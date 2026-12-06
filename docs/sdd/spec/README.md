# System specification

This repository has no areas, and it does not run sdd on itself: it has no
`.sdd/config.toml`, so `sddcheck.py` refuses it and the write hook allows
everything here. The `sdd` plugin's behaviour is pinned by the tests under
`tests/` (the checker, the write hook, the workflows against stubbed agents, the
plugin's shape and the fixture project), not by criteria here.

Those tests contain AC-shaped strings (`AC-p-1`, `AC-pricing-1` and the like) as
test data. If a config were ever added, `coverage` would read them as dangling
ids, so specifying this repository would start by keeping them out of the test
globs' sight or out of token shape.
