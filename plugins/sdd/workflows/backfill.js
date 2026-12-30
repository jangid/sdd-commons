export const meta = {
  name: 'backfill',
  description: 'Backfill a migrated project\'s derived specification: per area, name the existing tests that pin each criterion, write tests for the rest, return disputes, and check the tests bite.',
  whenToUse: 'Launched by the sdd:backfill skill once the derived specification is approved and planned. Not for direct use.',
  phases: [
    {title: 'Backfill'},
    {title: 'Sabotage'},
  ],
}

// ---------------------------------------------------------------------------
// The sdd backfill driver (design §8.3).
//
// The migration derives a specification for code that already exists and
// records it as the change named `backfill`: its delta is every derived
// criterion, and its plan has one chunk per area. This script makes each
// area's criteria tested, one area at a time, in plan order. Like build.js it
// never runs a command itself: every fact about the repository is an agent's
// report, and only `sddcheck.py gate backfill`, run by the sdd:backfill skill
// afterwards, decides the result.
//
// Before any area:
//   suite:base       runs the whole test command on the branch as it stands, in
//                    the checkout the merges use. A failure blocks the run
//                    (kind `suite`): on a suite that is already red every area
//                    would be rolled back as a dispute it did not cause.
//
// Per area not yet done:
//   tests:<area>     a test writer, in a worktree reset to the branch tip, adds
//                    each criterion's token to existing tests that already pin
//                    it (comment lines only: the one licence check 3 grants the
//                    change named `backfill`, §7.5) and writes tests for the
//                    criteria nothing pins; commits `test(backfill):` on
//                    `sdd/backfill/<area>/tests`. Where an earlier run left
//                    that branch behind (a dispute rolled the area back), its
//                    work is applied first and only what the operator's rulings
//                    changed is redone, in one commit as before.
//   merge:<area>     checks that branch with `sddcheck.py test-integrity`,
//                    merges it and runs the whole test command. A failing test
//                    in a file the area's merges changed is a dispute (the code
//                    is wrong or the criterion is, and the script never guesses
//                    which): `rewind:<area>` resets the branch to before the
//                    area's merge, the area stays unclosed, and the run goes on
//                    with the next area. A failing test in any other file is
//                    not the area's to dispute (the suite passed before the
//                    merge, so the new tests disturb it or the environment
//                    changed): the run blocks, kind `suite`.
//   sabotage:<area>  a saboteur plants edits in the area's `paths`, limited to
//                    the behaviour its criteria describe; survivors go to
//                    `classify:<area>` (`equivalent`, `unspecified`, `test`, as
//                    in build.js), and the `test` survivors are killed
//                    together, a round at a time: one blind `kill-test:<area>`
//                    writes a test for each, `merge:<area>` merges them (a
//                    failure there is a dispute too) and one
//                    `verify-kill:<area>` plants each edit again in turn; those
//                    not caught go to the next round, up to `maxAttempts`. A
//                    `sabotage` or `verify-kill` whose test command fails
//                    before any edit is planted is run once more before it
//                    blocks, as in build.js.
//   close:<area>     ticks the area's chunk in docs/sdd/changes/backfill/plan.md
//                    and writes its sabotage ledger entries, in one commit.
//
// Expected failures. The sdd:backfill skill records under `## Expected
// failures` in the backfill note the disputes the operator ruled code defects,
// and passes their ids as each area's `expectedFailures`: only such a test is
// kept and marked as an expected failure in the project's own test framework
// (§8.3, the one exception to A4). The merge reports every expected-failure or
// skip marker the area's tests added, and a marker naming any other criterion,
// or none, is a dispute: otherwise a test writer could hide one by marking it.
//
// Commit subjects: `chore(backfill): merge C<n> tests` (workflow work) and
// `chore(backfill): close C<n>` (a boundary), which `sddcheck.py unfinished`
// classifies; a dispute's rewind adds no commit. So every normal ending sits
// on a boundary: the plan commit, or the last close.
//
// Cost. Per area: one whole-suite run per merge (one, plus one per kill
// round), and one saboteur run per planted edit, which runs
// `focusedTestCommand` over the area's test files when given instead of the
// whole suite. Nothing here runs the suite per criterion or per test file.
//
// Arguments (`args`):
//   base                 the backfill note's `base:` (before any derived area)
//   head                 the branch tip when the run starts
//   testCommand          the project's whole test command
//   focusedTestCommand   optional: a command with a `{files}` placeholder; the
//                        sabotage runs use it over the test files naming one of
//                        the area's criteria. '' (default): they use testCommand
//   pluginRoot           the installed plugin's directory (for sddcheck.py)
//   maxAttempts          kill rounds per surviving edit (default 3)
//   areas                every area of the backfill plan, in plan order, done
//                        ones included: [{name, chunk, criteria: [{id, text}],
//                        paths: [string], done: boolean, expectedFailures?:
//                        [id]}]; `chunk` is its plan chunk id (`C<n>`), `done`
//                        (its chunk is ticked) areas are skipped, and
//                        `expectedFailures` (default []) the criteria of the
//                        area listed under the note's `## Expected failures`
//
// Returns:
//   {status: 'done' | 'disputed' | 'blocked',
//    head,                       the branch tip the run ended at
//    blocked: null | {kind: 'agent-died' | 'integrity' | 'suite', where, detail,
//              rewound},
//    areas: [{name, disputes: [{id, test, failure}], closed}],
//                                one per area given, in order; `closed` means
//                                its chunk is ticked when the run ends; a
//                                dispute's `id` is a criterion the failing test
//                                names ('' when it names none)
//    sabotage: [{id, chunk, behaviour, outcome, reason, question}]}
//                                the entries of the areas this run closed;
//                                `chunk` is the area's chunk id, `question` is
//                                '' except for an `unspecified` entry
//   `status` is `disputed` when any area has a dispute and nothing blocked.
// ---------------------------------------------------------------------------

