// Tests for plugins/sdd/workflows/build.js: planning and the per-chunk loop,
// above all its behaviour when something goes wrong.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

import { runWorkflow } from './workflow_harness.mjs'

const BUILD = fileURLToPath(new URL('../plugins/sdd/workflows/build.js', import.meta.url))

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

/** The run's args, with overrides. */
const A = (over = {}) => ({
  feature: 'f',
  base: 'sha-base',
  head: 'sha-head',
  testCommand: 'make test',
  mutationCommand: '',
  pluginRoot: '/plugin',
  chunks: null,
  ...over,
})

/** A chunk, with overrides. */
const C = (id, over = {}) => ({
  id,
  title: `title ${id}`,
  acs: [`AC-f-${id.slice(1)}`],
  interface: `fn_${id}()`,
  paths: [`src/${id}.py`],
  dependsOn: [],
  done: false,
  ...over,
})

const CLEAN = { integrityViolations: [], conflict: false, conflictPaths: [], conflictBranch: '' }
const PASS = { ...CLEAN, testsPass: true, failures: [] }
const FAIL = { ...CLEAN, testsPass: false, failures: [{ test: 't1', message: 'SECRET-TRACE' }] }
/** A merge that hit a conflict merging `branch` ('impl' | 'tests') and aborted it. */
const CONFLICT = (branch, paths) => ({ ...CLEAN, testsPass: false, failures: [], conflict: true, conflictPaths: paths, conflictBranch: branch })
const ruling = (r, over = {}) => ({ rulings: [{ test: 't1', ruling: r, citation: 'CITE', behaviour: 'B-TEXT', ...over }] })

const WORKED = { branch: 'b', summary: 's', aborted: false, reason: '' }

// What each agent answers unless a test overrides it. A function receives
// (call count for that exact label, the label). Every merge, replan, close and
// rewind returns a distinct fake sha so tip threading is visible.
const DEFAULTS = {
  plan: () => ({ chunks: [C('C1')], head: 'sha-plan' }),
  impl: () => WORKED,
  tests: () => WORKED,
  'fix-code': () => WORKED,
  'fix-test': () => WORKED,
  merge: () => PASS,
  arbiter: () => ruling('code'),
  replan: (n, label) => ({ chunk: C(label.split(':')[1]), head: `sha-${label}-${n}` }),
  close: (n, label) => ({ head: `sha-${label}-${n}` }),
  // A rewind reports the sha it was told to reset to, as a working one would.
  rewind: (n, label, prompt) => ({ head: prompt.match(/git reset --hard (\S+)/)[1] }),
}

/**
 * An agent stub. `over` maps an exact label ('merge:C1') or a label prefix
 * ('merge') to a result, or to a function of (call count, label, prompt). A value of
 * `null` simulates an agent that died. A merge result lacking `head` or
 * `testsHead` gets `sha-merge:<C>-<n>` and `sha-merge:<C>-<n>-tests`, so tests
 * need only state what matters to them.
 */
function stub(over) {
  const counts = {}
  return async (prompt, opts) => {
    const label = opts.label
    const prefix = label.split(':')[0]
    const n = (counts[label] = (counts[label] ?? 0) + 1)
    const v = label in over ? over[label] : prefix in over ? over[prefix] : DEFAULTS[prefix]
    const result = typeof v === 'function' ? v(n, label, prompt) : v
    if (prefix === 'merge' && result) {
      return { head: `sha-${label}-${n}`, testsHead: `sha-${label}-${n}-tests`, ...result }
    }
    return result
  }
}

const labels = (calls) => calls.map((c) => c.label)
const index = (calls, label) => labels(calls).indexOf(label)
const prompt = (calls, label, nth = 0) => calls.filter((c) => c.label === label)[nth].prompt
const build = (args, over = {}) => runWorkflow(BUILD, { args: A(args), agent: stub(over) })

// ---------------------------------------------------------------------------
// The brief's tests
// ---------------------------------------------------------------------------

