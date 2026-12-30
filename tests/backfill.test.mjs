// Tests for plugins/sdd/workflows/backfill.js: the migration's backfill of the
// derived specification, one area at a time, against stubbed agents.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

import { runWorkflow } from './workflow_harness.mjs'

const BACKFILL = fileURLToPath(new URL('../plugins/sdd/workflows/backfill.js', import.meta.url))
const BUILD = fileURLToPath(new URL('../plugins/sdd/workflows/build.js', import.meta.url))

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

// The chunk each fixture area has in the backfill plan.
const CHUNKS = { pricing: 'C1', auth: 'C2' }

/** An area of the backfill plan, with overrides. Criterion texts are distinct tokens. */
const AREA = (name, over = {}) => ({
  name,
  chunk: CHUNKS[name] ?? 'C9',
  criteria: [
    { id: `AC-${name}-1`, text: `${name.toUpperCase()}-ONE-TEXT` },
    { id: `AC-${name}-2`, text: `${name.toUpperCase()}-TWO-TEXT` },
  ],
  paths: [`src/${name}.py`],
  done: false,
  ...over,
})

/** The run's args, with overrides. */
const A = (over = {}) => ({
  base: 'sha-base',
  head: 'sha-head',
  testCommand: 'make test',
  pluginRoot: '/plugin',
  areas: [AREA('pricing')],
  ...over,
})

const WORKED = { branch: 'b', summary: 's', aborted: false, reason: '' }
// The file the fixture area's tests branch adds: a failure in it is the area's own.
const OWN = 'tests/test_new.py'
const CLEAN = { integrityViolations: [], conflict: false, conflictPaths: [], expectedFailures: [], changedFiles: [OWN] }
const PASS = { ...CLEAN, testsPass: true, failures: [] }
/** A merge whose test run fails on `test` (in `file`), which names `criteria`. */
const FAIL = (test = 't_bad', criteria = ['AC-pricing-1'], file = OWN) => ({
  ...CLEAN,
  testsPass: false,
  failures: [{ test, file, message: `${test} FAILED-MESSAGE`, criteria }],
})
/** A saboteur report: a passing baseline and these edits. */
/** The ids of the edits a kill-round prompt lists (`- <id>: <behaviour>`). */
const listed = (prompt) => [...prompt.matchAll(/^- (C\d+-\d+): /gm)].map((m) => m[1])
/** A verify-kill report: a passing baseline and these edit ids caught. */
const VK = (...caught) => ({ baselinePassed: true, caught })
const SAB = (...edits) => ({ baselinePassed: true, baselineOutput: '', edits })
const E = (behaviour, caught, crashed = false) => ({ behaviour, caught, crashed })

// What each agent answers unless a test overrides it; a function receives
// (call count for that exact label, the label, the prompt).
const DEFAULTS = {
  suite: () => ({ passed: true, output: '' }),
  tests: () => WORKED,
  merge: () => PASS,
  // A rewind reports the sha it was told to reset to, as a working one would.
  rewind: (n, label, prompt) => ({ head: prompt.match(/git reset --hard (\S+)/)[1] }),
  sabotage: () => SAB(E('B-CAUGHT', true)),
  classify: () => ({ rulings: [] }),
  'kill-test': () => WORKED,
  // Catches every edit the prompt lists unless a test says otherwise.
  'verify-kill': (n, label, prompt) => VK(...listed(prompt)),
  close: (n, label) => ({ head: `sha-${label}-${n}` }),
}