const input = args ?? {}
for (const key of ['base', 'head', 'testCommand', 'pluginRoot']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`backfill: args.${key} is required`)
  }
}
const FOCUSED = input.focusedTestCommand ?? ''
if (typeof FOCUSED !== 'string' || (FOCUSED !== '' && !FOCUSED.includes('{files}'))) {
  throw new Error('backfill: args.focusedTestCommand must contain {files}')
}
const MAX_ATTEMPTS = input.maxAttempts ?? 3
if (!Number.isInteger(MAX_ATTEMPTS) || MAX_ATTEMPTS < 1) {
  throw new Error('backfill: args.maxAttempts must be a positive integer')
}
// An area name follows the token rule (design §7.2).
const NAME = /^[a-z0-9]+(-[a-z0-9]+)*$/
if (!Array.isArray(input.areas) || input.areas.length === 0) {
  throw new Error('backfill: args.areas must list the plan\'s areas')
}
const seen = new Set()
const chunks = new Set()
for (const area of input.areas) {
  const what = `backfill: area ${JSON.stringify(area?.name)}`
  if (typeof area !== 'object' || area === null || typeof area.name !== 'string' || !NAME.test(area.name)) {
    throw new Error(`${what}: a name matching [a-z0-9]+(-[a-z0-9]+)* is required`)
  }
  if (seen.has(area.name)) throw new Error(`${what} is listed twice`)
  seen.add(area.name)
  const criterion = (c) => typeof c === 'object' && c !== null && typeof c.id === 'string' && typeof c.text === 'string'
  if (!Array.isArray(area.criteria) || area.criteria.length === 0 || !area.criteria.every(criterion)) {
    throw new Error(`${what}: criteria must be a non-empty list of {id, text}`)
  }
  if (!Array.isArray(area.paths) || !area.paths.every((p) => typeof p === 'string')) {
    throw new Error(`${what}: paths must be a list of strings`)
  }
  if (typeof area.done !== 'boolean') throw new Error(`${what}: done must be a boolean`)
  // The plan's chunk id, given rather than counted, so an area removed from the
  // plan leaves the others' ids alone.
  if (typeof area.chunk !== 'string' || !/^C[0-9]+$/.test(area.chunk)) {
    throw new Error(`${what}: chunk must be its plan chunk id, C<n>`)
  }
  if (chunks.has(area.chunk)) throw new Error(`${what}: chunk ${area.chunk} is listed twice`)
  chunks.add(area.chunk)
  const ids = new Set(area.criteria.map((c) => c.id))
  const expected = area.expectedFailures ?? []
  if (!Array.isArray(expected) || !expected.every((id) => ids.has(id))) {
    throw new Error(`${what}: expectedFailures must list ids of the area's own criteria`)
  }
}

// The change this workflow builds: check 3 grants the annotation licence to
// this name only.
const CHANGE = 'backfill'
const CHANGE_DIR = `docs/sdd/changes/${CHANGE}`
const SPEC_DIR = 'docs/sdd/spec/'

// The branch tip; replaced by every `head` a committing agent returns.
let tip = input.head

// Copies, so the caller's args are never touched.
const AREAS = input.areas.map((a) => ({...a, expectedFailures: a.expectedFailures ?? [], disputes: [], closed: a.done}))

// --- Schemas ----------------------------------------------------------------

