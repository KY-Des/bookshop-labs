import os
import unittest
from importlib import reload
from tempfile import TemporaryDirectory
from unittest.mock import patch

from services.common import Problem


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"DATA_DIR": directory}):
            from services import catalog
            self.catalog = reload(catalog)

    def test_second_page_returns_the_second_book(self):
        result = self.catalog.list_books(page=2, size=1)

        self.assertEqual(result["total"], 3)
        self.assertEqual([book["id"] for book in result["items"]], ["book-2"])

    def test_missing_book_returns_not_found(self):
        with self.assertRaises(Problem) as failure:
            self.catalog.book("unknown-book")

        self.assertEqual(failure.exception.status, 404)