/**
 * An agent stub. `over` maps an exact label ('merge:pricing') or a prefix
 * ('merge') to a result, or to a function of (call count, label, prompt); `null`
 * is an agent that died. A merge result lacking `head` or `testsHead` gets
 * `sha-<label>-<n>` and `sha-<label>-<n>-tests`.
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
const prompt = (calls, label, nth = 0) => calls.filter((c) => c.label === label)[nth].prompt
const backfill = (args, over = {}) => runWorkflow(BACKFILL, { args: A(args), agent: stub(over) })

// ---------------------------------------------------------------------------
// The brief's tests
// ---------------------------------------------------------------------------

test('an area\'s close clears finished worktrees after its commit', async () => {
  const { calls } = await backfill({})
  const text = prompt(calls, 'close:pricing')
  const command = 'python3 "/plugin/tools/sddcheck.py" clear-worktrees'
  assert.ok(text.includes(command))
  assert.ok(text.indexOf(command) > text.indexOf('git rev-parse HEAD'))
  assert.match(text, /remove no worktree or branch by any other means/)
  // Areas run one after another, so only a close is ever alone in the run.
  for (const c of calls.filter((x) => !x.label.startsWith('close:'))) {
    assert.ok(!c.prompt.includes('clear-worktrees'), c.label)
  }
})

test('one clean area runs tests, merge, sabotage and close, in that order', async () => {
  const { result, calls } = await backfill({})
  assert.deepEqual(labels(calls), ['suite:base', 'tests:pricing', 'merge:pricing', 'sabotage:pricing', 'close:pricing'])
  assert.equal(result.status, 'done')
  assert.equal(result.blocked, null)
  assert.equal(result.head, 'sha-close:pricing-1')
  assert.deepEqual(result.areas, [{ name: 'pricing', disputes: [], closed: true }])
  assert.deepEqual(result.sabotage, [
    { id: 'C1-1', chunk: 'C1', behaviour: 'B-CAUGHT', outcome: 'caught', reason: '', question: '' },
  ])
  // The test writer works in a worktree; the merge and close commit on the branch.
  const tests = calls.find((c) => c.label === 'tests:pricing')
  assert.equal(tests.opts.agentType, 'sdd:test-writer')
  assert.equal(tests.opts.isolation, 'worktree')
  assert.equal(calls.find((c) => c.label === 'sabotage:pricing').opts.agentType, 'sdd:saboteur')
  assert.equal(calls.find((c) => c.label === 'merge:pricing').opts.isolation, undefined)
})

test('a failing new test is a dispute: the area is rewound, not closed, and the next area runs', async () => {
  const { result, calls } = await backfill(
    { areas: [AREA('pricing'), AREA('auth')] },
    { 'merge:pricing': FAIL('test_total', ['AC-pricing-1']) },
  )
  assert.deepEqual(labels(calls), [
    'suite:base', 'tests:pricing', 'merge:pricing', 'rewind:pricing',
    'tests:auth', 'merge:auth', 'sabotage:auth', 'close:auth',
  ])
  // The rewind goes back to the tip before the area's merge.
  assert.match(prompt(calls, 'rewind:pricing'), /git reset --hard sha-head\n/)
  // The next area starts from that tip, so the disputed test is not on it.
  assert.match(prompt(calls, 'tests:auth'), /git reset --hard sha-head\n/)
  assert.equal(result.status, 'disputed')
  assert.deepEqual(result.areas, [
    {
      name: 'pricing',
      disputes: [{ id: 'AC-pricing-1', test: 'test_total', failure: 'test_total FAILED-MESSAGE' }],
      closed: false,
    },
    { name: 'auth', disputes: [], closed: true },
  ])
  // Only the closed area's entries are recorded; the second area is chunk C2.
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.chunk]), [['C2-1', 'C2']])
  assert.match(prompt(calls, 'close:auth'), /\*\*C2\*\*/)
})

test('the tests prompt allows an existing test only comment lines carrying a token', async () => {
  const { calls } = await backfill({})
  const p = prompt(calls, 'tests:pricing')
  const flat = p.split(/\s+/).join(' ')
  assert.match(flat, /an existing test may only gain comment lines carrying a token/i)
  for (const marker of ['`#`', '`//`', '`--`', '`;`', '`%`']) assert.ok(p.includes(marker), marker)
  assert.ok(flat.includes('separated by spaces or commas'))
  assert.ok(flat.includes('nothing else on the line'))
  // The commit subject check 3 licenses, the branch the merge reads, the criteria.
  assert.ok(p.includes('test(backfill):'))
  assert.ok(p.includes('git branch -f sdd/backfill/pricing/tests HEAD'))
  assert.ok(p.includes('AC-pricing-1: PRICING-ONE-TEXT'))
  assert.match(p, /^Before anything else, run exactly these three commands/)
  assert.ok(p.includes('git update-ref refs/worktree/sdd-base sha-base'))
})