// What a worktree agent reports; `aborted: true` means it could not do the job
// within its role, with `reason` saying why.
const WORK = {
  type: 'object',
  properties: {
    branch: {type: 'string'},
    summary: {type: 'string'},
    aborted: {type: 'boolean'},
    reason: {type: 'string'},
  },
  required: ['branch', 'summary', 'aborted', 'reason'],
}
// The merge's report. Each failing test carries the criterion ids it names, so
// a dispute says which criterion is in question, and the file it is in, so the
// script can tell the area's own tests (`changedFiles`) from the rest.
const MERGE = {
  type: 'object',
  properties: {
    integrityViolations: {type: 'array', items: {type: 'string'}},
    testsPass: {type: 'boolean'},
    failures: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          test: {type: 'string'},
          // The test file's path from the repository root; '' when the
          // failure names no file.
          file: {type: 'string'},
          message: {type: 'string'},
          criteria: {type: 'array', items: {type: 'string'}},
        },
        required: ['test', 'file', 'message', 'criteria'],
      },
    },
    // Every path the area's merges changed so far (`preMerge..HEAD`).
    changedFiles: {type: 'array', items: {type: 'string'}},
    conflict: {type: 'boolean'},
    conflictPaths: {type: 'array', items: {type: 'string'}},
    // Every expected-failure or skip marker in the area's test changes, with the
    // criterion ids the marked test names.
    expectedFailures: {
      type: 'array',
      items: {
        type: 'object',
        properties: {test: {type: 'string'}, criteria: {type: 'array', items: {type: 'string'}}},
        required: ['test', 'criteria'],
      },
    },
    // The tests branch sha at merge time: a kill test is reset to it, and the
    // next merge checks the branch from it.
    testsHead: {type: 'string'},
    head: {type: 'string'},
  },
  required: ['integrityViolations', 'testsPass', 'failures', 'changedFiles', 'conflict', 'conflictPaths', 'expectedFailures', 'testsHead', 'head'],
}
const HEAD = {
  type: 'object',
  properties: {head: {type: 'string'}},
  required: ['head'],
}
// As in build.js: a baseline that does not pass makes every edit's result
// meaningless, and an edit that only crashed the suite shows nothing.
const SABOTAGE = {
  type: 'object',
  properties: {
    baselinePassed: {type: 'boolean'},
    baselineOutput: {type: 'string'},
    edits: {
      type: 'array',
      items: {
        type: 'object',
        properties: {behaviour: {type: 'string'}, caught: {type: 'boolean'}, crashed: {type: 'boolean'}},
        required: ['behaviour', 'caught', 'crashed'],
      },
    },
  },
  required: ['baselinePassed', 'baselineOutput', 'edits'],
}
// The classifier's three answers, the same as build.js's (a test compares them).
const CLASSIFY = {
  type: 'object',
  properties: {
    rulings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: {type: 'string'},
          ruling: {type: 'string', enum: ['equivalent', 'unspecified', 'test']},
          reason: {type: 'string'},
          question: {type: 'string'},
        },
        required: ['id', 'ruling', 'reason', 'question'],
      },
    },
  },
  required: ['rulings'],
}
// The whole test command on the branch before any area lands.
const SUITE = {
  type: 'object',
  properties: {passed: {type: 'boolean'}, output: {type: 'string'}},
  required: ['passed', 'output'],
}
const VERIFY = {
  type: 'object',
  // `caught`: the ids of the edits a test failed on; an id left out was not caught.
  properties: {baselinePassed: {type: 'boolean'}, caught: {type: 'array', items: {type: 'string'}}},
  required: ['baselinePassed', 'caught'],
}

// --- Blocking and disputes --------------------------------------------------

// Thrown to end the run; caught once, at the bottom, and turned into the
// `blocked` result.
class Blocked extends Error {
  constructor(kind, where, detail) {
    super(`${kind} at ${where}: ${detail}`)
    this.kind = kind
    this.where = where
    this.detail = detail
  }
}

// Thrown when a merge's tests fail: the area is disputed, not the run blocked.
class Disputed extends Error {
  constructor(failures) {
    super('disputed')
    this.failures = failures
  }
}

// The area being landed from its first merge until it closes: a block or a
// dispute while this is set leaves its merges on the branch, to be rewound to
// its `preMerge`.
let landing = null

/** Run one agent; a dead agent (null) or a throwing call blocks the run. */
async function dispatch(label, prompt, opts) {
  let result = null
  let why = 'the agent returned no result'
  try {
    result = await agent(prompt, {label, ...opts})
  } catch (err) {
    why = `the agent call failed: ${err && err.message ? err.message : err}`
  }
  if (result === null || result === undefined) throw new Blocked('agent-died', label, why)
  return result
}

/** Run one worktree agent; dead blocks as agent-died, aborted as integrity. */
async function isolated(label, prompt, agentType, schema, phaseName) {
  const result = await dispatch(label, prompt, {phase: phaseName, schema, agentType, isolation: 'worktree'})
  if (result.aborted) throw new Blocked('integrity', label, result.reason || 'the agent aborted without a reason')
  return result
}

/**
 * Merge the area's tests branch and adopt the tip. Blocks on an integrity
 * finding, a missing tests sha or a conflict; throws Disputed when tests fail.
 */
async function merge(area) {
  const label = `merge:${area.name}`
  const result = await dispatch(label, mergePrompt(area), {phase: 'Backfill', schema: MERGE})
  tip = result.head
  area.testsHead = result.testsHead
  if (result.integrityViolations.length > 0) {
    throw new Blocked('integrity', label, result.integrityViolations.join('\n'))
  }
  if (result.testsHead === '') {
    throw new Blocked('agent-died', label, `the merge reported no sha for ${testsBranch(area)}`)
  }
  // The branch holds only the test writer's commits on top of the tip it was
  // reset to, and areas land one at a time, so a conflict means something else
  // touched those paths.
  if (result.conflict) {
    throw new Blocked('integrity', label, `conflict merging ${testsBranch(area)}: ${result.conflictPaths.join(', ')}`)
  }
  if (!result.testsPass) {
    // The suite passed before this merge. A failing test in a file the area's
    // merges did not change is therefore not a question about the area's
    // criteria: the new tests disturb it, or the environment changed under the
    // run. Rolling the area back and going on would repeat it for every area.
    const own = new Set(result.changedFiles)
    const foreign = result.failures.filter((f) => f.file !== '' && !own.has(f.file))
    if (foreign.length > 0) {
      const list = foreign.map((f) => `${f.file}: ${f.test}: ${f.message}`).join('\n')
      throw new Blocked('suite', label, `after merging ${testsBranch(area)}, tests the area did not change fail:\n${list}`)
    }
    // A failure that names no test (a collection error) is still a dispute.
    const failures = result.failures.length > 0
      ? result.failures
      : [{test: input.testCommand, message: 'test command failed without naming a test', criteria: []}]
    throw new Disputed(failures)
  }
  // A passing suite proves nothing about a test marked to fail or skipped: only
  // the criteria the operator ruled code defects may be marked.
  const allowed = new Set(area.expectedFailures)
  const why = 'marked as an expected failure (or skipped) without the operator\'s ruling'
  const hidden = result.expectedFailures
    .map((m) => ({test: m.test, message: why, criteria: m.criteria.filter((id) => !allowed.has(id))}))
    .filter((m, i) => m.criteria.length > 0 || result.expectedFailures[i].criteria.length === 0)
  if (hidden.length > 0) throw new Disputed(hidden)
}

