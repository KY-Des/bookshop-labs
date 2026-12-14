"""Учебный брокер: отдельные очереди, получение сообщения и явный ACK."""

import json
from uuid import UUID

from services.common import Message, Problem, Store, app_for, topics

store = Store("broker", """
CREATE TABLE IF NOT EXISTS deliveries (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, eventId TEXT NOT NULL UNIQUE,
    queue TEXT NOT NULL, message TEXT NOT NULL, ack INTEGER NOT NULL DEFAULT 0
);
""")
app = app_for("broker")


@app.post("/messages", status_code=202)
def publish(message: Message):
    is_payment = message.eventType.startswith("payment.")
    if is_payment != (message.payload.paymentId is not None) or message.payload.orderId != message.correlationId:
        raise Problem(422, "Поля события не соответствуют его типу.")
    content = json.dumps(message.model_dump(mode="json", exclude_none=True), sort_keys=True)
    with store.open(write=True) as db:
        current = db.execute("SELECT message FROM deliveries WHERE eventId=?", (str(message.eventId),)).fetchone()
        if current and current["message"] != content:
            raise Problem(409, "Этот eventId уже используется для другого события.")
        db.execute("INSERT OR IGNORE INTO deliveries (eventId,queue,message) VALUES (?,?,?)",
                   (str(message.eventId), topics[message.eventType], content))
    return {"eventId": str(message.eventId)}


@app.get("/queues/{queue}")
def peek(queue: str):
    with store.open() as db:
        row = db.execute("SELECT message FROM deliveries WHERE queue=? AND ack=0 ORDER BY seq LIMIT 1", (queue,)).fetchone()
    return json.loads(row["message"]) if row else None


@app.put("/queues/{queue}/{event_id}/ack")
def ack(queue: str, event_id: UUID):
    with store.open(write=True) as db:
        db.execute("UPDATE deliveries SET ack=1 WHERE queue=? AND eventId=?", (queue, str(event_id)))
    return {"ack": str(event_id)}


@app.get("/diagnostics/orders/{order_id}/events", include_in_schema=False)
def inspect_events(order_id: UUID):
    """События заказа и данные об их обработке из журнала брокера."""
    with store.open() as db:
        rows = db.execute(
            """SELECT eventId, queue, ack, json_extract(message, '$.eventType') AS eventType
               FROM deliveries
               WHERE json_extract(message, '$.correlationId') = ?
               ORDER BY seq""",
            (str(order_id),),
        ).fetchall()
    return [dict(row) for row in rows]
