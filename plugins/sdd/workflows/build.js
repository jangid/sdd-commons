export const meta = {
  name: 'build',
  description: 'Build an approved sdd feature: plan it, build each chunk with an independent implementer and test writer, check the tests bite, and review the result cold.',
  whenToUse: 'Launched by the sdd:build skill once a feature spec is approved. Not for direct use.',
  phases: [
    {title: 'Plan'},
    {title: 'Build'},
    {title: 'Sabotage'},
    {title: 'Review'},
  ],
}

// ---------------------------------------------------------------------------
// The sdd build driver.
//
// This script is the plugin's control flow: it decides which agent runs next
// and stops the run when something cannot be settled unattended. It never runs
// a command itself (a Workflow script cannot); everything it knows about the
// repository is what an agent reports. The gate (`sddcheck.py gate`) is run by
// the sdd:build skill after this script returns, and only the gate decides the
// feature's final status.
//
// Phases:
//   Plan      `args.chunks === null` → the `plan` agent writes and commits
//             plan.md and returns the chunks. Chunks marked `done` are skipped.
//   Build     Chunks are grouped into waves by `dependsOn`. Per wave: every
//             chunk's implementer and test writer run concurrently, each in its
//             own worktree reset to the current feature-branch tip; then, one
//             chunk at a time, `merge:<C>` checks both branches' integrity,
//             merges them (resolving nothing: a conflict aborts) and runs the
//             test command; a conflict in the implementation goes back to the
//             implementer, a conflict in the tests blocks, failing tests go to
//             the arbiter and its rulings are repaired; then the chunk's
//             sabotage check runs; finally `close:<C>` ticks the chunk in
//             plan.md and records its sabotage ledger entries in one commit.
//   Sabotage  Per chunk, after its merge passes and before it closes:
//             `sabotage:<C>` plants edits in the chunk's code; survivors go to
//             `classify:<C>` (equivalent, with a reason, or real); each real
//             survivor gets a blind `kill-test:<C>:<id>`, merged by `merge:<C>`
//             (a failing merge takes the arbiter path above) and re-planted by
//             `verify-kill:<C>:<id>`, up to `maxAttempts` rounds. A survivor
//             still uncaught then is recorded `survived` and the chunk closes;
//             the run does not block for it (gate check 4 fails instead).
//   Review    After the last chunk: `refs` finds every chunk's tests sha, then
//             rounds of `review:<r>`; each behavioural finding is turned into a
//             test by `finding-test:<id>` and run by `finding-run:<id>`; a test
//             that fails confirms the finding, which `finding-fix:<id>` fixes
//             and `suite:<r>:<id>` merges and tests. A round confirming nothing
//             ends the review.
//
// Arguments (`args`):
//   feature, base, head  the feature name, the commit the feature branch left
//                        main at, and the feature-branch tip when the run starts
//   testCommand          the project's whole test command
//   mutationCommand      the project's diff-scoped mutation command, or ''
//   focusedTestCommand   optional: a command with a `{files}` placeholder that
//                        runs only the test files it is given. The sabotage
//                        runs use it over the feature's own test files, so a
//                        slow whole-suite command is not paid once per planted
//                        edit. '' (the default): they use testCommand. Merges,
//                        repairs and the gate always use testCommand.
//   pluginRoot           the installed plugin's directory (for sddcheck.py)
//   chunks               null to plan, else [{id, title, acs, interface, paths,
//                        dependsOn, done}]
//   maxAttempts          repair rounds allowed per chunk, kill rounds per
//                        sabotage survivor, and repair rounds per confirmed
//                        review finding (default 3)
//   maxReviewRounds      cold-review rounds allowed (default 3)
//
// Returns:
//   {status: 'built' | 'blocked',
//    head,                              the feature-branch tip the run ended at
//    blocked: null | {kind: 'spec' | 'attempts' | 'agent-died' | 'integrity',
//                     where, detail, rewound},
//    chunks: [{id, attempts}],          one entry per chunk this run worked on
//    sabotage: [{id, chunk, behaviour, outcome, reason}],
//                                       ledger entries of the chunks this run
//                                       closed, plus, on a block, those of the
//                                       unfinished chunk
//    survivors: [{id, chunk, behaviour, outcome, reason}],
//                                       the closed chunks' entries still
//                                       `survived` (no kill round caught them;
//                                       recorded in sabotage.json, where gate
//                                       check 4 fails on them)
//    unfinishedSurvivors: [...],        on a block, the unfinished chunk's
//                                       survivors: rewound with the chunk and
//                                       never recorded; for information only,
//                                       as the chunk is rebuilt on the next run
//    crashed,                           edits that only crashed the suite
//                                       before any test ran; not in `sabotage`
//    review: {rounds, confirmed, dropped, unverified, advisory}}
//                                       rounds run, and the findings of each
//                                       kind as {id, kind, chunk, claim, behaviour}
//
// The feature-branch tip. A worktree agent does not start at the session's
// commit (it starts at the remote default branch), so every worktree agent is
// told to `git reset --hard` to an explicit target first. Agents that commit on
// the feature branch (plan, merge, suite, replan, close, rewind) run without isolation in the
// session's checkout and each returns the new tip as `head`; the latest one is
// the tip from then on. Of those, only `replan` and `rewind` are told to
// reset: each rewinds the feature branch to the tip before the chunk's merges.
//
// A blocked run leaves the feature branch at the last point no unfinished
// chunk had touched: when the block comes after the chunk's first merge was
// attempted, `rewind:<C>` resets the branch to that chunk's `preMerge` before
// the script returns (`blocked.rewound` says whether it happened). A review
// finding is landed the same way: a block after its first `suite` merge
// rewinds (`rewind:<id>`) to the tip before that finding's merges.
// ---------------------------------------------------------------------------

const input = args ?? {}
for (const key of ['feature', 'base', 'head', 'testCommand', 'pluginRoot']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`build: args.${key} is required`)
  }
}
const FOCUSED = input.focusedTestCommand ?? ''
if (typeof FOCUSED !== 'string' || (FOCUSED !== '' && !FOCUSED.includes('{files}'))) {
  throw new Error('build: args.focusedTestCommand must contain {files}')
}
const FEATURE = input.feature
const MAX_ATTEMPTS = input.maxAttempts ?? 3
const MAX_REVIEW_ROUNDS = input.maxReviewRounds ?? 3

// The feature-branch tip; replaced by every `head` a committing agent returns.
let tip = input.head

// One {id, attempts} per chunk worked on, in the order work began; it is
// returned on a block too, so the operator sees how far each chunk got.
const chunkLog = []

// --- Schemas ----------------------------------------------------------------