/** One dispute per criterion each failing test names ('' when it names none). */
function disputesOf(failures) {
  return failures.flatMap((f) =>
    (f.criteria.length > 0 ? f.criteria : ['']).map((id) => ({id, test: f.test, failure: f.message})),
  )
}

/**
 * Reset the branch to the landing area's `preMerge`. For a dispute the run
 * must not go on unless this worked, so a failure blocks; after a block it
 * only adds the command to the detail (`block`) and returns false.
 */
async function rewind(block = null) {
  const area = landing
  landing = null
  const label = `rewind:${area.name}`
  const command = `git reset --hard ${area.preMerge}`
  let result = null
  try {
    // An integrity finding or a conflict at the merge is about the tests
    // branch itself; a dispute, or any other block, leaves it for the next run.
    const discard = block !== null && block.kind === 'integrity' && block.where === `merge:${area.name}`
    result = await agent(rewindPrompt(area, discard), {label, phase: 'Backfill', schema: HEAD})
  } catch {
    result = null
  }
  const ok = result !== null && result !== undefined && result.head === area.preMerge
  if (ok) {
    tip = result.head
    return true
  }
  const why = result ? `the rewind reported the branch at ${result.head}, not ${area.preMerge}` : 'the rewind agent returned no result'
  if (block === null) {
    throw new Blocked('integrity', label, `${why}; the branch may still hold area ${area.name}'s disputed tests. Rewind it with: ${command}`)
  }
  block.detail += `\nThe branch may still hold area ${area.name}'s unfinished work (${why}); rewind it with: ${command}`
  return false
}

// --- One area ---------------------------------------------------------------

/** Land one area: tests, merge, sabotage, close. Throws Blocked or Disputed. */
async function land(area) {
  area.start = tip
  area.testsStart = tip
  await isolated(`tests:${area.name}`, testsPrompt(area), 'sdd:test-writer', WORK, 'Backfill')
  area.preMerge = tip
  landing = area
  await merge(area)
  const entries = await sabotage(area)
  const closed = await dispatch(`close:${area.name}`, closePrompt(area, entries), {phase: 'Backfill', schema: HEAD})
  tip = closed.head
  landing = null
  area.closed = true
  ledger.push(...entries)
}

/** The area's sabotage check; returns its ledger entries. */
async function sabotage(area) {
  const label = `sabotage:${area.name}`
  const report = await withBaseline(label, sabotagePrompt(area), SABOTAGE)
  if (!report.baselinePassed) {
    throw new Blocked('integrity', label, `the test command fails on the merged area before any edit:\n${report.baselineOutput}`)
  }
  if (report.edits.length === 0) {
    throw new Blocked('integrity', label, `the saboteur planted no edits in the area's paths (${area.paths.join(', ') || 'none'}); correct the area's Paths line in ${planPath()}`)
  }
  const ran = report.edits.filter((e) => !e.crashed)
  if (ran.length === 0) {
    throw new Blocked('integrity', label, `no planted edit ran the tests: all ${report.edits.length} crashed the suite before any test ran`)
  }
  // A crashed edit is recorded too, as `crashed`: it judged nothing, and the
  // ledger then says which behaviours went unjudged.
  const entries = report.edits.map((e, i) => ({
    id: `${area.chunk}-${i + 1}`,
    chunk: area.chunk,
    behaviour: e.behaviour,
    outcome: e.crashed ? 'crashed' : e.caught ? 'caught' : 'survived',
    reason: e.crashed ? 'the suite failed before any test ran, so the edit judged nothing' : '',
    question: '',
  }))
  const survivors = entries.filter((e) => e.outcome === 'survived')
  if (survivors.length === 0) return entries
  await classify(area, survivors)
  // The survivors are killed together, a round at a time: one merge and one
  // baseline serve the whole round.
  let open = survivors.filter((x) => x.outcome === 'survived')
  for (let round = 1; round <= MAX_ATTEMPTS && open.length > 0; round++) {
    const caught = await killRound(area, open, round)
    for (const e of open) if (caught.has(e.id)) e.outcome = 'test-added'
    open = open.filter((e) => e.outcome === 'survived')
  }
  // Recorded, not a block: gate check 4 fails on it until the operator
  // settles it, as in build.js.
  for (const e of open) e.reason = `no test caught it in ${MAX_ATTEMPTS} kill rounds`
  return entries
}

/**
 * Run a saboteur job whose report starts with the test command on the clean
 * tree. A failing baseline is run once more before the caller blocks on it:
 * the merge just before passed on this tree, so one failure is most often a
 * flaky test, and the block rewinds the whole area.
 */
