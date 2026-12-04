// Tests for plugins/sdd/workflows/baseline.js: one saboteur per module over the
// existing code, and every module reported even when its agent cannot measure it.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'

import { runWorkflow } from './workflow_harness.mjs'

const BASELINE = fileURLToPath(new URL('../plugins/sdd/workflows/baseline.js', import.meta.url))

/** The run's args, with overrides. */
const A = (over = {}) => ({
  modules: ['src/alpha', 'src/beta'],
  testCommand: 'make test',
  head: 'sha-head',
  ...over,
})

/** A saboteur report: a passing baseline and these edits. */
const SAB = (...edits) => ({ baselinePassed: true, baselineOutput: '', edits })
/** One planted edit with its result ('caught' | 'survived' | 'crashed'). */
const E = (behaviour, result, possiblyEquivalent = false) => ({ behaviour, result, possiblyEquivalent })
/** A module's entry, with overrides. */
const M = (module, over = {}) => ({
  module, tried: 0, survived: 0, crashed: 0, possiblyEquivalent: 0, survivors: [], possiblyEquivalentSurvivors: [], error: null, ...over,
})

/**
 * An agent stub keyed on the module in the label (`sabotage-baseline:<module>`).
 * `over` maps a module to a report, to `null` (a dead agent) or to a function
 * of the prompt; every other module reports one caught edit.
 */
function stub(over = {}) {
  return async (prompt, opts) => {
    const module = opts.label.slice('sabotage-baseline:'.length)
    const v = module in over ? over[module] : SAB(E('B-CAUGHT', 'caught'))
    return typeof v === 'function' ? v(prompt) : v
  }
}

const baseline = (args, over) => runWorkflow(BASELINE, { args: A(args), agent: stub(over) })

// ---------------------------------------------------------------------------
// The brief's tests
// ---------------------------------------------------------------------------

test('one saboteur per module, in parallel, with the saboteur agent type', async () => {
  // Each agent waits until every other has started: a sequential script never
  // gets past the first, so the run would hang and the test time out.
  let started = 0
  let release
  const all = new Promise((r) => (release = r))
  const agent = async (prompt, opts) => {
    started += 1
    if (started === 3) release()
    await all
    return SAB(E('B', 'caught'))
  }
  const { calls } = await runWorkflow(BASELINE, { args: A({ modules: ['a', 'b', 'c'] }), agent })
  assert.deepEqual(
    calls.map((c) => c.label),
    ['sabotage-baseline:a', 'sabotage-baseline:b', 'sabotage-baseline:c'],
  )
  for (const c of calls) {
    assert.equal(c.opts.agentType, 'sdd:saboteur')
    assert.equal(c.opts.isolation, 'worktree')
  }
})

test('survivors are counted per module', async () => {
  const report = SAB(
    E('B1', 'caught'),
    E('S1', 'survived'),
    E('B2', 'caught'),
    E('S2', 'survived'),
    E('B3', 'caught'),
  )
  const { result } = await baseline({ modules: ['src/alpha', 'src/beta'] }, { 'src/alpha': report })
  assert.deepEqual(result.modules, [
    M('src/alpha', { tried: 5, survived: 2, survivors: ['S1', 'S2'] }),
    M('src/beta', { tried: 1 }),
  ])
})

test('a dead agent is reported, not dropped', async () => {
  const { result } = await baseline({ modules: ['src/alpha', 'src/beta', 'src/gamma'] }, { 'src/beta': null })
  assert.equal(result.modules.length, 3)
  assert.deepEqual(result.modules[1], M('src/beta', { error: 'agent-died' }))
  assert.equal(result.modules[0].error, null)
  assert.equal(result.modules[2].error, null)
})

// ---------------------------------------------------------------------------
// Decisions after the brief
// ---------------------------------------------------------------------------

test('a throwing agent call is reported as a dead agent', async () => {
  const { result } = await baseline({ modules: ['src/alpha'] }, {
    'src/alpha': () => {
      throw new Error('boom')
    },
  })
  assert.deepEqual(result.modules, [M('src/alpha', { error: 'agent-died' })])
})

test('every agent prompt starts with the reset to head', async () => {
  const { calls } = await baseline({ head: 'sha-tip-42' })
  assert.equal(calls.length, 2)
  for (const c of calls) {
    const reset = c.prompt.indexOf('git reset --hard sha-tip-42')
    const start = c.prompt.indexOf('git update-ref refs/worktree/sdd-start HEAD')
    // Not a feature: everything at head existed before, so head is the base too.
    const base = c.prompt.indexOf('git update-ref refs/worktree/sdd-base sha-tip-42')
    assert.ok(reset >= 0 && start > reset && base > start, c.label)
  }
})