const CHUNK = {
  type: 'object',
  properties: {
    id: {type: 'string'},
    title: {type: 'string'},
    acs: {type: 'array', items: {type: 'string'}},
    interface: {type: 'string'},
    paths: {type: 'array', items: {type: 'string'}},
    dependsOn: {type: 'array', items: {type: 'string'}},
    done: {type: 'boolean'},
  },
  required: ['id', 'title', 'acs', 'interface', 'paths', 'dependsOn', 'done'],
}
const PLAN = {
  type: 'object',
  properties: {chunks: {type: 'array', items: CHUNK}, head: {type: 'string'}},
  required: ['chunks', 'head'],
}
// What a worktree agent reports. `aborted: true` means it stopped without
// doing the job for a reason the run cannot repair (a conflict in a test path,
// the implementation in a test writer's tree); `reason` says why.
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
const MERGE = {
  type: 'object',
  properties: {
    integrityViolations: {type: 'array', items: {type: 'string'}},
    testsPass: {type: 'boolean'},
    failures: {
      type: 'array',
      items: {
        type: 'object',
        properties: {test: {type: 'string'}, message: {type: 'string'}},
        required: ['test', 'message'],
      },
    },
    // A merge resolves nothing: on a conflict it aborts that merge and reports
    // which branch it was merging ('tests' or 'impl') and the paths.
    conflict: {type: 'boolean'},
    conflictPaths: {type: 'array', items: {type: 'string'}},
    conflictBranch: {type: 'string', enum: ['', 'tests', 'impl']},
    // The sha of the chunk's tests branch at merge time: a test repair is
    // reset to it and its branch is checked from it.
    testsHead: {type: 'string'},
    head: {type: 'string'},
  },
  required: ['integrityViolations', 'testsPass', 'failures', 'conflict', 'conflictPaths', 'conflictBranch', 'testsHead', 'head'],
}
const ARBITER = {
  type: 'object',
  properties: {
    rulings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          test: {type: 'string'},
          ruling: {type: 'string', enum: ['code', 'test', 'plan', 'spec']},
          citation: {type: 'string'},
          behaviour: {type: 'string'},
        },
        required: ['test', 'ruling', 'citation', 'behaviour'],
      },
    },
  },
  required: ['rulings'],
}
const REPLAN = {
  type: 'object',
  properties: {chunk: CHUNK, head: {type: 'string'}},
  required: ['chunk', 'head'],
}
// What close and rewind report: the new tip.
const HEAD = {
  type: 'object',
  properties: {head: {type: 'string'}},
  required: ['head'],
}
// The saboteur's report. Edit ids are assigned by the script (`<C>-<n>`, in
// report order, counting only edits that ran the tests), not by the agent. A
// baseline that does not pass makes every edit's result meaningless, so the run
// never records edits from such a report. As in baseline.js, an edit that only
// crashed the suite before any test ran (`crashed`) shows nothing about
// behaviour: it is neither caught nor a survivor, and is counted, not recorded.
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
const CLASSIFY = {
  type: 'object',
  properties: {
    rulings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {id: {type: 'string'}, equivalent: {type: 'boolean'}, reason: {type: 'string'}},
        required: ['id', 'equivalent', 'reason'],
      },
    },
  },
  required: ['rulings'],
}
// As for SABOTAGE: a catch on a suite that already fails is no catch.
const VERIFY = {
  type: 'object',
  properties: {baselinePassed: {type: 'boolean'}, caught: {type: 'boolean'}},
  required: ['baselinePassed', 'caught'],
}
// Every chunk's tests-branch sha ('' when the branch does not exist).
const REFS = {
  type: 'object',
  properties: {
    refs: {
      type: 'array',
      items: {
        type: 'object',
        properties: {chunk: {type: 'string'}, sha: {type: 'string'}},
        required: ['chunk', 'sha'],
      },
    },
  },
  required: ['refs'],
}
// Finding ids are assigned by the script (`R<r>-<n>`), not by the reviewer.
const REVIEW = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          kind: {type: 'string', enum: ['behaviour', 'advisory']},
          chunk: {type: 'string'},
          claim: {type: 'string'},
          behaviour: {type: 'string'},
        },
        required: ['kind', 'chunk', 'claim', 'behaviour'],
      },
    },
  },
  required: ['findings'],
}
// The finding runner's report: whether the finding's test was collected and
// executed (`ran`), whether it then failed on the tip, the tests branch it
// merged, and whether that merge conflicted. `fails` means nothing unless `ran`.
const RUN = {
  type: 'object',
  properties: {fails: {type: 'boolean'}, ran: {type: 'boolean'}, branch: {type: 'string'}, conflict: {type: 'boolean'}},
  required: ['fails', 'ran', 'branch', 'conflict'],
}

// --- Blocking ---------------------------------------------------------------

// Thrown anywhere below to end the run; caught once, at the bottom of the
// main flow, and turned into the `blocked` result. Nothing is dispatched after
// it is thrown, because every dispatch below is awaited in sequence (concurrent
// agents are awaited together first, and only then checked).
class Blocked extends Error {
  constructor(kind, where, detail) {
    super(`${kind} at ${where}: ${detail}`)
    this.kind = kind
    this.where = where
    this.detail = detail
  }
}

// The chunk (or review finding) being landed once its first merge has been
// attempted, until it closes: a block while this is set leaves its work on the
// feature branch, so the run rewinds to its `preMerge` before returning.
let landing = null

/** Run one agent; a dead agent (null) or a throwing call blocks the run. */
async function dispatch(label, prompt, opts) {
  let result = null
  let why = 'the agent returned no result'
  try {
    result = await agent(prompt, {label, ...opts})
  } catch (err) {
    // agent() throws for an unsatisfiable schema or an exhausted token target;
    // either way the step did not happen, which is what agent-died means.
    why = `the agent call failed: ${err && err.message ? err.message : err}`
  }
  if (result === null || result === undefined) throw new Blocked('agent-died', label, why)
  return result
}

// --- Waves ------------------------------------------------------------------

/**
 * Group the chunks still to build into waves: every chunk in a wave depends
 * only on chunks that are done or in earlier waves. A duplicate id, an unknown
 * dependency or a cycle blocks the run here, before any agent is dispatched.
 */
function waves(chunks) {
  const known = new Set()
  for (const c of chunks) {
    if (known.has(c.id)) throw new Blocked('integrity', c.id, `chunk id ${c.id} appears more than once`)
    known.add(c.id)
  }
  const done = new Set(chunks.filter((c) => c.done).map((c) => c.id))
  let pending = chunks.filter((c) => !c.done)
  for (const c of pending) {
    for (const dep of c.dependsOn ?? []) {
      if (!known.has(dep)) {
        throw new Blocked('integrity', c.id, `${c.id} depends on unknown chunk ${dep}`)
      }
    }
  }
  const result = []
  while (pending.length > 0) {
    const ready = pending.filter((c) => (c.dependsOn ?? []).every((d) => done.has(d)))
    if (ready.length === 0) {
      // Nothing can start: the remaining chunks wait on each other. Name only
      // the chunks on a cycle, not those merely downstream of one.
      const cycle = onCycle(pending)
      throw new Blocked('integrity', cycle[0], `dependency cycle among ${cycle.join(', ')}`)
    }
    result.push(ready)
    for (const c of ready) done.add(c.id)
    pending = pending.filter((c) => !ready.includes(c))
  }
  return result
}

/** The ids, among `pending`, of chunks that can reach themselves through dependsOn. */
function onCycle(pending) {
  const byId = new Map(pending.map((c) => [c.id, c]))
  const reaches = (from, target, seen) => {
    for (const dep of byId.get(from)?.dependsOn ?? []) {
      if (dep === target) return true
      if (byId.has(dep) && !seen.has(dep)) {
        seen.add(dep)
        if (reaches(dep, target, seen)) return true
      }
    }
    return false
  }
  return pending.map((c) => c.id).filter((id) => reaches(id, id, new Set()))
}

// --- The per-chunk loop -----------------------------------------------------
//
// The integrity rule: every branch is checked against the commit its agent was
// reset to, because only the commits after that are the agent's own work. So
// `implStart` and `testsStart` are kept per chunk: both are the chunk's start
// after a dispatch from the tip; `implStart` becomes the tip a `fix-code` was
// dispatched from; `testsStart` becomes the tests-branch sha the last merge
// reported (`testsHead`), which is also what a `fix-test` or a `kill-test` is
// reset to. Neither is ever taken from the agent being checked.
//
// `preMerge` is the tip immediately before a chunk's first merge (and again
// before the first merge after a replan). Merges run one chunk at a time and a
// chunk runs through to `close` before the next chunk's merge starts, so
// everything after `preMerge` on the feature branch belongs to this chunk
// alone; a replan rewinds the feature branch to it, so the redone chunk starts
// from a tree without its failed work, and a block rewinds to it, so a resumed
// run does the same.
//
// A review finding is landed through the same merge, as a "unit" with the
// same fields as a chunk (`id`, `implStart`, `testsStart`, `testsHead`,
// `preMerge`) plus `branches` and `noun`, which a chunk takes by default.

/**
 * Run worktree agents concurrently. A dead one blocks the run as agent-died,
 * an aborted one as integrity, each with its label.
 */
