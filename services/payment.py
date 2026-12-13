from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field

from services.common import OrderKey, OUTBOX, Problem, RequestModel, Store, app_for, enqueue, publish_pending

store = Store("payments", """
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, orderId TEXT NOT NULL UNIQUE, amountKopecks INTEGER NOT NULL,
    currency TEXT NOT NULL, status TEXT NOT NULL
);
""" + OUTBOX)
app = app_for("payment-service", lambda: publish_pending(store))
event_for = {"PAID": "payment.completed", "DECLINED": "payment.failed"}


class CreatePayment(RequestModel):
    orderId: UUID
    amountKopecks: Annotated[int, Field(strict=True, ge=0)]
    currency: Literal["RUB"]


class Result(RequestModel):
    result: Literal["PAID", "DECLINED"]


@app.post("/internal/v1/payments", status_code=201)
def create(body: CreatePayment, key: OrderKey):
    if key != body.orderId:
        raise Problem(409, "Ключ платежа должен совпадать с ID заказа.")
    with store.open(write=True) as db:
        current = db.execute("SELECT * FROM payments WHERE orderId=?", (str(body.orderId),)).fetchone()
        if current:
            if current["amountKopecks"] != body.amountKopecks or current["currency"] != body.currency:
                raise Problem(409, "Платёж с этим ключом уже создан на другую сумму.")
            return dict(current)
        payment_id = str(uuid4())
        db.execute("INSERT INTO payments VALUES (?,?,?,?,?)",
                   (payment_id, str(body.orderId), body.amountKopecks, body.currency, "PENDING"))
    return {"id": payment_id, **body.model_dump(mode="json"), "status": "PENDING"}


@app.put("/api/v1/payments/{payment_id}/result")
def resolve(payment_id: UUID, body: Result):
    with store.open(write=True) as db:
        row = db.execute("SELECT * FROM payments WHERE id=?", (str(payment_id),)).fetchone()
        if row is None:
            raise Problem(404, "Платёж не найден.")
        if row["status"] == body.result:
            return dict(row)
        if row["status"] != "PENDING":
            raise Problem(409, "Платёж уже завершён с другим результатом.")
        db.execute("UPDATE payments SET status=? WHERE id=?", (body.result, str(payment_id)))
        enqueue(db, event_for[body.result], row["orderId"], paymentId=str(payment_id))
    return {**dict(row), "status": body.result}