test('sabotage prompts name the area paths and use the focused command when given', async () => {
  const area = AREA('pricing', { paths: ['src/price.py', 'src/tax.py'] })
  const survivor = {
    sabotage: SAB(E('B-SURVIVOR', false)),
    classify: { rulings: [{ id: 'C1-1', ruling: 'test', reason: '', question: '' }] },
  }
  const focused = await backfill({ areas: [area], focusedTestCommand: 'pytest {files}' }, survivor)
  for (const label of ['sabotage:pricing', 'verify-kill:pricing']) {
    const p = prompt(focused.calls, label)
    assert.ok(p.includes('src/price.py') && p.includes('src/tax.py'), label)
    assert.ok(p.includes('pytest {files}'), label)
    // The whole suite is not paid per planted edit.
    assert.ok(p.includes('do not run it'), label)
  }
  const whole = await backfill({ areas: [area] }, survivor)
  for (const label of ['sabotage:pricing', 'verify-kill:pricing']) {
    const p = prompt(whole.calls, label)
    assert.ok(p.includes('Test command: `make test`'), label)
    assert.ok(!p.includes('{files}'), label)
  }
})

test('an agent returning null blocks as agent-died, naming its label', async () => {
  for (const label of ['tests:pricing', 'merge:pricing', 'sabotage:pricing', 'close:pricing']) {
    const { result } = await backfill({}, { [label]: null })
    assert.equal(result.status, 'blocked', label)
    assert.equal(result.blocked.kind, 'agent-died', label)
    assert.equal(result.blocked.where, label)
    assert.deepEqual(result.areas, [{ name: 'pricing', disputes: [], closed: false }], label)
  }
})

test('done areas are skipped', async () => {
  const { result, calls } = await backfill({ areas: [AREA('pricing', { done: true }), AREA('auth')] })
  assert.deepEqual(labels(calls), ['suite:base', 'tests:auth', 'merge:auth', 'sabotage:auth', 'close:auth'])
  assert.deepEqual(result.areas, [
    { name: 'pricing', disputes: [], closed: true },
    { name: 'auth', disputes: [], closed: true },
  ])
  // Each area closes as the chunk it was given.
  assert.deepEqual(result.sabotage.map((e) => e.chunk), ['C2'])
})

test('the classifier rules exactly as build.js does', async () => {
  // A workflow script cannot import, so the classifier is written twice; its
  // three answers and their wording must stay the same in both.
  const rulings = (src) => {
    const body = src.slice(src.indexOf('function classifyPrompt'))
    const fn = body.slice(0, body.indexOf('\n}\n'))
    // In the source the backticks are escaped inside a template literal.
    return fn.match(/^- \\`(?:equivalent|unspecified|test)\\`:.*$/gm)
  }
  const enumOf = (src) => src.match(/ruling: \{type: 'string', enum: \[('equivalent'[^\]]*)\]\}/)[1]
  const [mine, theirs] = await Promise.all([readFile(BACKFILL, 'utf8'), readFile(BUILD, 'utf8')])
  assert.equal(rulings(mine).length, 3)
  assert.deepEqual(rulings(mine), rulings(theirs))
  assert.equal(enumOf(mine), enumOf(theirs))
})

// ---------------------------------------------------------------------------
// Sabotage, kills and the ledger
// ---------------------------------------------------------------------------

