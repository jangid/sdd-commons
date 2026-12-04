import unittest

from src.pricing import subtotal


class SubtotalTest(unittest.TestCase):
    def test_subtotal_sums_line_items(self):
        self.assertEqual(subtotal([250, 500, 1250]), 2000)


if __name__ == "__main__":
    unittest.main()