async function dispatchIsolated(jobs) {
  // `parallel` turns a throwing thunk into null, so a Blocked thrown inside a
  // thunk would be lost: the thunks call agent() directly and the nulls are
  // checked afterwards, in dispatch order, so the first dead label is reported.
  const results = await parallel(
    jobs.map((j) => () =>
      agent(j.prompt, {label: j.label, phase: j.phase ?? 'Build', schema: j.schema, agentType: j.agentType, isolation: 'worktree'}),
    ),
  )
  results.forEach((r, i) => {
    if (r === null || r === undefined) {
      throw new Blocked('agent-died', jobs[i].label, 'the agent returned no result')
    }
  })
  results.forEach((r, i) => {
    if (r.aborted) throw new Blocked('integrity', jobs[i].label, r.reason || 'the agent aborted without a reason')
  })
  return results
}

/**
 * Dispatch the implementer and test writer for every chunk in `group`
 * concurrently, all from the current tip, and record that tip as each chunk's
 * start. Both branches of a chunk therefore descend from its start.
 */
async function dispatchWork(group) {
  for (const c of group) {
    c.start = tip
    c.implStart = tip
    c.testsStart = tip
  }
  await dispatchIsolated(
    group.flatMap((c) => [
      {label: `impl:${c.id}`, prompt: implPrompt(c), agentType: 'sdd:implementer', schema: WORK},
      {label: `tests:${c.id}`, prompt: testsPrompt(c), agentType: 'sdd:test-writer', schema: WORK},
    ]),
  )
}

/**
 * Run a merge of `unit` (a chunk, or a review finding) and adopt the tip it
 * returns. Blocks on any integrity finding, and on a conflict while merging the
 * tests branch: that branch holds only the test writer's tests on top of the
 * commit it was reset to, so a conflict there means another branch touched
 * those test paths.
 */
async function merge(unit, label = `merge:${unit.id}`) {
  const result = await dispatch(label, mergePrompt(unit), {phase: 'Build', schema: MERGE})
  tip = result.head
  unit.testsHead = result.testsHead
  if (result.integrityViolations.length > 0) {
    throw new Blocked('integrity', label, result.integrityViolations.join('\n'))
  }
  // Every later test repair is reset to this sha; without it there is no
  // target, so the merge did not do its job.
  if (result.testsHead === '') {
    throw new Blocked('agent-died', label, `the merge reported no sha for ${branchName(unit, 'tests')}`)
  }
  if (result.conflict && result.conflictBranch !== 'impl') {
    const paths = result.conflictPaths.join(', ')
    throw new Blocked('integrity', label, `conflict merging ${branchName(unit, 'tests')}: ${paths}`)
  }
  // A failing run that names no test (a compile, import or collection error,
  // the likely result of two agents reading one interface differently) still
  // needs a ruling, so it reaches the arbiter as one synthetic failure.
  if (!result.conflict && !result.testsPass && result.failures.length === 0) {
    result.failures = [{test: input.testCommand, message: 'test command failed without naming a test'}]
  }
  return result
}

/**
 * Repair a chunk until its merge `result` is clean and the tests pass, or the
 * attempts run out. Every round counts against the chunk's log `entry`,
 * whichever merge failed (the chunk's first, or one after a kill test), so a
 * chunk's repairs are bounded by `maxAttempts` in total. Returns whether a
 * plan ruling redid the chunk; any failure it cannot settle throws Blocked.
 */
async function settle(chunk, result, entry) {
  let replanned = false
  while (result.conflict || !result.testsPass) {
    // `maxAttempts` counts repair rounds, so the check comes before a round
    // starts: with a limit of 2, two repair rounds run and a third failing
    // merge blocks.
    if (entry.attempts >= MAX_ATTEMPTS) {
      const open = result.conflict
        ? `conflict merging ${branchName(chunk, 'impl')}: ${result.conflictPaths.join(', ')}`
        : result.failures.map((f) => `${f.test}: ${f.message}`).join('\n')
      throw new Blocked('attempts', chunk.id, `still failing after ${entry.attempts} repair rounds:\n${open}`)
    }
    entry.attempts += 1

    // A conflict merging the implementation is a mechanical problem, not a
    // disagreement about the spec: the implementer brings its own work across
    // onto the current tip and resolves it in source files; no arbiter.
    if (result.conflict) {
      log(`${chunk.id}: merge conflict, repair round ${entry.attempts} of ${MAX_ATTEMPTS}`)
      chunk.implStart = tip
      await dispatchIsolated([
        {label: `fix-code:${chunk.id}`, prompt: fixConflictPrompt(chunk, result.conflictPaths), agentType: 'sdd:implementer', schema: WORK},
      ])
      result = await merge(chunk)
      continue
    }

    log(`${chunk.id}: tests fail, repair round ${entry.attempts} of ${MAX_ATTEMPTS}`)
    const arbiterLabel = `arbiter:${chunk.id}`
    const {rulings} = await dispatch(arbiterLabel, arbiterPrompt(chunk, result.failures), {
      phase: 'Build',
      schema: ARBITER,
    })
    // An arbiter that ruled on none of the failing tests (by name) did not do
    // its job; merging the same branches again would only fail the same way.
    const failing = new Set(result.failures.map((f) => f.test))
    if (!rulings.some((r) => failing.has(r.test))) {
      throw new Blocked('agent-died', arbiterLabel, 'the arbiter ruled on none of the failing tests')
    }

    // A spec ruling outranks every other: the spec is the operator's artifact
    // and an unattended run never picks an interpretation of it.
    const spec = rulings.filter((r) => r.ruling === 'spec')
    if (spec.length > 0) {
      const detail = spec.map((r) => `${r.test}: ${r.citation}\nQuestion: ${r.behaviour}`).join('\n\n')
      throw new Blocked('spec', arbiterLabel, detail)
    }

    // A plan ruling outranks code and test rulings: a wrong interface makes
    // both sides' work moot, so the replan agent rewinds the feature branch to
    // `preMerge`, amends plan.md, and the chunk is redone from its head (this
    // round counts as one attempt).
    const plan = rulings.filter((r) => r.ruling === 'plan')
    if (plan.length > 0) {
      const amended = await dispatch(`replan:${chunk.id}`, replanPrompt(chunk, plan), {phase: 'Build', schema: REPLAN})
      tip = amended.head
      // Keep the id and the attempt count; the amended fields replace the old.
      // Waves were fixed before the build began, so a changed dependsOn is not
      // re-scheduled; the replan prompt forbids changing it.
      Object.assign(chunk, amended.chunk, {id: chunk.id})
      // The amended plan commit is now the base this chunk's work sits on, so
      // a later replan or a block rewinds to it rather than discarding the
      // amendment.
      chunk.preMerge = tip
      replanned = true
      await dispatchWork([chunk])
      result = await merge(chunk)
      continue
    }

    // Code and test repairs touch different branches from different bases, so
    // they run concurrently.
    const code = rulings.filter((r) => r.ruling === 'code')
    const test = rulings.filter((r) => r.ruling === 'test')
    const jobs = []
    if (code.length > 0) {
      chunk.implStart = tip
      jobs.push({label: `fix-code:${chunk.id}`, prompt: fixCodePrompt(chunk, code, result.failures), agentType: 'sdd:implementer', schema: WORK})
    }
    if (test.length > 0) {
      chunk.testsStart = chunk.testsHead
      jobs.push({label: `fix-test:${chunk.id}`, prompt: fixTestPrompt(chunk, test), agentType: 'sdd:test-writer', schema: WORK})
    }
    await dispatchIsolated(jobs)
    result = await merge(chunk)
  }
  return replanned
}

/**
 * Land one chunk whose implementer and test writer have run: merge and repair
 * until the tests pass, run its sabotage check, then close it with its ledger
 * entries. Returns nothing; any failure it cannot settle throws Blocked.
 */
async function land(chunk) {
  const entry = {id: chunk.id, attempts: 0}
  chunkLog.push(entry)
  chunk.preMerge = tip
  landing = chunk
  await settle(chunk, await merge(chunk), entry)
  // A plan ruling during the check redoes the chunk, discarding the code the
  // check was about, so the check starts again on the new code. Each redo
  // costs the chunk one repair round, so this loop ends.
  let entries = await sabotage(chunk, entry)
  while (entries === null) entries = await sabotage(chunk, entry)
  const closed = await dispatch(`close:${chunk.id}`, closePrompt(chunk, entries), {phase: 'Build', schema: HEAD})
  tip = closed.head
  ledger.push(...entries)
  crashed += chunk.crashed
  landing = null // closed: nothing of this chunk is left to undo
}