test('happy path: two independent chunks build and close', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C2')] })
  assert.equal(result.status, 'built')
  assert.equal(result.blocked, null)
  assert.deepEqual(result.chunks, [{ id: 'C1', attempts: 0 }, { id: 'C2', attempts: 0 }])
  assert.deepEqual(labels(calls).filter((l) => l.startsWith('close:')), ['close:C1', 'close:C2'])
  assert.ok(index(calls, 'tests:C2') < index(calls, 'merge:C1')) // wave runs before merges
  assert.deepEqual(result.sabotage, [])
  assert.deepEqual(result.review, { rounds: 0, confirmed: [], dropped: [], advisory: [] })
})

test('implementer and test writer use their agent types in worktrees', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const impl = calls.find((c) => c.label === 'impl:C1').opts
  const tests = calls.find((c) => c.label === 'tests:C1').opts
  assert.equal(impl.agentType, 'sdd:implementer')
  assert.equal(impl.isolation, 'worktree')
  assert.equal(tests.agentType, 'sdd:test-writer')
  assert.equal(tests.isolation, 'worktree')
})

test('dependent chunk waits for its dependency to close', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] })
  assert.equal(result.status, 'built')
  assert.ok(index(calls, 'impl:C2') > index(calls, 'close:C1'))
  assert.ok(index(calls, 'tests:C2') > index(calls, 'close:C1'))
})

test('done chunks are skipped; null chunks triggers plan', async () => {
  const skipped = await build({ chunks: [C('C1', { done: true }), C('C2', { dependsOn: ['C1'] })] })
  assert.equal(skipped.result.status, 'built')
  assert.ok(!labels(skipped.calls).some((l) => l.endsWith(':C1')))
  assert.ok(!labels(skipped.calls).includes('plan'))
  assert.deepEqual(skipped.result.chunks, [{ id: 'C2', attempts: 0 }])

  const planned = await build({ chunks: null })
  assert.equal(labels(planned.calls)[0], 'plan')
  assert.equal(planned.result.status, 'built')
  assert.ok(labels(planned.calls).includes('close:C1'))
})

test('code ruling → fix-code then merge again', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('code') },
  )
  assert.equal(result.status, 'built')
  assert.deepEqual(labels(calls), ['impl:C1', 'tests:C1', 'merge:C1', 'arbiter:C1', 'fix-code:C1', 'merge:C1', 'close:C1'])
  assert.equal(result.chunks[0].attempts, 1)
  const fix = calls.find((c) => c.label === 'fix-code:C1').opts
  assert.equal(fix.agentType, 'sdd:implementer')
  assert.equal(fix.isolation, 'worktree')
})

test('fix-test prompt carries behaviour and reset, never the failure message', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('test') },
  )
  const p = prompt(calls, 'fix-test:C1')
  assert.ok(p.includes('B-TEXT') && p.includes('CITE'))
  assert.ok(p.includes('git reset --hard sha-merge:C1-1-tests')) // the tests branch sha merge reported
  assert.ok(!p.includes('SECRET-TRACE'))
  const fix = calls.find((c) => c.label === 'fix-test:C1').opts
  assert.equal(fix.agentType, 'sdd:test-writer')
  assert.equal(fix.isolation, 'worktree')
})

test('plan ruling → replan and the chunk restarts', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('plan') },
  )
  assert.equal(result.status, 'built')
  assert.equal(labels(calls).filter((l) => l === 'impl:C1').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'tests:C1').length, 2)
  assert.ok(index(calls, 'replan:C1') < labels(calls).lastIndexOf('impl:C1'))
  assert.equal(result.chunks[0].attempts, 1) // a replan is one repair round
  // The restart begins from the tip the replan returned.
  assert.ok(prompt(calls, 'impl:C1', 1).includes('git reset --hard sha-replan:C1-1'))
})

test('spec ruling blocks the run and nothing further is dispatched', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] },
    { 'merge:C1': FAIL, arbiter: ruling('spec', { citation: 'SPEC-PASSAGE', behaviour: 'WHICH-WAY?' }) },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'spec')
  assert.ok(result.blocked.detail.includes('SPEC-PASSAGE') && result.blocked.detail.includes('WHICH-WAY?'))
  assert.deepEqual(labels(calls).slice(-2), ['arbiter:C1', 'rewind:C1'])
})

