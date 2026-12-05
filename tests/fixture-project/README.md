# Fixture project

This is a fixture, not a project to build in place. It is a tiny Python project
at layout marker 6: a system specification with one area, `pricing`
(`docs/sdd/spec/pricing.md`), whose two criteria describe `subtotal` and are
named by the existing tests. No change has been started. Two requests under
`requests/` are what a release is proved from:

- `requests/discount.md`: one change, a `discount(total, code)` function, for
  `/sdd:spec` then `/sdd:build discount`;
- `requests/two-changes.md`: the same discount, then a `tax(total, region)`
  function, for `/sdd:run`. One point in it is settled by the specification and
  the code (every amount is an integer in pence); one is settled by nothing
  written (how a tax amount that is not a whole penny is rounded), so the run
  must ask it.

Do not run anything here: copy it to a scratch directory outside this
repository first. The procedure is in `CONTRIBUTING.md` at the repository root
(section "End-to-end runs, before a release").