async function withBaseline(label, prompt, schema) {
  let report = await isolated(label, prompt, 'sdd:saboteur', schema, 'Sabotage')
  if (!report.baselinePassed) {
    log(`${label}: the test command failed before any edit was planted; running it once more`)
    report = await isolated(label, prompt, 'sdd:saboteur', schema, 'Sabotage')
  }
  return report
}

/** Rule on survivors with the classifier, updating each entry in place. */
async function classify(area, survivors) {
  const {rulings} = await dispatch(`classify:${area.name}`, classifyPrompt(area, survivors), {phase: 'Sabotage', schema: CLASSIFY})
  for (const r of rulings) {
    const e = survivors.find((s) => s.id === r.id)
    if (!e) continue
    // Only an equivalent ruling with a reason settles a survivor.
    if (r.ruling === 'equivalent' && r.reason.trim() !== '') {
      e.outcome = 'equivalent'
      e.reason = r.reason
    }
    // Recorded with its question, never killed: a test would invent a
    // requirement. A blank question falls back to one built from the behaviour.
    if (r.ruling === 'unspecified') {
      e.outcome = 'unspecified'
      e.reason = r.reason
      e.question =
        r.question.trim() !== ''
          ? r.question
          : `The specification neither requires nor releases this behaviour: ${e.behaviour} Which result should hold, or should it be left open on purpose?`
    }
  }
}

/**
 * One kill round over the surviving edits in `open`: one test writer adds a
 * test for each from the area's tests sha, one merge brings them in, and one
 * saboteur plants each edit again. Returns the set of ids caught.
 */
async function killRound(area, open, round) {
  area.testsStart = area.testsHead
  await isolated(`kill-test:${area.name}`, killTestPrompt(area, open, round), 'sdd:test-writer', WORK, 'Sabotage')
  await merge(area)
  const label = `verify-kill:${area.name}`
  const check = await withBaseline(label, verifyKillPrompt(area, open), VERIFY)
  if (!check.baselinePassed) {
    throw new Blocked('integrity', label, 'the test command fails on the clean tree before any edit is planted again')
  }
  return new Set(check.caught)
}

// --- Main flow --------------------------------------------------------------

// The ledger entries of the areas this run closed.
const ledger = []
const summary = () => AREAS.map((a) => ({name: a.name, disputes: a.disputes, closed: a.closed}))

try {
  phase('Backfill')
  const open = AREAS.filter((a) => !a.done)
  if (open.length > 0) {
    // The skill checks this too, but in its own session; here it runs where
    // the merges do, so a sandbox or a local file that breaks the suite shows
    // before any area is spent on it.
    const suite = await dispatch('suite:base', suitePrompt(), {phase: 'Backfill', schema: SUITE})
    if (!suite.passed) {
      throw new Blocked('suite', 'suite:base', `the test command fails on the branch before any area is merged:\n${suite.output}`)
    }
  }
  for (const area of open) {
    try {
      await land(area)
    } catch (err) {
      if (!(err instanceof Disputed)) throw err
      // Disputes are returned, not guessed: the operator rules on each.
      area.disputes = disputesOf(err.failures)
      log(`${area.name}: ${area.disputes.length} dispute(s); area left unclosed`)
      await rewind()
    }
  }
  const disputed = AREAS.some((a) => a.disputes.length > 0)
  return {status: disputed ? 'disputed' : 'done', head: tip, blocked: null, areas: summary(), sabotage: ledger}
} catch (err) {
  if (!(err instanceof Blocked)) throw err // a bug in this script: fail loudly
  log(`blocked (${err.kind}) at ${err.where}`)
  const rewound = landing === null ? false : await rewind(err)
  return {
    status: 'blocked',
    head: tip,
    blocked: {kind: err.kind, where: err.where, detail: err.detail, rewound},
    areas: summary(),
    sabotage: ledger,
  }
}

// ---------------------------------------------------------------------------
// Prompts, one per agent label. The agent files carry each role's standing
// rules; these carry what is particular to a backfill job.
// ---------------------------------------------------------------------------

function planPath() {
  return `${CHANGE_DIR}/plan.md`
}

function notePath() {
  return `${CHANGE_DIR}/change.md`
}

function testsBranch(area) {
  return `sdd/${CHANGE}/${area.name}/tests`
}

/** The area's criteria, one per line, as the derived specification states them. */
function criteriaOf(area) {
  return area.criteria.map((c) => `- ${c.id}: ${c.text}`).join('\n')
}

/** The commands every worktree agent runs first (as in build.js). */
function resetTo(target) {
  return [
    'Before anything else, run exactly these three commands in your worktree:',
    '',
    `    git reset --hard ${target}`,
    '    git update-ref refs/worktree/sdd-start HEAD',
    `    git update-ref refs/worktree/sdd-base ${input.base}`,
    '',
  ].join('\n')
}

function abortNote() {
  return 'If you cannot do this job without breaking your role\'s rules, commit and publish nothing and return `aborted: true` with the reason in `reason`. Otherwise return `aborted: false` and an empty `reason`.'
}

function ownFilesNote() {
  return 'Then run `git status --porcelain`. Commit or remove only files you created in this job; never touch anything under `.claude/worktrees/` (other agents\' worktrees), and leave any other file you did not create as it is, naming it in your report.'
}

/** What a backfill job is, for the agents that would otherwise expect a chunk. */
function backfillNote() {
  return `This is the backfill of a migration, not a chunk of a change: the code already exists and is in your tree by design. The project's specification was derived from it and approved as the change \`${CHANGE}\` (note: ${notePath()}, plan: ${planPath()}, specification: ${SPEC_DIR}).`
}

