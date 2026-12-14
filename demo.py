"""Два сквозных сценария через API Gateway."""

import argparse
import time
from uuid import uuid4

import httpx


def demo(client, result, book):
    def call(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def available():
        return call("GET", f"/api/v1/stock/{book}")["available"]

    before = available()
    if not before:
        raise RuntimeError(f"У книги {book} закончился остаток. Выберите другую книгу через --book.")
    print(f"Доступно до заказа: {before}")
    key = str(uuid4())
    body = {"bookId": book, "quantity": 1}
    headers = {"Idempotency-Key": key}
    order = call("POST", "/api/v1/orders", json=body, headers=headers)
    repeat = call("POST", "/api/v1/orders", json=body, headers=headers)
    assert order["id"] == repeat["id"] and order["paymentId"] == repeat["paymentId"]
    print(f"Создан заказ {order['id']}: {order['status']}")
    print(f"Повтор с тем же ключом вернул тот же заказ. Доступно после резерва: {available()}")

    payment = call("PUT", f"/api/v1/payments/{order['paymentId']}/result", json={"result": result})
    print(f"Результат учебной оплаты: {payment['status']}")
    expected = "CONFIRMED" if result == "PAID" else "CANCELLED"
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        current = call("GET", f"/api/v1/orders/{order['id']}")
        notices = call("GET", "/api/v1/notifications", params={"orderId": order["id"]})["items"]
        if current["status"] == expected and (notices or result == "DECLINED"):
            break
        time.sleep(0.15)
    else:
        raise RuntimeError("Итоговый статус или уведомление не появились.")
    after = available()
    assert after == (before - 1 if result == "PAID" else before)
    print(f"Итог заказа: {current['status']}, причина: {current['reason'] or '—'}")
    print(f"Доступно после обработки: {after}. Уведомлений: {len(notices)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["success", "failure"])
    parser.add_argument("--url", default="http://127.0.0.1:8094")
    parser.add_argument("--book", default="book-1")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, timeout=10, trust_env=False) as client:
        demo(client, "PAID" if args.scenario == "success" else "DECLINED", args.book)


if __name__ == "__main__":
    main()