test('each prompt names its module, the test command and the number of edits', async () => {
  const { calls } = await baseline({ modules: ['src/alpha'], testCommand: 'pytest -q', samplesPerModule: 7 })
  const p = calls[0].prompt
  assert.ok(p.includes('src/alpha'))
  assert.ok(p.includes('pytest -q'))
  assert.ok(/\b7 edits\b/.test(p))
  // The default is five edits.
  const { calls: dflt } = await baseline({ modules: ['src/alpha'] })
  assert.ok(/\b5 edits\b/.test(dflt[0].prompt))
})

test('a failing baseline is reported as baseline-failed, with nothing counted', async () => {
  const failed = { baselinePassed: false, baselineOutput: 'ModuleNotFoundError', edits: [E('X', 'survived')] }
  const { result } = await baseline({ modules: ['src/alpha', 'src/beta'] }, { 'src/alpha': failed })
  assert.deepEqual(result.modules[0], M('src/alpha', { error: 'baseline-failed' }))
  assert.equal(result.modules[1].error, null)
})

test('an edit that only crashed the suite is counted as crashed, not tried', async () => {
  const report = SAB(E('B1', 'caught'), E('C1', 'crashed'), E('S1', 'survived'), E('C2', 'crashed'))
  const { result } = await baseline({ modules: ['src/alpha'] }, { 'src/alpha': report })
  assert.deepEqual(result.modules, [M('src/alpha', { tried: 2, survived: 1, crashed: 2, survivors: ['S1'] })])
})

test('a module with no edits after a passing baseline is reported as nothing-measured', async () => {
  const { result } = await baseline({ modules: ['src/alpha'] }, { 'src/alpha': SAB() })
  assert.deepEqual(result.modules, [M('src/alpha', { error: 'nothing-measured' })])
})

test('a module whose edits all crashed is reported as nothing-measured', async () => {
  const report = SAB(E('C1', 'crashed'), E('C2', 'crashed'))
  const { result } = await baseline({ modules: ['src/alpha'] }, { 'src/alpha': report })
  assert.deepEqual(result.modules, [M('src/alpha', { crashed: 2, error: 'nothing-measured' })])
})

test('a possibly equivalent survivor is counted apart from the survivors', async () => {
  const report = SAB(E('B1', 'caught'), E('S1', 'survived'), E('Q1', 'survived', true))
  const { result } = await baseline({ modules: ['src/alpha'] }, { 'src/alpha': report })
  assert.deepEqual(result.modules, [
    M('src/alpha', { tried: 3, survived: 1, survivors: ['S1'], possiblyEquivalent: 1, possiblyEquivalentSurvivors: ['Q1'] }),
  ])
})

test('samplesPerModule must be a positive integer', async () => {
  for (const bad of [0, -1, 2.5, '5']) {
    await assert.rejects(
      runWorkflow(BASELINE, { args: A({ samplesPerModule: bad }), agent: stub() }),
      /baseline: args\.samplesPerModule must be a positive integer/,
    )
  }
})

test('a module named twice is sampled once', async () => {
  const { result, calls } = await baseline({ modules: ['src/alpha', 'src/beta', 'src/alpha'] })
  assert.deepEqual(calls.map((c) => c.label), ['sabotage-baseline:src/alpha', 'sabotage-baseline:src/beta'])
  assert.deepEqual(result.modules.map((m) => m.module), ['src/alpha', 'src/beta'])
})

test('missing modules, testCommand or head throws a clear message', async () => {
  for (const key of ['modules', 'testCommand', 'head']) {
    const args = A()
    delete args[key]
    await assert.rejects(
      runWorkflow(BASELINE, { args, agent: stub() }),
      new RegExp(`baseline: args\\.${key} is required`),
    )
  }
})

test('no modules means no agents and an empty result', async () => {
  const { result, calls } = await baseline({ modules: [] })
  assert.deepEqual(result, { modules: [] })
  assert.equal(calls.length, 0)
})

test('no agent call sets a model', async () => {
  const { calls } = await baseline({ modules: ['a', 'b', 'c'] })
  assert.equal(calls.length, 3)
  assert.ok(calls.every((c) => !('model' in c.opts)))
})

test('meta names the workflow baseline', async () => {
  const { readFile } = await import('node:fs/promises')
  const source = await readFile(BASELINE, 'utf8')
  assert.match(source, /^export const meta = \{\n {2}name: 'baseline',/m)
})