test('survivors are classified: equivalent and unspecified recorded, test ruled ones killed', async () => {
  const { result, calls } = await backfill({}, {
    sabotage: SAB(E('B-CAUGHT', true), E('B-EQ', false), E('B-UNSPEC', false), E('B-KILL', false), E('B-CRASH', false, true)),
    classify: {
      rulings: [
        { id: 'C1-2', ruling: 'equivalent', reason: 'R-EQ', question: '' },
        { id: 'C1-3', ruling: 'unspecified', reason: '', question: 'Q-UNSPEC?' },
        { id: 'C1-4', ruling: 'test', reason: '', question: '' },
      ],
    },
  })
  assert.deepEqual(labels(calls), [
    'suite:base',
    'tests:pricing', 'merge:pricing', 'sabotage:pricing', 'classify:pricing',
    'kill-test:pricing', 'merge:pricing', 'verify-kill:pricing', 'close:pricing',
  ])
  assert.deepEqual(
    result.sabotage.map((e) => [e.id, e.outcome, e.reason, e.question]),
    [
      ['C1-1', 'caught', '', ''],
      ['C1-2', 'equivalent', 'R-EQ', ''],
      ['C1-3', 'unspecified', '', 'Q-UNSPEC?'],
      ['C1-4', 'test-added', '', ''],
      // A crashed edit judged nothing; it is recorded, so the report can say so.
      ['C1-5', 'crashed', 'the suite failed before any test ran, so the edit judged nothing', ''],
    ],
  )
  assert.equal(result.status, 'done')
  // The kill test starts from the tests sha the merge reported, blind to nothing
  // but the behaviour; the second merge checks the kill-test branch from there.
  assert.match(prompt(calls, 'kill-test:pricing'), /git reset --hard sha-merge:pricing-1-tests\n/)
  assert.ok(prompt(calls, 'kill-test:pricing').includes('B-KILL'))
  assert.ok(prompt(calls, 'kill-test:pricing').includes('mark no test as an expected failure'))
  assert.ok(prompt(calls, 'merge:pricing', 1).includes('--start sha-merge:pricing-1-tests'))
  // The ledger written at close holds every entry.
  assert.ok(prompt(calls, 'close:pricing').includes('"Q-UNSPEC?"'))
})

test('a survivor no kill round catches is recorded survived; the area still closes', async () => {
  const { result, calls } = await backfill({ maxAttempts: 2 }, {
    sabotage: SAB(E('B-KILL', false)),
    classify: { rulings: [{ id: 'C1-1', ruling: 'test', reason: '', question: '' }] },
    'verify-kill': VK(),
  })
  assert.equal(labels(calls).filter((l) => l.startsWith('kill-test')).length, 2)
  assert.equal(result.sabotage[0].outcome, 'survived')
  assert.match(result.sabotage[0].reason, /2 kill rounds/)
  assert.equal(result.areas[0].closed, true)
})

test('the survivors of an area are killed together, and a later round takes only those still uncaught', async () => {
  const { result, calls } = await backfill({}, {
    sabotage: SAB(E('B1', false), E('B2', false), E('B3', false)),
    // An id left out of `caught` is not a catch.
    'verify-kill': (n) => (n === 1 ? VK('C1-1', 'C1-3') : VK('C1-2')),
  })
  assert.deepEqual(labels(calls).slice(labels(calls).indexOf('kill-test:pricing')), [
    'kill-test:pricing', 'merge:pricing', 'verify-kill:pricing',
    'kill-test:pricing', 'merge:pricing', 'verify-kill:pricing', 'close:pricing',
  ])
  for (const label of ['kill-test:pricing', 'verify-kill:pricing']) {
    assert.deepEqual(listed(prompt(calls, label, 0)), ['C1-1', 'C1-2', 'C1-3'], label)
    assert.deepEqual(listed(prompt(calls, label, 1)), ['C1-2'], label)
  }
  assert.match(prompt(calls, 'verify-kill:pricing'), /one at a time/)
  assert.ok(prompt(calls, 'kill-test:pricing', 1).includes('did not catch'))
  assert.deepEqual(result.sabotage.map((e) => e.outcome), ['test-added', 'test-added', 'test-added'])
})

test('a baseline that fails once is run again; one that fails twice blocks', async () => {
  // One flaky test must not rewind a whole area: the merge before passed on the same tree.
  const flaky = (ok) => (n, label, prompt) => (n === 1 ? { ...ok(prompt), baselinePassed: false } : ok(prompt))
  const { result, calls } = await backfill({}, {
    sabotage: flaky(() => SAB(E('B1', false))),
    'verify-kill': flaky((prompt) => VK(...listed(prompt))),
  })
  assert.equal(result.status, 'done')
  assert.equal(labels(calls).filter((l) => l === 'sabotage:pricing').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'verify-kill:pricing').length, 2)
  assert.equal(labels(calls).filter((l) => l === 'kill-test:pricing').length, 1)
  assert.ok(!labels(calls).some((l) => l.startsWith('rewind:')))
  const twice = await backfill({}, { sabotage: SAB(E('B1', false)), 'verify-kill': { baselinePassed: false, caught: [] } })
  assert.deepEqual([twice.result.blocked.kind, twice.result.blocked.where], ['integrity', 'verify-kill:pricing'])
  assert.equal(labels(twice.calls).filter((l) => l === 'verify-kill:pricing').length, 2)
})

