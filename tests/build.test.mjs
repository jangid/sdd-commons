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

/**
 * A contract with one criterion of each kind, a left-open line and a defect.
 * Each text is a distinct token so a test can tell which reached a prompt.
 */
const CONTRACT = {
  added: [{ id: 'AC-f-1', text: 'ADDED-TEXT' }],
  modified: [{ id: 'AC-f-2', before: 'BEFORE-TEXT', after: 'AFTER-TEXT' }],
  removed: [{ id: 'AC-f-3', text: 'REMOVED-TEXT' }],
  leftOpenAdded: [{ area: 'f', line: 'LEFT-OPEN-LINE' }],
  leftOpenRemoved: [{ area: 'f', line: 'CLOSED-LINE' }],
  defects: [{ id: 'AC-f-4', detail: 'DEFECT-DETAIL' }],
}
/** An empty contract, for overriding one kind at a time. */
const NONE = { added: [], modified: [], removed: [], leftOpenAdded: [], leftOpenRemoved: [], defects: [] }

/** The run's args, with overrides. */
const A = (over = {}) => ({
  change: 'f',
  base: 'sha-base',
  head: 'sha-head',
  testCommand: 'make test',
  mutationCommand: '',
  ledger: [],
  pluginRoot: '/plugin',
  chunks: null,
  contract: CONTRACT,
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

const CLEAN = { integrityViolations: [], conflict: false, conflictPaths: [], conflictBranch: '', sourceChanged: true }
const PASS = { ...CLEAN, testsPass: true, failures: [] }
const FAIL = { ...CLEAN, testsPass: false, failures: [{ test: 't1', message: 'SECRET-TRACE' }] }
/** A merge that hit a conflict merging `branch` ('impl' | 'tests') and aborted it. */
const CONFLICT = (branch, paths) => ({ ...CLEAN, testsPass: false, failures: [], conflict: true, conflictPaths: paths, conflictBranch: branch })
const ruling = (r, over = {}) => ({ rulings: [{ test: 't1', ruling: r, citation: 'CITE', behaviour: 'B-TEXT', ...over }] })

const WORKED = { branch: 'b', summary: 's', aborted: false, reason: '' }

/** A saboteur report: a passing baseline and these edits. */
const SAB = (...edits) => ({ baselinePassed: true, baselineOutput: '', edits })
/** The ids of the edits a kill-round prompt lists (`- <id>: <behaviour>`). */
const listed = (prompt) => [...prompt.matchAll(/^- (C\d+-\d+): /gm)].map((m) => m[1])
/** A verify-kill report: a passing baseline and these edit ids caught. */
const VK = (...caught) => ({ baselinePassed: true, caught })
/** One planted edit; its agent-given id is ignored by the script. */
const E = (behaviour, caught, crashed = false) => ({ id: 'agent-id', behaviour, caught, crashed })
/** A cold-review finding. */
const F = (claim, over = {}) => ({ id: 'agent-id', kind: 'behaviour', chunk: 'C1', claim, behaviour: `${claim}-BEHAVIOUR`, ...over })
const REVIEW_EMPTY = { rounds: 1, confirmed: [], dropped: [], unverified: [], advisory: [] }
/** A reviewer that reports `findings` in round 1 and nothing afterwards. */
const firstRound = (findings) => (n, label) => ({ findings: label === 'review:1' ? findings : [] })

// What each agent answers unless a test overrides it. A function receives
// (call count for that exact label, the label). Every merge, replan, close and
// rewind returns a distinct fake sha so tip threading is visible.
const DEFAULTS = {
  plan: () => ({ chunks: [C('C1')], head: 'sha-plan' }),
  'plan-amend': () => ({ chunks: [C('C2')], head: 'sha-plan-amend' }),
  'record-amend': () => ({ head: 'sha-record-amend' }),
  reclassify: () => ({ rulings: [] }),
  branches: (n, label) => ({ tests: `sha-${label}-tests`, impl: `sha-${label}-impl` }),
  'record-ledger': () => ({ head: 'sha-record-ledger' }),
  // Releases nothing unless a test says otherwise.
  release: () => ({ rulings: [] }),
  'record-release': () => ({ head: 'sha-record-release' }),
  land: (n, label) => ({ head: `sha-${label}-${n}` }),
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
  sabotage: () => SAB(E('B-CAUGHT', true)),
  classify: () => ({ rulings: [] }),
  'kill-test': () => WORKED,
  // Catches every edit the prompt lists unless a test says otherwise.
  'verify-kill': (n, label, prompt) => VK(...listed(prompt)),
  refs: () => ({ refs: [] }),
  review: () => ({ findings: [] }),
  'finding-test': () => WORKED,
  'finding-run': () => ({ fails: true, ran: true, branch: 'b', conflict: false }),
  'finding-fix': () => WORKED,
  suite: () => PASS,
}

/**
 * An agent stub. `over` maps an exact label ('merge:C1') or a label prefix
 * ('merge') to a result, or to a function of (call count, label, prompt). A value of
 * `null` simulates an agent that died. A merge (or suite) result lacking `head`
 * or `testsHead` gets `sha-<label>-<n>` and `sha-<label>-<n>-tests`, so tests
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
    if ((prefix === 'merge' || prefix === 'suite') && result) {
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

test('a close clears finished worktrees, and no other agent is told to', async () => {
  const { calls } = await build({ chunks: [C('C1'), C('C2')] })
  const command = 'python3 "/plugin/tools/sddcheck.py" clear-worktrees'
  for (const label of ['close:C1', 'close:C2']) {
    const text = prompt(calls, label)
    assert.ok(text.includes(command), label)
    // After the commit whose sha it returns, and never by another route.
    assert.ok(text.indexOf(command) > text.indexOf('git rev-parse HEAD'), label)
    assert.match(text, /remove no worktree or branch by any other means/)
  }
  // A close runs alone. Any other agent may share the run with a worktree agent
  // at work, whose clean worktree the command would remove.
  for (const c of calls.filter((x) => !x.label.startsWith('close:'))) {
    assert.ok(!c.prompt.includes('clear-worktrees'), c.label)
  }
})

test('no worktree agent is at work while a close runs', async () => {
  // Worktree agents are made to take a turn of the event loop, so one still
  // running when a close starts would be counted.
  const inner = stub({})
  let running = 0
  const seen = []
  const agent = async (prompt, opts) => {
    if (opts.label.startsWith('close:')) seen.push([opts.label, running])
    if (opts.isolation !== 'worktree') return inner(prompt, opts)
    running += 1
    await new Promise((resolve) => setTimeout(resolve, 1))
    running -= 1
    return inner(prompt, opts)
  }
  const { result } = await runWorkflow(BUILD, { args: A({ chunks: [C('C1'), C('C2')] }), agent })
  assert.equal(result.status, 'built')
  assert.deepEqual(seen, [['close:C1', 0], ['close:C2', 0]])
})

test('happy path: two independent chunks build and close', async () => {
  const { result, calls } = await build({ chunks: [C('C1'), C('C2')] })
  assert.equal(result.status, 'built')
  assert.equal(result.blocked, null)
  assert.deepEqual(result.chunks, [{ id: 'C1', attempts: 0 }, { id: 'C2', attempts: 0 }])
  assert.deepEqual(labels(calls).filter((l) => l.startsWith('close:')), ['close:C1', 'close:C2'])
  assert.ok(index(calls, 'tests:C2') < index(calls, 'merge:C1')) // wave runs before merges
  assert.deepEqual(result.sabotage, [
    { id: 'C1-1', chunk: 'C1', behaviour: 'B-CAUGHT', outcome: 'caught', reason: '' },
    { id: 'C2-1', chunk: 'C2', behaviour: 'B-CAUGHT', outcome: 'caught', reason: '' },
  ])
  assert.deepEqual(result.review, REVIEW_EMPTY)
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
  assert.deepEqual(labels(calls), ['impl:C1', 'tests:C1', 'merge:C1', 'arbiter:C1', 'fix-code:C1', 'merge:C1', 'sabotage:C1', 'close:C1', 'refs', 'review:1'])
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
  assert.ok(calls.every((c) => c.opts.effort === undefined || c.label.startsWith('review:')))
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
    'sabotage:C1': 'sha-merge:C1-2', // the tip after the passing merge
  }
  const isolated = calls.filter((c) => c.opts.isolation === 'worktree')
  assert.deepEqual(isolated.map((c) => c.label).sort(), Object.keys(expected).sort())
  for (const c of isolated) {
    const reset = c.prompt.indexOf(`git reset --hard ${expected[c.label]}`)
    const ref = c.prompt.indexOf('git update-ref refs/worktree/sdd-start HEAD')
    const base = c.prompt.indexOf('git update-ref refs/worktree/sdd-base sha-base')
    assert.ok(reset >= 0, `${c.label} resets to ${expected[c.label]}`)
    assert.ok(ref > reset, `${c.label} records the start ref after the reset`)
    assert.ok(base > ref, `${c.label} records the feature base for the write hook`)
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
      // --change lets the check apply the gate's own-tests rules per branch, from the note's base.
      const cmd = `python3 "/plugin/tools/sddcheck.py" test-integrity --change f --role ${role} --start sha-head --head sdd/f/${id}/${branch}`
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
  assert.deepEqual(labels(calls), ['impl:C1', 'tests:C1', 'merge:C1', 'fix-code:C1', 'merge:C1', 'sabotage:C1', 'close:C1', 'refs', 'review:1'])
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

test('close and merge tidy only their own files and never touch agent worktrees', async () => {
  // Other agents' worktrees live under .claude/worktrees/ inside the repository; an
  // agent told to commit or remove whatever it finds would commit or delete them.
  const { calls } = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]) })
  for (const label of ['close:C1', 'merge:C1', 'suite:1:R1-1']) {
    const p = prompt(calls, label)
    assert.ok(!/anything (you )?left behind/.test(p), `${label} does not say to tidy everything`)
    assert.ok(p.includes('.claude/worktrees/'), `${label} names the agent worktrees`)
    assert.match(p, /never touch[^\n]*\.claude\/worktrees\//, label)
    assert.match(p, /files? you created/, label)
  }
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
  assert.match(agentFile, /never .*merge into the change branch/is)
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

// ---------------------------------------------------------------------------
// Sabotage (Task 10)
// ---------------------------------------------------------------------------

test('caught edits are recorded and nothing else is dispatched', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', true), E('B2', true)) })
  assert.equal(result.status, 'built')
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome]), [['C1-1', 'caught'], ['C1-2', 'caught']])
  assert.ok(!labels(calls).some((l) => /^(classify|kill-test|verify-kill):/.test(l)))
})

test('survivor judged equivalent is recorded with its reason', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), classify: { rulings: [{ id: 'C1-1', ruling: 'equivalent', reason: 'R-WHY', question: '' }] } },
  )
  assert.equal(result.status, 'built')
  assert.deepEqual(result.sabotage, [{ id: 'C1-1', chunk: 'C1', behaviour: 'B1', outcome: 'equivalent', reason: 'R-WHY' }])
  assert.ok(prompt(calls, 'classify:C1').includes('C1-1') && prompt(calls, 'classify:C1').includes('B1'))
  assert.ok(!labels(calls).some((l) => l.startsWith('kill-test:')))
})

test('an equivalent ruling without a reason, or no ruling at all, leaves the survivor real', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    {
      sabotage: SAB(E('B1', false), E('B2', false)),
      classify: { rulings: [{ id: 'C1-1', ruling: 'equivalent', reason: '  ', question: '' }] },
    },
  )
  // Both go to the one kill round.
  assert.deepEqual(listed(prompt(calls, 'kill-test:C1')), ['C1-1', 'C1-2'], 'a blank reason is not a ruling the gate accepts, and an unruled survivor is real')
})

test('real survivor gets a blind test and a verified kill', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B-SURVIVED', false)) })
  assert.equal(result.status, 'built')
  assert.equal(result.sabotage[0].outcome, 'test-added')
  // The test writer resets to the chunk's tests sha (decision: never the branch name).
  const kill = prompt(calls, 'kill-test:C1')
  assert.ok(kill.includes('git reset --hard sha-merge:C1-1-tests'))
  assert.ok(kill.includes('B-SURVIVED'))
  assert.ok(kill.includes('git branch -f sdd/f/C1/tests HEAD'))
  const opts = calls.find((c) => c.label === 'kill-test:C1').opts
  assert.equal(opts.agentType, 'sdd:test-writer')
  assert.equal(opts.isolation, 'worktree')
  // Then merged with the usual integrity rule, then re-planted on the new tip.
  assert.deepEqual(labels(calls).slice(labels(calls).indexOf('kill-test:C1'), labels(calls).indexOf('close:C1')), [
    'kill-test:C1',
    'merge:C1',
    'verify-kill:C1',
  ])
  assert.ok(prompt(calls, 'merge:C1', 1).includes('--role test-writer --start sha-merge:C1-1-tests --head sdd/f/C1/tests'))
  const verify = calls.find((c) => c.label === 'verify-kill:C1')
  assert.equal(verify.opts.agentType, 'sdd:saboteur')
  assert.equal(verify.opts.isolation, 'worktree')
  assert.ok(verify.prompt.includes('git reset --hard sha-merge:C1-2'))
  assert.ok(verify.prompt.includes('B-SURVIVED'))
})

test('the kill test is given the surviving behaviours only, never what the saboteur saw or the edits already caught', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: { ...SAB(E('B-ONE', false), E('B-OTHER', true)), baselineOutput: 'BASELINE-OUT' } },
  )
  const kill = prompt(calls, 'kill-test:C1')
  assert.ok(kill.includes('B-ONE'))
  assert.ok(!kill.includes('B-OTHER') && !kill.includes('BASELINE-OUT'))
})

test('a kill test may not create a file at a path taken on the change branch since its tree was cut', async () => {
  // Its tree is the chunk's tests branch, which holds none of the files that
  // landed since; the same path created twice is a conflict that blocks.
  const { calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B-ONE', false)) })
  const kill = prompt(calls, 'kill-test:C1')
  // From its own tree (HEAD after the reset) to the tip the kill merge lands on.
  assert.ok(kill.includes('git diff --name-only --diff-filter=A HEAD sha-merge:C1-1'))
  assert.match(kill, /Create no file at a path it lists/)
  assert.match(kill, /Read the names only: never open, show or check out a file from that commit/)
  // Only a chunk finished by an earlier run is sent to new files.
  assert.ok(!kill.includes('finished by an earlier run'))
})

test('a survivor no kill round catches is recorded survived, the chunk closes and the build goes on', async () => {
  // Decision: an unkillable survivor no longer blocks and rewinds the chunk. It is
  // written to the ledger as `survived`, where the operator can mark it equivalent
  // or a re-run can add a test; gate check 4 fails on it meanwhile.
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })], maxAttempts: 2 },
    {
      'sabotage:C1': SAB(E('B-CAUGHT', true), E('B1', false), E('B2', false)),
      'verify-kill': VK(),
    },
  )
  assert.equal(result.status, 'built')
  assert.equal(result.blocked, null)
  // Both survivors go through both rounds, one test writer and one verifier a round.
  assert.equal(labels(calls).filter((l) => l === 'kill-test:C1').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'verify-kill:C1').length, 2)
  for (const n of [0, 1]) assert.deepEqual(listed(prompt(calls, 'kill-test:C1', n)), ['C1-2', 'C1-3'])
  assert.ok(index(calls, 'close:C1') > labels(calls).lastIndexOf('verify-kill:C1'))
  assert.ok(labels(calls).includes('close:C2'), 'later chunks still build')
  assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  const why = 'no test caught it in 2 kill rounds'
  const survived = [
    { id: 'C1-2', chunk: 'C1', behaviour: 'B1', outcome: 'survived', reason: why },
    { id: 'C1-3', chunk: 'C1', behaviour: 'B2', outcome: 'survived', reason: why },
  ]
  assert.deepEqual(result.sabotage.filter((e) => e.chunk === 'C1').slice(1), survived)
  assert.deepEqual(result.survivors, survived)
  // The survivors reach the ledger through the close commit.
  const close = prompt(calls, 'close:C1')
  assert.ok(close.includes('"survived"') && close.includes(why))
})

test('a build with no survivor returns an empty survivors list and no crashes', async () => {
  const { result } = await build({ chunks: [C('C1')] })
  assert.deepEqual(result.survivors, [])
  assert.deepEqual(result.unfinishedSurvivors, [])
  assert.equal(result.crashed, 0)
})

test('a crashed edit is neither caught nor a survivor, and is recorded as crashed', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B-CRASH', false, true), E('B1', true), E('B-CRASH-2', true, true)) },
  )
  assert.equal(result.status, 'built')
  // Every planted edit has an entry, in the order planted, so the report can say
  // which behaviours went unjudged; `caught` on a crashed edit means nothing.
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.chunk, e.behaviour, e.outcome]), [
    ['C1-1', 'C1', 'B-CRASH', 'crashed'],
    ['C1-2', 'C1', 'B1', 'caught'],
    ['C1-3', 'C1', 'B-CRASH-2', 'crashed'],
  ])
  assert.match(result.sabotage[0].reason, /before any test ran/)
  assert.equal(result.sabotage[1].reason, '')
  assert.equal(result.crashed, 2)
  assert.ok(!labels(calls).some((l) => l.startsWith('classify:')), 'a crash is not a survivor')
  // The close commit writes them to sabotage.json with the rest.
  const close = prompt(calls, 'close:C1')
  assert.ok(close.includes('B-CRASH') && close.includes('"crashed"'))
})

test('an unspecified entry is said as its chunk closes, not only at the end', async () => {
  const { result, logs } = await build(
    { chunks: [C('C1'), C('C2', { dependsOn: ['C1'] })] },
    {
      'sabotage:C1': SAB(E('B1', false), E('B2', true)),
      'classify:C1': { rulings: [{ id: 'C1-1', ruling: 'unspecified', reason: '', question: 'Q-ORDER' }] },
    },
  )
  assert.equal(result.status, 'built')
  const said = logs.findIndex((l) => l.includes('C1-1') && l.includes('Q-ORDER'))
  assert.ok(said >= 0, logs.join('\n'))
  // Before the next chunk is started, so the operator has its whole build to think.
  assert.ok(said < logs.findIndex((l) => l.startsWith('wave: C2')))
})

test('a run that merges nothing keeps the review of an earlier finished build', async () => {
  const done = { chunks: [C('C1', { done: true })], ledger: [U('C1-1')], reviewed: 'sha-reviewed' }
  // A new left-open line releases the entry: only the ledger is recorded.
  const kept = await build(done, { release: { rulings: [RULE('C1-1', 'equivalent', { reason: 'LINE' })] } })
  assert.equal(kept.result.status, 'built')
  assert.deepEqual(labels(kept.calls), ['release:C1', 'record-release'])
  assert.equal(kept.result.review.kept, 'sha-reviewed')
  assert.equal(kept.result.review.rounds, 0)
  assert.ok(kept.logs.some((l) => /review not run again/.test(l) && l.includes('sha-reviewed')))
  // Without an earlier review that stands, the same run is reviewed.
  const { reviewed, ...unreviewed } = done
  for (const args of [unreviewed, { ...done, reviewed: '' }]) {
    const again = await build(args, { release: { rulings: [RULE('C1-1', 'equivalent', { reason: 'LINE' })] } })
    assert.deepEqual(labels(again.calls).slice(-2), ['refs', 'review:1'])
    assert.equal(again.result.review.kept, undefined)
  }
})

test('a run that lands a chunk or a kill test is reviewed whatever was reviewed before', async () => {
  // A chunk still to build: the code changes under the earlier review.
  const built = await build({ chunks: [C('C1', { done: true }), C('C2')], ledger: [L('C1-1', 'caught')], reviewed: 'sha-reviewed' })
  assert.ok(labels(built.calls).includes('review:1'))
  assert.equal(built.result.review.kept, undefined)
  // A criterion now decides an open entry: its kill test is merged, so the tests change.
  const killed = await build(
    { chunks: [C('C1', { done: true })], contract: AMENDED, ledger: [U('C1-1')], reviewed: 'sha-reviewed' },
    { reclassify: { rulings: [TEST('C1-1')] } },
  )
  assert.ok(labels(killed.calls).some((l) => l.startsWith('kill-test:')))
  assert.ok(labels(killed.calls).includes('review:1'))
  // A scoped amendment plans a chunk again: the review is run even if that chunk blocks nothing.
  const redone = await build(
    { chunks: [C('C1', { done: true }), C('C2', { done: true })], contract: AMENDED, amend: { added: [], redo: ['C2'], cover: ['AC-f-5'] }, ledger: [L('C1-1', 'caught')], reviewed: 'sha-reviewed' },
    { 'plan-amend': { chunks: [C('C3', { acs: ['AC-f-5'] })], head: 'sha-amend' } },
  )
  assert.ok(labels(redone.calls).includes('review:1'))
})

test('a block during a kill round still blocks, and reports the unfinished chunk\'s survivors and crashes', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    // Ids count every planted edit, so B1 and B2 are C1-2 and C1-3.
    { sabotage: SAB(E('B-CRASH', false, true), E('B1', false), E('B2', false)), 'kill-test:C1': null },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(labels(calls).at(-1), 'rewind:C1')
  // The rewound chunk's survivors never reached sabotage.json: they are kept
  // apart from recorded survivors, for information (the chunk is rebuilt).
  assert.deepEqual(result.survivors, [])
  assert.deepEqual(result.unfinishedSurvivors.map((e) => e.id), ['C1-2', 'C1-3'])
  assert.equal(result.crashed, 1)
})

test('a saboteur whose every edit crashed blocks as integrity', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B-CRASH', false, true)) })
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'sabotage:C1')
  assert.match(result.blocked.detail, /no planted edit ran the tests/)
  assert.ok(!labels(calls).includes('close:C1'))
  assert.equal(labels(calls).at(-1), 'rewind:C1')
})

test('the saboteur is asked for caught and crashed on every edit', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'sabotage:C1')
  assert.match(p, /\{behaviour, caught, crashed\}/)
  assert.match(p, /`crashed` is true[^\n]*before any test ran/)
})

test('a second kill round says the earlier test did not catch the edit', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), 'verify-kill:C1': (n) => (n === 2 ? VK('C1-1') : VK()) },
  )
  assert.ok(!prompt(calls, 'kill-test:C1', 0).includes('did not catch'))
  assert.ok(prompt(calls, 'kill-test:C1', 1).includes('did not catch'))
  // The second round starts from the tests sha the second merge reported.
  assert.ok(prompt(calls, 'kill-test:C1', 1).includes('git reset --hard sha-merge:C1-2-tests'))
})

test('sabotage runs before close, and close carries the ledger', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', true), E('B2', true)) })
  assert.ok(index(calls, 'merge:C1') < index(calls, 'sabotage:C1'))
  assert.ok(index(calls, 'sabotage:C1') < index(calls, 'close:C1'))
  const p = prompt(calls, 'close:C1')
  assert.ok(p.includes('"C1-1"') && p.includes('"C1-2"'))
  assert.ok(p.includes('docs/sdd/changes/f/sabotage.json'))
  // Earlier entries for this chunk (from an unfinished earlier run) are replaced, others kept.
  assert.match(p, /remove every entry[^\n]*"chunk"[^\n]*"C1"/)
  assert.match(p, /keep all other entries/)
  assert.ok(p.indexOf('sabotage.json') < p.indexOf('chore(f): close C1'), 'one commit for the tick and the ledger')
})

test('mutation command is passed to the saboteur only when configured', async () => {
  const off = await build({ chunks: [C('C1')] })
  assert.ok(!/mutation/i.test(prompt(off.calls, 'sabotage:C1')))
  const on = await build({ chunks: [C('C1')], mutationCommand: 'mutmut run --diff' })
  assert.ok(prompt(on.calls, 'sabotage:C1').includes('mutmut run --diff'))
})

test('a focused test command replaces the whole one in the sabotage runs only', async () => {
  // Off: the saboteur and the kill verifier run the whole command.
  const off = await build({ chunks: [C('C1')] }, { sabotage: { baselinePassed: true, baselineOutput: '', edits: [E('B1', false)] } })
  assert.ok(prompt(off.calls, 'sabotage:C1').includes('Test command: `make test`'))
  assert.ok(!prompt(off.calls, 'sabotage:C1').includes('{files}'))
  // On: both run the focused command over the feature's test files, found
  // from the feature base, and are told not to run the whole command.
  const on = await build(
    { chunks: [C('C1')], focusedTestCommand: 'pytest {files}' },
    { sabotage: { baselinePassed: true, baselineOutput: '', edits: [E('B1', false)] } },
  )
  for (const label of ['sabotage:C1', 'verify-kill:C1']) {
    const p = prompt(on.calls, label)
    assert.ok(p.includes('`pytest {files}`'), label)
    assert.ok(p.includes('git diff --name-only sha-base..'), label)
    assert.ok(p.includes('test_globs'), label)
    assert.ok(p.includes('do not run it'), label)
  }
  // Merges still run the whole command, never the focused one.
  assert.ok(prompt(on.calls, 'merge:C1').includes('make test'))
  assert.ok(!prompt(on.calls, 'merge:C1').includes('pytest'))
})

test('a focused test command without the {files} placeholder is refused', async () => {
  await assert.rejects(() => build({ chunks: [C('C1')], focusedTestCommand: 'pytest tests/unit' }), /focusedTestCommand must contain \{files\}/)
})

test('the saboteur is told the tests, the chunk diff to compute and its role', async () => {
  const { calls } = await build({ chunks: [C('C1'), C('C2')] })
  const c = calls.find((x) => x.label === 'sabotage:C2')
  assert.equal(c.opts.agentType, 'sdd:saboteur')
  assert.equal(c.opts.isolation, 'worktree')
  assert.ok(c.prompt.includes('make test'))
  // C2's pre-merge tip is close:C1's head; its tip is merge:C2's head.
  assert.ok(c.prompt.includes('git diff --name-only sha-close:C1-1..sha-merge:C2-1'))
  assert.ok(c.prompt.includes('git reset --hard sha-merge:C2-1'))
})

test('the saboteur plants only in what the chunk added or changed, not in the rest of a file it touched', async () => {
  // Planting anywhere in an edited file re-tests old code, and each unpinned
  // detail found there returns to the operator as a new question.
  const { calls } = await build({ chunks: [C('C1'), C('C2')] })
  const p = prompt(calls, 'sabotage:C2')
  assert.ok(p.includes('git diff sha-close:C1-1..sha-merge:C2-1 -- <file>'))
  assert.match(p, /only in the code the chunk added or changed/)
  assert.match(p, /code the chunk left as it found it is not this chunk's to test: plant nothing there/)
  assert.match(p, /A file the chunk created is the chunk's throughout/)
})

test('an implementer whose chunk the code already satisfies is told to commit nothing', async () => {
  // A comment-only commit would make the chunk read as one that changed source,
  // and it would be sabotaged through whole files instead of its criteria.
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'impl:C1')
  assert.match(p, /If it does, change nothing and commit nothing/)
  assert.match(p, /a comment, a rename or a rewording is not a reason for a commit/)
  assert.match(p, /Publish the branch at your start commit/)
  assert.match(p, /checked through its tests alone/)
  // Repairs are told the code is wrong, so they carry no such way out.
  const repaired = await build({ chunks: [C('C1')] }, { 'merge:C1': (n) => (n === 1 ? FAIL : PASS) })
  assert.ok(!prompt(repaired.calls, 'fix-code:C1').includes('commit nothing'))
})

test('a failing baseline blocks as integrity and records nothing', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: { baselinePassed: false, baselineOutput: 'BASE-FAIL', edits: [E('B1', false)] } },
  )
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'sabotage:C1')
  assert.ok(result.blocked.detail.includes('BASE-FAIL'))
  assert.deepEqual(result.sabotage, [])
  // Run once more before it blocks.
  assert.deepEqual(labels(calls).slice(-3), ['sabotage:C1', 'sabotage:C1', 'rewind:C1'])
})

test('a saboteur that plants no edits blocks as integrity', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB() })
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'sabotage:C1')
  assert.ok(result.blocked.detail.includes('saboteur planted no edits'))
  assert.ok(!labels(calls).includes('close:C1'))
})

test('a kill test that fails the suite goes through the arbiter path', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), 'merge:C1': (n) => (n === 2 ? FAIL : PASS), arbiter: ruling('code') },
  )
  assert.equal(result.status, 'built')
  const from = labels(calls).indexOf('kill-test:C1')
  assert.deepEqual(labels(calls).slice(from, labels(calls).indexOf('close:C1')), [
    'kill-test:C1',
    'merge:C1',
    'arbiter:C1',
    'fix-code:C1',
    'merge:C1',
    'verify-kill:C1',
  ])
  assert.equal(result.chunks[0].attempts, 1, 'the repair counts against the chunk')
  assert.equal(result.sabotage[0].outcome, 'test-added')
})

test('a plan ruling after a kill test redoes the chunk and checks it again from scratch', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    {
      sabotage: (n) => (n === 1 ? SAB(E('B1', false)) : SAB(E('B-NEW', true))),
      'merge:C1': (n) => (n === 2 ? FAIL : PASS),
      arbiter: ruling('plan'),
    },
  )
  assert.equal(result.status, 'built')
  assert.equal(labels(calls).filter((l) => l === 'sabotage:C1').length, 2)
  assert.ok(!labels(calls).includes('verify-kill:C1'), 'the old survivor belonged to the discarded code')
  assert.deepEqual(result.sabotage, [{ id: 'C1-1', chunk: 'C1', behaviour: 'B-NEW', outcome: 'caught', reason: '' }])
})

test('every new sabotage label that dies blocks with that label', async () => {
  const survivor = { sabotage: SAB(E('B1', false)) }
  for (const label of ['sabotage:C1', 'classify:C1', 'kill-test:C1', 'verify-kill:C1']) {
    const { result, calls } = await build({ chunks: [C('C1')] }, { ...survivor, [label]: null })
    assert.equal(result.blocked?.kind, 'agent-died', label)
    assert.equal(result.blocked.where, label)
    assert.equal(labels(calls).at(-1), 'rewind:C1', label)
  }
})

// ---------------------------------------------------------------------------
// Cold review (Task 10)
// ---------------------------------------------------------------------------

test('review stops after a round that confirms nothing', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] })
  assert.equal(result.status, 'built')
  assert.equal(result.review.rounds, 1)
  assert.ok(index(calls, 'close:C1') < index(calls, 'refs'))
  assert.ok(index(calls, 'refs') < index(calls, 'review:1'))
  assert.ok(!labels(calls).includes('review:2'))
})

test('finding whose test passes on current code is dropped', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: { findings: [F('CLAIM-1')] }, 'finding-run': { fails: false, ran: true, branch: 'b', conflict: false } },
  )
  assert.equal(result.status, 'built')
  assert.equal(result.review.rounds, 1)
  assert.deepEqual(result.review.dropped.map((f) => [f.id, f.claim]), [['R1-1', 'CLAIM-1']])
  assert.ok(!labels(calls).some((l) => l.startsWith('finding-fix:')))
})

test('confirmed finding is fixed and a second round runs', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]) },
  )
  assert.equal(result.status, 'built')
  assert.ok(labels(calls).includes('finding-fix:R1-1'))
  assert.ok(labels(calls).includes('suite:1:R1-1'))
  assert.ok(labels(calls).includes('review:2'))
  assert.equal(result.review.rounds, 2)
  assert.deepEqual(result.review.confirmed.map((f) => f.id), ['R1-1'])
  // The finding's landing ends on its boundary commit.
  assert.equal(result.head, 'sha-land:R1-1-1')
})

test('the review agents run with their roles, targets and branches', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), refs: { refs: [{ chunk: 'C1', sha: 'sha-c1-tests' }] } },
  )
  const get = (l) => calls.find((c) => c.label === l)
  const rv = get('review:1')
  assert.equal(rv.opts.agentType, 'sdd:reviewer')
  assert.equal(rv.opts.isolation, undefined)
  assert.ok(rv.prompt.includes('sha-base') && rv.prompt.includes('sha-close:C1-1') && rv.prompt.includes('docs/sdd/changes/f/change.md'))

  const ft = get('finding-test:R1-1')
  assert.equal(ft.opts.agentType, 'sdd:test-writer')
  assert.equal(ft.opts.isolation, 'worktree')
  assert.ok(ft.prompt.includes('git reset --hard sha-c1-tests'))
  assert.ok(ft.prompt.includes('CLAIM-1') && ft.prompt.includes('CLAIM-1-BEHAVIOUR'))
  assert.ok(ft.prompt.includes('git branch -f sdd/f/review/R1-1/tests HEAD'))

  const fr = get('finding-run:R1-1')
  assert.equal(fr.opts.agentType, undefined)
  assert.equal(fr.opts.isolation, 'worktree')
  assert.ok(fr.prompt.includes('git reset --hard sha-close:C1-1'))
  assert.ok(fr.prompt.includes('sdd/f/review/R1-1/tests'))

  const fx = get('finding-fix:R1-1')
  assert.equal(fx.opts.agentType, 'sdd:implementer')
  assert.equal(fx.opts.isolation, 'worktree')
  assert.ok(fx.prompt.includes('git reset --hard sha-close:C1-1'))
  assert.ok(fx.prompt.includes('CLAIM-1-BEHAVIOUR') && fx.prompt.includes('sdd/f/review/R1-1/tests'))
  assert.ok(fx.prompt.includes('git branch -f sdd/f/review/R1-1/fix HEAD'))

  const su = get('suite:1:R1-1')
  assert.equal(su.opts.isolation, undefined)
  assert.ok(su.prompt.includes('--role test-writer --start sha-c1-tests --head sdd/f/review/R1-1/tests'))
  assert.ok(su.prompt.includes('--role implementer --start sha-close:C1-1 --head sdd/f/review/R1-1/fix'))
  assert.ok(su.prompt.includes('make test'))
})

test('advisory findings never trigger a test or a fix', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: { findings: [F('NAMING', { kind: 'advisory', chunk: '' })] } },
  )
  assert.equal(result.status, 'built')
  assert.equal(result.review.rounds, 1)
  assert.deepEqual(result.review.advisory.map((f) => [f.id, f.claim]), [['R1-1', 'NAMING']])
  assert.ok(!labels(calls).some((l) => /^finding-/.test(l)))
})

test('review round limit blocks the run', async () => {
  const { result, calls } = await build({ chunks: [C('C1')], maxReviewRounds: 2 }, { review: { findings: [F('CLAIM')] } })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(result.blocked.where, 'review')
  assert.ok(!labels(calls).includes('review:3'))
  assert.equal(result.review.rounds, 2)
  assert.deepEqual(result.review.confirmed.map((f) => f.id), ['R1-1', 'R2-1'])
})

test('review round limit defaults to three', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { review: { findings: [F('CLAIM')] } })
  assert.equal(result.blocked.where, 'review')
  assert.equal(labels(calls).filter((l) => l.startsWith('review:')).length, 3)
})

test('reviewer prompt contains no checklist or verdict vocabulary', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]) })
  for (const p of [prompt(calls, 'review:1'), prompt(calls, 'review:2')]) {
    assert.ok(!/VERDICT|APPROVE/.test(p))
    assert.ok(!/checklist/i.test(p))
  }
})

test('the reviewer is asked to name the earliest chunk for each behavioural finding', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  assert.ok(/earliest chunk/.test(prompt(calls, 'review:1')))
})

test('refs falls back to base when a chunk has no tests branch or the finding names none', async () => {
  const { calls } = await build(
    { chunks: [C('C1'), C('C2'), C('C3', { done: true })] },
    {
      refs: { refs: [{ chunk: 'C1', sha: 'sha-c1-tests' }, { chunk: 'C2', sha: '' }] },
      review: firstRound([F('A', { chunk: 'C1' }), F('B', { chunk: 'C2' }), F('C', { chunk: 'C9' })]),
    },
  )
  // `refs` covers every chunk in the plan, closed ones included.
  const r = prompt(calls, 'refs')
  for (const id of ['C1', 'C2', 'C3']) assert.ok(r.includes(`sdd/f/${id}/tests`), id)
  assert.equal(calls.find((c) => c.label === 'refs').opts.isolation, undefined)
  assert.ok(prompt(calls, 'finding-test:R1-1').includes('git reset --hard sha-c1-tests'))
  assert.ok(prompt(calls, 'finding-test:R1-2').includes('git reset --hard sha-base'))
  assert.ok(prompt(calls, 'finding-test:R1-3').includes('git reset --hard sha-base'))
})

test('from round 2 the reviewer is told which claims are settled', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    {
      review: firstRound([F('CLAIM-CONFIRMED'), F('CLAIM-DROPPED')]),
      'finding-run:R1-2': { fails: false, ran: true, branch: 'b', conflict: false },
    },
  )
  const first = prompt(calls, 'review:1')
  assert.ok(!first.includes('settled'))
  const second = prompt(calls, 'review:2')
  assert.ok(second.includes('CLAIM-CONFIRMED') && second.includes('CLAIM-DROPPED'))
  assert.ok(/settled/.test(second) && /any wording/.test(second))
})

test('a dead finding test writer or runner blocks as agent-died', async () => {
  const over = { review: { findings: [F('CLAIM-1'), F('CLAIM-2')] } }
  for (const label of ['finding-test:R1-2', 'finding-run:R1-2', 'finding-fix:R1-1', 'refs', 'review:1']) {
    const { result, calls } = await build({ chunks: [C('C1')] }, { ...over, [label]: null })
    assert.equal(result.blocked?.kind, 'agent-died', label)
    assert.equal(result.blocked.where, label)
    assert.ok(!labels(calls).some((l) => l.startsWith('suite:')), `${label}: nothing is merged`)
    assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')), `${label}: nothing to rewind`)
  }
  const dead = await build({ chunks: [C('C1')] }, { ...over, 'finding-test:R1-1': null })
  assert.ok(!labels(dead.calls).includes('finding-run:R1-1'), 'no runner for a test that was not written')
})

test('an aborted finding test writer or a conflicting run blocks as integrity', async () => {
  const over = { review: { findings: [F('CLAIM-1')] } }
  const aborted = await build({ chunks: [C('C1')] }, { ...over, 'finding-test': { ...WORKED, aborted: true, reason: 'WHY' } })
  assert.equal(aborted.result.blocked.kind, 'integrity')
  assert.equal(aborted.result.blocked.where, 'finding-test:R1-1')
  const conflict = await build({ chunks: [C('C1')] }, { ...over, 'finding-run': { fails: false, ran: false, branch: 'b', conflict: true } })
  assert.equal(conflict.result.blocked.kind, 'integrity')
  assert.equal(conflict.result.blocked.where, 'finding-run:R1-1')
})

test('a failing suite after a fix is repaired, bounded, and a block rewinds to before the finding', async () => {
  const repaired = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'suite:1:R1-1': (n) => (n === 1 ? FAIL : PASS) },
  )
  assert.equal(repaired.result.status, 'built')
  assert.equal(labels(repaired.calls).filter((l) => l === 'finding-fix:R1-1').length, 2)
  const again = prompt(repaired.calls, 'finding-fix:R1-1', 1)
  assert.ok(again.includes('git reset --hard sha-suite:1:R1-1-1') && again.includes('SECRET-TRACE'))
  assert.ok(prompt(repaired.calls, 'suite:1:R1-1', 1).includes('--role implementer --start sha-suite:1:R1-1-1'))

  const { result, calls } = await build(
    { chunks: [C('C1')], maxAttempts: 1 },
    { review: { findings: [F('CLAIM-1')] }, suite: FAIL },
  )
  assert.equal(result.blocked.kind, 'attempts')
  assert.equal(result.blocked.where, 'review')
  assert.equal(labels(calls).filter((l) => l === 'finding-fix:R1-1').length, 2)
  assert.equal(labels(calls).at(-1), 'rewind:R1-1')
  assert.ok(prompt(calls, 'rewind:R1-1').includes('git reset --hard sha-close:C1-1'))
  assert.equal(result.blocked.rewound, true)
  assert.equal(result.head, 'sha-close:C1-1')
  assert.equal(result.review.rounds, 1, 'the review so far is returned on a block')
})

test('a block in a later finding rewinds only past that finding', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')], maxAttempts: 1 },
    { review: { findings: [F('CLAIM-1'), F('CLAIM-2')] }, 'suite:1:R1-2': FAIL },
  )
  assert.equal(result.blocked.where, 'review')
  // Back to R1-1's boundary commit, which ended its landing.
  assert.ok(prompt(calls, 'rewind:R1-2').includes('git reset --hard sha-land:R1-1-1'))
})

test('a suite integrity finding blocks with its label', async () => {
  const { result } = await build(
    { chunks: [C('C1')] },
    { review: { findings: [F('CLAIM-1')] }, suite: { ...PASS, integrityViolations: ['tests/old.py'] } },
  )
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'suite:1:R1-1')
  assert.equal(result.blocked.rewound, true)
})

test('when every chunk is already done the run goes straight to review', async () => {
  const { result, calls } = await build({ chunks: [C('C1', { done: true }), C('C2', { done: true })] })
  assert.equal(result.status, 'built')
  assert.deepEqual(labels(calls), ['refs', 'review:1'])
  assert.deepEqual(result.sabotage, [])
})

// ---------------------------------------------------------------------------
// Cross-cutting rules over a run that exercises every label
// ---------------------------------------------------------------------------

/** A run that dispatches every agent label the script has. */
const everything = () =>
  build(
    { chunks: [C('C1')] },
    {
      sabotage: SAB(E('B1', false)),
      'merge:C1': (n) => (n === 1 || n === 3 ? FAIL : PASS),
      arbiter: { rulings: [ruling('code').rulings[0], ruling('test').rulings[0]] },
      review: firstRound([F('CLAIM-1')]),
      'suite:1:R1-1': (n) => (n === 1 ? FAIL : PASS),
    },
  )

test('no isolated agent lacks the reset preamble', async () => {
  const { calls } = await everything()
  const isolated = calls.filter((c) => c.opts.isolation === 'worktree')
  const prefixes = new Set(isolated.map((c) => c.label.split(':')[0]))
  for (const p of ['impl', 'tests', 'fix-code', 'fix-test', 'sabotage', 'kill-test', 'verify-kill', 'finding-test', 'finding-run', 'finding-fix']) {
    assert.ok(prefixes.has(p), `the run exercises ${p}`)
  }
  for (const c of isolated) {
    const m = c.prompt.match(/^Before anything else, run exactly these three commands in your worktree:\n\n {4}git reset --hard (\S+)\n {4}git update-ref refs\/worktree\/sdd-start HEAD\n {4}git update-ref refs\/worktree\/sdd-base sha-base\n/)
    assert.ok(m, `${c.label} begins with the reset preamble`)
    assert.ok(!/undefined|null/.test(m[1]), `${c.label} resets to a real target`)
  }
})

test('every test-integrity check carries the change, whichever merge runs it', async () => {
  const { calls } = await everything()
  const checks = calls.flatMap((c) => c.prompt.match(/sddcheck\.py" test-integrity [^\n]*/g) ?? [])
  // Chunk merges after the first build, a code and test repair, a kill test, and the
  // finding suite: two checks each.
  assert.ok(checks.length >= 8, `found ${checks.length}`)
  for (const cmd of checks) assert.ok(cmd.includes('test-integrity --change f --role '), cmd)
  assert.ok(checks.some((cmd) => cmd.includes('--head sdd/f/review/R1-1/tests')), 'the finding suite too')
})

test('nothing sets model, and only review rounds set effort', async () => {
  const { calls } = await everything()
  assert.ok(calls.every((c) => !('model' in c.opts)))
  const withEffort = calls.filter((c) => 'effort' in c.opts)
  assert.deepEqual(withEffort.map((c) => c.label), ['review:1', 'review:2'])
  assert.ok(withEffort.every((c) => c.opts.effort === 'high'))
})

// ---------------------------------------------------------------------------
// Pre-review rulings (Task 10)
// ---------------------------------------------------------------------------

const RAN = (fails) => ({ fails, ran: true, branch: 'b', conflict: false })
const NOT_LOADED = { fails: false, ran: false, branch: 'b', conflict: false }

test('a finding test that does not load is written once more, and confirms when the retry fails', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'finding-run:R1-1': (n) => (n === 1 ? NOT_LOADED : RAN(true)) },
  )
  assert.equal(result.status, 'built')
  assert.deepEqual(labels(calls).filter((l) => l.endsWith(':R1-1')).slice(0, 4), [
    'finding-test:R1-1',
    'finding-run:R1-1',
    'finding-test:R1-1',
    'finding-run:R1-1',
  ])
  assert.ok(labels(calls).includes('finding-fix:R1-1'))
  assert.deepEqual(result.review.confirmed.map((f) => f.id), ['R1-1'])
  assert.deepEqual(result.review.unverified, [])
})

test('a finding test that does not load twice leaves the finding unverified, unfixed and reported', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'finding-run': NOT_LOADED },
  )
  assert.equal(result.status, 'built')
  assert.equal(labels(calls).filter((l) => l === 'finding-test:R1-1').length, 2, 'one retry only')
  assert.equal(labels(calls).filter((l) => l === 'finding-run:R1-1').length, 2)
  assert.ok(!labels(calls).some((l) => l.startsWith('finding-fix:')))
  assert.deepEqual(result.review.unverified.map((f) => [f.id, f.claim]), [['R1-1', 'CLAIM-1']])
  assert.deepEqual(result.review.confirmed, [])
  assert.deepEqual(result.review.dropped, [])
})

