"""Общий формат ошибок, SQLite и обмен событиями."""

import json
import logging
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Header, Path as PathParam, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

log = logging.getLogger("uvicorn.error")
BookId = Annotated[str, PathParam(pattern=r"^[a-zA-Z0-9-]+$")]
OrderKey = Annotated[UUID, Header(alias="Idempotency-Key")]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
Size = Annotated[int, Query(ge=1, le=100)]
topics = {
    "payment.completed": "order-service",
    "payment.failed": "order-service",
    "order.confirmed": "notification-service",
}
OUTBOX = """
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY, message TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0
);
"""


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BookQuantity(RequestModel):
    bookId: Annotated[str, Field(pattern=r"^[a-zA-Z0-9-]+$")]
    quantity: Annotated[int, Field(strict=True, ge=1, le=100)]


class MessagePayload(RequestModel):
    orderId: UUID
    paymentId: UUID | None = None


class Message(RequestModel):
    eventId: UUID
    eventType: Literal["payment.completed", "payment.failed", "order.confirmed"]
    occurredAt: datetime
    schemaVersion: Literal[1]
    correlationId: UUID
    payload: MessagePayload


class Problem(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def error_response(status: int, detail: str) -> JSONResponse:
    titles = {
        404: "Ресурс не найден", 405: "Метод не поддерживается",
        409: "Конфликт", 422: "Ошибка проверки данных", 503: "Сервис временно недоступен",
    }
    return JSONResponse(
        {"type": "about:blank", "title": titles.get(status, "Ошибка запроса"),
         "status": status, "detail": detail},
        status_code=status, media_type="application/problem+json",
    )


def app_for(service: str, work: Callable[[], None] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        stop = Event()

        def run_worker() -> None:
            while not stop.is_set():
                try:
                    work()
                except Problem as error:
                    log.warning("Повтор фоновой обработки %s: %s", service, error)
                    stop.wait(1)
                except Exception:
                    log.exception("Повтор фоновой обработки %s", service)
                    stop.wait(1)
                stop.wait(0.25)

        worker = Thread(target=run_worker, daemon=True) if work else None
        if worker:
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                worker.join(timeout=3)

    app = FastAPI(title=service, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Problem)
    async def handle_problem(_, error: Problem):
        return error_response(error.status, error.detail)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_, error: RequestValidationError):
        message = "; ".join(".".join(map(str, item["loc"])) for item in error.errors())
        return error_response(422, f"Проверьте поля и параметры: {message}.")

    @app.exception_handler(HTTPException)
    async def handle_http(_, error: HTTPException):
        return error_response(error.status_code, str(error.detail))

    @app.exception_handler(sqlite3.Error)
    async def handle_storage(_, error: sqlite3.Error):
        log.error("Ошибка хранилища %s: %s", service, error)
        return error_response(503, "Хранилище временно недоступно.")

    @app.get("/health")
    def health():
        return {"service": service, "status": "ok"}

    return app


class Store:
    def __init__(self, filename: str, schema: str):
        self.path = Path(os.environ.get("DATA_DIR", ".data")) / (filename + ".sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.open() as db:
            db.executescript(schema)

    @contextmanager
    def open(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()


def address(service: str) -> str:
    return os.environ.get(service.upper() + "_URL", f"http://{service}:8000")


def socket_path(service: str) -> str | None:
    directory = os.environ.get("LAB_SOCKET_DIR")
    return str(Path(directory) / f"{service}.sock") if directory else None


def request(service: str, method: str, path: str, **kwargs):
    try:
        with httpx.Client(timeout=2, trust_env=False, transport=httpx.HTTPTransport(uds=socket_path(service))) as client:
            response = client.request(method, address(service) + path, **kwargs)
    except httpx.RequestError as error:
        raise Problem(503, f"Сервис {service} временно не отвечает.") from error
    if response.is_error:
        detail = f"Сервис {service} вернул ошибку."
        if response.headers.get("content-type", "").startswith("application/problem+json"):
            detail = response.json().get("detail", detail)
        raise Problem(response.status_code if response.status_code < 500 else 503, detail)
    return response.json()


def page(items, number, size, total):
    return {"items": [dict(row) for row in items], "page": number, "size": size, "total": total}


def enqueue(db, event_type, order_id, **fields):
    message = {
        "eventId": str(uuid4()), "eventType": event_type, "schemaVersion": 1,
        "occurredAt": datetime.now(timezone.utc).isoformat(),
        "correlationId": order_id, "payload": {"orderId": order_id, **fields},
    }
    db.execute("INSERT INTO outbox (event_id,message) VALUES (?,?)",
               (message["eventId"], json.dumps(message)))


def publish_pending(store: Store):
    with store.open() as db:
        events = db.execute("SELECT event_id,message FROM outbox WHERE sent=0 ORDER BY rowid LIMIT 8").fetchall()
    for event in events:
        request("broker", "POST", "/messages", json=json.loads(event["message"]))
        with store.open(write=True) as db:
            db.execute("UPDATE outbox SET sent=1 WHERE event_id=?", (event["event_id"],))


def consume_one(queue: str, handle: Callable[[Message], None]):
    message = request("broker", "GET", f"/queues/{queue}")
    if message is not None:
        event = Message.model_validate(message)
        handle(event)
        request("broker", "PUT", f"/queues/{queue}/{event.eventId}/ack")