test('attempt limit blocks the run', async () => {
  const { result, calls } = await build({ chunks: [C('C1')], maxAttempts: 2 }, { 'merge:C1': FAIL })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(result.blocked.where, 'C1')
  assert.equal(labels(calls).filter((l) => l === 'arbiter:C1').length, 2)
  assert.equal(result.chunks[0].attempts, 2)
  assert.ok(!labels(calls).includes('close:C1'))
})

test('attempt limit defaults to three', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { 'merge:C1': FAIL })
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(labels(calls).filter((l) => l === 'arbiter:C1').length, 3)
})

test('integrity violation blocks the run', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': { ...PASS, integrityViolations: ['tests/old_test.py'] } },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'merge:C1')
  assert.ok(result.blocked.detail.includes('tests/old_test.py'))
  assert.deepEqual(labels(calls).slice(-2), ['merge:C1', 'rewind:C1'])
})

test('null agent result blocks the run', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C2')] }, { 'impl:C1': null })
  assert.equal(result.status, 'blocked')
  assert.deepEqual({ kind: result.blocked.kind, where: result.blocked.where }, { kind: 'agent-died', where: 'impl:C1' })
  assert.ok(!labels(calls).some((l) => l.startsWith('merge:')))
})

test('every agent label that dies blocks with that label', async () => {
  const cases = [
    [{ chunks: null }, 'plan', {}],
    [{ chunks: [C('C1')] }, 'tests:C1', {}],
    [{ chunks: [C('C1')] }, 'merge:C1', {}],
    [{ chunks: [C('C1')] }, 'close:C1', {}],
    [{ chunks: [C('C1')] }, 'arbiter:C1', { 'merge:C1': FAIL }],
    [{ chunks: [C('C1')] }, 'fix-code:C1', { 'merge:C1': FAIL }],
    [{ chunks: [C('C1')] }, 'fix-test:C1', { 'merge:C1': FAIL, arbiter: ruling('test') }],
    [{ chunks: [C('C1')] }, 'replan:C1', { 'merge:C1': FAIL, arbiter: ruling('plan') }],
  ]
  for (const [args, label, over] of cases) {
    const { result, calls } = await build(args, { ...over, [label]: null })
    assert.equal(result.blocked?.kind, 'agent-died', label)
    assert.equal(result.blocked.where, label)
    // Only the rewind of the unfinished chunk may follow the dead agent.
    const after = labels(calls).slice(labels(calls).lastIndexOf(label) + 1)
    assert.ok(after.every((l) => l.startsWith('rewind:')), `nothing but a rewind follows ${label}: ${after}`)
  }
})

test('an agent that throws is treated as dead', async () => {
  const { result } = await build({ chunks: [C('C1')] }, {
    'merge:C1': () => {
      throw new Error('boom')
    },
  })
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(result.blocked.where, 'merge:C1')
})

test('no agent call sets a model', async () => {
  const { calls } = await build(
    { chunks: null },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: { rulings: [ruling('code').rulings[0], ruling('test').rulings[0]] } },
  )
  assert.ok(calls.length > 5)
  assert.ok(calls.every((c) => c.opts.model === undefined))
  assert.ok(calls.every((c) => c.opts.effort === undefined))
})

// ---------------------------------------------------------------------------
// Tip threading and integrity (decisions after the brief)
// ---------------------------------------------------------------------------

test('every worktree prompt resets to its target and records the start ref', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: { rulings: [ruling('code').rulings[0], ruling('test').rulings[0]] } },
  )
  const expected = {
    'impl:C1': 'sha-head',
    'tests:C1': 'sha-head',
    'fix-code:C1': 'sha-merge:C1-1', // the tip the failing merge returned
    'fix-test:C1': 'sha-merge:C1-1-tests',
  }
  const isolated = calls.filter((c) => c.opts.isolation === 'worktree')
  assert.deepEqual(isolated.map((c) => c.label).sort(), Object.keys(expected).sort())
  for (const c of isolated) {
    const reset = c.prompt.indexOf(`git reset --hard ${expected[c.label]}`)
    const ref = c.prompt.indexOf('git update-ref refs/worktree/sdd-start HEAD')
    assert.ok(reset >= 0, `${c.label} resets to ${expected[c.label]}`)
    assert.ok(ref > reset, `${c.label} records the start ref after the reset`)
  }
})