test('the retry prompt says only that the previous test did not load', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    {
      review: firstRound([F('CLAIM-1')]),
      'finding-test:R1-1': { ...WORKED, summary: 'SECRET-TRACE from the first test' },
      'finding-run:R1-1': (n) => (n === 1 ? NOT_LOADED : RAN(false)),
    },
  )
  const first = prompt(calls, 'finding-test:R1-1', 0)
  const retry = prompt(calls, 'finding-test:R1-1', 1)
  assert.ok(!/did not load/.test(first))
  assert.ok(/did not load/.test(retry))
  assert.ok(!retry.includes('SECRET-TRACE'))
  assert.ok(retry.includes('CLAIM-1') && retry.includes('git reset --hard sha-base'))
})

test('the finding-run prompt defines ran', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]) })
  const p = prompt(calls, 'finding-run:R1-1')
  assert.match(p, /`ran: false`/)
  assert.match(p, /syntax error/)
  assert.match(p, /does not exist yet/)
})

test('a round whose findings all end unverified stops the review', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: { findings: [F('CLAIM-1')] }, 'finding-run': NOT_LOADED },
  )
  assert.equal(result.status, 'built')
  assert.equal(result.review.rounds, 1)
  assert.ok(!labels(calls).includes('review:2'))
})

test('an unverified claim is settled for later rounds', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-CONFIRMED'), F('CLAIM-UNLOADABLE')]), 'finding-run:R1-2': NOT_LOADED },
  )
  const second = prompt(calls, 'review:2')
  assert.ok(second.includes('CLAIM-UNLOADABLE'))
  assert.ok(second.includes('CLAIM-CONFIRMED'))
})