// --- Sabotage ---------------------------------------------------------------

/**
 * The sabotage check of one merged chunk whose tests pass. Returns the chunk's
 * ledger entries, or null when a plan ruling redid the chunk while a kill test
 * was being merged (the caller runs the check again). The entries are also
 * kept on `chunk.ledger`, so a blocked run can still report them.
 */
async function sabotage(chunk, entry) {
  const label = `sabotage:${chunk.id}`
  chunk.ledger = []
  const [report] = await dispatchIsolated([
    {label, prompt: sabotagePrompt(chunk), agentType: 'sdd:saboteur', schema: SABOTAGE, phase: 'Sabotage'},
  ])
  if (!report.baselinePassed) {
    throw new Blocked('integrity', label, `the test command fails on the merged chunk before any edit:\n${report.baselineOutput}`)
  }
  // The gate rejects an empty ledger, and a chunk with no source change for
  // the saboteur to edit should not exist as a chunk.
  if (report.edits.length === 0) throw new Blocked('integrity', label, 'saboteur planted no edits')
  const ran = report.edits.filter((e) => !e.crashed)
  chunk.crashed = report.edits.length - ran.length
  // Edits that all crashed measured nothing: 0 survivors must not read as tests
  // that bite (baseline.js's 'nothing-measured').
  if (ran.length === 0) {
    throw new Blocked('integrity', label, `no planted edit ran the tests: all ${chunk.crashed} crashed the suite before any test ran`)
  }

  const entries = ran.map((e, i) => ({
    id: `${chunk.id}-${i + 1}`,
    chunk: chunk.id,
    behaviour: e.behaviour,
    outcome: e.caught ? 'caught' : 'survived',
    reason: '',
  }))
  chunk.ledger = entries
  const survivors = entries.filter((e) => e.outcome === 'survived')
  if (survivors.length === 0) return entries

  // Every survivor still open when a block ends the run says why, for the report.
  let rulings
  try {
    ;({rulings} = await dispatch(`classify:${chunk.id}`, classifyPrompt(chunk, survivors), {phase: 'Sabotage', schema: CLASSIFY}))
  } catch (err) {
    for (const e of survivors) e.reason = 'not attempted: the run stopped before any kill'
    throw err
  }
  // Only an equivalent ruling with a reason settles a survivor (the gate keeps
  // a reasonless one open); a survivor without a ruling stays real.
  for (const r of rulings) {
    const e = survivors.find((s) => s.id === r.id)
    if (e && r.equivalent && r.reason.trim() !== '') {
      e.outcome = 'equivalent'
      e.reason = r.reason
    }
  }

  // Each kill round merges onto the feature branch, so survivors go one at a time.
  const real = survivors.filter((e) => e.outcome === 'survived')
  for (const [i, e] of real.entries()) {
    let killed
    try {
      killed = await kill(chunk, e, entry)
    } catch (err) {
      // A block from something else (a dead agent, an integrity finding, a
      // chunk out of repair rounds) still ends the run and rewinds the chunk.
      e.reason = 'kill interrupted by a block'
      for (const rest of real.slice(i + 1)) rest.reason = `not attempted: the run stopped at ${e.id}`
      throw err
    }
    if (killed === null) return null
    if (killed) {
      e.outcome = 'test-added'
      continue
    }
    // Out of kill rounds: recorded `survived`, not a block (decision after the
    // final review). The chunk closes with it in the ledger, and gate check 4
    // fails on it until the operator settles it: they commit a test that
    // catches it and set the entry `test-added`, or mark it `equivalent` with a
    // reason, then re-run the gate (no re-run of this workflow revisits it).
    // Blocking here would rewind the chunk and discard the entry, leaving the
    // operator nothing to mark.
    e.reason = `no test caught it in ${MAX_ATTEMPTS} kill rounds`
    log(`${e.id} survived ${MAX_ATTEMPTS} kill rounds; recorded as survived`)
  }
  return entries
}

/**
 * Kill one surviving edit: a blind test from the chunk's tests sha, merged
 * like any test repair, then the edit planted again on the new tip. Returns
 * true once the re-planted edit is caught, false after `maxAttempts` rounds,
 * or null when a plan ruling redid the chunk during a merge.
 */
async function kill(chunk, e, entry) {
  // Kill tests never share a reset sha: survivors are killed one at a time and
  // every round starts from the tests sha the previous merge reported, which
  // already holds every earlier kill test. Two kill-test branches therefore
  // never diverge from one commit, and cannot conflict with each other.
  const suffix = `${chunk.id}:${e.id}`
  for (let round = 1; round <= MAX_ATTEMPTS; round++) {
    chunk.testsStart = chunk.testsHead
    await dispatchIsolated([
      {label: `kill-test:${suffix}`, prompt: killTestPrompt(chunk, e, round), agentType: 'sdd:test-writer', schema: WORK, phase: 'Sabotage'},
    ])
    if (await settle(chunk, await merge(chunk), entry)) return null
    const label = `verify-kill:${suffix}`
    const [check] = await dispatchIsolated([
      {label, prompt: verifyKillPrompt(chunk, e), agentType: 'sdd:saboteur', schema: VERIFY, phase: 'Sabotage'},
    ])
    if (!check.baselinePassed) {
      throw new Blocked('integrity', label, 'the test command fails on the clean tree before the edit is planted again')
    }
    if (check.caught) return true
  }
  return false
}

// --- Review -----------------------------------------------------------------
//
// Known limit: the tests and fixes the review lands are not given a sabotage
// check of their own. They are subject to the gate like every other change
// (the full suite, criterion coverage and test integrity), but no second
// saboteur pass checks that the review's new tests bite.

/** Run one agent, returning null when it died or its call threw. */
async function attempt(label, prompt, opts) {
  try {
    return (await agent(prompt, {label, ...opts})) ?? null
  } catch {
    return null
  }
}

/**
 * The cold review loop over the whole feature. Rounds run until one confirms
 * nothing; a round at the limit that still confirms a finding blocks. Fills
 * `reviewLog` as it goes, so a blocked run reports the review so far.
 */
async function review(chunks) {
  phase('Review')
  const {refs} = await dispatch('refs', refsPrompt(chunks), {phase: 'Review', schema: REFS})
  const testsShas = new Map(refs.filter((r) => r.sha !== '').map((r) => [r.chunk, r.sha]))
  for (let round = 1; ; round++) {
    reviewLog.rounds = round
    const {findings} = await dispatch(`review:${round}`, reviewPrompt(round), {
      phase: 'Review',
      schema: REVIEW,
      agentType: 'sdd:reviewer',
      effort: 'high',
    })
    const numbered = findings.map((f, i) => ({id: `R${round}-${i + 1}`, kind: f.kind, chunk: f.chunk, claim: f.claim, behaviour: f.behaviour}))
    // Advisory findings go to the operator and are never acted on.
    reviewLog.advisory.push(...numbered.filter((f) => f.kind === 'advisory'))
    const tested = await testFindings(numbered.filter((f) => f.kind === 'behaviour'), testsShas)
    // A finding whose test never loaded is unverified: not fixed, and, like a
    // dropped one, neither keeps the review going nor may be raised again.
    reviewLog.unverified.push(...tested.filter((t) => !t.ran).map((t) => t.finding))
    reviewLog.dropped.push(...tested.filter((t) => t.ran && !t.fails).map((t) => t.finding))
    const confirmed = tested.filter((t) => t.fails)
    reviewLog.confirmed.push(...confirmed.map((t) => t.finding))
    if (confirmed.length === 0) return
    // Each landing merges onto the feature branch, so findings go one at a time.
    for (const t of confirmed) await landFinding(t, round)
    if (round >= MAX_REVIEW_ROUNDS) {
      const open = confirmed.map((t) => `${t.finding.id}: ${t.finding.claim}`).join('\n')
      throw new Blocked('attempts', 'review', `review round ${round} of ${MAX_REVIEW_ROUNDS} still confirmed findings; their fixes are merged, but no round is left to review the result:\n${open}`)
    }
  }
}

