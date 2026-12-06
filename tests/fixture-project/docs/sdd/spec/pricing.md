---
area: pricing
next: 3
---

# pricing

## Purpose

The amounts an order is priced from, in `src/pricing.py` (imported as
`from src.pricing import subtotal`). Every amount, argument and result alike, is
an integer number of pence; no floating-point arithmetic is involved.

## Criteria

- **AC-pricing-1** `subtotal(prices)` returns the sum of a list of line-item
  prices: `subtotal([250, 500, 1250])` returns `2000`.
- **AC-pricing-2** `subtotal` of an empty list is zero: `subtotal([])` returns
  `0`.