test('verify-kill on a failing baseline blocks as integrity', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), 'verify-kill': { baselinePassed: false, caught: [] } },
  )
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'verify-kill:C1')
  assert.notEqual(result.sabotage[0].outcome, 'test-added')
  // Run once more before it blocks.
  assert.equal(labels(calls).filter((l) => l.startsWith('verify-kill:')).length, 2)
  assert.equal(labels(calls).at(-1), 'rewind:C1')
  assert.ok(/clean tree/.test(prompt(calls, 'verify-kill:C1')))
  assert.ok(prompt(calls, 'verify-kill:C1').includes('baselinePassed'))
})

test('a runner reporting fails on a test that did not run confirms nothing', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'finding-run': { ...NOT_LOADED, fails: true } },
  )
  assert.deepEqual(result.review.confirmed, [])
  assert.deepEqual(result.review.unverified.map((f) => f.id), ['R1-1'])
  assert.ok(!labels(calls).some((l) => l.startsWith('finding-fix:')))
})

// ---------------------------------------------------------------------------
// Review fix round 1 (Task 10)
// ---------------------------------------------------------------------------

test('each finding test goes in a new file of its own, named after the finding', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1'), F('CLAIM-2')]), 'finding-run:R1-2': (n) => (n === 1 ? NOT_LOADED : RAN(true)) },
  )
  for (const [id, file] of [['R1-1', 'r1_1'], ['R1-2', 'r1_2']]) {
    const p = prompt(calls, `finding-test:${id}`)
    assert.ok(p.includes(file), `${id} names ${file}`)
    assert.match(p, /one new test file/)
    assert.match(p, /test_globs/)
    assert.match(p, /[Cc]hange no existing file/)
    // Its tree is a chunk's tests sha, older than the tip it is merged onto.
    assert.match(p, /git diff --name-only --diff-filter=A HEAD sha-\S+/)
    assert.match(p, /Create no file at a path it lists/)
  }
  const retry = prompt(calls, 'finding-test:R1-2', 1)
  assert.match(retry, /same file/)
  assert.ok(retry.includes('r1_2'))
})

