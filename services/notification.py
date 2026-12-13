from uuid import UUID, uuid4

from services.common import Message, Page, Size, Store, app_for, consume_one, page as make_page

store = Store("notifications", """
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY, orderId TEXT NOT NULL UNIQUE, message TEXT NOT NULL, eventId TEXT NOT NULL UNIQUE
);
""")


def record(event: Message):
    with store.open(write=True) as db:
        db.execute("INSERT OR IGNORE INTO notifications VALUES (?,?,?,?)",
                   (str(uuid4()), str(event.payload.orderId), "Заказ подтверждён.", str(event.eventId)))


app = app_for("notification-service", lambda: consume_one("notification-service", record))


@app.get("/api/v1/notifications")
def notifications(orderId: UUID | None = None, page: Page = 1, size: Size = 20):
    condition, args = ("WHERE orderId=?", (str(orderId),)) if orderId else ("", ())
    with store.open() as db:
        total = db.execute(f"SELECT COUNT(*) FROM notifications {condition}", args).fetchone()[0]
        rows = db.execute(f"SELECT id,orderId,message FROM notifications {condition} ORDER BY rowid LIMIT ? OFFSET ?",
                          (*args, size, (page - 1) * size)).fetchall()
    return make_page(rows, page, size, total)