test('a kill test that fails on the existing code is a dispute and rewinds the whole area', async () => {
  const { result, calls } = await backfill({}, {
    sabotage: SAB(E('B-KILL', false)),
    classify: { rulings: [{ id: 'C1-1', ruling: 'test', reason: '', question: '' }] },
    merge: (n) => (n === 2 ? FAIL('test_kill', ['AC-pricing-2']) : PASS),
  })
  assert.deepEqual(labels(calls).slice(-2), ['merge:pricing', 'rewind:pricing'])
  assert.match(prompt(calls, 'rewind:pricing'), /git reset --hard sha-head\n/)
  assert.equal(result.status, 'disputed')
  assert.equal(result.head, 'sha-head')
  assert.deepEqual(result.areas[0].disputes, [{ id: 'AC-pricing-2', test: 'test_kill', failure: 'test_kill FAILED-MESSAGE' }])
  assert.deepEqual(result.sabotage, [])
})

test('a failing test naming several criteria, or none, gives one dispute per id', async () => {
  const merge = { ...CLEAN, testsPass: false, failures: [
    { test: 't1', file: OWN, message: 'm1', criteria: ['AC-pricing-1', 'AC-pricing-2'] },
    { test: 't2', file: '', message: 'm2', criteria: [] },
  ] }
  const { result } = await backfill({}, { merge })
  assert.deepEqual(result.areas[0].disputes, [
    { id: 'AC-pricing-1', test: 't1', failure: 'm1' },
    { id: 'AC-pricing-2', test: 't1', failure: 'm1' },
    { id: '', test: 't2', failure: 'm2' },
  ])
})

// ---------------------------------------------------------------------------
// Blocks
// ---------------------------------------------------------------------------

test('an integrity finding blocks and rewinds the area', async () => {
  const { result, calls } = await backfill({}, { merge: { ...PASS, integrityViolations: ['tests/test_x.py (existed...)'] } })
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.kind, 'integrity')
  assert.equal(result.blocked.where, 'merge:pricing')
  assert.ok(labels(calls).includes('rewind:pricing'))
  assert.equal(result.blocked.rewound, true)
})

test('a disputed area whose rewind fails blocks: the next area must not start on its tests', async () => {
  const { result, calls } = await backfill(
    { areas: [AREA('pricing'), AREA('auth')] },
    { 'merge:pricing': FAIL(), rewind: { head: 'sha-elsewhere' } },
  )
  assert.equal(result.status, 'blocked')
  assert.equal(result.blocked.where, 'rewind:pricing')
  assert.ok(result.blocked.detail.includes('git reset --hard sha-head'))
  assert.ok(!labels(calls).includes('tests:auth'))
})

test('an aborted test writer, a conflict and a failing baseline block as integrity', async () => {
  const cases = [
    [{ tests: { ...WORKED, aborted: true, reason: 'WHY' } }, 'tests:pricing'],
    [{ merge: { ...PASS, conflict: true, conflictPaths: ['tests/x.py'] } }, 'merge:pricing'],
    [{ sabotage: { baselinePassed: false, baselineOutput: 'OUT', edits: [] } }, 'sabotage:pricing'],
    [{ sabotage: SAB() }, 'sabotage:pricing'],
    [{ sabotage: SAB(E('B', false, true)) }, 'sabotage:pricing'],
  ]
  for (const [over, where] of cases) {
    const { result } = await backfill({}, over)
    assert.equal(result.status, 'blocked', where)
    assert.deepEqual([result.blocked.kind, result.blocked.where], ['integrity', where])
  }
})

// The suite must pass before any area lands, and a failure outside the area's
// own tests is not a dispute: both stop the run instead of spending every area.

test('a suite that fails before any area blocks as suite, with nothing to rewind', async () => {
  const { result, calls } = await backfill(
    { areas: [AREA('pricing'), AREA('auth')] },
    { suite: { passed: false, output: 'BASE-OUTPUT' } },
  )
  assert.deepEqual(labels(calls), ['suite:base'])
  assert.equal(result.status, 'blocked')
  assert.deepEqual([result.blocked.kind, result.blocked.where, result.blocked.rewound], ['suite', 'suite:base', false])
  assert.ok(result.blocked.detail.includes('BASE-OUTPUT'))
  assert.equal(result.head, 'sha-head')
  assert.deepEqual(result.areas.map((a) => a.closed), [false, false])
})