test('the survivors of one chunk are killed together: one test writer, one merge, one verifier', async () => {
  // Three survivors cost one kill-test, one merge and one verify-kill, not three of each.
  const { result, calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', false), E('B2', false), E('B3', false)) })
  const from = labels(calls).indexOf('kill-test:C1')
  assert.deepEqual(labels(calls).slice(from, labels(calls).indexOf('close:C1')), ['kill-test:C1', 'merge:C1', 'verify-kill:C1'])
  for (const label of ['kill-test:C1', 'verify-kill:C1']) {
    assert.deepEqual(listed(prompt(calls, label)), ['C1-1', 'C1-2', 'C1-3'], label)
    for (const b of ['B1', 'B2', 'B3']) assert.ok(prompt(calls, label).includes(b), label)
  }
  assert.match(prompt(calls, 'verify-kill:C1'), /one at a time/)
  assert.deepEqual(result.sabotage.map((e) => e.outcome), ['test-added', 'test-added', 'test-added'])
})

test('a later kill round takes only the edits still uncaught, from the refreshed tests sha', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false), E('B2', false)), 'verify-kill:C1': (n) => (n === 1 ? VK('C1-1') : VK('C1-2')) },
  )
  assert.deepEqual(listed(prompt(calls, 'kill-test:C1', 1)), ['C1-2'])
  assert.deepEqual(listed(prompt(calls, 'verify-kill:C1', 1)), ['C1-2'])
  // Never from the sha the first round started from.
  assert.ok(prompt(calls, 'kill-test:C1', 0).includes('git reset --hard sha-merge:C1-1-tests'))
  assert.ok(prompt(calls, 'kill-test:C1', 1).includes('git reset --hard sha-merge:C1-2-tests'))
  assert.deepEqual(result.sabotage.map((e) => e.outcome), ['test-added', 'test-added'])
})