/**
 * Turn each behavioural finding into a test from a tree without the code it
 * concerns, and run that test on the tip. A test that did not load is written
 * once more, told only that it did not load. Returns [{finding, testsStart,
 * ran, fails}] in finding order. A dead or aborted agent blocks once every
 * finding's pipeline has finished, for the first finding (in order) that had one.
 */
async function testFindings(findings, testsShas) {
  // Both return a Blocked value instead of throwing: `pipeline` turns a throw
  // into null, so the throw happens after the pipeline.
  const write = async (f, testsStart, retry) => {
    const label = `finding-test:${f.id}`
    const work = await attempt(label, findingTestPrompt(f, testsStart, retry), {
      phase: 'Review',
      schema: WORK,
      agentType: 'sdd:test-writer',
      isolation: 'worktree',
    })
    if (work === null) return new Blocked('agent-died', label, 'the agent returned no result')
    if (work.aborted) return new Blocked('integrity', label, work.reason || 'the agent aborted without a reason')
    return null
  }
  const run = async (f) => {
    const label = `finding-run:${f.id}`
    const result = await attempt(label, findingRunPrompt(f), {phase: 'Review', schema: RUN, isolation: 'worktree'})
    if (result === null) return new Blocked('agent-died', label, 'the agent returned no result')
    if (result.conflict) return new Blocked('integrity', label, `merging ${findingBranch(f, 'tests')} onto ${tip} conflicted`)
    return result
  }
  const outcomes = await pipeline(
    findings,
    async (f) => {
      // The named chunk's tests sha holds nothing of its implementation; an
      // unknown chunk or a missing branch falls back to the base, which holds
      // nothing of the feature.
      const testsStart = testsShas.get(f.chunk) || input.base
      return {finding: f, testsStart, blocked: await write(f, testsStart, false)}
    },
    async (prev) => {
      if (prev.blocked) return prev
      let result = await run(prev.finding)
      // A test that never ran says nothing about the code, so it neither
      // drops nor confirms the finding: it gets one more try.
      if (!(result instanceof Blocked) && !result.ran) {
        const blocked = await write(prev.finding, prev.testsStart, true)
        if (blocked) return {...prev, blocked}
        result = await run(prev.finding)
      }
      if (result instanceof Blocked) return {...prev, blocked: result}
      return {...prev, ran: result.ran, fails: result.ran && result.fails}
    },
  )
  outcomes.forEach((o, i) => {
    if (o === null) throw new Blocked('agent-died', `finding-test:${findings[i].id}`, 'the finding pipeline failed')
    if (o.blocked) throw o.blocked
  })
  return outcomes
}

/**
 * Land one confirmed finding: the implementer fixes it from the tip, then
 * `suite:<r>:<id>` checks and merges the finding's tests and fix branches and
 * runs the whole test command; a failing suite goes back to the implementer,
 * up to `maxAttempts` repair rounds.
 */
async function landFinding(t, round) {
  const f = t.finding
  const unit = {
    id: f.id,
    noun: `review finding ${f.id}`,
    branches: {tests: findingBranch(f, 'tests'), impl: findingBranch(f, 'fix')},
    testsStart: t.testsStart,
    implStart: tip,
    preMerge: tip,
  }
  const label = `suite:${round}:${f.id}`
  const fix = async (failed) => {
    unit.implStart = tip
    await dispatchIsolated([
      {label: `finding-fix:${f.id}`, prompt: findingFixPrompt(f, unit, failed), agentType: 'sdd:implementer', schema: WORK, phase: 'Review'},
    ])
  }
  await fix(null)
  landing = unit // from the first merge on, a block rewinds to `preMerge`
  let result = await merge(unit, label)
  let repairs = 0
  while (result.conflict || !result.testsPass) {
    if (repairs >= MAX_ATTEMPTS) {
      const open = result.conflict
        ? `conflict merging ${branchName(unit, 'impl')}: ${result.conflictPaths.join(', ')}`
        : result.failures.map((x) => `${x.test}: ${x.message}`).join('\n')
      throw new Blocked('attempts', 'review', `${f.id} still failing after ${repairs} repair rounds:\n${open}`)
    }
    repairs += 1
    log(`${f.id}: suite fails, repair round ${repairs} of ${MAX_ATTEMPTS}`)
    await fix(result)
    result = await merge(unit, label)
  }
  landing = null
}

/**
 * After a block, rewind the feature branch past the unfinished unit's work.
 * Returns whether it was rewound; a dead rewind agent does not raise a second
 * block, it adds the command to `block.detail` for the operator to run.
 */
async function rewind(block) {
  if (landing === null) return false // nothing merged for an unfinished unit
  const unit = landing
  const result = await attempt(`rewind:${unit.id}`, rewindPrompt(unit), {phase: 'Build', schema: HEAD})
  const command = `git reset --hard ${unit.preMerge}`
  if (result === null) {
    block.detail += `\nThe feature branch still holds ${noun(unit)}'s unfinished work; rewind it with: ${command}`
    return false
  }
  // A rewind that ended anywhere but the sha it was given did not do its job;
  // the tip stays the last one trusted, and the operator gets the command.
  if (result.head !== unit.preMerge) {
    block.detail += `\nThe rewind reported the feature branch at ${result.head}, not ${unit.preMerge}; check it and rewind it with: ${command}`
    return false
  }
  tip = result.head
  return true
}

// --- Main flow --------------------------------------------------------------

// The sabotage ledger entries of every chunk this run closed.
const ledger = []
// Edits of those chunks that crashed the suite before any test ran.
let crashed = 0
/** The entries still `survived` among `entries`, for the report to list. */
const survivorsOf = (entries) => entries.filter((e) => e.outcome === 'survived')
// The review's counts and findings, filled in as the review runs.
const reviewLog = {rounds: 0, confirmed: [], dropped: [], unverified: [], advisory: []}

try {
  phase('Plan')
  let chunks = input.chunks
  if (chunks === null || chunks === undefined) {
    const planned = await dispatch('plan', planPrompt(), {phase: 'Plan', schema: PLAN})
    chunks = planned.chunks
    tip = planned.head
  }
  // Copies, so the bookkeeping fields added below never touch the caller's args.
  chunks = chunks.map((c) => ({...c, dependsOn: [...(c.dependsOn ?? [])]}))
  const schedule = waves(chunks)

  // A resumed run whose chunks are all done has an empty schedule and goes
  // straight to the review.
  phase('Build')
  for (const group of schedule) {
    log(`wave: ${group.map((c) => c.id).join(', ')}`)
    await dispatchWork(group)
    // Merges run one chunk at a time: each starts from wherever the previous
    // one left the tip, so no two agents commit on the feature branch at once.
    for (const chunk of group) await land(chunk)
  }

  await review(chunks)
  return {status: 'built', head: tip, blocked: null, chunks: chunkLog, sabotage: ledger, survivors: survivorsOf(ledger), unfinishedSurvivors: [], crashed, review: reviewLog}
} catch (err) {
  if (!(err instanceof Blocked)) throw err // a bug in this script: fail loudly
  log(`blocked (${err.kind}) at ${err.where}`)
  // Read before the rewind: the unfinished unit is what `landing` names.
  const unfinished = landing?.ledger ?? []
  const unfinishedCrashed = landing?.crashed ?? 0
  const rewound = await rewind(err)
  // The unfinished chunk's entries too, so the report can show what survived.
  const sabotage = [...ledger, ...unfinished]
  return {
    status: 'blocked',
    head: tip,
    blocked: {kind: err.kind, where: err.where, detail: err.detail, rewound},
    chunks: chunkLog,
    sabotage,
    // Recorded survivors are in sabotage.json; the unfinished chunk's were
    // rewound with it and never written, so they are reported apart.
    survivors: survivorsOf(ledger),
    unfinishedSurvivors: survivorsOf(unfinished),
    crashed: crashed + unfinishedCrashed,
    review: reviewLog,
  }
}