test('the suite check runs the whole test command on the branch, changing nothing', async () => {
  const { calls } = await backfill({ testCommand: 'make WHOLE-SUITE' })
  const check = calls.find((c) => c.label === 'suite:base')
  assert.equal(check.opts.isolation, undefined)
  assert.ok(check.prompt.includes('    make WHOLE-SUITE\n'), check.prompt)
  assert.match(check.prompt, /do not switch branches, push, commit or edit any file/)
})

test('no suite check when every area is already done', async () => {
  const { result, calls } = await backfill({ areas: [AREA('pricing', { done: true })] })
  assert.deepEqual(labels(calls), [])
  assert.equal(result.status, 'done')
})

test('a failing test the area did not change blocks as suite: the next area does not start', async () => {
  const { result, calls } = await backfill(
    { areas: [AREA('pricing'), AREA('auth')] },
    { 'merge:pricing': FAIL('test_deploy', [], 'tests/boundary/test_deploy_check.py') },
  )
  assert.deepEqual(labels(calls), ['suite:base', 'tests:pricing', 'merge:pricing', 'rewind:pricing'])
  assert.equal(result.status, 'blocked')
  assert.deepEqual([result.blocked.kind, result.blocked.where, result.blocked.rewound], ['suite', 'merge:pricing', true])
  assert.ok(result.blocked.detail.includes('tests/boundary/test_deploy_check.py: test_deploy: test_deploy FAILED-MESSAGE'))
  // Not a dispute: the operator has no criterion to rule on.
  assert.deepEqual(result.areas.map((a) => a.disputes), [[], []])
})

test('the area\'s own failing test beside an unrelated one still blocks, naming only the unrelated', async () => {
  const merge = { ...CLEAN, testsPass: false, failures: [
    { test: 't_own', file: OWN, message: 'OWN-MSG', criteria: ['AC-pricing-1'] },
    { test: 't_other', file: 'tests/test_old.py', message: 'OTHER-MSG', criteria: [] },
  ] }
  const { result } = await backfill({}, { merge })
  assert.equal(result.blocked.kind, 'suite')
  assert.ok(result.blocked.detail.includes('OTHER-MSG'))
  assert.ok(!result.blocked.detail.includes('OWN-MSG'))
})

test('a failing kill test in a file a later merge of the area added is still a dispute', async () => {
  const { result } = await backfill({}, {
    sabotage: SAB(E('B-SURVIVED', false)),
    classify: { rulings: [{ id: 'C1-1', ruling: 'test', reason: '', question: '' }] },
    merge: (n) => (n === 1 ? PASS : { ...FAIL('t_kill', ['AC-pricing-1'], 'tests/test_kill.py'), changedFiles: [OWN, 'tests/test_kill.py'] }),
  })
  assert.equal(result.status, 'disputed')
  assert.deepEqual(result.areas[0].disputes.map((d) => d.test), ['t_kill'])
})

test('the merge reports each failing test\'s file and the paths the area changed', async () => {
  const { calls } = await backfill({})
  const p = prompt(calls, 'merge:pricing')
  assert.ok(p.includes('`file`'), p)
  assert.ok(p.includes('`changedFiles`: every path `git diff --name-only sha-head..HEAD` prints'), p)
})

// A dispute keeps the area's tests branch, and the next run starts from it:
// rewriting a whole area for one disputed criterion doubles the slowest step.

test('the tests prompt starts from the tests branch an earlier run left, uncommitted', async () => {
  const { calls } = await backfill({})
  const p = prompt(calls, 'tests:pricing')
  assert.ok(p.includes('    git rev-parse -q --verify refs/heads/sdd/backfill/pricing/tests\n'), p)
  assert.ok(p.includes('    git merge-base HEAD sdd/backfill/pricing/tests\n'), p)
  // Uncommitted, so the area still lands as one commit check 3 judges whole.
  assert.ok(p.includes('    git cherry-pick -n <fork>..sdd/backfill/pricing/tests\n'), p)
  assert.match(p, /Commit everything as one commit with a subject starting `test\(backfill\):`/)
  // Only test commits are taken, and a failure falls back to a fresh start.
  assert.ok(p.includes('Every subject the first prints must start `test(backfill):`'), p)
  assert.ok(p.includes('`git reset --hard sha-head`, and start from nothing'), p)
  // What the rulings changed is found from the area file's own history.
  assert.ok(p.includes('git diff <fork>..HEAD -- docs/sdd/spec/pricing.md'), p)
  assert.ok(p.includes('Do not rewrite a test for any other reason.'), p)
})

