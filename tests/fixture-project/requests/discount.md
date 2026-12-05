# Request: a discount code at checkout

Add a function `discount(total, code)` to `src/pricing.py` (imported as
`from src.pricing import discount`). It takes an order total and a discount
code and returns the total the customer pays. Like every amount in this
project, the total and the result are integers in pence.

What it must do:

1. The only code is `SAVE10`. It takes 10% off an order of at least 10000 pence
   (100.00), rounded down to a whole penny: the discount is `total // 10`, so
   `discount(20000, "SAVE10")` is `18000` and `discount(10005, "SAVE10")` is
   `9005`.
2. The threshold is inclusive: `discount(10000, "SAVE10")` is `9000`, while one
   penny below it, `discount(9999, "SAVE10")`, is `9999`, unchanged.
3. An unknown code is an error, not a silent no-discount:
   `discount(20000, "BOGUS")` raises `ValueError`, and so does
   `discount(5000, "BOGUS")` (the code is checked below the threshold too).

Not wanted: other codes, stacking codes, currency formatting, any change to
`subtotal`, or validation of `total` (a negative or non-integer total is out of
scope).
