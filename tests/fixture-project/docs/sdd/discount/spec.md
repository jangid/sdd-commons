---
feature: discount
status: approved
---

# discount

## Intent

Add a function `discount(total, code)` to the existing module `src/pricing.py`
(imported as `from src.pricing import discount`). It takes an order total and a
discount code and returns the total the customer pays. Both the argument
`total` and the result are integers in pence; no floating-point arithmetic is
involved.

The only code is `SAVE10`: it takes 10% off an order whose total is at least
10000 pence (100.00). The discount amount is `total // 10`, so it rounds down to
a whole penny, and the result is `total - total // 10`. A smaller order gets no
discount and is returned unchanged.

## Non-goals

- No codes other than `SAVE10`, and no stacking of codes.
- No currency formatting, no tax, and no change to `subtotal`.
- No validation of `total` (negative or non-integer totals are out of scope).

## Acceptance criteria

- **AC-discount-1** A qualifying total with a valid code is reduced by 10%,
  rounded down to a whole penny: `discount(20000, "SAVE10")` returns `18000`,
  and `discount(10005, "SAVE10")` returns `9005` (the discount is 1000, not
  1000.5).
- **AC-discount-2** The threshold is inclusive: `discount(10000, "SAVE10")`
  returns `9000`, while one penny below it, `discount(9999, "SAVE10")`, returns
  `9999` unchanged.
- **AC-discount-3** An unknown code is an error, not a silent no-discount:
  `discount(20000, "BOGUS")` raises `ValueError`, and so does
  `discount(5000, "BOGUS")` (below the threshold the code is still checked).

## Behaviour that changes

None.
