import socket
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from run_local import launch, shutdown, wait_until_ready


class BookshopIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sockets = cls.enterClassContext(TemporaryDirectory(prefix="bookshop-test-", dir="/tmp"))
        data = Path(cls.enterClassContext(TemporaryDirectory()))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # У некоторых CI-песочниц AF_UNIX отключён, тогда тестируем через TCP loopback.
        try:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.bind(str(Path(sockets) / "probe.sock"))
        except (AttributeError, OSError):
            sockets = None
        processes, local_ports = launch(sockets, data, port)
        cls.addClassCleanup(shutdown, processes)
        wait_until_ready(processes, sockets, local_ports)
        cls.client = cls.enterClassContext(httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False))

    def status(self, method, path, expected, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        return response

    def stock(self, book):
        return self.status("GET", f"/api/v1/stock/{book}", 200).json()["available"]

    def wait_for(self, test):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            value = test()
            if value:
                return value
            time.sleep(0.1)
        self.fail("Ожидаемое состояние не появилось.")

    def create(self, book, key=None, quantity=1):
        headers = {"Idempotency-Key": key or str(uuid4())}
        return self.status("POST", "/api/v1/orders", 201, headers=headers,
                           json={"bookId": book, "quantity": quantity}).json()

    def use_payment(self, order, result):
        return self.status("PUT", f"/api/v1/payments/{order['paymentId']}/result", 200, json={"result": result}).json()

    def reached(self, order, status):
        path = f"/api/v1/orders/{order['id']}"
        def ready():
            item = self.status("GET", path, 200).json()
            return item if item["status"] == status else None
        return self.wait_for(ready)

    def notices(self, order):
        return self.status("GET", "/api/v1/notifications", 200, params={"orderId": order["id"]}).json()["items"]

    def test_catalog_pagination_and_gateway_boundary(self):
        first = self.status("GET", "/api/v1/books?page=1&size=1", 200).json()
        second = self.status("GET", "/api/v1/books?page=2&size=1", 200).json()
        self.assertEqual((first["total"], len(first["items"])), (3, 1))
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.status("GET", "/internal/v1/books/book-1", 404)
        invalid = self.status("GET", "/api/v1/books?size=0", 422)
        self.assertEqual(invalid.headers["content-type"], "application/problem+json")
        self.assertEqual(invalid.json()["status"], 422)

    def test_success_and_retries(self):
        book, key = "book-1", str(uuid4())
        before = self.stock(book)
        order = self.create(book, key)
        self.assertEqual(order["status"], "PENDING_PAYMENT")
        duplicate = self.create(book, key)
        self.assertEqual((duplicate["id"], duplicate["paymentId"]), (order["id"], order["paymentId"]))
        self.assertEqual(self.stock(book), before - 1)
        self.status("POST", "/api/v1/orders", 409, headers={"Idempotency-Key": key},
                    json={"bookId": book, "quantity": 2})
        paid = self.use_payment(order, "PAID")
        self.assertEqual(self.use_payment(order, "PAID"), paid)
        self.assertEqual(paid["status"], "PAID")
        self.reached(order, "CONFIRMED")
        self.assertEqual(self.stock(book), before - 1)
        self.assertEqual(len(self.wait_for(lambda: self.notices(order))), 1)

    def test_declined_payment_releases_reservation(self):
        book = "book-2"
        before = self.stock(book)
        order = self.create(book)
        self.assertEqual(self.stock(book), before - 1)
        self.use_payment(order, "DECLINED")
        cancelled = self.reached(order, "CANCELLED")
        self.assertEqual(cancelled["reason"], "PAYMENT_DECLINED")
        self.assertEqual(self.stock(book), before)
        self.assertEqual(self.notices(order), [])

    def test_stock_conflict_does_not_create_payment(self):
        book = "book-3"
        before = self.stock(book)
        order = self.create(book, quantity=100)
        self.assertEqual((order["status"], order["reason"], order["paymentId"]),
                         ("CANCELLED", "OUT_OF_STOCK", None))
        self.assertEqual(self.stock(book), before)