test('a dispute keeps the tests branch; a merge the integrity check refused deletes it', async () => {
  const del = 'git branch -D sdd/backfill/pricing/tests'
  const disputed = await backfill({}, { merge: FAIL() })
  assert.ok(!prompt(disputed.calls, 'rewind:pricing').includes(del))
  const refused = await backfill({}, { merge: { ...PASS, integrityViolations: ['tests/test_x.py (existed...)'] } })
  assert.ok(prompt(refused.calls, 'rewind:pricing').includes(del))
  const conflict = await backfill({}, { merge: { ...PASS, conflict: true, conflictPaths: ['tests/x.py'] } })
  assert.ok(prompt(conflict.calls, 'rewind:pricing').includes(del))
  // Any other block leaves the work for the next run: an unrelated failing
  // test, or a saboteur that could not start.
  const suite = await backfill({}, { merge: FAIL('t_old', [], 'tests/test_old.py') })
  assert.ok(!prompt(suite.calls, 'rewind:pricing').includes(del))
  const sab = await backfill({}, { sabotage: { baselinePassed: false, baselineOutput: 'OUT', edits: [] } })
  assert.ok(!prompt(sab.calls, 'rewind:pricing').includes(del))
})

test('the result reports the areas a block left untouched as not closed', async () => {
  const { result } = await backfill({ areas: [AREA('pricing'), AREA('auth')] }, { 'tests:auth': null })
  assert.deepEqual(result.areas.map((a) => a.closed), [true, false])
  assert.deepEqual(result.sabotage.map((e) => e.chunk), ['C1'])
})

// ---------------------------------------------------------------------------
// Arguments
// ---------------------------------------------------------------------------

test('arguments are checked before any agent runs', async () => {
  const bad = [
    { base: '' },
    { head: undefined },
    { testCommand: '' },
    { pluginRoot: '' },
    { areas: [] },
    { areas: 'pricing' },
    { areas: [AREA('Bad_Name')] },
    { areas: [AREA('pricing'), AREA('pricing')] },
    { areas: [AREA('pricing', { criteria: [] })] },
    { areas: [AREA('pricing', { paths: 'src/p.py' })] },
    { areas: [AREA('pricing', { done: 'no' })] },
    { focusedTestCommand: 'pytest' },
    { maxAttempts: 0 },
  ]
  for (const over of bad) {
    let called = false
    const agent = async () => {
      called = true
      return null
    }
    await assert.rejects(runWorkflow(BACKFILL, { args: A(over), agent }), /backfill:/, JSON.stringify(over))
    assert.equal(called, false)
  }
})

test('the commit subjects are the ones sddcheck classifies', async () => {
  const over = {
    sabotage: SAB(E('B-KILL', false)),
    classify: { rulings: [{ id: 'C1-1', ruling: 'test', reason: '', question: '' }] },
  }
  const { calls } = await backfill({}, over)
  assert.ok(prompt(calls, 'merge:pricing').includes('git merge --no-ff -m "chore(backfill): merge C1 tests" sdd/backfill/pricing/tests'))
  assert.ok(prompt(calls, 'close:pricing').includes('`chore(backfill): close C1`'))
  assert.ok(prompt(calls, 'close:pricing').includes('docs/sdd/changes/backfill/plan.md'))
  assert.ok(prompt(calls, 'kill-test:pricing').includes('test(backfill):'))
})

// ---------------------------------------------------------------------------
// Chunk ids and expected failures (review fixes)
// ---------------------------------------------------------------------------