test('an id the verifier leaves out of caught, or one it was not asked about, is not a catch', async () => {
  const { result } = await build(
    { chunks: [C('C1')], maxAttempts: 1 },
    { sabotage: SAB(E('B1', false), E('B2', false)), 'verify-kill': VK('C1-2', 'C9-9') },
  )
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome]), [['C1-1', 'survived'], ['C1-2', 'test-added']])
})

test('a baseline that fails once is run again, and the chunk goes on when it then passes', async () => {
  // One flaky test must not rewind a whole chunk: the merge before passed on the same tree.
  const flaky = (ok) => (n, label, prompt) => (n === 1 ? { ...ok(prompt), baselinePassed: false } : ok(prompt))
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    {
      sabotage: flaky(() => SAB(E('B1', false))),
      'verify-kill': flaky((prompt) => VK(...listed(prompt))),
    },
  )
  assert.equal(result.status, 'built')
  assert.equal(labels(calls).filter((l) => l === 'sabotage:C1').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'verify-kill:C1').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'kill-test:C1').length, 1, 'the retry is of the check alone')
  assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  assert.equal(result.sabotage[0].outcome, 'test-added')
})

test('the finding runner judges a missing name against the plan and the specification', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]) })
  const p = prompt(calls, 'finding-run:R1-1')
  assert.ok(p.includes('docs/sdd/spec/') && p.includes('docs/sdd/changes/f/plan.md'))
  assert.match(p, /Interface:/)
  assert.match(p, /invented/)
})

test('a fix whose merge conflicted is told the tree holds only the test', async () => {
  const conflicted = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'suite:1:R1-1': (n) => (n === 1 ? CONFLICT('impl', ['src/x.py']) : PASS) },
  )
  const p = prompt(conflicted.calls, 'finding-fix:R1-1', 1)
  assert.ok(p.includes('src/x.py'))
  assert.ok(!p.includes('merged with your earlier fix'))
  assert.match(p, /holds the confirming test .* but not your earlier fix/s)
  const failed = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), 'suite:1:R1-1': (n) => (n === 1 ? FAIL : PASS) },
  )
  assert.ok(prompt(failed.calls, 'finding-fix:R1-1', 1).includes('merged with your earlier fix'))
})

test('survivors on a block other than kill exhaustion say why they are open', async () => {
  const killing = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false), E('B2', false)), 'kill-test:C1': null },
  )
  assert.deepEqual(killing.result.sabotage.map((e) => [e.id, e.outcome, e.reason]), [
    ['C1-1', 'survived', 'kill interrupted by a block'],
    ['C1-2', 'survived', 'kill interrupted by a block'],
  ])
  const classify = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', false)), classify: null })
  assert.match(classify.result.sabotage[0].reason, /^not attempted/)
})

test('the header lists suite among the agents that commit on the change branch', async () => {
  const source = await readFile(BUILD, 'utf8')
  assert.ok(source.includes('(plan, merge, suite, replan, close, rewind)'))
})

// ---------------------------------------------------------------------------
// The change's contract (2.0, Task 7)
// ---------------------------------------------------------------------------

test('the planner, implementer and test writer are given the contract', async () => {
  const { calls } = await build({ chunks: null })
  for (const label of ['plan', 'impl:C1', 'tests:C1']) {
    const p = prompt(calls, label)
    assert.ok(p.includes('AC-f-1') && p.includes('ADDED-TEXT'), `${label} has the added criterion`)
  }
  const t = prompt(calls, 'tests:C1')
  assert.ok(t.includes('AC-f-2') && t.includes('BEFORE-TEXT') && t.includes('AFTER-TEXT'), 'the modified criterion, before and after')
  assert.ok(t.includes('AC-f-3'), 'the removed criterion')
  assert.match(t, /change or delete the existing tests that name a modified or removed criterion/i)
  // The planner writes the contract hash, not 1.x's spec hash.
  const plan = prompt(calls, 'plan')
  assert.ok(plan.includes('contract_sha256: <the output of: python3 "/plugin/tools/sddcheck.py" contract-hash f>'))
  assert.ok(plan.includes('change: f') && !plan.includes('spec_sha256') && !plan.includes('feature:'))
  for (const c of calls) assert.ok(!c.prompt.includes('spec.md'), `${c.label} names no spec.md`)
})

test('every prompt that judges against the specification is given the contract', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { 'merge:C1': (n) => (n === 1 ? FAIL : PASS), sabotage: SAB(E('B1', false)), classify: { rulings: [] } },
  )
  for (const label of ['arbiter:C1', 'classify:C1', 'review:1']) {
    const p = prompt(calls, label)
    assert.ok(p.includes('ADDED-TEXT') && p.includes('AFTER-TEXT') && p.includes('DEFECT-DETAIL'), label)
    assert.ok(p.includes('docs/sdd/spec/'), `${label} names the specification`)
  }
})

test('the change name, not a feature, names subjects, branches and paths', async () => {
  const { calls } = await build({ change: 'price-cut', chunks: null, contract: { ...NONE, added: [{ id: 'AC-pricing-1', text: 'T' }] } })
  assert.ok(prompt(calls, 'plan').includes('chore(price-cut): plan'))
  assert.ok(prompt(calls, 'plan').includes('docs/sdd/changes/price-cut/plan.md'))
  assert.ok(prompt(calls, 'impl:C1').includes('`feat(price-cut):`'))
  assert.ok(prompt(calls, 'impl:C1').includes('git branch -f sdd/price-cut/C1/impl HEAD'))
  assert.ok(prompt(calls, 'tests:C1').includes('`test(price-cut):`'))
  assert.ok(prompt(calls, 'merge:C1').includes('chore(price-cut): merge C1 tests'))
  assert.ok(prompt(calls, 'close:C1').includes('docs/sdd/changes/price-cut/sabotage.json'))
  assert.ok(prompt(calls, 'impl:C1').includes('docs/sdd/changes/price-cut/change.md'))
})

test('a defect is given to both sides as a failing test to write and a fix to make', async () => {
  const { calls } = await build({ chunks: [C('C1', { acs: ['AC-f-4'] })], contract: { ...NONE, defects: [{ id: 'AC-f-4', detail: 'DEFECT-DETAIL' }] } })
  const t = prompt(calls, 'tests:C1')
  assert.ok(t.includes('AC-f-4') && t.includes('DEFECT-DETAIL'))
  assert.match(t, /write a test that reproduces it[^\n]*fails on the code as it stands/i)
  const i = prompt(calls, 'impl:C1')
  assert.ok(i.includes('AC-f-4') && i.includes('DEFECT-DETAIL'))
  assert.match(i, /fix the code so the criterion holds for the defect's input/i)
  // A contract with only a defect lists no criterion to add.
  assert.ok(!/Added criteria/.test(t))
})

test('the classifier may answer unspecified, which is recorded and does not block', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    {
      sabotage: SAB(E('B1', false), E('B2', false)),
      classify: { rulings: [{ id: 'C1-1', ruling: 'unspecified', reason: 'R', question: 'Q' }, { id: 'C1-2', ruling: 'test', reason: '', question: '' }] },
    },
  )
  assert.equal(result.status, 'built')
  assert.deepEqual(result.sabotage[0], { id: 'C1-1', chunk: 'C1', behaviour: 'B1', outcome: 'unspecified', reason: 'R', question: 'Q' })
  assert.equal(result.sabotage[1].outcome, 'test-added')
  assert.deepEqual(listed(prompt(calls, 'kill-test:C1')), ['C1-2'], 'no kill test for an unspecified edit; a test ruling still gets one')
  assert.deepEqual(result.survivors, [], 'unspecified is not a survivor')
  // It reaches sabotage.json through the close commit, with its question.
  const close = prompt(calls, 'close:C1')
  assert.ok(close.includes('"unspecified"') && close.includes('"question": "Q"'))
  // The classifier is told what each of the three rulings means.
  const p = prompt(calls, 'classify:C1')
  for (const word of ['`equivalent`', '`unspecified`', '`test`']) assert.ok(p.includes(word), word)
  assert.match(p, /neither requires nor releases/)
})

test('an unspecified ruling without a question is still unspecified, with a question built from its behaviour', async () => {
  // The classifier has said the specification does not decide the behaviour: a
  // kill test would invent a requirement, whatever the question field holds.
  const { result, calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), classify: { rulings: [{ id: 'C1-1', ruling: 'unspecified', reason: '', question: ' ' }] } },
  )
  assert.ok(!labels(calls).some((l) => l.startsWith('kill-test:')))
  assert.equal(result.sabotage[0].outcome, 'unspecified')
  assert.ok(result.sabotage[0].question.includes('B1'), result.sabotage[0].question)
  assert.match(result.sabotage[0].question, /specification/)
})

test('the classifier and the saboteur are told not to quote a criterion', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', false)) })
  for (const label of ['classify:C1', 'sabotage:C1']) {
    assert.ok(prompt(calls, label).includes("Describe behaviour in your own words; do not quote a criterion's text"), label)
  }
})

test('the reviewer is given this run\'s unspecified entries, as advisory only', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B-OPEN', false)), classify: { rulings: [{ id: 'C1-1', ruling: 'unspecified', reason: '', question: 'Q-OPEN' }] } },
  )
  const p = prompt(calls, 'review:1')
  assert.ok(p.includes('C1-1') && p.includes('B-OPEN') && p.includes('Q-OPEN'))
  assert.match(p, /does not decide[^\n]*advisory, never a behaviour finding/)
  // With none, nothing about them is said.
  const none = await build({ chunks: [C('C1')] })
  assert.ok(!prompt(none.calls, 'review:1').includes('advisory, never a behaviour finding'))
})

test('the classifier is shown the left-open lines of the areas', async () => {
  const { calls } = await build({ chunks: [C('C1')] }, { sabotage: SAB(E('B1', false)) })
  const p = prompt(calls, 'classify:C1')
  assert.ok(p.includes('Left open on purpose'))
  assert.ok(p.includes('LEFT-OPEN-LINE'), 'and the lines this change adds')
})

test('a chunk with no source diff is sabotaged through its Paths', async () => {
  const chunk = C('C1', { acs: ['AC-f-2'], paths: ['src/price.py', 'tests/test_price.py'] })
  const { result, calls } = await build(
    { chunks: [chunk] },
    { merge: { ...PASS, sourceChanged: false }, sabotage: SAB(E('B1', false)) },
  )
  assert.equal(result.status, 'built')
  const p = prompt(calls, 'sabotage:C1')
  assert.ok(p.includes('src/price.py'), 'the Paths line is named')
  assert.ok(p.includes('AC-f-2') && p.includes('AFTER-TEXT'), 'and the criteria the plants are restricted to')
  assert.match(p, /changed no source file/)
  assert.ok(!p.includes('git diff --name-only sha-head..'), 'the empty chunk diff is not the place to plant')
  assert.ok(prompt(calls, 'verify-kill:C1').includes('src/price.py'))
  // Its ledger entries are recorded as usual.
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome]), [['C1-1', 'test-added']])
  assert.ok(prompt(calls, 'close:C1').includes('"C1-1"'))
  // With a source diff the chunk diff is used, as in 1.x.
  const normal = await build({ chunks: [chunk] })
  assert.ok(prompt(normal.calls, 'sabotage:C1').includes('git diff --name-only sha-head..sha-merge:C1-1'))
  assert.ok(!/changed no source file/.test(prompt(normal.calls, 'sabotage:C1')))
})