// ---------------------------------------------------------------------------
// Prompts, one per agent label. Each names the exact commands the agent must
// run. The agent files carry each role's standing rules; these prompts carry
// only what is particular to this job.
// ---------------------------------------------------------------------------

function specPath() {
  return `docs/sdd/${FEATURE}/spec.md`
}

function planPath() {
  return `docs/sdd/${FEATURE}/plan.md`
}

/** A unit's `impl` or `tests` branch; a chunk's are `sdd/<feature>/<C>/<kind>`. */
function branchName(unit, kind) {
  return unit.branches?.[kind] ?? `sdd/${FEATURE}/${unit.id}/${kind}`
}

/** A review finding's `tests` or `fix` branch. */
function findingBranch(finding, kind) {
  return `sdd/${FEATURE}/review/${finding.id}/${kind}`
}

/** What a unit is called in a prompt: "chunk C1" or "review finding R1-1". */
function noun(unit) {
  return unit.noun ?? `chunk ${unit.id}`
}

/** A review finding as the reviewer stated it, for agents that may see it. */
function describeFinding(finding) {
  return `Claim: ${finding.claim}\nBehaviour: ${finding.behaviour}`
}

/** How a worktree agent stops when it cannot do the job within its role. */
function abortNote() {
  return 'If you cannot do this job without breaking your role\'s rules, commit and publish nothing and return `aborted: true` with the reason in `reason`. Otherwise return `aborted: false` and an empty `reason`.'
}

/**
 * The commands every worktree agent runs first (design §12, decision 1). The
 * write-guard hook reads both refs: `sdd-start` says which tests existed when
 * the agent began, `sdd-base` which existed before the feature, so a test the
 * implementer added in an earlier job stays its own to change.
 */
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

/**
 * How an agent committing on the feature branch leaves the tree. Other agents'
 * worktrees live under .claude/worktrees/ inside the repository and may
 * persist; an agent told to tidy whatever it finds would commit or delete them.
 */
function ownFilesNote() {
  return 'Then run `git status --porcelain`. Commit or remove only files you created in this job; never touch anything under `.claude/worktrees/` (other agents\' worktrees), and leave any other file you did not create as it is, naming it in your report.'
}

/** The chunk as the plan states it. */
function describeChunk(chunk) {
  return [
    `Chunk ${chunk.id} — ${chunk.title}`,
    `  Acceptance criteria: ${chunk.acs.join(', ')}`,
    `  Interface: ${chunk.interface}`,
    `  Paths (advisory): ${chunk.paths.join(', ')}`,
  ].join('\n')
}

/** Arbiter rulings as citation and behaviour only, never a trace or source. */
function describeRulings(rulings) {
  return rulings
    .map((r, i) => `${i + 1}. Spec: ${r.citation}\n   Behaviour: ${r.behaviour}`)
    .join('\n')
}

function planPrompt() {
  return `You are planning the build of the sdd feature \`${FEATURE}\`. You work in the session's checkout, on the feature branch; do not switch branches, push, or edit ${specPath()}.

Read the approved spec at ${specPath()} and the codebase, then write ${planPath()} in exactly this format:

    ---
    feature: ${FEATURE}
    spec_sha256: <the output of: python3 "${input.pluginRoot}/tools/sddcheck.py" spec-hash ${FEATURE}>
    base: ${input.base}
    ---

    - [ ] **C1** — <title>
      AC: AC-${FEATURE}-1, AC-${FEATURE}-2
      Interface: <the public signatures this chunk exposes>
      Paths: <files this chunk is expected to touch>
      Depends on: <chunk ids, or none>

One \`- [ ] **C<n>**\` line per chunk, numbered from C1, each followed by its four indented lines.

- Every acceptance criterion in the spec is covered by at least one chunk; each chunk names the criteria it covers.
- \`Interface:\` fixes the public names and signatures the chunk exposes. An implementer and a test writer will work from it separately, neither seeing the other's work, so it must be exact enough for both.
- \`Paths:\` is advisory. \`Depends on:\` names only earlier chunks whose interface this one uses; chunks with no dependency between them are built in parallel, so do not chain them needlessly.
- If the project has no test runner that \`${input.testCommand}\` can run, the first chunk sets one up.

Commit plan.md alone with the subject \`chore(${FEATURE}): plan\`. Leave the working tree clean.

Return \`chunks\` in plan order, each as {id, title, acs, interface, paths, dependsOn, done: false}, and \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

function implPrompt(chunk) {
  return `${resetTo(chunk.start)}
Implement this chunk of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}):

${describeChunk(chunk)}

Test command: \`${input.testCommand}\`. Commit your work with a subject starting \`feat(${FEATURE}):\`, then publish it with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, the files you changed, the test command's last lines and exit status, and anything in the spec or plan you found wrong or ambiguous.

${abortNote()}`
}

function testsPrompt(chunk) {
  return `${resetTo(chunk.start)}
Write the tests for this chunk of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}):

${describeChunk(chunk)}

Your tree holds everything before this chunk and none of its implementation. Commit with a subject starting \`test(${FEATURE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha, each test with the criterion it covers, criteria you could not test and why, and any existing test you changed.

${abortNote()}`
}

function mergePrompt(chunk) {
  // --feature and --base apply the gate's history rules per branch (a test from
  // before the feature changed without a listed behaviour change; a test the
  // implementer owns), so a breach is caught here, while it can still be repaired.
  const check = (role, start, kind) =>
    `    python3 "${input.pluginRoot}/tools/sddcheck.py" test-integrity --role ${role} --start ${start} --head ${branchName(chunk, kind)} --feature ${FEATURE} --base ${input.base}`
  return `You merge ${noun(chunk)} of the sdd feature \`${FEATURE}\` onto the feature branch. You work in the session's checkout, on the feature branch, from the repository root; do not switch branches or push, and never edit a test file.

1. Check both branches first, from the repository root:

${check('implementer', chunk.implStart, 'impl')}
${check('test-writer', chunk.testsStart, 'tests')}

   Also record \`testsHead\`: the output of \`git rev-parse ${branchName(chunk, 'tests')}\`.

   Put every line either command prints in \`integrityViolations\`. If either exits non-zero without printing a finding (a usage or configuration error), put its error message there instead. If \`integrityViolations\` is not empty, stop here: merge nothing and report.

2. Merge both branches, tests first, one command at a time:

    git merge --no-ff -m "chore(${FEATURE}): merge ${chunk.id} tests" ${branchName(chunk, 'tests')}
    git merge --no-ff -m "chore(${FEATURE}): merge ${chunk.id} implementation" ${branchName(chunk, 'impl')}

   A branch already contained in HEAD reports "Already up to date"; that is fine. You resolve nothing, in any file. If a merge stops on a conflict, list the conflicting paths (\`git diff --name-only --diff-filter=U\`), then run \`git merge --abort\` and stop: do not run the other merge or the tests. Report \`conflict: true\`, the paths in \`conflictPaths\`, \`conflictBranch\` as \`tests\` or \`impl\` for the branch whose merge conflicted, \`testsPass: false\` and empty \`failures\`. Without a conflict, report \`conflict: false\`, empty \`conflictPaths\` and an empty \`conflictBranch\`.

3. Run the whole test command from the repository root:

    ${input.testCommand}

   \`testsPass\` is true only if it exits 0. List each failing test in \`failures\` with its failure message. If it fails with no identifiable failing test (a compile, import or collection error), report one failure whose \`test\` is \`${input.testCommand}\` and whose \`message\` is the last lines of its output.

${ownFilesNote()} Return \`head\`: the output of \`git rev-parse HEAD\` when you finish.`
}

