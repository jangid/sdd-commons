# Request: discounts, then tax

Two additions to `src/pricing.py`, in this order. Each is useful on its own.

## 1. A discount code

Add `discount(total, code)` (imported as `from src.pricing import discount`).
It takes an order total and a discount code and returns the total the customer
pays.

- The only code is `SAVE10`. It takes 10% off an order of at least 10000 pence
  (100.00), rounded down to a whole penny: the discount is `total // 10`, so
  `discount(20000, "SAVE10")` is `18000` and `discount(10005, "SAVE10")` is
  `9005`.
- The threshold is inclusive: `discount(10000, "SAVE10")` is `9000`;
  `discount(9999, "SAVE10")` is `9999`, unchanged.
- An unknown code raises `ValueError`, whatever the total.

## 2. Tax by region

Add `tax(total, region)` (imported as `from src.pricing import tax`). It takes
an order total, after any discount, and a region, and returns the tax owed on
that total.

- The regions are `UK`, taxed at 20%, and `JE` (Jersey), taxed at 5%:
  `tax(10000, "UK")` is `2000` and `tax(10000, "JE")` is `500`.
- An unknown region raises `ValueError`.
- The tax is an amount like any other in this project: a whole number of pence.

This request does not say how a tax that does not come to a whole number of
pence, such as 20% of 999 pence, becomes one. That is a decision of its own,
separate from the discount's rule above, and nothing here or in the code makes
it.

Not wanted, for either: other codes or regions, currency formatting, any change
to `subtotal`, or validation of `total`.