test('the planner names, for every chunk, the source files that carry its criteria', async () => {
  const { calls } = await build({ chunks: null })
  assert.match(prompt(calls, 'plan'), /every chunk's `Paths:` names the source files that carry its criteria's behaviour, whether or not the chunk edits them/i)
})

test('a tests-only chunk whose Paths name no source file blocks as a planning error', async () => {
  const chunk = C('C1', { acs: ['AC-f-2'], paths: ['tests/test_price.py'] })
  const { result, calls } = await build({ chunks: [chunk] }, { merge: { ...PASS, sourceChanged: false }, sabotage: SAB() })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'plan')
  assert.equal(result.blocked.where, 'sabotage:C1')
  assert.match(result.blocked.detail, /the plan named no source file for C1/)
  assert.ok(result.blocked.detail.includes('tests/test_price.py'), 'the Paths line it gave is quoted')
  assert.ok(!labels(calls).includes('close:C1'))
  // A chunk with a source diff whose saboteur planted nothing is still integrity.
  const plain = await build({ chunks: [C('C1')] }, { sabotage: SAB() })
  assert.equal(plain.result.blocked.kind, 'integrity')
})

test('the merge reports whether the chunk changed a source file', async () => {
  const { calls } = await build({ chunks: [C('C1')] })
  const p = prompt(calls, 'merge:C1')
  assert.ok(p.includes('git diff --name-only sha-head..HEAD'))
  assert.match(p, /`sourceChanged`/)
})

test('a contract with nothing in it is refused', async () => {
  await assert.rejects(() => build({ chunks: [C('C1')], contract: NONE }), /contract/)
  await assert.rejects(() => build({ chunks: [C('C1')], contract: undefined }), /args\.contract is required/)
  // Any one kind on its own is enough.
  for (const kind of ['added', 'modified', 'removed', 'defects']) {
    const { result } = await build({ chunks: [C('C1')], contract: { ...NONE, [kind]: CONTRACT[kind] } })
    assert.equal(result.status, 'built', kind)
  }
})

// ---------------------------------------------------------------------------
// Nothing to build: a contract of left-open lines only (design §7.6)
// ---------------------------------------------------------------------------

test('a left-open-only contract gets an empty plan and nothing else', async () => {
  for (const kind of ['leftOpenAdded', 'leftOpenRemoved']) {
    const contract = { ...NONE, [kind]: CONTRACT[kind] }
    const { result, calls } = await build({ chunks: null, contract }, { plan: { chunks: [], head: 'sha-empty-plan' } })
    assert.deepEqual(labels(calls), ['plan'], kind)
    assert.equal(result.status, 'built')
    assert.equal(result.blocked, null)
    assert.equal(result.head, 'sha-empty-plan')
    assert.deepEqual(result.chunks, [])
    assert.deepEqual(result.sabotage, [])
    assert.match(result.note, /nothing to build/)
    const p = prompt(calls, 'plan')
    assert.match(p, /no chunk lines/)
    assert.ok(p.includes('contract_sha256:') && p.includes('chore(f): plan'))
    assert.ok(p.includes(CONTRACT[kind][0].line), 'the planner sees the line')
  }
})

test('a resumed left-open-only change runs nothing at all', async () => {
  const { result, calls } = await build({ chunks: [], contract: { ...NONE, leftOpenAdded: CONTRACT.leftOpenAdded } })
  assert.deepEqual(calls, [])
  assert.equal(result.status, 'built')
  assert.match(result.note, /nothing to build/)
})

test('a planner that gives chunks to a left-open-only contract blocks', async () => {
  const { result } = await build({ chunks: null, contract: { ...NONE, leftOpenAdded: CONTRACT.leftOpenAdded } })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.match(result.blocked.detail, /changes no criterion/)
})

test('a normal build carries an empty note, and removed left-open lines reach the prompts', async () => {
  const { result, calls } = await build({ chunks: null }, { sabotage: SAB(E('B1', false)) })
  assert.equal(result.note, '')
  for (const label of ['plan', 'tests:C1', 'classify:C1']) {
    assert.ok(prompt(calls, label).includes('CLOSED-LINE'), label)
  }
})

// ---------------------------------------------------------------------------
// Additive amendment and re-classification (design §7.6, Task 8)
// ---------------------------------------------------------------------------

/** A ledger entry recorded by an earlier run. */
const L = (id, outcome, over = {}) => ({ id, chunk: id.split('-')[0], behaviour: `B-${id}`, outcome, reason: '', ...over })
/** An open entry: `unspecified`, with the question an earlier run recorded. */
const U = (id) => L(id, 'unspecified', { reason: 'R-OLD', question: `Q-OLD-${id}` })
/** The contract after an amendment that added AC-f-5 to a change that added AC-f-1. */
const AMENDED = { ...NONE, added: [{ id: 'AC-f-1', text: 'ADDED-TEXT' }, { id: 'AC-f-5', text: 'AMEND-TEXT' }] }
/** `args.amend` adding AC-f-5. */
const AMEND = (added = [{ id: 'AC-f-5', text: 'AMEND-TEXT' }]) => ({ added })
/** A test ruling on `id`, restating the edit as `behaviour`. */
const TEST = (id, behaviour = `B-RESTATED-${id}`) => ({ id, ruling: 'test', reason: `R-NEW-${id}`, question: '', behaviour })
const RULE = (id, ruling, over = {}) => ({ id, ruling, reason: `R-NEW-${id}`, question: '', behaviour: '', ...over })
/** A finished one-chunk change, amended to add AC-f-5, over `ledger`. */
const amended = (ledger = [L('C1-1', 'caught')], over = {}, args = {}) =>
  build({ chunks: [C('C1', { done: true })], contract: AMENDED, amend: AMEND(), ledger, ...args }, over)

test('an amendment appends chunks and keeps finished ones', async () => {
  const { result, calls } = await amended([L('C1-1', 'caught')], {
    // A planner that returns its chunk as done still has it built.
    'plan-amend': { chunks: [C('C2', { acs: ['AC-f-5'], done: true })], head: 'sha-amend' },
  })
  assert.equal(result.status, 'built')
  assert.equal(labels(calls)[0], 'plan-amend')
  const p = prompt(calls, 'plan-amend')
  assert.ok(p.includes('AC-f-5') && p.includes('AMEND-TEXT'), 'the added criterion is named with its text')
  assert.match(p, /append/i)
  assert.ok(p.includes('**C2**'), 'numbered after the last chunk')
  assert.ok(p.includes('names, by id, the added criteria it covers'), 'no criterion text in plan.md')
  assert.ok(p.includes('contract_sha256') && p.includes('sddcheck.py" contract-hash f'), 'the new hash goes into plan.md')
  assert.ok(p.includes('`chore(f): amend plan`'), 'the subject sddcheck recognises as a boundary')
  assert.ok(!p.includes('sabotage.json'), 'the amend commit leaves the ledger alone')
  assert.equal(calls.find((c) => c.label === 'plan-amend').opts.isolation, undefined, 'it commits on the change branch')
  // The finished chunk is kept; the appended one is built from the amend commit.
  assert.ok(!labels(calls).includes('impl:C1') && !labels(calls).includes('tests:C1'))
  for (const label of ['impl:C2', 'tests:C2', 'merge:C2', 'sabotage:C2', 'close:C2', 'review:1']) assert.ok(labels(calls).includes(label), label)
  assert.ok(prompt(calls, 'impl:C2').includes('git reset --hard sha-amend'))
  assert.deepEqual(result.chunks, [{ id: 'C2', attempts: 0 }])
  // The ledger is kept, and the appended chunk's entries follow it.
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome]), [['C1-1', 'caught'], ['C2-1', 'caught']])
  // Nothing was open, so nothing is re-classified or recorded.
  assert.ok(!labels(calls).some((l) => l.startsWith('reclassify:') || l === 'record-ledger'))
})

test('an amendment numbers appended chunks after the highest, and on from C1 when there were none', async () => {
  const gap = await build({ chunks: [C('C1', { done: true }), C('C3', { done: true })], contract: AMENDED, amend: AMEND() }, { 'plan-amend': { chunks: [C('C4')], head: 'h' } })
  assert.ok(prompt(gap.calls, 'plan-amend').includes('**C4**'))
  // A change that built nothing (left-open lines only), now given a criterion.
  const none = await build({ chunks: [], contract: AMENDED, amend: AMEND() }, { 'plan-amend': { chunks: [C('C1')], head: 'h' } })
  assert.ok(prompt(none.calls, 'plan-amend').includes('**C1**'))
  assert.ok(labels(none.calls).includes('close:C1'))
})

test('a planner that appends no chunk for an added criterion blocks as a planning error', async () => {
  const ledger = [U('C1-1')]
  const { result, calls } = await amended(ledger, { 'plan-amend': { chunks: [], head: 'h' } })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'plan')
  assert.equal(result.blocked.where, 'plan-amend')
  assert.ok(!labels(calls).includes('review:1') && !labels(calls).includes('reclassify:C1'))
  // The amend commit already holds the new hash, so a re-run would plan nothing
  // for the criterion: the block takes the commit back off.
  assert.equal(result.blocked.rewound, true)
  assert.ok(prompt(calls, 'rewind:amend').includes('git reset --hard sha-head'))
  assert.deepEqual(result.sabotage, ledger, 'the ledger is reported as it stands')
  // Reusing an existing chunk's id is the same planning error.
  const clash = await amended(ledger, { 'plan-amend': { chunks: [C('C1')], head: 'h' } })
  assert.equal(clash.result.blocked.kind, 'plan')
  assert.match(clash.result.blocked.detail, /reused the ids of existing chunks: C1/)
})

test('a criterion requiring the edited behaviour: the appended chunk builds it, then the entry is killed on the new code', async () => {
  // The reviewer's case: the operator answers the entry's question with the result
  // the edit produced. C2 builds it; only then is C1-1 re-classified, and the kill
  // test pins the restated departure, so no repair touches the finished chunk.
  const { result, calls } = await amended([U('C1-1'), L('C1-2', 'caught')], {
    'plan-amend': { chunks: [C('C2', { acs: ['AC-f-5'] })], head: 'sha-amend' },
    reclassify: { rulings: [TEST('C1-1')] },
  })
  assert.equal(result.status, 'built')
  const order = ['plan-amend', 'impl:C2', 'close:C2', 'reclassify:C1', 'branches:C1', 'kill-test:C1', 'merge:C1', 'verify-kill:C1', 'record-ledger', 'refs', 'review:1']
  assert.deepEqual(labels(calls).filter((l) => order.includes(l)), order)
  assert.ok(!labels(calls).some((l) => l.startsWith('fix-code:') || l.startsWith('arbiter:')))
  // The restated behaviour replaces the old one for the kill test and its check.
  for (const label of ['kill-test:C1', 'verify-kill:C1']) {
    assert.ok(prompt(calls, label).includes('B-RESTATED-C1-1') && !prompt(calls, label).includes('B-C1-1'), label)
  }
  const p = prompt(calls, 'reclassify:C1')
  assert.ok(p.includes('C1-1: B-C1-1') && !p.includes('C1-2'), 'only the open entry is put to it')
  assert.ok(p.includes('AMEND-TEXT'))
  assert.match(p, /earlier run[^\n]*`unspecified`/)
  assert.match(p, /code as it now stands/)
  assert.match(p, /`behaviour`/)
  const entry = result.sabotage.find((e) => e.id === 'C1-1')
  assert.deepEqual(entry, { id: 'C1-1', chunk: 'C1', behaviour: 'B-RESTATED-C1-1', outcome: 'test-added', reason: 'R-NEW-C1-1' })
  // The finished chunk's shas come from its branches; the kill test starts from its
  // tests branch, and the merge checks the implementation branch from itself.
  assert.ok(prompt(calls, 'kill-test:C1').includes('git reset --hard sha-branches:C1-tests'))
  // That branch predates C2: the tests go in new files, at paths C2 left free.
  assert.ok(prompt(calls, 'kill-test:C1').includes('git diff --name-only --diff-filter=A HEAD sha-close:C2-1'))
  assert.match(prompt(calls, 'kill-test:C1'), /finished by an earlier run and later chunks may have changed its test files[^\n]*new files of their own/)
  assert.ok(prompt(calls, 'merge:C1').includes('--role implementer --start sha-branches:C1-impl --head sdd/f/C1/impl'))
  assert.ok(prompt(calls, 'merge:C1').includes('--role test-writer --start sha-branches:C1-tests --head sdd/f/C1/tests'))
  assert.match(prompt(calls, 'verify-kill:C1'), /finished by an earlier run/)
  // The record commit carries the changed entry only, in sabotage.json alone.
  const rec = prompt(calls, 'record-ledger')
  assert.ok(rec.includes('"id": "C1-1"') && !rec.includes('"id": "C1-2"'))
  assert.ok(rec.includes('`chore(f): reclassify sabotage entries`'))
  assert.match(rec, /do not touch[^\n]*plan\.md/i)
  assert.equal(result.head, 'sha-record-ledger')
  assert.deepEqual(result.chunks.map((c) => c.id), ['C2', 'C1'])
})

