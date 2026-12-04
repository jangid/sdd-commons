// Placeholder so `node --test tests/` has a test to run until real node tests land.
import { test } from "node:test";
import assert from "node:assert";

test("node test runner is wired up", () => {
  assert.strictEqual(1 + 1, 2);
});