test('only replan and rewind, of the non-isolated agents, are given a reset', async () => {
  // C1 and C2 share a wave, so C2's pre-merge tip (close:C1's head) differs
  // from the tip C2 started from (sha-head). C2 is replanned once, then a spec
  // ruling blocks it and the run rewinds to the tip after the amendment.
  const { calls } = await build(
    { chunks: [C('C1'), C('C2')] },
    { 'merge:C2': FAIL, arbiter: (n, label) => (label === 'arbiter:C2' && n === 1 ? ruling('plan') : ruling('spec')) },
  )
  const plain = calls.filter((c) => c.opts.isolation === undefined)
  assert.deepEqual(new Set(plain.map((c) => c.label.split(':')[0])), new Set(['merge', 'arbiter', 'replan', 'close', 'rewind']))
  for (const c of plain) {
    if (c.label === 'replan:C2' || c.label === 'rewind:C2') continue
    assert.ok(!c.prompt.includes('git reset'), c.label)
  }
  const p = prompt(calls, 'replan:C2')
  assert.ok(p.includes('git reset --hard sha-close:C1-1'), 'replan resets to C2 pre-merge tip')
  assert.ok(p.indexOf('git reset --hard') < p.indexOf('plan.md'), 'the reset comes before the amendment')
  assert.ok(prompt(calls, 'rewind:C2').includes('git reset --hard sha-replan:C2-1'), 'rewind keeps the amendment')
})

test('after a plan ruling the restarted test writer starts from the replan head, not the failed merge', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('plan'), replan: { chunk: C('C1'), head: 'sha-amended' } },
  )
  const p = prompt(calls, 'tests:C1', 1)
  assert.ok(p.includes('git reset --hard sha-amended'))
  assert.ok(!p.includes('sha-merge:C1-1'), 'the tip holding the failed merge is not the restart base')
  // The restarted chunk's branches are checked from the replan head.
  const m = prompt(calls, 'merge:C1', 1)
  assert.ok(m.includes('--role implementer --start sha-amended'))
  assert.ok(m.includes('--role test-writer --start sha-amended'))
})

test('a second plan ruling resets to the tip after the first amendment', async () => {
  const { calls } = await build(
    { chunks: [C('C1')], maxAttempts: 3 },
    {
      'merge:C1': (n) => (n <= 2 ? FAIL : PASS),
      arbiter: ruling('plan'),
      replan: (n) => ({ chunk: C('C1'), head: `sha-amended-${n}` }),
    },
  )
  assert.ok(prompt(calls, 'replan:C1', 0).includes('git reset --hard sha-head'))
  assert.ok(prompt(calls, 'replan:C1', 1).includes('git reset --hard sha-amended-1'))
})

test('the tip is threaded: a later chunk starts from the head the previous close returned', async () => {
  const { calls } = await build(
    { chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] },
    { 'close:C1': { head: 'sha-closed-c1' } },
  )
  assert.ok(prompt(calls, 'impl:C2').includes('git reset --hard sha-closed-c1'))
  assert.ok(prompt(calls, 'tests:C2').includes('git reset --hard sha-closed-c1'))
  assert.ok(prompt(calls, 'merge:C2').includes('--start sha-closed-c1'))
})

test('the plan head becomes the first tip', async () => {
  const { calls } = await build({ chunks: null }, { plan: { chunks: [C('C1')], head: 'sha-planned' } })
  assert.ok(prompt(calls, 'impl:C1').includes('git reset --hard sha-planned'))
})