test('re-classification rulings: equivalent, unspecified, none, an unusable test or equivalent', async () => {
  const ledger = [U('C1-1'), U('C1-2'), U('C1-3'), U('C1-4'), U('C1-5')]
  const { result, calls } = await amended(ledger, {
    reclassify: {
      rulings: [
        RULE('C1-1', 'equivalent', { reason: 'released by LEFT-OPEN-LINE' }),
        RULE('C1-2', 'unspecified', { question: 'Q-NEW' }),
        // C1-3 gets no ruling and C1-5 an equivalent with no reason: both stay
        // exactly as they were. C1-4 is a test with no restated behaviour: it stays
        // open, and its reason says so, for the operator.
        TEST('C1-4', ' '),
        RULE('C1-5', 'equivalent', { reason: ' ' }),
      ],
    },
  })
  assert.equal(result.status, 'built')
  const byId = Object.fromEntries(result.sabotage.map((e) => [e.id, e]))
  // Leaving `unspecified` drops the question; the reason is the new ruling's.
  assert.deepEqual(byId['C1-1'], { id: 'C1-1', chunk: 'C1', behaviour: 'B-C1-1', outcome: 'equivalent', reason: 'released by LEFT-OPEN-LINE' })
  assert.deepEqual(byId['C1-2'], { ...U('C1-2'), reason: 'R-NEW-C1-2', question: 'Q-NEW' })
  for (const id of ['C1-3', 'C1-5']) assert.deepEqual(byId[id], U(id), id)
  const { reason, ...rest } = byId['C1-4']
  assert.deepEqual(rest, (({ reason: _, ...u }) => u)(U('C1-4')))
  assert.match(reason, /ruled a test was needed and gave no behaviour to plant/)
  assert.ok(!labels(calls).some((l) => l.startsWith('kill-test:')))
  const rec = prompt(calls, 'record-ledger')
  for (const id of ['C1-1', 'C1-2', 'C1-4']) assert.ok(rec.includes(`"id": "${id}"`), id)
  for (const id of ['C1-3', 'C1-5']) assert.ok(!rec.includes(`"id": "${id}"`), id)
  // The reviewer still hears of what stays open.
  assert.ok(prompt(calls, 'review:1').includes('Q-NEW'))
})

test('a re-classified entry no kill round catches stays survived', async () => {
  const { result } = await amended([U('C1-1')], {
    reclassify: { rulings: [TEST('C1-1')] },
    'verify-kill': VK(),
  })
  assert.equal(result.status, 'built')
  const e = result.sabotage.find((x) => x.id === 'C1-1')
  assert.equal(e.outcome, 'survived')
  assert.equal(e.question, undefined)
  assert.match(e.reason, /no test caught it in 3 kill rounds/)
  assert.deepEqual(result.survivors.map((x) => x.id), ['C1-1'])
})

test('a resumed run with a current hash still re-classifies the ledger\'s open entries', async () => {
  // A run that died after the appended chunks closed but before the entries were
  // recorded: the next run sees nothing added, and re-classifies all the same.
  const { result, calls } = await build(
    { chunks: [C('C1', { done: true }), C('C2', { done: true })], contract: AMENDED, ledger: [U('C1-1'), L('C2-1', 'caught')] },
    { reclassify: { rulings: [RULE('C1-1', 'equivalent', { reason: 'R' })] } },
  )
  assert.deepEqual(labels(calls), ['reclassify:C1', 'record-ledger', 'refs', 'review:1'])
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome]), [['C1-1', 'equivalent'], ['C2-1', 'caught']])
  // With the contract unchanged it stays open, and nothing is recorded.
  const same = await build({ chunks: [C('C1', { done: true })], ledger: [U('C1-1')] }, { reclassify: { rulings: [RULE('C1-1', 'unspecified', { question: 'Q-OLD-C1-1', reason: 'R-OLD' })] } })
  assert.deepEqual(labels(same.calls), ['release:C1', 'reclassify:C1', 'refs', 'review:1'])
  assert.deepEqual(same.result.sabotage, [U('C1-1')])
})

test('a first run that records unspecified entries does not re-classify its own', async () => {
  const { calls } = await build(
    { chunks: [C('C1')] },
    { sabotage: SAB(E('B1', false)), classify: { rulings: [{ id: 'C1-1', ruling: 'unspecified', reason: '', question: 'Q' }] } },
  )
  assert.ok(!labels(calls).some((l) => l.startsWith('reclassify:') || l === 'record-ledger'))
})

test('a finished chunk whose branch is gone blocks for a full re-plan', async () => {
  for (const [branches, missing] of [[{ tests: '', impl: 'i' }, 'sdd/f/C1/tests'], [{ tests: 't', impl: '' }, 'sdd/f/C1/impl']]) {
    const { result, calls } = await amended([U('C1-1')], { reclassify: { rulings: [TEST('C1-1')] }, branches })
    assert.equal(result.status, 'blocked')
    assert.equal(result.blocked.kind, 'plan')
    assert.equal(result.blocked.where, 'branches:C1')
    assert.ok(result.blocked.detail.includes(missing), missing)
    assert.match(result.blocked.detail, /full re-plan/)
    assert.ok(!labels(calls).some((l) => l.startsWith('kill-test:')))
    // Nothing was merged yet, so nothing is rewound.
    assert.equal(result.blocked.rewound, false)
    assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  }
})

test('a block during re-classification rewinds its kill merges and reports the ledger as it was', async () => {
  const ledger = [U('C1-1')]
  const { result, calls } = await amended(ledger, {
    reclassify: { rulings: [TEST('C1-1')] },
    'verify-kill': { baselinePassed: false, caught: [] },
  })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.rewound, true)
  assert.ok(prompt(calls, 'rewind:reclassify').includes('git reset --hard sha-close:C2-1'), 'back to before the first kill merge')
  assert.ok(!labels(calls).includes('record-ledger'))
  assert.deepEqual(result.sabotage.filter((e) => e.chunk === 'C1'), ledger, 'nothing was recorded')
})

test('a plan ruling on a finished chunk blocks instead of redoing it', async () => {
  const { result, calls } = await amended([U('C1-1')], {
    reclassify: { rulings: [TEST('C1-1')] },
    'merge:C1': FAIL,
    arbiter: ruling('plan'),
  })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'plan')
  assert.ok(!labels(calls).some((l) => l.startsWith('replan:')))
  assert.ok(labels(calls).includes('rewind:reclassify'))
})

// --- A scoped amendment ------------------------------------------------------

test('a scoped amendment plans only the touched chunks again and keeps the rest', async () => {
  // C1 and C2 are built, C3 was parked; the answer reworded C3's criterion.
  const { result, calls } = await build(
    {
      chunks: [C('C1', { done: true }), C('C2', { done: true }), C('C3')],
      contract: AMENDED,
      amend: { added: [], redo: ['C3'], cover: ['AC-f-3'] },
      ledger: [L('C1-1', 'caught'), L('C2-1', 'caught')],
    },
    { 'plan-amend': { chunks: [C('C4', { acs: ['AC-f-3'] })], head: 'sha-amend' } },
  )
  assert.equal(result.status, 'built')
  const order = labels(calls)
  assert.equal(order[0], 'plan-amend')
  // Only the appended chunk is built: nothing of C1, C2 or the deleted C3.
  assert.deepEqual(order.filter((l) => /^(impl|tests|merge|close):/.test(l)), ['impl:C4', 'tests:C4', 'merge:C4', 'close:C4'])
  assert.deepEqual(result.chunks.map((c) => c.id), ['C4'])
  // The kept chunks' entries stand in the result.
  assert.deepEqual(result.sabotage.map((e) => e.chunk), ['C1', 'C2', 'C4'])
  const p = prompt(calls, 'plan-amend')
  assert.match(p, /they are planned again: \*\*C3\*\*\. Delete each one's chunk line/)
  assert.match(p, /never untick one/)
  assert.match(p, /whose `"chunk"` is one of `"C3"`/)
  assert.match(p, /now have no chunk: AC-f-3\./)
  assert.ok(p.includes('numbered on from `**C4**`'), 'a deleted chunk\'s id is not reused')
  assert.ok(p.includes('`chore(f): amend plan`'))
  // C3 was never built, so there is no built work to speak of.
  assert.ok(!/(was|were) already built/.test(p))
})

test('a scoped amendment says which built chunks it plans again, and may append none', async () => {
  const args = { chunks: [C('C1', { done: true }), C('C2', { done: true })], contract: AMENDED, ledger: [L('C2-1', 'caught')] }
  const redone = await build({ ...args, amend: { added: [], redo: ['C1'], cover: ['AC-f-1'] } }, { 'plan-amend': { chunks: [C('C3', { acs: ['AC-f-1'] })], head: 'h' } })
  assert.match(prompt(redone.calls, 'plan-amend'), /C1 was already built: that code and those tests are on the change branch/)
  assert.deepEqual(redone.result.chunks.map((c) => c.id), ['C3'])
  // Reusing the deleted chunk's id is refused like any clash.
  const clash = await build({ ...args, amend: { added: [], redo: ['C1'], cover: ['AC-f-1'] } }, { 'plan-amend': { chunks: [C('C1')], head: 'h' } })
  assert.equal(clash.result.blocked.kind, 'plan')
  // A criterion withdrawn before its chunk was built: the chunk goes, nothing is appended.
  const none = await build({ chunks: [C('C1', { done: true }), C('C2')], contract: AMENDED, amend: { added: [], redo: ['C2'], cover: [] }, ledger: [L('C1-1', 'caught')] })
  assert.equal(none.result.status, 'built')
  assert.equal(labels(none.calls)[0], 'record-amend')
  assert.match(prompt(none.calls, 'record-amend'), /append none/)
  assert.ok(!labels(none.calls).some((l) => l.endsWith(':C2')))
})

// --- Parking -----------------------------------------------------------------

/** A merge whose tests branch changed an old test it may not. */
const OLD_TEST = (path) => ({ ...PASS, integrityViolations: [path] })

test('a chunk that blocks is parked and the chunks that do not need it are built', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2'), C('C3')] },
    { 'merge:C1': OLD_TEST('tests/old_a.py'), 'merge:C3': OLD_TEST('tests/old_c.py') },
  )
  assert.equal(result.status, 'blocked')
  // Both blocks come back together, each rewound, in the order they were met.
  assert.deepEqual(result.parked.map((p) => [p.chunk, p.kind, p.where, p.rewound]), [
    ['C1', 'integrity', 'merge:C1', true],
    ['C3', 'integrity', 'merge:C3', true],
  ])
  assert.ok(result.parked[0].detail.includes('tests/old_a.py') && result.parked[1].detail.includes('tests/old_c.py'))
  assert.deepEqual(result.blocked, { kind: 'integrity', where: 'merge:C1', detail: result.parked[0].detail, rewound: true })
  assert.deepEqual(result.waiting, [])
  // C2 was merged, checked and closed after C1 was rewound.
  const order = labels(calls)
  assert.ok(order.indexOf('rewind:C1') < order.indexOf('merge:C2'))
  assert.ok(order.includes('close:C2') && !order.includes('close:C1') && !order.includes('close:C3'))
  assert.deepEqual(result.sabotage.map((e) => e.chunk), ['C2'])
  // C2 starts from the tip the rewind left, and its close is under C3's rewind.
  assert.ok(prompt(calls, 'rewind:C3').includes('git reset --hard sha-close:C2-1'))
  assert.equal(result.head, 'sha-close:C2-1')
  // A change with a chunk missing is not reviewed or re-classified.
  assert.ok(!order.some((l) => l === 'refs' || l.startsWith('review:') || l.startsWith('reclassify:')))
})

test('what needs a parked chunk waits, and so does what needs that', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2'), C('C3', { dependsOn: ['C1'] }), C('C4', { dependsOn: ['C3'] }), C('C5', { dependsOn: ['C2'] })] },
    { 'merge:C1': OLD_TEST('tests/old_a.py') },
  )
  assert.deepEqual(result.parked.map((p) => p.chunk), ['C1'])
  assert.deepEqual(result.waiting, ['C3', 'C4'])
  const order = labels(calls)
  for (const id of ['C3', 'C4']) assert.ok(!order.some((l) => l.endsWith(`:${id}`)), id)
  // C5 needs only C2, which closed.
  assert.ok(order.includes('close:C2') && order.includes('close:C5'))
})

