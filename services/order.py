import logging
from threading import Lock
from uuid import UUID, uuid4

from services.common import (
    BookQuantity, Message, OrderKey, OUTBOX, Problem, Store, app_for,
    consume_one, enqueue, publish_pending, request,
)

log = logging.getLogger("uvicorn.error")
store = Store("orders", """
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE,
    bookId TEXT NOT NULL, quantity INTEGER NOT NULL, totalKopecks INTEGER NOT NULL,
    currency TEXT NOT NULL, status TEXT NOT NULL, paymentId TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS received (event_id TEXT PRIMARY KEY);
""" + OUTBOX)
creation_lock = Lock()
selection = "id,bookId,quantity,totalKopecks,currency,status,paymentId,reason"


def find_order(order_id: str):
    with store.open() as db:
        return db.execute(f"SELECT {selection} FROM orders WHERE id=?", (order_id,)).fetchone()


def payment_received(event: Message):
    order_id = str(event.payload.orderId)
    event_id = str(event.eventId)
    paid = event.eventType == "payment.completed"
    new_order_status = "CONFIRMED" if paid else "CANCELLED"
    reservation_status = "COMMITTED" if paid else "RELEASED"
    reason = None if paid else "PAYMENT_DECLINED"

    with store.open() as db:
        if db.execute("SELECT 1 FROM received WHERE event_id=?", (event_id,)).fetchone():
            return
        order = db.execute("SELECT status,paymentId FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None or order["paymentId"] != str(event.payload.paymentId):
        raise Problem(503, "Заказ пока не готов к обработке результата платежа.")
    if order["status"] == new_order_status:
        with store.open(write=True) as db:
            db.execute("INSERT OR IGNORE INTO received VALUES (?)", (event_id,))
        return
    if order["status"] != "PENDING_PAYMENT":
        raise Problem(409, "Результат платежа конфликтует со статусом заказа.")

    request("inventory", "PUT", f"/internal/v1/reservations/{order_id}/status", json={"status": reservation_status})
    with store.open(write=True) as db:
        db.execute("UPDATE orders SET status=?,reason=? WHERE id=?", (new_order_status, reason, order_id))
        db.execute("INSERT INTO received VALUES (?)", (event_id,))
        if paid:
            enqueue(db, "order.confirmed", order_id)
    log.info("Заказ %s: %s, резерв %s", order_id, new_order_status, reservation_status)


def process_events():
    publish_pending(store)
    consume_one("order-service", payment_received)


app = app_for("order-service", process_events)


@app.post("/api/v1/orders", status_code=201)
def create(body: BookQuantity, key: OrderKey):
    # Один worker обслуживает сервис. Блокировка защищает от одновременных повторов POST.
    with creation_lock:
        with store.open() as db:
            existing = db.execute(f"SELECT {selection} FROM orders WHERE key=?", (str(key),)).fetchone()
        if existing:
            if existing["bookId"] != body.bookId or existing["quantity"] != body.quantity:
                raise Problem(409, "Этот Idempotency-Key уже связан с другим запросом.")
            if existing["status"] != "PROCESSING":
                return dict(existing)
            order_id = existing["id"]
            amount, currency = existing["totalKopecks"], existing["currency"]
        else:
            book = request("catalog", "GET", f"/internal/v1/books/{body.bookId}")
            order_id = str(uuid4())
            amount, currency = book["priceKopecks"] * body.quantity, book["currency"]
            with store.open(write=True) as db:
                db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)",
                           (order_id, str(key), body.bookId, body.quantity, amount, currency, "PROCESSING", None, None))

        try:
            request("inventory", "PUT", f"/internal/v1/reservations/{order_id}", json=body.model_dump())
        except Problem as error:
            if error.status != 409:
                raise
            with store.open(write=True) as db:
                db.execute("UPDATE orders SET status='CANCELLED',reason='OUT_OF_STOCK' WHERE id=?", (order_id,))
            return dict(find_order(order_id))

        payment = request("payment", "POST", "/internal/v1/payments",
                          json={"orderId": order_id, "amountKopecks": amount, "currency": currency},
                          headers={"Idempotency-Key": order_id})
        with store.open(write=True) as db:
            db.execute("UPDATE orders SET status='PENDING_PAYMENT',paymentId=? WHERE id=?", (payment["id"], order_id))
        return dict(find_order(order_id))


@app.get("/api/v1/orders/{order_id}")
def get(order_id: UUID):
    order = find_order(str(order_id))
    if order is None:
        raise Problem(404, "Заказ не найден.")
    return dict(order)