function arbiterPrompt(chunk, failures) {
  const list = failures.map((f, i) => `${i + 1}. ${f.test}\n   ${f.message}`).join('\n')
  return `You are the arbiter for chunk ${chunk.id} of the sdd feature \`${FEATURE}\`. Its tests and implementation were written separately from the same spec and plan, and after merging these tests fail:

${list}

${describeChunk(chunk)}

Read the spec (${specPath()}), the plan (${planPath()}), the failing tests and the code in the session's checkout. Change nothing: no edits, no commits, no branch switches.

For each failing test, give exactly one ruling:
- \`code\`: the code departs from the spec. The implementer will fix the code.
- \`test\`: the test departs from the spec. The test writer will fix the test, given only your citation and behaviour.
- \`plan\`: the planned interface is wrong, so the spec cannot be met through it. The plan will be amended and the chunk redone.
- \`spec\`: the spec is silent or ambiguous here. The run stops and the operator is asked; never pick an interpretation yourself.

For \`code\` and \`test\`, \`citation\` is the spec text that decides the case, quoted, and \`behaviour\` states the input, the result the spec requires and the result actually produced, written so that someone who has not seen the implementation can act on it. Never put a stack trace or a source excerpt in either field.
For \`plan\`, \`citation\` is the plan's line that is wrong and \`behaviour\` says what the interface must be instead and why.
For \`spec\`, \`citation\` is the spec passage that is silent or ambiguous and \`behaviour\` is the question the operator must answer.`
}

function fixCodePrompt(chunk, rulings, failures) {
  const names = new Set(rulings.map((r) => r.test))
  const messages = failures
    .filter((f) => names.has(f.test))
    .map((f) => `- ${f.test}: ${f.message}`)
    .join('\n')
  return `${resetTo(tip)}
Repair the implementation of chunk ${chunk.id} of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). Your tree is the feature branch with the chunk's code and tests merged. The arbiter ruled that the code departs from the spec here:

${describeRulings(rulings)}

The failing tests reported:
${messages}

Make the spec's behaviour hold in the code; never change a test. Test command: \`${input.testCommand}\`. Commit with a subject starting \`fix(${FEATURE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, the files you changed, and the test command's last lines and exit status.

${abortNote()}`
}

function fixTestPrompt(chunk, rulings) {
  return `${resetTo(chunk.testsHead)}
Repair the tests of chunk ${chunk.id} of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). Your tree is this chunk's tests branch, without its implementation. An arbiter found that a test departs from the spec:

${describeRulings(rulings)}

Make the tests pin the behaviour the spec requires for these inputs. Commit with a subject starting \`test(${FEATURE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha and each test you changed or added.

${abortNote()}`
}

function fixConflictPrompt(chunk, paths) {
  return `${resetTo(tip)}
Your tree is the feature branch of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). Merging your implementation of chunk ${chunk.id} onto it conflicted in:

${paths.map((p) => `- ${p}`).join('\n')}

Your earlier branch conflicts with the tip: this is the one job in which your role lets you merge. Bring your own earlier work across onto this tree (cherry-picking your own commits is equally fine):

    git merge ${branchName(chunk, 'impl')}

Resolve the conflicts in source files only, keeping both sides' intent. Never edit a test file: if a conflict is in a test path, run \`git merge --abort\` and return \`aborted: true\` naming the path. Run \`${input.testCommand}\`, then commit the merge with a subject starting \`fix(${FEATURE}):\` and publish with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, how you resolved each conflict, and the test command's last lines and exit status.

${abortNote()}`
}

function replanPrompt(chunk, rulings) {
  // The one agent outside a worktree that is told to reset: it rewinds the
  // feature branch to the tip before this chunk's merges (see `preMerge`),
  // which discards only this chunk's failed work.
  return `You work in the session's checkout, on the feature branch; do not switch branches, push, or edit ${specPath()}. First, discard chunk ${chunk.id}'s failed merges from the feature branch by running exactly:

    git reset --hard ${chunk.preMerge}

The planned interface of chunk ${chunk.id} of the sdd feature \`${FEATURE}\` is wrong. The arbiter ruled:

${describeRulings(rulings)}

${describeChunk(chunk)}

Then amend this chunk's entry in ${planPath()} so the spec can be met through its interface. Change only this chunk: keep its id, its acceptance criteria and its \`Depends on:\` line, and leave its checkbox unticked. Commit plan.md alone with the subject \`chore(${FEATURE}): amend plan for ${chunk.id}\`. Leave the working tree clean.

Return \`chunk\`: the amended chunk as {id, title, acs, interface, paths, dependsOn, done: false}, and \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

function rewindPrompt(unit) {
  // Non-isolated and told to reset, like replan: it discards only the work of
  // the chunk or finding being landed, which is everything after its preMerge.
  return `The build of the sdd feature \`${FEATURE}\` has stopped while ${noun(unit)} was unfinished. You work in the session's checkout, on the feature branch; do not switch branches or push. Discard its unfinished work by running exactly:

    git reset --hard ${unit.preMerge}

Return \`head\`: the output of \`git rev-parse HEAD\` afterwards.`
}

/**
 * The close prompt. `entries` are this chunk's sabotage ledger entries; they
 * are recorded in the same commit as the tick. They replace any entries an
 * earlier, unfinished attempt at this chunk left in the ledger.
 */
function closePrompt(chunk, entries) {
  return `Close chunk ${chunk.id} of the sdd feature \`${FEATURE}\`. You work in the session's checkout, on the feature branch; do not switch branches or push.

In ${planPath()}, change the line \`- [ ] **${chunk.id}**\` to \`- [x] **${chunk.id}**\` and change nothing else in the file.

In docs/sdd/${FEATURE}/sabotage.json (create it as {"entries": []} if it does not exist), remove every entry of the \`entries\` array whose \`"chunk"\` is \`"${chunk.id}"\`, keep all other entries as they are, and append these:

${JSON.stringify(entries, null, 2)}

Commit both files together with the subject \`chore(${FEATURE}): close ${chunk.id}\`. The gate fails on uncommitted files. ${ownFilesNote()}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

// The command a sabotage agent runs after each planted edit. With a focused
// command it is run over every test file the feature has added or changed so
// far, not the whole suite: an edit that only an unrelated test would notice is
// then reported as not caught, which costs an extra test, never a missed gap.
function sabotageCommand() {
  if (!FOCUSED) return `Test command: \`${input.testCommand}\`.`
  return `Test command for this job: \`${FOCUSED}\`, with \`{files}\` replaced by the feature's test files, space-separated: the paths \`git diff --name-only ${input.base}..${tip}\` lists that match \`test_globs\` in .sdd/config.toml and still exist. Work that list out once and use the same command for every run. The project's whole test command (\`${input.testCommand}\`) has already passed on this tree; do not run it.`
}

function sabotagePrompt(chunk) {
  const mutation = input.mutationCommand
    ? `
Before planting edits of your own, run the project's mutation command, scoped to these files as far as it allows:

    ${input.mutationCommand}

Report each mutant it says survived as one edit with \`caught: false\`, described as behaviour like your own edits. Then plant your own edits as well.
`
    : ''
  return `${resetTo(tip)}
Check whether the tests notice breakage in chunk ${chunk.id} of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). Your tree is the feature branch with the chunk merged and its tests passing.

The chunk's changed files are those this command lists:

    git diff --name-only ${chunk.preMerge}..${tip}

leaving out test files (\`test_globs\` in .sdd/config.toml) and everything under docs/sdd/. Plant edits only in the remaining source files.

${sabotageCommand()} Run it once on the clean tree first. Report \`baselinePassed\`: true only if it exits 0. If it does not, put its last lines in \`baselineOutput\`, plant nothing and return no edits; otherwise \`baselineOutput\` may be empty.
${mutation}
Return every edit you planted in \`edits\`, each as {behaviour, caught, crashed}: \`behaviour\` gives the input, the wrong result the edit produces and the right result the spec requires, never quoting code or naming the line; \`caught\` is true only if a test failed; \`crashed\` is true if the suite failed before any test ran (an import or syntax error), which shows nothing about behaviour, with \`caught\` false. Commit nothing, publish no branch, and leave the tree clean.`
}

