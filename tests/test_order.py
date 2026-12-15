import os
import unittest
from importlib import reload
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from services.common import BookQuantity


class OrderTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"DATA_DIR": directory}):
            from services import order
            self.order = reload(order)

    def test_repeated_key_reuses_order_and_payment(self):
        payment_id = str(uuid4())
        book = BookQuantity(bookId="book-1", quantity=2)
        key = uuid4()
        replies = [{"priceKopecks": 79900, "currency": "RUB"}, {}, {"id": payment_id}]

        with patch.object(self.order, "request", side_effect=replies) as request:
            first = self.order.create(book, key)
            repeated = self.order.create(book, key)

        self.assertEqual(first["status"], "PENDING_PAYMENT")
        self.assertEqual(first["totalKopecks"], 159800)
        self.assertEqual(first["paymentId"], payment_id)
        self.assertEqual(repeated, first)
        self.assertEqual(request.call_count, 3)
