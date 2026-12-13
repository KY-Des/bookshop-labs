from services.common import BookId, Page, Problem, Size, Store, app_for, page as make_page

store = Store("catalog", """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
    priceKopecks INTEGER NOT NULL CHECK (priceKopecks >= 0), currency TEXT NOT NULL
);
INSERT OR IGNORE INTO books VALUES
    ('book-1','Мастер и Маргарита','Михаил Булгаков',79900,'RUB'),
    ('book-2','Вино из одуванчиков','Рэй Брэдбери',64900,'RUB'),
    ('book-3','Маленький принц','Антуан де Сент-Экзюпери',49900,'RUB');
""")
app = app_for("catalog-service")


@app.get("/api/v1/books")
def list_books(page: Page = 1, size: Size = 20):
    with store.open() as db:
        total = db.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        rows = db.execute("SELECT * FROM books ORDER BY id LIMIT ? OFFSET ?", (size, (page - 1) * size)).fetchall()
    return make_page(rows, page, size, total)


@app.get("/internal/v1/books/{book_id}")
def book(book_id: BookId):
    with store.open() as db:
        row = db.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    if row is None:
        raise Problem(404, "Книга не найдена.")
    return dict(row)