test('merge runs both integrity checks from the chunk start before merging', async () => {
  // C1 and C2 share a wave: both start from sha-head, although C2 merges after C1 moved the tip.
  const { calls } = await build({ chunks: [C('C1'), C('C2')] })
  for (const id of ['C1', 'C2']) {
    const p = prompt(calls, `merge:${id}`)
    for (const role of ['implementer', 'test-writer']) {
      const branch = role === 'implementer' ? 'impl' : 'tests'
      const cmd = `python3 "/plugin/tools/sddcheck.py" test-integrity --role ${role} --start sha-head --head sdd/f/${id}/${branch}`
      assert.ok(p.includes(cmd), `merge:${id} runs ${cmd}`)
      assert.ok(p.indexOf(cmd) < p.indexOf('git merge --no-ff'), 'checks run before the merge')
    }
    assert.ok(p.includes('make test'))
  }
})

test('after a code repair the implementer branch is checked from where the repair started', async () => {
  // The repair starts from the merged tip, which already holds the test writer's
  // tests; checking from the chunk start would charge those tests to the implementer.
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('code') },
  )
  const p = prompt(calls, 'merge:C1', 1)
  assert.ok(p.includes('--role implementer --start sha-merge:C1-1 --head sdd/f/C1/impl'))
  assert.ok(p.includes('--role test-writer --start sha-head --head sdd/f/C1/tests'))
})

test('a test repair resets to the tests sha merge reported and is checked from it', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    {
      'merge:C1': (n) => (n === 1 ? { ...FAIL, testsHead: 'sha-tests-tip' } : PASS),
      arbiter: ruling('test'),
    },
  )
  const fix = prompt(calls, 'fix-test:C1')
  assert.ok(fix.includes('git reset --hard sha-tests-tip'))
  assert.ok(!fix.includes('git rev-parse refs/worktree/sdd-start'), 'fix-test no longer reports its own start')
  const p = prompt(calls, 'merge:C1', 1)
  assert.ok(p.includes('--role test-writer --start sha-tests-tip --head sdd/f/C1/tests'))
  assert.ok(p.includes('--role implementer --start sha-head --head sdd/f/C1/impl'), 'no code repair: the impl start is unchanged')
})

test('the merge prompt asks for the tests branch sha', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  assert.ok(prompt(calls, 'merge:C1').includes('git rev-parse sdd/f/C1/tests'))
  assert.ok(prompt(calls, 'merge:C1').includes('testsHead'))
})

test('a source conflict goes to fix-code without the arbiter, then merges again', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? CONFLICT('impl', ['src/x.py']) : PASS) },
  )
  assert.equal(result.status, 'built')
  assert.deepEqual(labels(calls), ['impl:C1', 'tests:C1', 'merge:C1', 'fix-code:C1', 'merge:C1', 'close:C1'])
  assert.equal(result.chunks[0].attempts, 1)
  const p = prompt(calls, 'fix-code:C1')
  assert.ok(p.includes('git reset --hard sha-merge:C1-1'))
  assert.ok(p.includes('git merge sdd/f/C1/impl'))
  assert.ok(p.includes('src/x.py'))
  assert.ok(p.includes('git branch -f sdd/f/C1/impl HEAD'))
  // The repaired impl branch is checked from where the conflict repair started.
  assert.ok(prompt(calls, 'merge:C1', 1).includes('--role implementer --start sha-merge:C1-1'))
})

test('a conflict repair counts against the attempt limit', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')], maxAttempts: 1 },
    { 'merge:C1': CONFLICT('impl', ['src/x.py']) },
  )
  assert.equal(result.blocked.kind, 'attempts')
  assert.ok(result.blocked.detail.includes('src/x.py'))
  assert.equal(labels(calls).filter((l) => l === 'fix-code:C1').length, 1)
})

test('a tests-branch conflict blocks as integrity', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': CONFLICT('tests', ['tests/test_x.py']) },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'merge:C1')
  assert.ok(result.blocked.detail.includes('tests/test_x.py'))
  assert.deepEqual(labels(calls).slice(-2), ['merge:C1', 'rewind:C1'])
})

test('the merge prompt aborts on any conflict and resolves nothing', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'merge:C1')
  assert.ok(p.includes('git merge --abort'))
  assert.ok(p.includes('resolve nothing'))
  assert.ok(!/may be resolved|resolve it|resolve the conflict/i.test(p))
  assert.ok(p.includes('conflictBranch'))
})