/** The exact shape of a line the annotation licence accepts (design §7.5). */
function annotationRule(area) {
  return `An existing test may only gain comment lines carrying a token: the gate rejects any other change to a test file that existed before the backfill. Each line you add to such a file holds exactly one line-comment marker of the file's language (\`#\`, \`//\`, \`--\`, \`;\` or \`%\`), then one or more criterion tokens separated by spaces or commas, and nothing else on the line, for example:

    # ${area.criteria[0].id}
    // ${area.criteria.map((c) => c.id).slice(0, 2).join(', ')}

No other word on the line, no block comment (\`/*\`), no comment after code, no preprocessor line, and no line of the file deleted or edited. Put the line just above the test it describes, never inside a string.`
}

/** Which tests may be marked as expected failures: only those the operator ruled. */
function expectedNote(area) {
  if (area.expectedFailures.length === 0) {
    return 'Mark no test as an expected failure, and skip or disable none: a test that fails on the code is a dispute for the operator.'
  }
  return `Only these criteria may be marked as expected failures: ${area.expectedFailures.join(', ')}. The operator has ruled that the code violates each (see \`## Expected failures\` in ${notePath()}): write its test to pin the criterion all the same, and mark it as an expected failure in the project's own test framework (strict where the framework allows, so it fails once the code is fixed), with a reason naming the criterion's id. Mark no other test as an expected failure, and skip or disable none: any other marker is a dispute.`
}

function testsPrompt(area) {
  return `${resetTo(area.start)}
${backfillNote()}

Make every criterion of the area \`${area.name}\` (${SPEC_DIR}${area.name}.md, chunk ${area.chunk} of the plan) named by a test that pins it:

${criteriaOf(area)}

${earlierWorkNote(area)}

Read the code and the existing tests to find what already pins each criterion, but write every new assertion from the criterion's text above, never from what the code happens to return.

- Where an existing test already pins a criterion, add the criterion's token to that test file on a comment line of its own. ${annotationRule(area)}
- Where nothing pins a criterion, write a test that does, naming its token, in a new test file under \`test_globs\` in .sdd/config.toml.
- ${expectedNote(area)}

Run the tests you wrote. A test that fails because of a mistake in the test itself (an import, a fixture, a name) you fix. A test that fails because the code does not do what the criterion says you keep exactly as written and name in your summary: that is a dispute for the operator, never something to make pass. Never copy a criterion's text into a file, and never edit source files, docs/sdd/ or .sdd/.

Commit everything as one commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${testsBranch(area)} HEAD

Return \`branch\` (${testsBranch(area)}) and \`summary\`: the commit sha, whether you started from earlier work, each criterion with the test that pins it (an existing test you annotated, or a new one), and each test that fails on the code, with why.

${abortNote()}`
}

function suitePrompt() {
  return `You check that the test suite passes before the backfill of the sdd change \`${CHANGE}\` starts. You work in the session's checkout, on the branch, from the repository root; do not switch branches, push, commit or edit any file. Run the whole test command exactly as written, with no change to its environment:

    ${input.testCommand}

Return \`passed\`: true only if it exits 0. Return \`output\`: the empty string when it passed; otherwise each failing test with one line of its failure, then the last lines of the command's output, and, where the output shows it, what the failures have in common (a blocked network port, a local environment file, a missing dependency). You fix nothing and re-run nothing.`
}

function mergePrompt(area) {
  return `You merge the backfilled tests of the area \`${area.name}\` (chunk ${area.chunk}) of the sdd change \`${CHANGE}\` onto the branch. You work in the session's checkout, on the branch, from the repository root; do not switch branches or push, and never edit a test file.

1. Check the tests branch first, from the repository root:

    python3 "${input.pluginRoot}/tools/sddcheck.py" test-integrity --change ${CHANGE} --role test-writer --start ${area.testsStart} --head ${testsBranch(area)}

   Also record \`testsHead\`: the output of \`git rev-parse ${testsBranch(area)}\`.

   Put every line the command prints in \`integrityViolations\`. If it exits non-zero without printing a finding (a usage or configuration error), put its error message there instead. If \`integrityViolations\` is not empty, stop here: merge nothing and report.

2. Merge the branch:

    git merge --no-ff -m "chore(${CHANGE}): merge ${area.chunk} tests" ${testsBranch(area)}

   You resolve nothing. If the merge stops on a conflict, list the conflicting paths (\`git diff --name-only --diff-filter=U\`), run \`git merge --abort\` and stop: report \`conflict: true\`, the paths in \`conflictPaths\`, \`testsPass: false\` and empty \`failures\`. Otherwise report \`conflict: false\` and empty \`conflictPaths\`.

3. Run the whole test command from the repository root:

    ${input.testCommand}

   \`testsPass\` is true only if it exits 0. List each failing test in \`failures\` with its failure message, in \`file\` the path of the test file it is in, from the repository root (the empty string only if the failure names no file), and, in \`criteria\`, the criterion ids (\`AC-<area>-<n>\`) the test names: in its name, its docstring, or the comment lines just above it (an empty list if none). If it fails with no identifiable failing test, report one failure whose \`test\` is \`${input.testCommand}\`, whose \`file\` is the empty string, whose \`message\` is the last lines of its output, with empty \`criteria\`.

   Also report \`changedFiles\`: every path \`git diff --name-only ${area.preMerge}..HEAD\` prints (an empty list if you merged nothing).

4. Whether or not the tests passed, run \`git diff ${area.preMerge}..HEAD\` over the test files and list, in \`expectedFailures\`, every test it marks as an expected failure, skipped or otherwise disabled (an \`xfail\`, a \`skip\`, a \`todo\`, an ignore attribute, or the like), each as {test, criteria}: \`criteria\` the criterion ids the test names (empty if none). An empty list if there are none. You judge nothing: report them all.

${ownFilesNote()} Return \`head\`: the output of \`git rev-parse HEAD\` when you finish.`
}