test('each area closes as the chunk id it was given, not by its position', async () => {
  const { result, calls } = await backfill({ areas: [AREA('pricing', { chunk: 'C4' })] })
  assert.match(prompt(calls, 'close:pricing'), /- \[ \] \*\*C4\*\*/)
  assert.ok(prompt(calls, 'merge:pricing').includes('"chore(backfill): merge C4 tests"'))
  assert.deepEqual(result.sabotage.map((e) => [e.id, e.chunk]), [['C4-1', 'C4']])
})

test('chunk ids and expected failures are checked before any agent runs', async () => {
  const bad = [
    { areas: [AREA('pricing', { chunk: undefined })] },
    { areas: [AREA('pricing', { chunk: 'X1' })] },
    { areas: [AREA('pricing', { chunk: 'C1' }), AREA('auth', { chunk: 'C1' })] },
    { areas: [AREA('pricing', { expectedFailures: 'AC-pricing-1' })] },
    { areas: [AREA('pricing', { expectedFailures: ['AC-auth-1'] })] },
  ]
  for (const over of bad) {
    let called = false
    const agent = async () => {
      called = true
      return null
    }
    await assert.rejects(runWorkflow(BACKFILL, { args: A(over), agent }), /backfill:/, JSON.stringify(over))
    assert.equal(called, false)
  }
})

test('the tests prompt allows expected failures only for the listed criteria', async () => {
  const listed = await backfill({ areas: [AREA('pricing', { expectedFailures: ['AC-pricing-2'] })] })
  const p = prompt(listed.calls, 'tests:pricing').split(/\s+/).join(' ')
  assert.ok(p.includes('Only these criteria may be marked as expected failures: AC-pricing-2'), p)
  assert.ok(p.includes("mark it as an expected failure in the project's own test framework"))
  assert.ok(p.includes('Mark no other test as an expected failure, and skip or disable none'))
  const none = await backfill({})
  const q = prompt(none.calls, 'tests:pricing').split(/\s+/).join(' ')
  assert.ok(q.includes('Mark no test as an expected failure, and skip or disable none'), q)
  assert.ok(!q.includes('Only these criteria'))
})

test('the tests prompt keeps a failing test as written and never edits source', async () => {
  const { calls } = await backfill({})
  const p = prompt(calls, 'tests:pricing').split(/\s+/).join(' ')
  assert.ok(p.includes('you keep exactly as written and name in your summary'), p)
  assert.ok(p.includes('never something to make pass'))
  assert.ok(p.includes('never edit source files'))
})

test('the merge reports every expected-failure or skip marker the area added', async () => {
  const { calls } = await backfill({})
  const p = prompt(calls, 'merge:pricing').split(/\s+/).join(' ')
  assert.ok(p.includes('`expectedFailures`'), p)
  assert.ok(p.includes('git diff sha-head..HEAD'))
  assert.ok(p.includes('expected failure, skipped or otherwise disabled'))
})

test('a listed expected failure passes through', async () => {
  const { result, calls } = await backfill(
    { areas: [AREA('pricing', { expectedFailures: ['AC-pricing-1'] })] },
    { merge: { ...PASS, expectedFailures: [{ test: 't_total', criteria: ['AC-pricing-1'] }] } },
  )
  assert.equal(result.status, 'done')
  assert.ok(labels(calls).includes('close:pricing'))
})

test('an unlisted expected failure, or one naming no criterion, is a dispute', async () => {
  const merge = { ...PASS, expectedFailures: [
    { test: 't_ok', criteria: ['AC-pricing-1'] },
    { test: 't_hidden', criteria: ['AC-pricing-1', 'AC-pricing-2'] },
    { test: 't_bare', criteria: [] },
  ] }
  const { result, calls } = await backfill(
    { areas: [AREA('pricing', { expectedFailures: ['AC-pricing-1'] }), AREA('auth')] },
    { 'merge:pricing': merge },
  )
  assert.deepEqual(labels(calls).slice(1, 4), ['tests:pricing', 'merge:pricing', 'rewind:pricing'])
  assert.ok(labels(calls).includes('close:auth'))
  assert.equal(result.status, 'disputed')
  const why = 'marked as an expected failure (or skipped) without the operator\'s ruling'
  assert.deepEqual(result.areas[0].disputes, [
    { id: 'AC-pricing-2', test: 't_hidden', failure: why },
    { id: '', test: 't_bare', failure: why },
  ])
  assert.equal(result.areas[0].closed, false)
})
