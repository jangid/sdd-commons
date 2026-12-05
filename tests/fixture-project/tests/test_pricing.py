import unittest

from src.pricing import subtotal


class SubtotalTest(unittest.TestCase):
    # AC-pricing-1
    def test_subtotal_sums_line_items(self):
        self.assertEqual(subtotal([250, 500, 1250]), 2000)

    # AC-pricing-2
    def test_subtotal_of_no_items_is_zero(self):
        self.assertEqual(subtotal([]), 0)


if __name__ == "__main__":
    unittest.main()
