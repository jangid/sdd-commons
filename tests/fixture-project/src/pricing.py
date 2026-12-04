"""Pricing helpers. All amounts are integers in pence, so no rounding questions arise."""


def subtotal(prices):
    """Return the sum of a list of line-item prices, in pence."""
    return sum(prices)