test('a dead agent stops the build, with the chunks parked before it', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2'), C('C3')] },
    { 'merge:C1': OLD_TEST('tests/old_a.py'), 'merge:C2': null },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(result.blocked.where, 'merge:C2')
  assert.deepEqual(result.parked.map((p) => p.chunk), ['C1'])
  // Whatever killed it would kill C3's agents too: C3 is not merged.
  assert.ok(!labels(calls).includes('merge:C3'))
})

test('a chunk whose rewind failed stops the build: the next would be built on its work', async () => {
  const { result, calls } = await build(
    { chunks: [C('C1'), C('C2')] },
    { 'merge:C1': OLD_TEST('tests/old_a.py'), rewind: null },
  )
  assert.equal(result.blocked.where, 'merge:C1')
  assert.equal(result.blocked.rewound, false)
  assert.match(result.blocked.detail, /rewind it with: git reset --hard/)
  assert.deepEqual(result.parked, [])
  assert.ok(!labels(calls).includes('merge:C2'))
  // The rewind is tried once, not again when the build ends.
  assert.equal(labels(calls).filter((l) => l === 'rewind:C1').length, 1)
})

test('a parked chunk\'s surviving edits are reported apart from the recorded ledger', async () => {
  // C1 passes its merge, a planted edit survives, and its kill test breaks a rule.
  const { result } = await build(
    { chunks: [C('C1'), C('C2')] },
    { 'sabotage:C1': SAB(E('B-SURVIVES', false)), classify: { rulings: [] }, 'merge:C1': (n) => (n === 1 ? PASS : OLD_TEST('tests/old_a.py')) },
  )
  assert.deepEqual(result.parked.map((p) => p.chunk), ['C1'])
  assert.deepEqual(result.unfinishedSurvivors.map((e) => e.chunk), ['C1'])
  assert.deepEqual(result.survivors, [])
  assert.deepEqual(result.sabotage.map((e) => e.chunk).sort(), ['C1', 'C2'])
})

test('a plan that needs the operator\'s go-ahead stops after its commit, once', async () => {
  const need = 'C2: pulls the postgres:16 image, which no project file declares'
  const first = await build({ chunks: null }, { plan: { chunks: [C('C1'), C('C2')], head: 'sha-plan', goAhead: [need, '  '] } })
  assert.equal(first.result.status, 'blocked')
  assert.deepEqual(labels(first.calls), ['plan'])
  const b = first.result.blocked
  assert.equal(b.kind, 'go-ahead')
  assert.equal(b.where, 'plan')
  assert.ok(b.detail.includes(`- ${need}`) && b.detail.includes('Building again is the go-ahead'))
  // The plan commit stays: nothing is rewound, and the result's head is the plan's.
  assert.equal(b.rewound, false)
  assert.equal(first.result.head, 'sha-plan')
  // The next launch has the plan, so no planner runs and nothing asks again.
  const second = await build({ chunks: [C('C1'), C('C2')] })
  assert.equal(second.result.status, 'built')
  assert.ok(!labels(second.calls).includes('plan'))
  // The planner is told it cannot promise a pause, and what to list instead.
  const p = prompt(first.calls, 'plan')
  assert.match(p, /never write in the plan that a step waits for the operator/)
  assert.match(p, /do not already declare as a dependency/)
  assert.match(p, /`goAhead`/)
})

test('a plan with no go-ahead builds straight on, and an amendment can need one too', async () => {
  const plain = await build({ chunks: null }, { plan: { chunks: [C('C1')], head: 'sha-plan', goAhead: [] } })
  assert.equal(plain.result.status, 'built')
  const { result, calls } = await amended(undefined, {
    'plan-amend': { chunks: [C('C2', { acs: ['AC-f-5'] })], head: 'sha-amend', goAhead: ['C2: a paid geocoding service'] },
  })
  assert.equal(result.blocked.kind, 'go-ahead')
  assert.equal(result.blocked.where, 'plan-amend')
  // The amend commit stays, so the next launch builds the appended chunk.
  assert.equal(result.blocked.rewound, false)
  assert.equal(result.head, 'sha-amend')
  assert.ok(!labels(calls).some((l) => l.startsWith('impl:')))
  assert.match(prompt(calls, 'plan-amend'), /never write in the plan that a step waits for the operator/)
})

test('what a left-open line settles is recorded before any chunk is built', async () => {
  // Two finished chunks with open entries, one still to build. The operator
  // has opened a left-open line that names C1-1's behaviour.
  const args = {
    chunks: [C('C1', { done: true }), C('C2', { done: true }), C('C3')],
    ledger: [U('C1-1'), U('C1-2'), U('C2-1')],
  }
  const over = {
    'release:C1': { rulings: [RULE('C1-1', 'equivalent', { reason: 'LEFT-OPEN-LINE' }), RULE('C1-2', 'unspecified', { question: 'Q-NEW' })] },
    // A test ruling is not acted on this early: its criterion may not be built yet.
    'release:C2': { rulings: [TEST('C2-1')] },
  }
  const { result, calls } = await build(args, over)
  assert.equal(result.status, 'built')
  const order = labels(calls)
  assert.deepEqual(order.slice(0, 3), ['release:C1', 'release:C2', 'record-release'])
  assert.ok(order.indexOf('record-release') < order.indexOf('impl:C3'))
  // The classifier is told to release only, and sees the contract's left-open line.
  const asked = prompt(calls, 'release:C1')
  assert.match(asked, /Rule `equivalent` on an edit only when a `## Left open on purpose` line now names/)
  assert.match(asked, /Give no `test` ruling here/)
  assert.ok(asked.includes('LEFT-OPEN-LINE'))
  // Only the released entry is written, without its question, in a boundary commit.
  const rec = prompt(calls, 'record-release')
  assert.ok(rec.includes('"C1-1"') && !rec.includes('"C1-2"') && !rec.includes('"C2-1"'))
  assert.ok(!rec.includes('Q-OLD-C1-1'))
  assert.ok(rec.includes('`chore(f): reclassify sabotage entries`'))
  // The others keep their recorded question and are asked about again at the end.
  assert.ok(order.indexOf('reclassify:C1') > order.indexOf('close:C3'))
  assert.ok(prompt(calls, 'reclassify:C1').includes('C1-2') && !prompt(calls, 'reclassify:C1').includes('C1-1'))
  assert.deepEqual(result.sabotage.slice(0, 3).map((e) => [e.id, e.outcome, e.question]), [
    ['C1-1', 'equivalent', undefined],
    ['C1-2', 'unspecified', 'Q-OLD-C1-2'],
    ['C2-1', 'unspecified', 'Q-OLD-C2-1'],
  ])
  // The end pass records nothing the early one already wrote.
  assert.ok(!order.includes('record-ledger'))
})

test('a build that blocks after the release reports the released entry as settled', async () => {
  const { result } = await build(
    { chunks: [C('C1', { done: true }), C('C2')], ledger: [U('C1-1')] },
    { 'release:C1': { rulings: [RULE('C1-1', 'equivalent', { reason: 'LEFT-OPEN-LINE' })] }, 'impl:C2': null },
  )
  assert.equal(result.status, 'blocked')
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.outcome, e.reason]), [['C1-1', 'equivalent', 'LEFT-OPEN-LINE']])
  assert.equal(result.head, 'sha-record-release')
})

test('with no left-open line in the contract nothing is asked before the build', async () => {
  const { calls } = await build(
    { chunks: [C('C1', { done: true }), C('C2')], ledger: [U('C1-1')], contract: { ...CONTRACT, leftOpenAdded: [] } },
  )
  assert.ok(!labels(calls).some((l) => l.startsWith('release:') || l === 'record-release'))
  assert.ok(labels(calls).includes('reclassify:C1'))
})

test('an amendment that adds only left-open lines plans nothing', async () => {
  const contract = { ...NONE, added: [{ id: 'AC-f-1', text: 'ADDED-TEXT' }], leftOpenAdded: CONTRACT.leftOpenAdded }
  const { result, calls } = await build(
    { chunks: [C('C1', { done: true })], contract, amend: AMEND([]), ledger: [U('C1-1')] },
    { reclassify: { rulings: [RULE('C1-1', 'equivalent', { reason: 'LEFT-OPEN-LINE' })] } },
  )
  assert.equal(result.status, 'built')
  // No planner: the plan only takes the new hash; then the entry is re-classified.
  assert.deepEqual(labels(calls), ['record-amend', 'release:C1', 'reclassify:C1', 'record-ledger', 'refs', 'review:1'])
  const p = prompt(calls, 'record-amend')
  assert.ok(p.includes('sddcheck.py" contract-hash f') && p.includes('`chore(f): amend plan`'))
  assert.match(p, /append no chunk/i)
  // True also for an amendment that only edited the note's prose (amend.added empty).
  assert.match(p, /changed without adding a criterion/)
  assert.ok(!/only adds lines under/.test(p), 'it does not claim only left-open lines were added')
  assert.ok(!p.includes('sabotage.json'))
  assert.equal(result.head, 'sha-record-ledger')
  assert.deepEqual(result.sabotage, [{ id: 'C1-1', chunk: 'C1', behaviour: 'B-C1-1', outcome: 'equivalent', reason: 'LEFT-OPEN-LINE' }])
  assert.deepEqual(result.chunks, [])
})

test('a nothing-to-build change amended with another left-open line only takes the new hash', async () => {
  const contract = { ...NONE, leftOpenAdded: CONTRACT.leftOpenAdded }
  const { result, calls } = await build({ chunks: [], contract, amend: AMEND([]) })
  assert.deepEqual(labels(calls), ['record-amend'])
  assert.equal(result.status, 'built')
  assert.match(result.note, /nothing to build/)
})

test('an amendment needs the existing plan, and well-formed amend and ledger', async () => {
  await assert.rejects(() => build({ chunks: null, amend: AMEND() }), /args\.chunks/)
  await assert.rejects(() => build({ chunks: [], amend: { added: 'x' } }), /args\.amend/)
  await assert.rejects(() => build({ chunks: [], amend: { added: [{ id: 'AC-f-5' }] } }), /args\.amend/)
  await assert.rejects(() => build({ chunks: [], ledger: 'x' }), /args\.ledger/)
  // Required on every run: a first run passes [], so an omitted one is a bug that
  // would silently skip re-classification.
  await assert.rejects(() => build({ chunks: [], ledger: undefined }), /args\.ledger/)
  await assert.rejects(() => build({ chunks: [], ledger: null }), /args\.ledger/)
  // An open entry for a chunk the plan lacks (or has not finished) blocks before
  // anything is dispatched.
  for (const chunks of [[C('C1', { done: true })], [C('C9')], null]) {
    const { result, calls } = await build({ chunks, ledger: [U('C9-1')] })
    assert.equal(result.blocked.kind, 'integrity')
    assert.match(result.blocked.detail, /C9/)
    assert.deepEqual(calls, [])
  }
})

test('each landed review finding ends on a boundary commit', async () => {
  const { result, calls } = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]) })
  assert.equal(result.status, 'built')
  const order = ['suite:1:R1-1', 'land:R1-1', 'review:2']
  assert.deepEqual(labels(calls).filter((l) => order.includes(l)), order)
  const p = prompt(calls, 'land:R1-1')
  assert.ok(p.includes('git commit --allow-empty -m "chore(f): land review finding R1-1"'))
  assert.equal(calls.find((c) => c.label === 'land:R1-1').opts.isolation, undefined)
  assert.equal(result.head, 'sha-land:R1-1-1')
  // A land that dies leaves the finding's merges unfinished: the run rewinds them.
  const dead = await build({ chunks: [C('C1')] }, { review: firstRound([F('CLAIM-1')]), land: null })
  assert.equal(dead.result.blocked.kind, 'agent-died')
  assert.equal(dead.result.blocked.where, 'land:R1-1')
  assert.equal(dead.result.blocked.rewound, true)
})

test('a land that reports the head it was given made no boundary commit: a block', async () => {
  // The suite merge left the tip at sha-suite:1:R1-1-1; a land answering that same
  // sha committed nothing, so `unfinished` could not tell the landing ended.
  const { result } = await build(
    { chunks: [C('C1')] },
    { review: firstRound([F('CLAIM-1')]), land: () => ({ head: 'sha-suite:1:R1-1-1' }) },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'agent-died')
  assert.equal(result.blocked.where, 'land:R1-1')
  assert.match(result.blocked.detail, /no boundary commit/)
  // Like a dead land, the finding's unfinished merges are rewound.
  assert.equal(result.blocked.rewound, true)
})
