from typing import Literal
from uuid import UUID

from services.common import BookId, BookQuantity, Problem, RequestModel, Store, app_for

store = Store("inventory", """
CREATE TABLE IF NOT EXISTS stock (
    bookId TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK (available >= 0)
);
CREATE TABLE IF NOT EXISTS reservations (
    orderId TEXT PRIMARY KEY, bookId TEXT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL
);
INSERT OR IGNORE INTO stock VALUES ('book-1',8),('book-2',5),('book-3',6);
""")
app = app_for("inventory-service")


class InventoryResult(RequestModel):
    status: Literal["COMMITTED", "RELEASED"]


def load_stock(db, book_id):
    row = db.execute("SELECT * FROM stock WHERE bookId=?", (book_id,)).fetchone()
    if row is None:
        raise Problem(404, "Нет складской записи для этой книги.")
    return row


@app.get("/api/v1/stock/{book_id}")
def stock(book_id: BookId):
    with store.open() as db:
        return dict(load_stock(db, book_id))


@app.put("/internal/v1/reservations/{order_id}")
def hold(order_id: UUID, body: BookQuantity):
    with store.open(write=True) as db:
        current = db.execute("SELECT * FROM reservations WHERE orderId=?", (str(order_id),)).fetchone()
        if current:
            if current["bookId"] != body.bookId or current["quantity"] != body.quantity:
                raise Problem(409, "Для заказа уже есть резерв с другими данными.")
            return dict(current)
        row = load_stock(db, body.bookId)
        if row["available"] < body.quantity:
            raise Problem(409, "Недостаточно книг в наличии.")
        db.execute("UPDATE stock SET available=available-? WHERE bookId=?", (body.quantity, body.bookId))
        db.execute("INSERT INTO reservations VALUES (?,?,?,?)", (str(order_id), body.bookId, body.quantity, "HELD"))
    return {"orderId": str(order_id), **body.model_dump(), "status": "HELD"}


@app.put("/internal/v1/reservations/{order_id}/status")
def finish(order_id: UUID, body: InventoryResult):
    with store.open(write=True) as db:
        current = db.execute("SELECT * FROM reservations WHERE orderId=?", (str(order_id),)).fetchone()
        if current is None:
            raise Problem(404, "Резерв не найден.")
        if current["status"] == body.status:
            return dict(current)
        if current["status"] != "HELD":
            raise Problem(409, "Резерв уже завершён другим результатом.")
        if body.status == "RELEASED":
            db.execute("UPDATE stock SET available=available+? WHERE bookId=?", (current["quantity"], current["bookId"]))
        db.execute("UPDATE reservations SET status=? WHERE orderId=?", (body.status, str(order_id)))
    return {**dict(current), "status": body.status}


@app.get("/diagnostics/orders/{order_id}/reservation", include_in_schema=False)
def inspect_reservation(order_id: UUID):
    """Фактическое состояние резерва для экрана защиты."""
    with store.open() as db:
        row = db.execute("SELECT * FROM reservations WHERE orderId=?", (str(order_id),)).fetchone()
    return dict(row) if row else None