function classifyPrompt(chunk, survivors) {
  const list = survivors.map((e) => `- ${e.id}: ${e.behaviour}`).join('\n')
  return `You judge edits the test suite did not notice in chunk ${chunk.id} of the sdd feature \`${FEATURE}\`. A saboteur planted each edit in the chunk's code, ran the test command, and no test failed. Each is described as behaviour:

${list}

Read the spec (${specPath()}), the plan (${planPath()}) and the code in the session's checkout. Change nothing: no edits, no commits, no branch switches.

Give one ruling per id. \`equivalent: true\` only when the change described cannot alter any result the spec cares about, for any input; \`reason\` then says why, in terms of behaviour. Otherwise \`equivalent: false\` with an empty \`reason\`, and a test will be written for it. When in doubt, it is not equivalent.`
}

function killTestPrompt(chunk, e, round) {
  const again =
    round > 1
      ? '\nA test added for this earlier did not catch the change when it was planted again; pin the behaviour more precisely.\n'
      : ''
  return `${resetTo(chunk.testsHead)}
Add a test to chunk ${chunk.id} of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). Your tree is this chunk's tests branch, without its implementation. Someone changed the chunk's code like this and no test noticed:

    ${e.behaviour}

Write a test that pins the behaviour the spec requires here, so that this change would fail it.
${again}
Commit with a subject starting \`test(${FEATURE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha and each test you added.

${abortNote()}`
}

function verifyKillPrompt(chunk, e) {
  return `${resetTo(tip)}
Your tree is the feature branch of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}) with chunk ${chunk.id} merged, including a test just added to catch this change, which the suite earlier failed to notice:

    ${e.behaviour}

${sabotageCommand()} First run it once on the clean tree. Report \`baselinePassed\`: true only if it exits 0; if it does not, plant nothing and return \`caught: false\`.

The chunk's source files are among those \`git diff --name-only ${chunk.preMerge}..${tip}\` lists. Plant that one change again, and only it, then run the same command again, then restore the file (\`git checkout -- <file>\`) and check no tracked changes remain.

Return \`caught\`: true only if a test failed with the change in place. A crash before any test runs is not a catch. Commit nothing and publish no branch.`
}

function refsPrompt(chunks) {
  const list = chunks.map((c) => `- ${c.id}: ${branchName(c, 'tests')}`).join('\n')
  return `Report the commit each of these branches of the sdd feature \`${FEATURE}\` points to. You work in the session's checkout; change nothing and never switch branches.

${list}

For each, run \`git rev-parse --verify --quiet refs/heads/<branch>\`. Return \`refs\`: one {chunk, sha} per chunk listed, with \`sha\` the command's output, or an empty string when the branch does not exist.`
}

function reviewPrompt(round) {
  const earlier = [
    ...reviewLog.confirmed.map((f) => `- ${f.id} (confirmed by a failing test, then fixed): ${f.claim}`),
    ...reviewLog.dropped.map((f) => `- ${f.id} (dropped: a test showed the code already does what the spec requires): ${f.claim}`),
    ...reviewLog.unverified.map((f) => `- ${f.id} (unverified: no test for it would load; the operator will read it): ${f.claim}`),
  ]
  const settled =
    round > 1 && earlier.length > 0
      ? `
Earlier rounds of this review settled these claims. They are settled: do not raise any of them again, in any wording.

${earlier.join('\n')}
`
      : ''
  return `Review the sdd feature \`${FEATURE}\` cold. Its spec is ${specPath()}. The change is everything from ${input.base}, where the feature branch left main, to ${tip}, the feature-branch tip:

    git diff ${input.base}..${tip}

You work in the session's checkout, at that tip. Change nothing, commit nothing, and never switch branches.

Report each finding with its \`kind\`:
- \`behaviour\`: the code does something the spec rules out, or fails to do something it requires. \`claim\` says what is wrong in one sentence. \`behaviour\` gives a concrete input, the result the spec requires (cite the criterion or passage), the result the code produces, and whether you saw that result by running it or worked it out by reading. \`chunk\` names the earliest chunk in ${planPath()} whose code is involved (its id, such as C1).
- \`advisory\`: anything else worth the operator's attention (naming, structure, clarity, a risk you cannot pin to an input). \`behaviour\` and \`chunk\` may be empty.
${settled}
If nothing is wrong, return an empty \`findings\` list.`
}

function findingTestPrompt(finding, testsStart, retry) {
  // Every finding test of a round is written concurrently, often from the same
  // chunk's tests sha, and is merged onto a tip that may have moved since; a
  // file of its own keeps two such branches from conflicting with each other
  // or with later chunks' edits to a shared test file.
  const file = finding.id.toLowerCase().replace(/-/g, '_')
  // A retry is told only that its test did not load: no output, no source.
  const again = retry
    ? `\nYour previous test for this did not load: it errored before it ran. Rewrite that same file (the one whose name carries \`${file}\`) so that the test is collected and runs.\n`
    : ''
  return `${resetTo(testsStart)}
A reviewer of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}) reports that the code does not do what the spec requires:

${describeFinding(finding)}

${again}
Your tree does not hold the code this is about. Write a test that pins the behaviour the spec requires for this input, so that it fails if the report is right and passes if the code already does what the spec requires.

Put it in one new test file of its own whose name carries \`${file}\` (for example \`test_${file}\` with the project's usual extension), in a place the project's \`test_globs\` (in .sdd/config.toml) collect. Change no existing file. Commit with a subject starting \`test(${FEATURE}):\`, then publish with:

    git branch -f ${findingBranch(finding, 'tests')} HEAD

Return \`branch\` (${findingBranch(finding, 'tests')}) and \`summary\`: the commit sha, the test file and the test's name.

${abortNote()}`
}

function findingRunPrompt(finding) {
  const branch = findingBranch(finding, 'tests')
  return `${resetTo(tip)}
Run one new test against the feature branch of the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). In your worktree, merge the branch that holds it:

    git merge --no-ff -m "chore(${FEATURE}): try ${finding.id} test" ${branch}

If the merge conflicts, run \`git merge --abort\` and return \`conflict: true\` and \`fails: false\`. Otherwise list the test files that branch added or changed (\`git diff --name-only HEAD^1 HEAD\`) and run only those tests, the way \`${input.testCommand}\` runs tests. Change no file.

Return \`branch\` (${branch}), \`conflict: false\`, \`ran\` and \`fails\`:
- \`ran: true\` only if the new test was collected and executed. A test that errors before it runs (a syntax error, a missing fixture, a wrong path) is \`ran: false\`, with \`fails: false\`.
- A test that runs and fails is \`ran: true, fails: true\`. That includes a test that fails because it calls a name that does not exist yet, but only when that name appears on an \`Interface:\` line of the plan or in the spec. A name the test writer invented is \`ran: false\`.
- A test that runs and passes is \`ran: true, fails: false\`.`
}

function findingFixPrompt(finding, unit, failed) {
  const tests = branchName(unit, 'tests')
  // After an implementation conflict the merge of the fix was aborted, so the
  // tree holds the test alone; after failing tests it holds both.
  const bring = failed?.conflict
    ? `Your tree already holds the confirming test from ${tests} (it was merged), but not your earlier fix: merging ${branchName(unit, 'impl')} conflicted in: ${failed.conflictPaths.join(', ')}. Make the fix again on this tree.`
    : failed
      ? `Your tree already holds the confirming test from ${tests}, merged with your earlier fix. The test command then failed:

${failed.failures.map((x) => `- ${x.test}: ${x.message}`).join('\n')}`
      : `The test that confirmed it is on ${tests}. To run it, bring it into your tree without committing it:

    git diff HEAD...${tests} | git apply

and take it out again before you commit, with \`git diff HEAD...${tests} | git apply -R\`.`
  return `${resetTo(tip)}
Fix the sdd feature \`${FEATURE}\` (spec: ${specPath()}, plan: ${planPath()}). A cold review reported, and a test confirmed, that the code does not do what the spec requires:

${describeFinding(finding)}

${bring}

Make that test and the whole test command (\`${input.testCommand}\`) pass by changing source files only; never change or commit a test file. Commit with a subject starting \`fix(${FEATURE}):\`, then publish with:

    git branch -f ${branchName(unit, 'impl')} HEAD

Return \`branch\` (${branchName(unit, 'impl')}) and \`summary\`: the commit sha, the files you changed, and the test command's last lines and exit status.

${abortNote()}`
}