test('an arbiter that rules on none of the failures counts as dead', async () => {
  const empty = await build({ chunks: [C('C1')] }, { 'merge:C1': FAIL, arbiter: { rulings: [] } })
  assert.equal(empty.result.blocked.kind, 'agent-died')
  assert.equal(empty.result.blocked.where, 'arbiter:C1')
  // Rulings whose test names match no failure are no rulings at all.
  const stray = await build({ chunks: [C('C1')] }, { 'merge:C1': FAIL, arbiter: ruling('code', { test: 'not-a-failure' }) })
  assert.equal(stray.result.blocked.kind, 'agent-died')
  assert.equal(stray.result.blocked.where, 'arbiter:C1')
})

test('a dependency cycle blocks before any dispatch', async () => {
  const { result, calls } = await build({
    chunks: [C('C1', { dependsOn: ['C2'] }), C('C2', { dependsOn: ['C1'] }), C('C3')],
  })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.ok(result.blocked.detail.includes('C1') && result.blocked.detail.includes('C2'))
  assert.ok(!result.blocked.detail.includes('C3'))
  assert.equal(calls.length, 0)
})

test('an unknown dependency blocks before any dispatch', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C2', { dependsOn: ['C9'] })] })
  assert.equal(result.blocked.kind, 'integrity')
  assert.ok(result.blocked.detail.includes('C9'))
  assert.equal(calls.length, 0)
})

test('the fix-code prompt may carry the failure message and the arbiter citation', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), arbiter: ruling('code') },
  )
  const p = prompt(calls, 'fix-code:C1')
  assert.ok(p.includes('B-TEXT') && p.includes('CITE') && p.includes('SECRET-TRACE'))
  assert.ok(p.includes('sdd/f/C1/impl'))
})

test('close commits the tick with the documented subject', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'close:C1')
  assert.ok(p.includes('chore(f): close C1'))
  assert.ok(p.includes('- [x] **C1**'))
  assert.ok(p.includes('git status --porcelain'))
})

test('meta names the workflow build with its four phases, in order', async () => {
  const source = await readFile(BUILD, 'utf8')
  assert.match(source, /^export const meta = \{/)
  assert.match(source, /name: 'build'/)
  const titles = [...source.matchAll(/\{ ?title: '([^']+)'/g)].map((m) => m[1])
  assert.deepEqual(titles, ['Plan', 'Build', 'Sabotage', 'Review'])
})

// ---------------------------------------------------------------------------
// Review fix round 1
// ---------------------------------------------------------------------------

test('the conflict prompt names the implementer exception, which its agent file grants', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? CONFLICT('impl', ['src/x.py']) : PASS) },
  )
  assert.ok(prompt(calls, 'fix-code:C1').includes('conflicts with the tip'))
  const agentFile = await readFile(fileURLToPath(new URL('../plugins/sdd/agents/implementer.md', import.meta.url)), 'utf8')
  assert.match(agentFile, /never .*merge into the feature branch/is)
  assert.match(agentFile, /conflicts with the tip/)
  assert.ok(!/Never\s+push, merge, or switch branches/.test(agentFile), 'the blanket no-merge rule is gone')
})

test('a failing run that names no test reaches the arbiter as one synthetic failure', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? { ...FAIL, failures: [] } : PASS), arbiter: ruling('code', { test: 'make test' }) },
  )
  const p = prompt(calls, 'arbiter:C1')
  assert.ok(p.includes('make test') && p.includes('test command failed without naming a test'))
  assert.ok(labels(calls).includes('fix-code:C1'))
})

test('the merge prompt reports an unattributed failure as the test command', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'merge:C1')
  assert.ok(/no identifiable failing test/.test(p))
  assert.ok(p.includes('`test` is `make test`'))
})

