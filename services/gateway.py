import re
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from services.common import Problem, address, app_for, socket_path

app = app_for("gateway")
web = Path(__file__).with_name("web")
app.mount("/assets", StaticFiles(directory=web), name="assets")


@app.get("/")
def demo_page():
    return FileResponse(web / "index.html")


@app.get("/demo/orders/{order_id}/events")
async def demo_events(order_id: UUID, incoming: Request):
    return await send("broker", incoming, f"/diagnostics/orders/{order_id}/events")


@app.get("/demo/orders/{order_id}/reservation")
async def demo_reservation(order_id: UUID, incoming: Request):
    return await send("inventory", incoming, f"/diagnostics/orders/{order_id}/reservation")


routes = (
    ("GET", re.compile(r"books"), "catalog"),
    ("GET", re.compile(r"stock/[A-Za-z0-9-]+"), "inventory"),
    ("POST", re.compile(r"orders"), "order"),
    ("GET", re.compile(r"orders/[A-Za-z0-9-]+"), "order"),
    ("PUT", re.compile(r"payments/[A-Za-z0-9-]+/result"), "payment"),
    ("GET", re.compile(r"notifications"), "notification"),
)


@app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT"])
async def forward(path: str, incoming: Request):
    for method, pattern, service in routes:
        if incoming.method == method and pattern.fullmatch(path):
            break
    else:
        raise Problem(404, "Маршрут не открыт в API Gateway.")

    return await send(service, incoming, "/api/v1/" + path)


async def send(service: str, incoming: Request, path: str):
    headers = {name: incoming.headers[name] for name in ("content-type", "idempotency-key") if name in incoming.headers}
    try:
        transport = httpx.AsyncHTTPTransport(uds=socket_path(service))
        async with httpx.AsyncClient(timeout=10, trust_env=False, transport=transport) as client:
            response = await client.request(incoming.method, address(service) + path,
                                            params=incoming.query_params, headers=headers,
                                            content=await incoming.body())
    except httpx.RequestError as error:
        raise Problem(503, f"Сервис {service} временно не отвечает.") from error
    return Response(content=response.content, status_code=response.status_code,
                    media_type=response.headers.get("content-type", "application/json"))
