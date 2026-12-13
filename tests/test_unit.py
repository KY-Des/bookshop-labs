import os
import unittest
from importlib import reload
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from services.common import BookQuantity, Problem


class ReservationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"DATA_DIR": directory}):
            from services import inventory
            self.inventory = reload(inventory)
        self.order_id = uuid4()
        self.body = BookQuantity(bookId="book-1", quantity=2)

    def test_repeat_hold_does_not_change_stock_twice(self):
        first = self.inventory.hold(self.order_id, self.body)
        self.assertEqual(self.inventory.hold(self.order_id, self.body), first)
        self.assertEqual(self.inventory.stock("book-1")["available"], 6)

    def test_release_restores_stock_once(self):
        self.inventory.hold(self.order_id, self.body)
        result = self.inventory.InventoryResult(status="RELEASED")
        self.inventory.finish(self.order_id, result)
        self.inventory.finish(self.order_id, result)
        self.assertEqual(self.inventory.stock("book-1")["available"], 8)

    def test_commit_and_release_conflict(self):
        self.inventory.hold(self.order_id, self.body)
        self.inventory.finish(self.order_id, self.inventory.InventoryResult(status="COMMITTED"))
        with self.assertRaises(Problem) as failure:
            self.inventory.finish(self.order_id, self.inventory.InventoryResult(status="RELEASED"))
        self.assertEqual(failure.exception.status, 409)
        self.assertEqual(self.inventory.stock("book-1")["available"], 6)