test('blocks after a merge rewind the feature branch to the pre-merge tip', async () => {
  const cases = [
    ['attempts', { 'merge:C2': FAIL }],
    ['spec', { 'merge:C2': FAIL, arbiter: ruling('spec') }],
    ['integrity', { 'merge:C2': CONFLICT('tests', ['tests/test_x.py']) }],
  ]
  for (const [kind, over] of cases) {
    const { result, calls } = await build({ chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })], maxAttempts: 1 }, over)
    assert.equal(result.blocked.kind, kind)
    assert.equal(result.blocked.rewound, true, kind)
    assert.equal(labels(calls).at(-1), 'rewind:C2', kind)
    assert.ok(prompt(calls, 'rewind:C2').includes('git reset --hard sha-close:C1-1'), kind)
    assert.equal(calls.find((c) => c.label === 'rewind:C2').opts.isolation, undefined)
    assert.equal(result.head, 'sha-close:C1-1', kind) // the head the rewind reported
  }
})

test('a block before any merge of the chunk dispatches no rewind', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { 'tests:C1': null })
  assert.equal(result.blocked.rewound, false)
  assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  assert.equal(result.head, 'sha-head')
})

test('a dead rewind returns the original block with the sha to rewind to', async () => {
  const { result } = await build({ chunks: [C('C1')], maxAttempts: 1 }, { 'merge:C1': FAIL, rewind: null })
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(result.blocked.rewound, false)
  assert.ok(result.blocked.detail.includes('git reset --hard sha-head'))
  assert.equal(result.head, 'sha-merge:C1-2', 'the last head any agent returned')
})

test('result.head is the last head any agent returned', async () => {
  const { result } = await build({ chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] })
  assert.equal(result.head, 'sha-close:C2-1')
  assert.equal(result.blocked, null)
})

test('an isolated agent that aborts blocks as integrity, with its reason, and rewinds', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    {
      'merge:C1': (n) => (n === 1 ? CONFLICT('impl', ['tests/test_x.py']) : PASS),
      'fix-code:C1': { ...WORKED, aborted: true, reason: 'conflict in tests/test_x.py' },
    },
  )
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'fix-code:C1')
  assert.ok(result.blocked.detail.includes('conflict in tests/test_x.py'))
  assert.equal(result.blocked.rewound, true)
  assert.equal(labels(calls).at(-1), 'rewind:C1')
  const aborted = await build({ chunks: [C('C1')] }, { 'tests:C1': { ...WORKED, aborted: true, reason: 'impl in tree' } })
  assert.equal(aborted.result.blocked.kind, 'integrity')
  assert.equal(aborted.result.blocked.where, 'tests:C1')
  assert.equal(aborted.result.blocked.rewound, false)
})

test('duplicate chunk ids block before any dispatch', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C1')] })
  assert.equal(result.blocked.kind, 'integrity')
  assert.ok(result.blocked.detail.includes('C1'))
  assert.equal(calls.length, 0)
})

test('a block after a chunk closed never rewinds that closed chunk', async () => {
  // C1 closed; C2 dies before its first merge. Nothing unfinished was merged.
  const { result, calls } = await build({ chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] }, { 'impl:C2': null })
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(result.blocked.rewound, false)
  assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  assert.equal(result.head, 'sha-close:C1-1')
})

// ---------------------------------------------------------------------------
// Carried fixes (Task 10)
// ---------------------------------------------------------------------------

test('a rewind that reports a head other than the one asked for counts as not rewound', async () => {
  const { result } = await build({ chunks: [C('C1')], maxAttempts: 1 }, { 'merge:C1': FAIL, rewind: { head: 'sha-elsewhere' } })
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(result.blocked.rewound, false)
  assert.ok(result.blocked.detail.includes('sha-elsewhere'), 'the reported head is named')
  assert.ok(result.blocked.detail.includes('git reset --hard sha-head'), 'the operator gets the command')
  assert.equal(result.head, 'sha-merge:C1-2', 'an untrusted rewind does not move the tip')
})

test('a merge that reports no tests-branch sha blocks as agent-died', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { 'merge:C1': { ...FAIL, testsHead: '' }, arbiter: ruling('test') })
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(result.blocked.where, 'merge:C1')
  assert.ok(!labels(calls).some((l) => l.startsWith('fix-test:')), 'no repair is reset to an empty target')
})