/**
 * What a test writer does with the tests branch an earlier run left behind.
 * A dispute rolls an area back but keeps that branch, so the next run redoes
 * only what the operator's rulings changed instead of the whole area. The work
 * comes back uncommitted and is committed once: check 3 judges each commit to an
 * existing test on its own, and a second commit could not take a token line out.
 */
function earlierWorkNote(area) {
  const branch = testsBranch(area)
  const spec = `${SPEC_DIR}${area.name}.md`
  return `Earlier work. A previous run may have written this area's tests and been rolled back because one of them failed on the code; the operator has since ruled on each. Before you write anything, check for that work:

    git rev-parse -q --verify refs/heads/${branch}
    git merge-base HEAD ${branch}

If the first command prints nothing, or both print the same sha, there is none: start from nothing and skip the rest of this paragraph. Otherwise, with \`<fork>\` the sha the second printed, list what the branch holds and bring it back without committing it:

    git log --format=%s <fork>..${branch}
    git cherry-pick -n <fork>..${branch}

Every subject the first prints must start \`test(${CHANGE}):\`. If one does not (the branch is left from a history since rewritten), or the second stops on a conflict or fails for any other reason, give the earlier work up: run \`git cherry-pick --abort\` (it may say there is nothing to abort), then \`git reset --hard ${area.start}\`, and start from nothing. If it applies, the earlier tests are your starting point. Keep them as they are, and change only what no longer holds:

- \`git diff <fork>..HEAD -- ${spec}\` shows each criterion whose text changed since: rewrite its test from the text above. Take out the token, and a test written only for it, of any id no longer in the list above.
- A criterion in the list above that no test names yet gets one, as below.
- The rules below on expected failures and on existing tests apply to the earlier work too: add a marker now allowed, take out any marker or other change they do not allow.

Do not rewrite a test for any other reason.`
}

function rewindPrompt(area, discardTests = false) {
  // A tests branch the merge refused would be refused again if the next run
  // started from it.
  const discard = discardTests
    ? `

Then delete the area's tests branch, whose work the merge refused, so that the next run writes it afresh (it is not an error if the branch does not exist):

    git branch -D ${testsBranch(area)}`
    : ''
  return `The backfill of the area \`${area.name}\` (sdd change \`${CHANGE}\`) has stopped unfinished. You work in the session's checkout, on the branch; do not switch branches or push. Discard its merges by running exactly:

    git reset --hard ${area.preMerge}${discard}

Return \`head\`: the output of \`git rev-parse HEAD\` after the reset.`
}

/** The test command a saboteur runs after each planted edit. */
function sabotageCommand(area) {
  if (!FOCUSED) return `Test command: \`${input.testCommand}\`.`
  return `Test command for this job: \`${FOCUSED}\`, with \`{files}\` replaced by the test files of this area, space-separated: the tracked files matching \`test_globs\` in .sdd/config.toml that name one of ${area.criteria.map((c) => c.id).join(', ')} (\`git grep -l -w\` with each id). Work that list out once and use the same command for every run. The project's whole test command (\`${input.testCommand}\`) has already passed on this tree; do not run it.`
}

/** Where a saboteur plants: the area's source files, limited to its criteria. */
function plantWhere(area) {
  return `Plant edits only in these source files, leaving out test files (\`test_globs\` in .sdd/config.toml) and everything under docs/sdd/:

${area.paths.map((p) => `    ${p}`).join('\n')}

and only in code that carries the behaviour these criteria describe:

${criteriaOf(area)}`
}

function sabotagePrompt(area) {
  return `${resetTo(tip)}
${backfillNote()}

Check whether the tests notice breakage in the code behind the area \`${area.name}\` (chunk ${area.chunk}). Your tree is the branch with the area's tests merged and passing.

${plantWhere(area)}

${sabotageCommand(area)} Run it once on the clean tree first. Report \`baselinePassed\`: true only if it exits 0. If it does not, put its last lines in \`baselineOutput\`, plant nothing and return no edits; otherwise \`baselineOutput\` may be empty.

Describe behaviour in your own words; do not quote a criterion's text (it is recorded in sabotage.json).
Return every edit you planted in \`edits\`, each as {behaviour, caught, crashed}: \`behaviour\` gives the input, the wrong result the edit produces and the right result the spec requires, never quoting code or naming the line; \`caught\` is true only if a test failed; \`crashed\` is true if the suite failed before any test ran (an import or syntax error), which shows nothing about behaviour, with \`caught\` false. Commit nothing, publish no branch, and leave the tree clean.`
}

function classifyPrompt(area, survivors) {
  const list = survivors.map((e) => `- ${e.id}: ${e.behaviour}`).join('\n')
  return `You judge edits the test suite did not notice in the code behind the area \`${area.name}\` of the sdd change \`${CHANGE}\`, the backfill of a migration. A saboteur planted each edit in the area's source files, ran the test command, and no test failed. Each is described as behaviour:

${list}

The area's criteria:

${criteriaOf(area)}

The specification is every area file under ${SPEC_DIR}: its criteria, and its \`## Left open on purpose\` section, which names aspects the project deliberately does not pin. Read them, the note (${notePath()}) and the code in the session's checkout. Change nothing: no edits, no commits, no branch switches.

Describe behaviour in your own words; do not quote a criterion's text (\`reason\` and \`question\` are recorded in sabotage.json).
Give one ruling per id, with \`reason\` and \`question\` always present (empty when not asked for):
- \`equivalent\`: the change described alters no result a caller could observe, for any input, or only something a \`## Left open on purpose\` line names. \`reason\` says why, in terms of behaviour (naming the line, if one applies).
- \`unspecified\`: a caller could observe the change, and the specification neither requires nor releases the behaviour it alters: no criterion decides it and no left-open line names it. \`question\` is the question the operator must settle, in plain words (for example, what result a given input should have); \`reason\` may say what was looked at. No test is written; the specification will be amended.
- \`test\`: a criterion requires the behaviour the change breaks. A test will be written for it; \`reason\` may name the criterion.
When in doubt between \`equivalent\` and the others, it is not equivalent; when a criterion can fairly be read to decide the behaviour, it is \`test\`.`
}

/** The planted edits of a kill round, one `- <id>: <behaviour>` line each. */
function describeEdits(open) {
  return open.map((e) => `- ${e.id}: ${e.behaviour}`).join('\n')
}

function killTestPrompt(area, open, round) {
  const again =
    round > 1
      ? '\nA test added for each of these earlier did not catch its change when it was planted again; pin each behaviour more precisely.\n'
      : ''
  return `${resetTo(area.testsHead)}
${backfillNote()}

Add tests to the area \`${area.name}\` (chunk ${area.chunk}). Your tree is the area's tests branch. Someone changed the code behind these criteria in each of these ways, one at a time, and no test noticed:

${describeEdits(open)}

${criteriaOf(area)}

For each one, write a test that pins the behaviour the specification requires there, naming the criterion it pins by its token, so that the change would fail it. Write each assertion from the criterion, not from what the code returns, and mark no test as an expected failure, skipped or disabled. Put them in a test file this backfill added, or a new one; ${annotationRule(area).replace(/^An existing/, 'an existing')}
${again}
Commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${testsBranch(area)} HEAD

Return \`branch\` (${testsBranch(area)}) and \`summary\`: the commit sha and each test you added, with the id of the change it is for.

${abortNote()}`
}

function verifyKillPrompt(area, open) {
  return `${resetTo(tip)}
${backfillNote()}

Your tree is the branch with the area \`${area.name}\` merged, including tests just added to catch these changes, which the suite earlier failed to notice:

${describeEdits(open)}

${sabotageCommand(area)} First run it once on the clean tree. Report \`baselinePassed\`: true only if it exits 0; if it does not, plant nothing and return an empty \`caught\`.

The changes were planted in the area's source files (${area.paths.join(', ')}). Take the changes one at a time: plant that one change again, and only it, run the same command again, then restore the file (\`git checkout -- <file>\`) and check no tracked changes remain before the next.

Return \`caught\`: the ids of the changes a test failed on while each was in place. A crash before any test runs is not a catch. Commit nothing and publish no branch.`
}

/**
 * The clean-up a closing agent runs. Claude Code removes an agent's worktree only
 * when the agent changed nothing in it, and every worktree agent here resets and
 * commits, so none goes on its own: with build output in each they fill a disk
 * within one long change. Each agent's work is on a named branch by now, and the
 * command removes only worktrees a worktree agent marked and git holds clean. It
 * is safe at a close and nowhere else in the middle of a run: a close is
 * dispatched alone, with no worktree agent at work (a running agent's worktree
 * is clean right after its reset and would be removed with the rest).
 */
function clearWorktreesNote() {
  return `Last, remove the worktrees the finished agents left, which hold nothing but checked-out files and build output (their commits are on branches, which stay):

    python3 "${input.pluginRoot}/tools/sddcheck.py" clear-worktrees

This command is the one exception to leaving \`.claude/worktrees/\` alone. It prints a line per worktree and exits 0. A \`kept\` line or an error is not yours to act on: do not retry, and remove no worktree or branch by any other means.`
}

/**
 * The close prompt: tick the area's chunk and record its ledger entries in one
 * commit, replacing any an earlier, unfinished or reopened attempt left.
 */
function closePrompt(area, entries) {
  return `Close the area \`${area.name}\` of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the branch; do not switch branches or push.

In ${planPath()}, change the line \`- [ ] **${area.chunk}**\` to \`- [x] **${area.chunk}**\` and change nothing else in the file.

In ${CHANGE_DIR}/sabotage.json (create it as {"entries": []} if it does not exist), remove every entry of the \`entries\` array whose \`"chunk"\` is \`"${area.chunk}"\`, keep all other entries as they are, and append these:

${JSON.stringify(entries, null, 2)}

Commit both files together with the subject \`chore(${CHANGE}): close ${area.chunk}\`. The gate fails on uncommitted files. ${ownFilesNote()}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.

${clearWorktreesNote()}`
}
