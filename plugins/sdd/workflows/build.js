export const meta = {
  name: 'build',
  description: 'Build an approved sdd change from its contract: plan it, build each chunk with an independent implementer and test writer, check the tests bite, and review the result cold.',
  whenToUse: 'Launched by the sdd:build skill once a change is approved. Not for direct use.',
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
// change's final status.
//
// What is built is the change's contract (design §7.3): the criteria the change
// adds, modifies or removes in the system specification (docs/sdd/spec/<area>.md),
// the left-open lines it adds, and the defects its note (change.md) lists. The
// planner, implementer, test writer, arbiter, classifier and reviewer are each
// given the contract in their prompt; criterion text appears there, and no agent
// is told to copy it into any file.
//
// Phases:
//   Plan      `args.chunks === null` → the `plan` agent writes and commits
//             plan.md and returns the chunks. Chunks marked `done` are skipped.
//             With `args.amend` (an additive amendment) the plan is kept:
//             `plan-amend` appends chunks for the added criteria, or
//             `record-amend` (no criterion added) appends none; either writes
//             the new contract_sha256 into plan.md in one `amend plan` commit.
//   Release   Before any chunk is built, when the contract opens a left-open
//             line: `release:<C>` asks, per finished chunk with an
//             `unspecified` entry in `args.ledger`, which entries such a line
//             now names; `record-release` commits those as `equivalent`
//             (`chore(<change>): reclassify sabotage entries`). So a run that
//             blocks later does not report settled entries as open.
//   Re-classify  After the last chunk closes, on any run: the ledger entries
//             that were `unspecified` when the run started (`args.ledger`) go to
//             `reclassify:<C>` against the specification and code as they now
//             stand. `equivalent` and `unspecified` rulings are recorded; a
//             `test` ruling restates the edit as a departure from what the
//             specification now requires and gets the kill flow (`branches:<C>`
//             finds the finished chunk's shas first). `record-ledger` commits
//             the changed entries to sabotage.json (`chore(<change>):
//             reclassify sabotage entries`), never touching plan.md.
//   Build     Chunks are grouped into waves by `dependsOn`. Per wave: every
//             chunk's implementer and test writer run concurrently, each in its
//             own worktree reset to the current change-branch tip; then, one
//             chunk at a time, `merge:<C>` checks both branches' integrity,
//             merges them (resolving nothing: a conflict aborts) and runs the
//             test command; a conflict in the implementation goes back to the
//             implementer, a conflict in the tests blocks, failing tests go to
//             the arbiter and its rulings are repaired; then the chunk's
//             sabotage check runs; finally `close:<C>` ticks the chunk in
//             plan.md and records its sabotage ledger entries in one commit.
//   Sabotage  Per chunk, after its merge passes and before it closes:
//             `sabotage:<C>` plants edits in the code the chunk added or
//             changed, never in code it left as it found it, even in a file it
//             edited (or, when the merge reported that the chunk changed no
//             source file, in the source files its Paths name, limited to its
//             criteria; an implementer whose chunk the code already satisfies
//             is told to commit nothing, so such a chunk stays tests-only);
//             survivors
//             go to `classify:<C>`: `equivalent` (with a reason), `unspecified`
//             (with the question it poses; recorded, no kill, the build goes on,
//             gate check 4 fails on it) or `test`. The `test` survivors (and those
//             with no usable ruling) are killed together, a round at a time:
//             one blind `kill-test:<C>` writes a test for each (told to create
//             no file at a path taken on the change branch since its tree was
//             cut, which it lists by name only; so is a `finding-test`), `merge:<C>`
//             merges them (a failing merge takes the arbiter path above) and
//             one `verify-kill:<C>` plants each edit again in turn; those not
//             caught go to the next round, up to `maxAttempts` rounds. A survivor
//             still uncaught then is recorded `survived` and the chunk closes;
//             the run does not block for it (gate check 4 fails instead).
//             A `sabotage` or `verify-kill` whose test command fails before
//             any edit is planted is run once more before it blocks: the merge
//             before it passed on the same tree, so a first failure is most
//             often a flaky test, and a block rewinds the whole chunk.
//   Review    After the last chunk: `refs` finds every chunk's tests sha, then
//             rounds of `review:<r>`; each behavioural finding is turned into a
//             test by `finding-test:<id>` and run by `finding-run:<id>`; a test
//             that fails confirms the finding, which `finding-fix:<id>` fixes
//             and `suite:<r>:<id>` merges and tests. A round confirming nothing
//             ends the review.
//
// Arguments (`args`):
//   change, base, head   the change name, the note's `base:` (the commit the
//                        change branch started from), and the change-branch tip
//                        when the run starts
//   contract             {added: [{id, text}], modified: [{id, before, after}],
//                         removed: [{id, text}], leftOpenAdded: [{area, line}],
//                         leftOpenRemoved: [{area, line}], defects: [{id, detail}]}:
//                        `sddcheck.py delta` plus the note's `## Defects`.
//                        Required; a kind left out is empty. A contract with
//                        nothing in it is refused. One holding only left-open
//                        lines is "nothing to build" (design §7.6): the planner
//                        writes a plan with no chunk lines, and no chunk,
//                        sabotage or review stage runs.
//   testCommand          the project's whole test command
//   mutationCommand      the project's diff-scoped mutation command, or ''
//   focusedTestCommand   optional: a command with a `{files}` placeholder that
//                        runs only the test files it is given. The sabotage
//                        runs use it over the change's own test files, so a
//                        slow whole-suite command is not paid once per planted
//                        edit. '' (the default): they use testCommand. Merges,
//                        repairs and the gate always use testCommand.
//   pluginRoot           the installed plugin's directory (for sddcheck.py)
//   chunks               null to plan, else [{id, title, acs, interface, paths,
//                        dependsOn, done}]
//   amend                null, or for an additive amendment (`sddcheck.py
//                        amendment` says additive) {added: [{id, text}]}, the
//                        criteria the amendment added. `chunks` then holds the
//                        existing plan.
//   ledger               sabotage.json's entries when the run starts, [{id,
//                        chunk, behaviour, outcome, reason, question?}].
//                        Required on every run ([] on a first run). Its `unspecified` entries are
//                        re-classified once every chunk is done; each must
//                        belong to a chunk `chunks` marks done.
//   reviewed             optional: the head of the report of an earlier
//                        finished build since which nothing outside docs/sdd/
//                        has changed (`sddcheck.py build-input` works it
//                        out), or ''. When this run merges nothing either
//                        (it only records ledger entries), the cold review is
//                        not run again and `review.kept` names that head.
//   maxAttempts          repair rounds allowed per chunk, kill rounds per
//                        sabotage survivor, and repair rounds per confirmed
//                        review finding (default 3)
//   maxReviewRounds      cold-review rounds allowed (default 3)
//
// Returns:
//   {status: 'built' | 'blocked',
//    head,                              the change-branch tip the run ended at
//    blocked: null | {kind: 'spec' | 'plan' | 'attempts' | 'agent-died' | 'integrity' | 'go-ahead',
//                     where, detail, rewound},
//                                       `plan`, in four cases: the plan gave a
//                                       tests-only chunk no source file to
//                                       sabotage on its Paths line (amend the
//                                       plan and build again); `plan-amend`
//                                       appended no chunk or reused an existing
//                                       id (its commit is rewound; build again);
//                                       the arbiter ruled the plan of a finished
//                                       chunk wrong during a re-classified
//                                       entry's kill (amend the plan); or a
//                                       finished chunk's impl or tests branch is
//                                       gone, so no kill test can be written for
//                                       it (a full re-plan is needed).
//                                       `go-ahead`: the planner named things
//                                       only the operator can allow; the plan
//                                       is committed, nothing is built, and
//                                       building again is the go-ahead
//    parked: [{chunk, kind, where, detail, rewound}],
//                                       on a block only: every chunk whose
//                                       landing blocked and was rewound, while
//                                       the chunks not depending on it were
//                                       built (`blocked` is the first of them,
//                                       or the block that stopped the build)
//    waiting: [chunk id],               on a block only: chunks not attempted
//                                       because they depend on a parked one
//    chunks: [{id, attempts}],          one entry per chunk this run worked on
//    sabotage: [{id, chunk, behaviour, outcome, reason}],
//                                       an `unspecified` entry also carries
//                                       `question`; `args.ledger`'s entries first
//                                       (as re-classified, once `record-ledger`
//                                       recorded them); then the entries of the chunks this run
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
//    crashed,                           how many edits only crashed the suite
//                                       before any test ran; each is in
//                                       `sabotage` with the outcome `crashed`
//    review: {rounds, confirmed, dropped, unverified, advisory, kept?},
//                                       rounds run, and the findings of each
//                                       kind as {id, kind, chunk, claim, behaviour};
//                                       `kept` (a sha) only when the review was
//                                       not run again: the earlier report's
//                                       review, at that head, still stands
//    note}                              '' normally; for a left-open-only
//                                       contract, says there was nothing to build
//
// The change-branch tip. A worktree agent does not start at the session's
// commit (it starts at the remote default branch), so every worktree agent is
// told to `git reset --hard` to an explicit target first. Agents that commit on
// the change branch (plan, merge, suite, replan, close, rewind) run without isolation in the
// session's checkout and each returns the new tip as `head`; the latest one is
// the tip from then on. The amendment's `plan-amend` and `record-amend`, the
// re-classification's `record-ledger` and the review's `land:<id>` commit there
// too. Of those, only `replan` and `rewind` are told to
// reset: each rewinds the change branch to the tip before the chunk's merges.
//
// A blocked run leaves the change branch at the last point no unfinished
// chunk had touched: when the block comes after the chunk's first merge was
// attempted, `rewind:<C>` resets the branch to that chunk's `preMerge` before
// the script returns (`blocked.rewound` says whether it happened). A review
// finding is landed the same way: a block after its first `suite` merge
// rewinds (`rewind:<id>`) to the tip before that finding's merges.
// ---------------------------------------------------------------------------

const input = args ?? {}
for (const key of ['change', 'base', 'head', 'testCommand', 'pluginRoot']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`build: args.${key} is required`)
  }
}
// The contract: every list defaults to empty, so a caller may omit a kind it
// has none of; a value that is not a list is a caller's bug and throws.
if (typeof input.contract !== 'object' || input.contract === null) {
  throw new Error('build: args.contract is required')
}
const CONTRACT = {}
for (const kind of ['added', 'modified', 'removed', 'leftOpenAdded', 'leftOpenRemoved', 'defects']) {
  const list = input.contract[kind] ?? []
  if (!Array.isArray(list)) throw new Error(`build: args.contract.${kind} must be a list`)
  CONTRACT[kind] = list
}
// The gate refuses an empty contract, so the build does too.
if (Object.values(CONTRACT).every((list) => list.length === 0)) {
  throw new Error('build: the contract is empty: it changes no criterion or left-open line and names no defect')
}
// A contract that changes no criterion and names no defect (only left-open
// lines) asks for no code and no test: nothing to build (design §7.6). The gate
// accepts its chunkless plan and empty ledger, and for no other contract.
const NOTHING_TO_BUILD = ['added', 'modified', 'removed', 'defects'].every((kind) => CONTRACT[kind].length === 0)
const FOCUSED = input.focusedTestCommand ?? ''
if (typeof FOCUSED !== 'string' || (FOCUSED !== '' && !FOCUSED.includes('{files}'))) {
  throw new Error('build: args.focusedTestCommand must contain {files}')
}
const CHANGE = input.change
// An additive amendment (design §7.6): the approved change was amended only by
// added criteria or added left-open lines since its plan was written. `added`
// is the criteria the amendment added ({id, text}). The existing plan is kept,
// so `chunks` must hold it.
//
// A scoped amendment (sddcheck.py's `amendment`) is not additive, but what it
// changed is pinned to criteria: `redo` names the chunks to plan again (those
// naming a changed criterion, and their dependants) and `cover` the criteria
// the appended chunks must cover. Every other chunk stands, finished ones with
// their ticks and ledger entries, so an answer that rewords one parked chunk's
// criterion costs that chunk and not the hours of building around it.
const AMEND = input.amend ?? null
if (AMEND !== null) {
  const criterion = (c) => typeof c === 'object' && c !== null && typeof c.id === 'string' && typeof c.text === 'string'
  if (typeof AMEND !== 'object' || !Array.isArray(AMEND.added) || !AMEND.added.every(criterion)) {
    throw new Error('build: args.amend must be null or {added: [{id, text}, ...]}')
  }
  const strings = (v) => Array.isArray(v) && v.every((x) => typeof x === 'string')
  if ((AMEND.redo !== undefined || AMEND.cover !== undefined) && !(strings(AMEND.redo) && strings(AMEND.cover))) {
    throw new Error('build: args.amend.redo and args.amend.cover must both be lists of strings')
  }
  if (!Array.isArray(input.chunks)) {
    throw new Error('build: args.chunks must hold the existing plan when args.amend is set')
  }
}
// The chunks a scoped amendment plans again, and the criteria needing chunks.
const REDO = new Set(AMEND?.redo ?? [])
const COVER = AMEND?.redo !== undefined ? AMEND.cover : (AMEND?.added ?? []).map((c) => c.id)
// sabotage.json's entries when the run starts. Those already `unspecified`
// are re-classified once every chunk is done, on any run, so a run that dies
// before recording their rulings is recovered by the next (design §7.6).
// Required on every run (a first run passes []): an omitted ledger would
// silently skip the re-classification and drop the earlier entries from the
// result, failing only at the gate with nothing to say why.
const START_LEDGER = input.ledger
// The reason recorded with an edit that crashed the suite before any test ran.
const CRASHED_REASON = 'the suite failed before any test ran, so the edit judged nothing'
// The head of the report of an earlier finished build whose cold review still
// stands: nothing outside docs/sdd/ has changed since ('' when there is none).
// If this run lands nothing either, the review is not run again.
const REVIEWED = typeof input.reviewed === 'string' ? input.reviewed : ''
if (!Array.isArray(START_LEDGER) || !START_LEDGER.every((e) => typeof e === 'object' && e !== null)) {
  throw new Error('build: args.ledger is required: sabotage.json\'s entries as a list ([] on a first run)')
}
// The system specification: one file per area, criteria `AC-<area>-<n>`. Set
// here, above the main flow, because the prompts below are called from it.
const SPEC_DIR = 'docs/sdd/spec/'
const MAX_ATTEMPTS = input.maxAttempts ?? 3
const MAX_REVIEW_ROUNDS = input.maxReviewRounds ?? 3

// The change-branch tip; replaced by every `head` a committing agent returns.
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
// `goAhead`: what the planned chunks need that only the operator can allow
// (`goAheadNote`); optional, and empty for most plans.
const PLAN = {
  type: 'object',
  properties: {
    chunks: {type: 'array', items: CHUNK},
    head: {type: 'string'},
    goAhead: {type: 'array', items: {type: 'string'}},
  },
  required: ['chunks', 'head'],
}
// The amending planner's report: only the chunks it appended, and the new tip.
const PLAN_AMEND = PLAN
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
    // Whether the unit's merges, from its `preMerge`, changed any file outside
    // the test globs and docs/sdd/. A chunk whose diff holds tests only (a
    // reworded criterion, or behaviour the code already has) is sabotaged
    // through its Paths instead of its empty source diff.
    sourceChanged: {type: 'boolean'},
    head: {type: 'string'},
  },
  required: ['integrityViolations', 'testsPass', 'failures', 'conflict', 'conflictPaths', 'conflictBranch', 'testsHead', 'sourceChanged', 'head'],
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
// never records edits from such a report. As in backfill.js, an edit that only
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
// The classifier's three answers (design §7.6): `equivalent` (nothing observable
// changes, or only what a `## Left open on purpose` line releases; `reason`
// says why), `unspecified` (a caller could observe the change and the
// specification neither requires nor releases it; `question` is what the
// operator must settle), `test` (a criterion requires the behaviour: a kill
// test is written).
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
// A re-classifier's rulings carry one more field: for `test`, `behaviour` is
// the edit restated as a departure from what the specification now requires
// (empty for the other rulings). The kill test and its check use it instead of
// the old description, which may describe what an amendment now requires.
const RULING = CLASSIFY.properties.rulings.items
const RECLASSIFY = {
  type: 'object',
  properties: {
    rulings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {...RULING.properties, behaviour: {type: 'string'}},
        required: [...RULING.required, 'behaviour'],
      },
    },
  },
  required: ['rulings'],
}
// The impl and tests branch shas of a finished chunk ('' when one is gone).
const BRANCHES = {
  type: 'object',
  properties: {impl: {type: 'string'}, tests: {type: 'string'}},
  required: ['impl', 'tests'],
}
// As for SABOTAGE: a catch on a suite that already fails is no catch. `caught`
// lists the ids of the edits a test failed on; an id left out was not caught.
const VERIFY = {
  type: 'object',
  properties: {baselinePassed: {type: 'boolean'}, caught: {type: 'array', items: {type: 'string'}}},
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
// change branch, so the run rewinds to its `preMerge` before returning.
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
// everything after `preMerge` on the change branch belongs to this chunk
// alone; a replan rewinds the change branch to it, so the redone chunk starts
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
  // Measured from `preMerge` every time, so the latest merge speaks for all of
  // the unit's work; only an explicit false sends the saboteur to the Paths.
  unit.sourceChanged = result.sourceChanged !== false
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
    // both sides' work moot, so the replan agent rewinds the change branch to
    // `preMerge`, amends plan.md, and the chunk is redone from its head (this
    // round counts as one attempt).
    const plan = rulings.filter((r) => r.ruling === 'plan')
    if (plan.length > 0 && chunk.done) {
      // A chunk finished by an earlier run (here only for a re-classified
      // entry's kill test) is not redone unattended: redoing it would discard
      // closed, recorded work. The operator settles the plan.
      const detail = plan.map((r) => `${r.citation}\n${r.behaviour}`).join('\n\n')
      throw new Blocked('plan', arbiterLabel, `the arbiter ruled the plan of finished chunk ${chunk.id} wrong; amend ${planPath()} and build again:\n${detail}`)
    }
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
  touched = true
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
  // Said as the chunk closes, not only in the final report: the operator can
  // think an answer over while the later chunks build (`sddcheck.py status`
  // lists the same questions from the ledger the close commit wrote).
  for (const e of entries.filter((x) => x.outcome === 'unspecified')) {
    log(`${e.id} is unspecified, a question for the operator: ${e.question}`)
  }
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
  const report = await withBaseline({label, prompt: sabotagePrompt(chunk), agentType: 'sdd:saboteur', schema: SABOTAGE, phase: 'Sabotage'})
  if (!report.baselinePassed) {
    throw new Blocked('integrity', label, `the test command fails on the merged chunk before any edit:\n${report.baselineOutput}`)
  }
  // The gate rejects an empty ledger. A chunk with no source diff was already
  // sent to its Paths, so this is a chunk whose Paths name no source either.
  if (report.edits.length === 0) {
    // A tests-only chunk is planted through its Paths; nothing planted there
    // means the plan named no source file carrying its criteria, which the
    // operator settles by amending the plan, not by repairing code or tests.
    if (chunk.sourceChanged === false) {
      throw new Blocked(
        'plan',
        label,
        `the plan named no source file for ${chunk.id}: it changed no source file, so it is sabotaged through the source files its Paths line names, and the saboteur found none to plant in (Paths: ${chunk.paths.join(', ') || 'empty'}). Amend ${planPath()} so ${chunk.id}'s Paths names the source files that carry the behaviour of ${chunk.acs.join(', ')}, then build again.`,
      )
    }
    throw new Blocked('integrity', label, 'saboteur planted no edits')
  }
  const ran = report.edits.filter((e) => !e.crashed)
  chunk.crashed = report.edits.length - ran.length
  // Edits that all crashed measured nothing: 0 survivors must not read as tests
  // that bite.
  if (ran.length === 0) {
    throw new Blocked('integrity', label, `no planted edit ran the tests: all ${chunk.crashed} crashed the suite before any test ran`)
  }

  // A crashed edit is recorded too, as `crashed`: it judged nothing, and the
  // ledger is what lets the report say which behaviours went unjudged. No
  // later step acts on one (it is neither caught nor a survivor).
  const entries = report.edits.map((e, i) => ({
    id: `${chunk.id}-${i + 1}`,
    chunk: chunk.id,
    behaviour: e.behaviour,
    outcome: e.crashed ? 'crashed' : e.caught ? 'caught' : 'survived',
    reason: e.crashed ? CRASHED_REASON : '',
  }))
  chunk.ledger = entries
  const survivors = entries.filter((e) => e.outcome === 'survived')
  if (survivors.length === 0) return entries

  await classify(chunk, survivors, `classify:${chunk.id}`)
  const real = survivors.filter((e) => e.outcome === 'survived')
  if ((await killAll(chunk, real, entry)) === null) return null
  return entries
}

/**
 * Run a saboteur job whose report starts with the test command on the clean
 * tree. A failing baseline is run once more before the caller blocks on it:
 * the merge just before passed on this tree, so one failure is most often a
 * flaky test, and the block rewinds the whole chunk.
 */
async function withBaseline(job) {
  let [report] = await dispatchIsolated([job])
  if (!report.baselinePassed) {
    log(`${job.label}: the test command failed before any edit was planted; running it once more`)
    ;[report] = await dispatchIsolated([job])
  }
  return report
}

/**
 * Kill `real` (entries still `survived` after the classifier) together, a
 * round at a time, updating each in place: `test-added` once caught, or left
 * `survived` with the reason when the kill rounds run out. Returns null when a
 * plan ruling redid the chunk during a merge (the caller checks the new code
 * again), else true.
 */
async function killAll(chunk, real, entry) {
  let open = real
  for (let round = 1; round <= MAX_ATTEMPTS && open.length > 0; round++) {
    let caught
    try {
      caught = await killRound(chunk, open, round, entry)
    } catch (err) {
      // A block from something else (a dead agent, an integrity finding, a
      // chunk out of repair rounds) still ends the run and rewinds the chunk.
      for (const e of open) e.reason = 'kill interrupted by a block'
      throw err
    }
    if (caught === null) return null
    for (const e of open) if (caught.has(e.id)) e.outcome = 'test-added'
    open = open.filter((e) => e.outcome === 'survived')
  }
  for (const e of open) {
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
  return true
}

/**
 * Rule on `survivors` (entries still `survived`) with the classifier, updating
 * each entry in place. Kept apart from the kill loop so an entry recorded
 * earlier can be put to the classifier again (`reclassify`: with `context`
 * saying so in the prompt, and the RECLASSIFY schema). A dead classifier
 * blocks, and every survivor then says why it is still open, for the report.
 * Returns the classifier's rulings.
 */
async function classify(chunk, survivors, label, context = '', schema = CLASSIFY) {
  let rulings
  try {
    ;({rulings} = await dispatch(label, classifyPrompt(chunk, survivors, context), {phase: 'Sabotage', schema}))
  } catch (err) {
    for (const e of survivors) e.reason = 'not attempted: the run stopped before any kill'
    throw err
  }
  for (const r of rulings) {
    const e = survivors.find((s) => s.id === r.id)
    if (!e) continue
    // Only an equivalent ruling with a reason settles a survivor (the gate
    // keeps a reasonless one open).
    if (r.ruling === 'equivalent' && r.reason.trim() !== '') {
      e.outcome = 'equivalent'
      e.reason = r.reason
    }
    // An unspecified ruling is recorded with its question and never gets a
    // kill test: a test for behaviour the specification does not decide would
    // invent a requirement. The build goes on; gate check 4 fails on the entry
    // until the operator amends the specification. A blank question falls
    // back to one built from the behaviour, so the operator still has one.
    if (r.ruling === 'unspecified') {
      e.outcome = 'unspecified'
      e.reason = r.reason
      e.question =
        r.question.trim() !== ''
          ? r.question
          : `The specification neither requires nor releases this behaviour: ${e.behaviour} Which result should hold, or should it be left open on purpose?`
    }
  }
  // A `test` ruling, an unusable one, or none at all leaves the entry
  // `survived`: the caller writes a kill test for it.
  return rulings
}

/**
 * One kill round over the surviving edits in `open`: one blind test writer
 * adds a test for each from the chunk's tests sha, one merge brings them in
 * like any test repair, and one saboteur plants each edit again on the new
 * tip. One merge and one baseline serve the whole round, where a round per
 * edit ran the suite three times for each. Returns the set of ids caught, or
 * null when a plan ruling redid the chunk during the merge.
 */
async function killRound(chunk, open, round, entry) {
  // Every round starts from the tests sha the previous merge reported, which
  // already holds every earlier kill test, so two rounds never diverge.
  chunk.testsStart = chunk.testsHead
  await dispatchIsolated([
    {label: `kill-test:${chunk.id}`, prompt: killTestPrompt(chunk, open, round), agentType: 'sdd:test-writer', schema: WORK, phase: 'Sabotage'},
  ])
  if (await settle(chunk, await merge(chunk), entry)) return null
  const label = `verify-kill:${chunk.id}`
  const check = await withBaseline({label, prompt: verifyKillPrompt(chunk, open), agentType: 'sdd:saboteur', schema: VERIFY, phase: 'Sabotage'})
  if (!check.baselinePassed) {
    throw new Blocked('integrity', label, 'the test command fails on the clean tree before any edit is planted again')
  }
  return new Set(check.caught)
}

// --- Additive amendment -----------------------------------------------------
//
// An approved change amended only by added criteria or added left-open lines
// is not re-planned (design §7.6). Before any chunk is built, one commit,
// `chore(<change>): amend plan` (the subject sddcheck.py's `amendment` and
// `unfinished` treat as a boundary), writes the new contract_sha256 into
// plan.md and, when criteria were added, appends chunks for them
// (`plan-amend`; `record-amend` when no criterion was added: left-open lines
// only, or an edit of the note's prose). The
// appended chunks are then built like any other, and the earlier runs'
// `unspecified` entries are re-classified after them (below).

/**
 * Make the amend commit. Returns the plan's chunks with the appended ones (not
 * done) after the existing ones.
 */
async function amendPlan(chunks) {
  const appending = COVER.length > 0
  const label = appending ? 'plan-amend' : 'record-amend'
  // Appended chunks are numbered on from the highest existing one, the ones
  // planned again included: an id is never reused, since branches, commits
  // and ledger entries of the old chunk carry it.
  const last = Math.max(0, ...chunks.map((c) => Number(/^C(\d+)$/.exec(c.id)?.[1] ?? 0)))
  const before = tip
  const done = await dispatch(label, amendPrompt(`C${last + 1}`, chunks), {phase: 'Plan', schema: appending ? PLAN_AMEND : HEAD})
  tip = done.head
  const standing = chunks.filter((c) => !REDO.has(c.id))
  if (!appending) return standing
  const ids = new Set(chunks.map((c) => c.id))
  const clash = done.chunks.filter((c) => ids.has(c.id)).map((c) => c.id)
  if (done.chunks.length === 0 || clash.length > 0) {
    // The amend commit already holds the new hash: a re-run would then see no
    // added criterion and plan nothing for it, so the block rewinds it.
    landing = rewindUnit('amend', 'the amendment', before)
    const why = clash.length > 0 ? `reused the ids of existing chunks: ${clash.join(', ')}` : 'appended no chunk'
    throw new Blocked('plan', label, `the amending planner ${why} for the criteria ${COVER.join(', ')}; build again`)
  }
  landing = null
  checkGoAhead(done, label)
  return [...standing, ...done.chunks.map((c) => ({...c, done: false}))]
}

/**
 * Stop after a planner's commit when its plan needs the operator's go-ahead.
 * Nothing in a build can pause or ask, so a plan that said "the run waits for
 * the operator here" was a promise no agent kept: the implementer went ahead
 * as soon as it could. The one point a build can hand over is before its first
 * chunk. The plan commit stays (nothing is rewound: `landing` is null), so the
 * next launch finds the plan, plans nothing, and builds: resuming is the
 * go-ahead, and it is asked for once.
 */
function checkGoAhead(planned, label) {
  const needs = (planned.goAhead ?? []).filter((n) => typeof n === 'string' && n.trim() !== '')
  if (needs.length === 0) return
  throw new Blocked('go-ahead', label, `${planPath()} is written and committed, and nothing has been built. Before it is, the plan needs the operator's go-ahead for:\n${needs.map((n) => `- ${n}`).join('\n')}\nBuilding again is the go-ahead: the build resumes from the plan and does not ask twice.`)
}

/** A unit to rewind that is not a chunk: everything after `preMerge`. */
function rewindUnit(id, noun, preMerge) {
  return {id, noun, preMerge}
}

// --- Re-classification ------------------------------------------------------
//
// On any run, once every chunk is done (so after an amendment's appended
// chunks are built), the ledger entries that were `unspecified` when the run
// started are put to the classifier again (`reclassify:<C>`) against the
// specification and the code as they now stand: an amendment may settle them.
// Entries this run's own classifier recorded are not: nothing has changed
// since. (What a new left-open line releases is recorded earlier, before any
// chunk is built: `releaseSettled`.) A `test` ruling restates the edit as a departure from what the
// specification now requires, so that whichever result an operator's new
// criterion chose, the planted edit breaks it, and the kill flow runs on it.
// One commit, `record-ledger` (`chore(<change>): reclassify sabotage entries`,
// a boundary for sddcheck.py), records the changed entries in sabotage.json
// and never touches plan.md. From the first kill merge until that commit,
// `landing` is the re-classification as a whole: a block rewinds the change
// branch to before the first kill merge.

/**
 * Before anything is dispatched: every open entry of the starting ledger must
 * belong to a chunk the plan marks done, since only a finished chunk has
 * recorded entries.
 */
function checkStartLedger(chunks) {
  const done = new Set((chunks ?? []).filter((c) => c.done).map((c) => c.id))
  const stray = START_LEDGER.filter((e) => e.outcome === 'unspecified' && !done.has(e.chunk))
  if (stray.length > 0) {
    const names = [...new Set(stray.map((e) => e.chunk))].join(', ')
    throw new Blocked('integrity', 'ledger', `ledger entries ${stray.map((e) => e.id).join(', ')} name chunk ${names}, which ${planPath()} lacks or has not finished`)
  }
}

/**
 * Before any chunk is built: release the starting ledger's open entries that a
 * `## Left open on purpose` line of the contract now names, and record them
 * (`release:<C>`, then `record-release`, the same boundary commit as
 * `record-ledger`). Nothing else is settled this early. A `test` ruling needs
 * a kill test that passes on the finished code, and the criterion that decides
 * it may be one an appended chunk has yet to build, so those wait for
 * `reclassifyAll`, which asks again about every entry still open.
 *
 * Without this a build that blocks again before its last chunk reports every
 * entry the operator has already settled as still open, in its report and at
 * the gate. It costs one classifier call per finished chunk with an open
 * entry, and only when the contract opens a left-open line at all.
 */
async function releaseSettled(chunks) {
  if (CONTRACT.leftOpenAdded.length === 0) return
  const open = new Map()
  ledger.slice(0, START_LEDGER.length).forEach((e, i) => {
    if (e.outcome !== 'unspecified') return
    if (!open.has(e.chunk)) open.set(e.chunk, [])
    open.get(e.chunk).push(i)
  })
  const released = []
  for (const [id, indexes] of open) {
    // Copies put to the classifier as survivors; only an `equivalent` ruling
    // with a reason is taken from them, and the ledger entry is otherwise left
    // exactly as recorded (its question included).
    const asked = indexes.map((i) => ({...ledger[i], outcome: 'survived'}))
    await classify(chunks.find((c) => c.id === id), asked, `release:${id}`, releaseContext(), RECLASSIFY)
    asked.forEach((e, n) => {
      if (e.outcome !== 'equivalent') return
      const {question, ...entry} = e // released: it no longer asks anything
      released.push([indexes[n], entry])
    })
  }
  if (released.length === 0) return
  const recorded = await dispatch('record-release', recordLedgerPrompt(released.map(([, e]) => e)), {phase: 'Sabotage', schema: HEAD})
  tip = recorded.head
  for (const [i, e] of released) ledger[i] = e
}

/** Re-classify the starting ledger's open entries, chunk by chunk, and record them. */
async function reclassifyAll(chunks) {
  // Copies to work on: `ledger` keeps what sabotage.json holds until the
  // record commit, so a block reports the ledger as it stands.
  const work = ledger.slice(0, START_LEDGER.length).map((e) => ({...e}))
  // What sabotage.json holds now: the starting ledger, less what
  // `releaseSettled` has already recorded.
  const recorded = work.map((e) => JSON.stringify(e))
  const open = new Map()
  for (const e of work.filter((x) => x.outcome === 'unspecified')) {
    if (!open.has(e.chunk)) open.set(e.chunk, [])
    open.get(e.chunk).push(e)
  }
  if (open.size === 0) return
  for (const [id, entries] of open) await reclassify(chunks.find((c) => c.id === id), entries)
  // Only entries whose ruling changed something are rewritten in sabotage.json.
  const changed = work.filter((e, i) => JSON.stringify(e) !== recorded[i])
  if (changed.length > 0) {
    const done = await dispatch('record-ledger', recordLedgerPrompt(changed), {phase: 'Sabotage', schema: HEAD})
    tip = done.head
  }
  landing = null // recorded: the kill merges are no longer unfinished work
  ledger.splice(0, work.length, ...work)
}

/**
 * Put `open` (a finished chunk's `unspecified` entries, updated in place) to
 * the classifier again. `equivalent` (a new left-open line releases it) and
 * `unspecified` (still undecided, perhaps with a new question) are recorded as
 * ruled; `test` with a restated behaviour goes to the kill flow on that
 * behaviour; an entry with no usable ruling stays exactly as it was. An entry
 * that leaves `unspecified` loses its question.
 */
async function reclassify(chunk, open) {
  const before = open.map((e) => ({...e}))
  // The classifier rules on survivors, so each open entry is put to it as one.
  for (const e of open) e.outcome = 'survived'
  const rulings = await classify(chunk, open, `reclassify:${chunk.id}`, reclassifyContext(), RECLASSIFY)
  const tests = new Map(rulings.filter((r) => r.ruling === 'test' && r.behaviour.trim() !== '').map((r) => [r.id, r]))
  const blank = new Set(rulings.filter((r) => r.ruling === 'test' && r.behaviour.trim() === '').map((r) => r.id))
  open.forEach((e, i) => {
    if (e.outcome === 'survived' && !tests.has(e.id)) {
      Object.assign(e, before[i])
      // Still open, but no longer undecided: say so in the recorded entry, so
      // the operator sees a criterion now applies and no kill test was tried.
      if (blank.has(e.id)) e.reason = 'the re-classifier ruled a test was needed and gave no behaviour to plant, so no kill test was written'
      return
    }
    if (e.outcome === 'unspecified') return
    delete e.question
    if (e.outcome === 'survived') {
      // The old description may be what an amendment now requires; the
      // restated one is a departure from it, whichever way it was answered.
      e.behaviour = tests.get(e.id).behaviour
      e.reason = tests.get(e.id).reason
    }
  })
  const real = open.filter((e) => e.outcome === 'survived')
  if (real.length === 0) return
  touched = true // a kill test is about to be merged

  // The chunk was finished by an earlier run, so this run knows none of its
  // shas. A kill test is written from its tests branch (blind to its code,
  // and older than every later chunk: `killTestPrompt` has it put the tests in
  // new files at paths still free on the change branch);
  // its implementation branch, which a kill round leaves alone, is checked
  // from its own sha, so the check finds nothing new on it unless a repair
  // moves `implStart` to the tip. Without either branch neither can be done.
  const entry = {id: chunk.id, attempts: 0}
  chunkLog.push(entry)
  const label = `branches:${chunk.id}`
  const shas = await dispatch(label, branchesPrompt(chunk), {phase: 'Sabotage', schema: BRANCHES})
  const missing = ['impl', 'tests'].filter((kind) => shas[kind] === '').map((kind) => branchName(chunk, kind))
  if (missing.length > 0) {
    throw new Blocked('plan', label, `${missing.join(' and ')} no longer exist${missing.length === 1 ? 's' : ''}, so no kill test can be written for finished chunk ${chunk.id} (entries ${real.map((e) => e.id).join(', ')}); a full re-plan is needed`)
  }
  chunk.testsHead = shas.tests
  chunk.implStart = shas.impl
  chunk.preMerge = tip
  // From the first kill merge on, a block rewinds to before it; nothing was
  // merged before this point, so a block above rewinds nothing.
  if (landing === null) landing = rewindUnit('reclassify', 'the re-classification', tip)
  // `settle` blocks on a plan ruling for a finished chunk, so this never
  // returns null.
  await killAll(chunk, real, entry)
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
 * The cold review loop over the whole change. Rounds run until one confirms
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
    // Each landing merges onto the change branch, so findings go one at a time.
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
      // nothing of the change.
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
  // A boundary commit ends the landing, so `sddcheck.py unfinished` can tell a
  // landed finding from a dead run's merges on a fully ticked plan.
  const landed = await dispatch(`land:${f.id}`, landPrompt(f), {phase: 'Review', schema: HEAD})
  // The same head back means no commit was made: without the boundary the landing
  // cannot be told from a dead run's merges, so treat it as a dead agent (the block
  // still rewinds the finding's merges, since `landing` is set).
  if (landed.head === tip) {
    throw new Blocked('agent-died', `land:${f.id}`, `the land agent reported the head it was given (${tip}): no boundary commit was made`)
  }
  tip = landed.head
  landing = null
}

/**
 * After a block, rewind the change branch past the unfinished unit's work.
 * Returns whether it was rewound; a dead rewind agent does not raise a second
 * block, it adds the command to `block.detail` for the operator to run.
 */
async function rewind(block) {
  if (landing === null) return false // nothing merged for an unfinished unit
  const unit = landing
  const result = await attempt(`rewind:${unit.id}`, rewindPrompt(unit), {phase: 'Build', schema: HEAD})
  const command = `git reset --hard ${unit.preMerge}`
  if (result === null) {
    block.detail += `\nThe change branch still holds ${noun(unit)}'s unfinished work; rewind it with: ${command}`
    return false
  }
  // A rewind that ended anywhere but the sha it was given did not do its job;
  // the tip stays the last one trusted, and the operator gets the command.
  if (result.head !== unit.preMerge) {
    block.detail += `\nThe rewind reported the change branch at ${result.head}, not ${unit.preMerge}; check it and rewind it with: ${command}`
    return false
  }
  tip = result.head
  return true
}

// --- Parking -----------------------------------------------------------------
//
// A block inside one chunk's landing does not end the build. The chunk is
// rewound and parked, the chunks that do not depend on it are built, and the
// run then returns `blocked` with every parked chunk, so the operator settles
// them in one amendment. Stopping at the first one meant a build that ran for
// hours found the next chunk's block only after the first had been answered
// and the build resumed: two old tests an amendment had not listed cost two
// stops, two approvals and most of a day apart.
//
// Not parked: a dead agent (whatever killed it, a permission prompt nobody
// answered or a spent limit, would kill the next chunk's agents too), and a
// chunk whose rewind failed (its half-landed work is still on the change
// branch, and the next chunk would be built on it). Those stop the build as
// before, with the chunks parked so far in the result.
//
// The cost: an answer that is not additive re-plans, and discards the chunks
// built after the park along with the rest. An answer that only adds (a
// criterion, a left-open line, an old test's path) keeps them.

// Each parked chunk's block, in the order they were parked.
const parked = []
// The parked chunks and those waiting on one: nothing that needs them is built.
const held = new Set()
// The chunks not attempted because they depend on a parked one.
const waiting = []
// The ledger entries, and crashed edits, of chunks rewound before they closed.
const unfinished = []
let unfinishedCrashed = 0

/**
 * Park `chunk` after `block` stopped its landing: keep what its sabotage check
 * found for the report, rewind the change branch to before the chunk, and
 * record the block. Throws the block on, marked, when the build cannot go on.
 */
async function park(chunk, block) {
  unfinished.push(...(chunk.ledger ?? []))
  unfinishedCrashed += chunk.crashed ?? 0
  const rewound = await rewind(block)
  const record = {chunk: chunk.id, kind: block.kind, where: block.where, detail: block.detail, rewound}
  if (block.kind === 'agent-died' || !rewound) {
    block.stopped = record
    throw block
  }
  log(`parked ${chunk.id} (${block.kind}) at ${block.where}`)
  landing = null // rewound: nothing of this chunk is left on the change branch
  parked.push(record)
  held.add(chunk.id)
}

/**
 * The result of a run that did not finish. `first` is the block the report
 * leads with: the one that stopped the build, else the first parked chunk's.
 */
function blockedResult(first) {
  return {
    status: 'blocked',
    head: tip,
    blocked: {kind: first.kind, where: first.where, detail: first.detail, rewound: first.rewound},
    parked: parked.map((p) => ({...p})),
    waiting: [...waiting],
    chunks: chunkLog,
    // The unfinished chunks' entries too, so the report can show what survived.
    sabotage: [...ledger, ...unfinished],
    // Recorded survivors are in sabotage.json; an unfinished chunk's were
    // rewound with it and never written, so they are reported apart.
    survivors: survivorsOf(ledger),
    unfinishedSurvivors: survivorsOf(unfinished),
    crashed: crashed + unfinishedCrashed,
    review: reviewLog,
    note: '',
  }
}

// --- Main flow --------------------------------------------------------------

// The sabotage ledger: the starting ledger's entries first (re-classified once
// `record-ledger` records them), then those of every chunk this run closed.
const ledger = START_LEDGER.map((e) => ({...e}))
// Edits of those chunks that crashed the suite before any test ran.
let crashed = 0
/** The entries still `survived` among `entries`, for the report to list. */
const survivorsOf = (entries) => entries.filter((e) => e.outcome === 'survived')
// The review's counts and findings, filled in as the review runs.
const reviewLog = {rounds: 0, confirmed: [], dropped: [], unverified: [], advisory: []}
// True once this run merges anything (a chunk, a kill test), and from the
// start when a scoped amendment plans chunks again: the code an earlier review
// read is then no longer the code of the change.
let touched = REDO.size > 0
// The result's `note` for a contract that asks for nothing to be built.
const NOTHING_NOTE = 'nothing to build: the contract changes only `## Left open on purpose` lines, so the plan has no chunks and no chunk, sabotage or review stage ran'

try {
  checkStartLedger(input.chunks)
  phase('Plan')
  let chunks = input.chunks
  let planned = null // the planner's report, when this run wrote the plan
  if (AMEND !== null) {
    // Copies, as below, so the caller's args are never touched.
    chunks = await amendPlan(chunks.map((c) => ({...c, dependsOn: [...(c.dependsOn ?? [])]})))
  } else if (chunks === null || chunks === undefined) {
    planned = await dispatch('plan', planPrompt(), {phase: 'Plan', schema: PLAN})
    chunks = planned.chunks
    tip = planned.head
  }
  if (NOTHING_TO_BUILD) {
    // Only left-open lines changed: the plan has no chunks, and no chunk,
    // sabotage or review stage runs. A plan with chunks here disagrees with
    // the contract, which the gate would refuse anyway.
    if (chunks.length > 0) {
      throw new Blocked('integrity', 'plan', `the contract changes no criterion and names no defect, but the plan has chunks: ${chunks.map((c) => c.id).join(', ')}`)
    }
    log('nothing to build: the contract changes only left-open lines')
    return {status: 'built', head: tip, blocked: null, chunks: chunkLog, sabotage: ledger, survivors: survivorsOf(ledger), unfinishedSurvivors: [], crashed: 0, review: reviewLog, note: NOTHING_NOTE}
  }
  if (planned !== null) checkGoAhead(planned, 'plan')
  // Copies, so the bookkeeping fields added below never touch the caller's args.
  chunks = chunks.map((c) => ({...c, dependsOn: [...(c.dependsOn ?? [])]}))
  const schedule = waves(chunks)

  // What a new left-open line has settled is recorded before anything is
  // built, so a block further on does not report it as still open.
  await releaseSettled(chunks)

  // A resumed run whose chunks are all done has an empty schedule and goes
  // straight to the review.
  phase('Build')
  for (const group of schedule) {
    // A chunk that needs a parked one cannot be built: its start would lack
    // what it depends on. It waits too, and so does whatever needs it.
    const live = group.filter((c) => !(c.dependsOn ?? []).some((d) => held.has(d)))
    for (const c of group.filter((x) => !live.includes(x))) {
      held.add(c.id)
      waiting.push(c.id)
    }
    if (live.length === 0) continue
    log(`wave: ${live.map((c) => c.id).join(', ')}`)
    await dispatchWork(live)
    // Merges run one chunk at a time: each starts from wherever the previous
    // one left the tip, so no two agents commit on the change branch at once.
    for (const chunk of live) {
      try {
        await land(chunk)
      } catch (err) {
        if (!(err instanceof Blocked)) throw err
        await park(chunk, err)
      }
    }
  }
  // Parked chunks end the run here, all reported together: the review and the
  // re-classification judge a finished change.
  if (parked.length > 0) {
    log(`blocked: ${parked.map((p) => `${p.chunk} (${p.kind})`).join(', ')}`)
    return blockedResult(parked[0])
  }

  // Every chunk is done: settle what the starting ledger left open, if the
  // specification now decides it.
  await reclassifyAll(chunks)
  if (REVIEWED !== '' && !touched) {
    // An earlier finished build reviewed exactly this code, and this run only
    // recorded ledger entries: a second cold review would read the same diff.
    reviewLog.kept = REVIEWED
    log(`review not run again: nothing outside docs/sdd/ has changed since the review of ${REVIEWED}`)
  } else {
    await review(chunks)
  }
  return {status: 'built', head: tip, blocked: null, chunks: chunkLog, sabotage: ledger, survivors: survivorsOf(ledger), unfinishedSurvivors: [], crashed, review: reviewLog, note: ''}
} catch (err) {
  if (!(err instanceof Blocked)) throw err // a bug in this script: fail loudly
  log(`blocked (${err.kind}) at ${err.where}`)
  // A block `park` could not carry on from has been rewound, or not, already.
  if (err.stopped === undefined) {
    // Read before the rewind: the unfinished unit is what `landing` names.
    unfinished.push(...(landing?.ledger ?? []))
    unfinishedCrashed += landing?.crashed ?? 0
    err.stopped = {kind: err.kind, where: err.where, detail: err.detail, rewound: await rewind(err)}
  }
  return blockedResult(err.stopped)
}

// ---------------------------------------------------------------------------
// Prompts, one per agent label. Each names the exact commands the agent must
// run. The agent files carry each role's standing rules; these prompts carry
// only what is particular to this job.
// ---------------------------------------------------------------------------

/** The change's own directory, which holds its note, plan, ledger and report. */
function changeDir() {
  return `docs/sdd/changes/${CHANGE}`
}

/** The change note: intent, non-goals, assumptions, defects. No criterion text. */
function notePath() {
  return `${changeDir()}/change.md`
}

function planPath() {
  return `${changeDir()}/plan.md`
}

/** Where an agent may read what the change is held to; it may edit none of them. */
function sources() {
  return `specification: ${SPEC_DIR}, change note: ${notePath()}, plan: ${planPath()}`
}

/**
 * The change's contract, as given to every agent that builds or judges it:
 * the added and modified criteria with their text, the removed ones, the
 * left-open lines added and the defects. A kind with no entries is left out.
 */
function describeContract() {
  const parts = []
  const section = (title, lines) => {
    if (lines.length > 0) parts.push(`${title}:\n${lines.join('\n')}`)
  }
  section('Added criteria', CONTRACT.added.map((c) => `- ${c.id}: ${c.text}`))
  section(
    'Modified criteria (the tests must now hold the new text)',
    CONTRACT.modified.map((c) => `- ${c.id}\n    before: ${c.before}\n    after:  ${c.after}`),
  )
  section('Removed criteria (no test may name them afterwards)', CONTRACT.removed.map((c) => `- ${c.id} (was: ${c.text})`))
  section(
    'Lines added under `## Left open on purpose` (what they name is deliberately not pinned)',
    CONTRACT.leftOpenAdded.map((l) => `- ${l.area}: ${l.line}`),
  )
  section(
    'Lines removed from `## Left open on purpose` (what they named is no longer deliberately unpinned)',
    CONTRACT.leftOpenRemoved.map((l) => `- ${l.area}: ${l.line}`),
  )
  section(
    'Defects (an existing criterion the code violates, with the input that shows it; the criterion is unchanged)',
    CONTRACT.defects.map((d) => `- ${d.id}: ${d.detail}`),
  )
  return `The contract of change \`${CHANGE}\`: what it changes in the system specification (${SPEC_DIR}), and the defects its note lists.\n\n${parts.join('\n\n')}`
}

/**
 * A chunk's criteria with the text the contract gives each (the new text of a
 * modified one); an id the contract does not carry is read from the area file.
 */
function criteriaOf(chunk) {
  const text = new Map([
    ...CONTRACT.added.map((c) => [c.id, c.text]),
    ...CONTRACT.modified.map((c) => [c.id, c.after]),
    ...CONTRACT.removed.map((c) => [c.id, `(removed) ${c.text}`]),
    ...CONTRACT.defects.map((d) => [d.id, `(defect) ${d.detail}`]),
  ])
  return chunk.acs
    .map((id) => `- ${id}: ${text.get(id) ?? `its text is in its area file under ${SPEC_DIR}`}`)
    .join('\n')
}

/** A unit's `impl` or `tests` branch; a chunk's are `sdd/<change>/<C>/<kind>`. */
function branchName(unit, kind) {
  return unit.branches?.[kind] ?? `sdd/${CHANGE}/${unit.id}/${kind}`
}

/** A review finding's `tests` or `fix` branch. */
function findingBranch(finding, kind) {
  return `sdd/${CHANGE}/review/${finding.id}/${kind}`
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
 * the agent began, `sdd-base` which existed before the change, so a test the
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
 * How an agent committing on the change branch leaves the tree. Other agents'
 * worktrees live under .claude/worktrees/ inside the repository and may
 * persist; an agent told to tidy whatever it finds would commit or delete them.
 */
function ownFilesNote() {
  return 'Then run `git status --porcelain`. Commit or remove only files you created in this job; never touch anything under `.claude/worktrees/` (other agents\' worktrees), and leave any other file you did not create as it is, naming it in your report.'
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
  if (NOTHING_TO_BUILD) return emptyPlanPrompt()
  return `You are planning the build of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push, and edit neither the specification (${SPEC_DIR}) nor the change note (${notePath()}).

${describeContract()}

Read the change note (${notePath()}), the area files the contract touches and the codebase, then write ${planPath()} in exactly this format:

    ---
    change: ${CHANGE}
    contract_sha256: <the output of: python3 "${input.pluginRoot}/tools/sddcheck.py" contract-hash ${CHANGE}>
    base: ${input.base}
    ---

    - [ ] **C1** — <title>
      AC: AC-<area>-1, AC-<area>-2
      Interface: <the public signatures this chunk exposes>
      Paths: <the source files that carry this chunk's criteria, and files it is expected to touch>
      Depends on: <chunk ids, or none>

One \`- [ ] **C<n>**\` line per chunk, numbered from C1, each followed by its four indented lines.

- Every added, modified and removed criterion and every defect in the contract is covered by at least one chunk; each chunk's \`AC:\` line names, by id, the criteria it covers (a defect by the id of the criterion it violates). A modified or removed criterion's chunk changes or deletes the existing tests that name it and makes the code follow; a chunk may change tests only, when the code already does what its criteria say.
- Plan nothing for a left-open line alone: it relaxes what the tests are held to and asks for no code.
- \`Interface:\` fixes the public names and signatures the chunk exposes. An implementer and a test writer will work from it separately, neither seeing the other's work, so it must be exact enough for both.
- Every chunk's \`Paths:\` names the source files that carry its criteria's behaviour, whether or not the chunk edits them, as well as the files it is expected to touch. A chunk that changes tests only is checked by planting breakage in those source files, so its Paths must name at least one. Otherwise \`Paths:\` is advisory. \`Depends on:\` names only earlier chunks whose interface this one uses; chunks with no dependency between them are built in parallel, so do not chain them needlessly.
- If the project has no test runner that \`${input.testCommand}\` can run, the first chunk sets one up. No chunk may change .sdd/config.toml: the gate fails a change that edits it.

- ${goAheadNote()}

Commit plan.md alone with the subject \`chore(${CHANGE}): plan\`. Leave the working tree clean.

Return \`chunks\` in plan order, each as {id, title, acs, interface, paths, dependsOn, done: false}, \`head\`: the output of \`git rev-parse HEAD\` after your commit, and \`goAhead\` as above.`
}

/**
 * What a planner is told about the operator's go-ahead. Dependencies the
 * project already declares are left out on purpose: every fresh worktree
 * fetches those, and asking about them would stop every build.
 */
function goAheadNote() {
  return 'Nothing in a build can pause or ask the operator: every chunk is built unattended, start to finish. So never write in the plan that a step waits for the operator or needs their go-ahead. If a chunk needs something only the operator can allow before it runs (downloading an image, tool or data set that the project\'s own files do not already declare as a dependency, a paid or external service, a credential, access outside the repository), plan the chunk as it must be and name each such thing in `goAhead`, one line each: the chunk id, what it needs, and why. The build then stops after your commit and the operator starts it again to allow them. Return an empty `goAhead` when there is none, which is the usual case.'
}

/**
 * The planner's prompt for a contract that changes only left-open lines: a
 * plan.md with the usual frontmatter and no chunk lines (design §7.6).
 */
function emptyPlanPrompt() {
  return `You are planning the build of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push, and edit neither the specification (${SPEC_DIR}) nor the change note (${notePath()}).

${describeContract()}

This contract changes no criterion and names no defect, so there is nothing to build: write ${planPath()} with this frontmatter and no chunk lines after it:

    ---
    change: ${CHANGE}
    contract_sha256: <the output of: python3 "${input.pluginRoot}/tools/sddcheck.py" contract-hash ${CHANGE}>
    base: ${input.base}
    ---

Commit plan.md alone with the subject \`chore(${CHANGE}): plan\`. Leave the working tree clean.

Return \`chunks\` as an empty list, and \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

function implPrompt(chunk) {
  return `${resetTo(chunk.start)}
Implement this chunk of the sdd change \`${CHANGE}\` (${sources()}):

${describeChunk(chunk)}

${describeContract()}

Make the code do what this chunk's criteria say: an added criterion's text, a modified one's new text, and for a removed one whatever the change note intends. For each defect this chunk covers, fix the code so the criterion holds for the defect's input. Never change an existing test, the specification or the change note.

${alreadyDoneNote()}

Test command: \`${input.testCommand}\`. Commit your work with a subject starting \`feat(${CHANGE}):\`, then publish it with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, the files you changed (or that you changed none), the test command's last lines and exit status, and anything in the spec or plan you found wrong or ambiguous.

${abortNote()}`
}

/**
 * What an implementer does when the code already meets its chunk's criteria
 * (a criterion added to pin behaviour that exists, often the answer to an
 * `unspecified` entry). A commit that changes no behaviour (a comment, a
 * rewording) would still make the chunk read as one that changed source, and
 * the saboteur would then plant in everything that commit touched: old code,
 * whose unpinned details come back as new questions for the operator. With no
 * commit the chunk is tests-only and is sabotaged through its criteria alone.
 */
function alreadyDoneNote() {
  return 'First check whether the code already does everything this chunk\'s criteria say, for the inputs they give. If it does, change nothing and commit nothing: a comment, a rename or a rewording is not a reason for a commit. Publish the branch at your start commit with the command below and say in `summary` that the code already met the criteria. The chunk is then checked through its tests alone.'
}

function testsPrompt(chunk) {
  return `${resetTo(chunk.start)}
Write the tests for this chunk of the sdd change \`${CHANGE}\` (${sources()}):

${describeChunk(chunk)}

${describeContract()}

Work from the criteria text above and the planned interface. Name each criterion your test covers by its id (\`AC-<area>-<n>\`) in the test file, as the project's tests already do; never copy a criterion's text into a file. For the criteria this chunk covers:
- Write tests for each added criterion, and for a modified one's new text.
- Change or delete the existing tests that name a modified or removed criterion: a modified one's tests must pin its new text, and no test may name a removed id afterwards. These, and any path the change note lists under \`## Other tests that change\`, are the only existing tests you may change.
- For each defect, write a test that reproduces it with the input it gives, naming the criterion; it fails on the code as it stands. An existing test of that criterion may be changed if it asserted the faulty behaviour.

Your tree holds everything before this chunk and none of its implementation. Commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha, each test with the criterion it covers, criteria you could not test and why, and any existing test you changed.

${abortNote()}`
}

function mergePrompt(chunk) {
  // --change applies the gate's history rules per branch, measured from the
  // note's base (a test from before the change that the contract does not
  // license; a test the implementer owns), so a breach is caught here, while
  // it can still be repaired.
  const check = (role, start, kind) =>
    `    python3 "${input.pluginRoot}/tools/sddcheck.py" test-integrity --change ${CHANGE} --role ${role} --start ${start} --head ${branchName(chunk, kind)}`
  return `You merge ${noun(chunk)} of the sdd change \`${CHANGE}\` onto the change branch. You work in the session's checkout, on the change branch, from the repository root; do not switch branches or push, and never edit a test file.

1. Check both branches first, from the repository root:

${check('implementer', chunk.implStart, 'impl')}
${check('test-writer', chunk.testsStart, 'tests')}

   Also record \`testsHead\`: the output of \`git rev-parse ${branchName(chunk, 'tests')}\`.

   Put every line either command prints in \`integrityViolations\`. If either exits non-zero without printing a finding (a usage or configuration error), put its error message there instead. If \`integrityViolations\` is not empty, stop here: merge nothing and report.

2. Merge both branches, tests first, one command at a time:

    git merge --no-ff -m "chore(${CHANGE}): merge ${chunk.id} tests" ${branchName(chunk, 'tests')}
    git merge --no-ff -m "chore(${CHANGE}): merge ${chunk.id} implementation" ${branchName(chunk, 'impl')}

   A branch already contained in HEAD reports "Already up to date"; that is fine. You resolve nothing, in any file. If a merge stops on a conflict, list the conflicting paths (\`git diff --name-only --diff-filter=U\`), then run \`git merge --abort\` and stop: do not run the other merge or the tests. Report \`conflict: true\`, the paths in \`conflictPaths\`, \`conflictBranch\` as \`tests\` or \`impl\` for the branch whose merge conflicted, \`testsPass: false\` and empty \`failures\`. Without a conflict, report \`conflict: false\`, empty \`conflictPaths\` and an empty \`conflictBranch\`.

3. Run the whole test command from the repository root:

    ${input.testCommand}

   \`testsPass\` is true only if it exits 0. List each failing test in \`failures\` with its failure message. If it fails with no identifiable failing test (a compile, import or collection error), report one failure whose \`test\` is \`${input.testCommand}\` and whose \`message\` is the last lines of its output.

4. Whether or not you stopped early, run:

    git diff --name-only ${chunk.preMerge}..HEAD

   Report \`sourceChanged\`: true if it lists any path that matches none of \`test_globs\` in .sdd/config.toml and is not under docs/sdd/, otherwise false.

${ownFilesNote()} Return \`head\`: the output of \`git rev-parse HEAD\` when you finish.`
}

function arbiterPrompt(chunk, failures) {
  const list = failures.map((f, i) => `${i + 1}. ${f.test}\n   ${f.message}`).join('\n')
  return `You are the arbiter for chunk ${chunk.id} of the sdd change \`${CHANGE}\`. Its tests and implementation were written separately from the same spec and plan, and after merging these tests fail:

${list}

${describeChunk(chunk)}

${describeContract()}

The spec is the contract above and, for any criterion it does not carry, the area files under ${SPEC_DIR}. Read them, the change note (${notePath()}), the plan (${planPath()}), the failing tests and the code in the session's checkout. Change nothing: no edits, no commits, no branch switches.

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
Repair the implementation of chunk ${chunk.id} of the sdd change \`${CHANGE}\` (${sources()}). Your tree is the change branch with the chunk's code and tests merged. The arbiter ruled that the code departs from the spec here:

${describeRulings(rulings)}

The failing tests reported:
${messages}

Make the spec's behaviour hold in the code; never change a test. Test command: \`${input.testCommand}\`. Commit with a subject starting \`fix(${CHANGE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, the files you changed, and the test command's last lines and exit status.

${abortNote()}`
}

function fixTestPrompt(chunk, rulings) {
  return `${resetTo(chunk.testsHead)}
Repair the tests of chunk ${chunk.id} of the sdd change \`${CHANGE}\` (${sources()}). Your tree is this chunk's tests branch, without its implementation. An arbiter found that a test departs from the spec:

${describeRulings(rulings)}

Make the tests pin the behaviour the spec requires for these inputs. Commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha and each test you changed or added.

${abortNote()}`
}

function fixConflictPrompt(chunk, paths) {
  return `${resetTo(tip)}
Your tree is the change branch of the sdd change \`${CHANGE}\` (${sources()}). Merging your implementation of chunk ${chunk.id} onto it conflicted in:

${paths.map((p) => `- ${p}`).join('\n')}

Your earlier branch conflicts with the tip: this is the one job in which your role lets you merge. Bring your own earlier work across onto this tree (cherry-picking your own commits is equally fine):

    git merge ${branchName(chunk, 'impl')}

Resolve the conflicts in source files only, keeping both sides' intent. Never edit a test file: if a conflict is in a test path, run \`git merge --abort\` and return \`aborted: true\` naming the path. Run \`${input.testCommand}\`, then commit the merge with a subject starting \`fix(${CHANGE}):\` and publish with:

    git branch -f ${branchName(chunk, 'impl')} HEAD

Return \`branch\` (${branchName(chunk, 'impl')}) and \`summary\`: the commit sha, how you resolved each conflict, and the test command's last lines and exit status.

${abortNote()}`
}

function replanPrompt(chunk, rulings) {
  // The one agent outside a worktree that is told to reset: it rewinds the
  // change branch to the tip before this chunk's merges (see `preMerge`),
  // which discards only this chunk's failed work.
  return `You work in the session's checkout, on the change branch; do not switch branches or push, and edit neither the specification (${SPEC_DIR}) nor the change note (${notePath()}). First, discard chunk ${chunk.id}'s failed merges from the change branch by running exactly:

    git reset --hard ${chunk.preMerge}

The planned interface of chunk ${chunk.id} of the sdd change \`${CHANGE}\` is wrong. The arbiter ruled:

${describeRulings(rulings)}

${describeChunk(chunk)}

Then amend this chunk's entry in ${planPath()} so the spec can be met through its interface. Change only this chunk: keep its id, its acceptance criteria and its \`Depends on:\` line, and leave its checkbox unticked. Commit plan.md alone with the subject \`chore(${CHANGE}): amend plan for ${chunk.id}\`. Leave the working tree clean.

Return \`chunk\`: the amended chunk as {id, title, acs, interface, paths, dependsOn, done: false}, and \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

function rewindPrompt(unit) {
  // Non-isolated and told to reset, like replan: it discards only the work of
  // the chunk or finding being landed, which is everything after its preMerge.
  return `The build of the sdd change \`${CHANGE}\` has stopped while ${noun(unit)} was unfinished. You work in the session's checkout, on the change branch; do not switch branches or push. Discard its unfinished work by running exactly:

    git reset --hard ${unit.preMerge}

Return \`head\`: the output of \`git rev-parse HEAD\` afterwards.`
}

/**
 * The close prompt. `entries` are this chunk's sabotage ledger entries; they
 * are recorded in the same commit as the tick. They replace any entries an
 * earlier, unfinished attempt at this chunk left in the ledger.
 */
function closePrompt(chunk, entries) {
  return `Close chunk ${chunk.id} of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push.

In ${planPath()}, change the line \`- [ ] **${chunk.id}**\` to \`- [x] **${chunk.id}**\` and change nothing else in the file.

In ${changeDir()}/sabotage.json (create it as {"entries": []} if it does not exist), remove every entry of the \`entries\` array whose \`"chunk"\` is \`"${chunk.id}"\`, keep all other entries as they are, and append these:

${JSON.stringify(entries, null, 2)}

Commit both files together with the subject \`chore(${CHANGE}): close ${chunk.id}\`. The gate fails on uncommitted files. ${ownFilesNote()}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.

${clearWorktreesNote()}`
}

/**
 * The amend commit's prompt for a scoped amendment: take the `redo` chunks out
 * of plan.md and their entries out of the ledger, append chunks for `COVER`,
 * and write the new contract_sha256. Everything else in the plan stands.
 */
function scopedAmendPrompt(first, chunks) {
  const redo = chunks.filter((c) => REDO.has(c.id))
  const built = redo.filter((c) => c.done).map((c) => c.id)
  const ids = redo.map((c) => `**${c.id}**`).join(', ')
  const appending = COVER.length > 0
  const takeOut = redo.length === 0 ? 'Every existing chunk stands: leave each chunk line, its checkbox and its indented lines exactly as they are.' : `What these chunks were planned for has changed, so they are planned again: ${ids}. Delete each one's chunk line and its indented lines from ${planPath()}. Every other chunk stands, built or not: leave its line, its checkbox and its indented lines exactly as they are, and never untick one.

In ${changeDir()}/sabotage.json, if it exists, remove every entry of the \`entries\` array whose \`"chunk"\` is one of ${redo.map((c) => `\`"${c.id}"\``).join(', ')} and keep all other entries as they are.`
  const onBranch = built.length === 0 ? '' : `

${built.join(', ')} ${built.length === 1 ? 'was' : 'were'} already built: that code and those tests are on the change branch, written for the contract as it was. The chunks you append change that work to follow the contract as it now stands; they do not start again, and their titles say what changes.`
  const head = `You are amending the plan of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push, and edit neither the specification (${SPEC_DIR}) nor the change note (${notePath()}).

${describeContract()}

The change was amended and approved again after ${planPath()} was written. The amendment changed part of the contract, and only the chunks that part belongs to are planned again; the rest of the plan, and everything already built for it, is kept.

${takeOut}${onBranch}

In ${planPath()}'s frontmatter, replace the \`contract_sha256:\` value with the output of:

    python3 "${input.pluginRoot}/tools/sddcheck.py" contract-hash ${CHANGE}

and change nothing else in the frontmatter.`
  const commit = `Commit ${planPath()}${redo.length > 0 ? ` and ${changeDir()}/sabotage.json (if you changed it) together` : ' alone'} with the subject \`chore(${CHANGE}): amend plan\`. Leave the working tree clean.`
  if (!appending) {
    return `${head}

No criterion of the contract is left without a chunk, so append none.

${commit}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
  }
  return `${head}

These criteria and defects of the contract now have no chunk: ${COVER.join(', ')}.

Read the change note, the area files they belong to and the codebase, then append to ${planPath()}, after its last chunk, the chunks that build them, numbered on from \`**${first}**\` (never reuse the id of a chunk you deleted), each in the plan's format:

    - [ ] **${first}** — <title>
      AC: AC-<area>-<n>, ...
      Interface: <the public signatures this chunk exposes>
      Paths: <the source files that carry this chunk's criteria, and files it is expected to touch>
      Depends on: <ids of chunks still in the plan, or none>

- Every criterion and defect listed above is covered by at least one appended chunk, and an appended chunk covers only those. Each appended chunk's \`AC:\` line names them by id (a defect by the id of the criterion it violates); never copy a criterion's text into plan.md. A modified or removed criterion's chunk changes or deletes the existing tests that name it and makes the code follow.
- \`Interface:\` fixes the public names and signatures the chunk exposes. An implementer and a test writer will work from it separately, neither seeing the other's work, so it must be exact enough for both. Keep the interfaces the standing chunks were built against.
- Every appended chunk's \`Paths:\` names the source files that carry its criteria's behaviour, whether or not the chunk edits them, as well as the files it is expected to touch. \`Depends on:\` names only chunks whose interface this one uses, and never a deleted one.
- No chunk may change .sdd/config.toml: the gate fails a change that edits it.
- ${goAheadNote()}

${commit}

Return \`chunks\`: only the chunks you appended, in plan order, each as {id, title, acs, interface, paths, dependsOn, done: false}, \`head\`: the output of \`git rev-parse HEAD\` after your commit, and \`goAhead\` as above.`
}

// The command a sabotage agent runs after each planted edit. With a focused
// command it is run over every test file the change has added or changed so
// far, not the whole suite: an edit that only an unrelated test would notice is
// then reported as not caught, which costs an extra test, never a missed gap.
function sabotageCommand() {
  if (!FOCUSED) return `Test command: \`${input.testCommand}\`.`
  return `Test command for this job: \`${FOCUSED}\`, with \`{files}\` replaced by the change's test files, space-separated: the paths \`git diff --name-only ${input.base}..${tip}\` lists that match \`test_globs\` in .sdd/config.toml and still exist. Work that list out once and use the same command for every run. The project's whole test command (\`${input.testCommand}\`) has already passed on this tree; do not run it.`
}

/**
 * Where a saboteur plants. Normally the source files the chunk's merges
 * changed. A chunk whose merges changed no source file (a reworded criterion,
 * or one added for behaviour the code already has: its diff holds tests only)
 * has no diff to plant in, so the saboteur plants in the source files its
 * Paths name, and only in code carrying the behaviour its criteria describe
 * (design §7.6).
 */
function plantWhere(chunk) {
  if (chunk.sourceChanged === false) {
    return `This chunk's merges changed no source file: its diff holds tests only. Plant edits in the source files its Paths line names, leaving out test files (\`test_globs\` in .sdd/config.toml) and everything under docs/sdd/:

${chunk.paths.map((path) => `    ${path}`).join('\n')}

and only in code that carries the behaviour its criteria describe:

${criteriaOf(chunk)}`
  }
  // The chunk's own lines, not the whole of each file it touched: in a file
  // that existed before the chunk, the code it left alone belongs to an earlier
  // chunk (or to no change at all), was sabotaged then if at all, and every
  // unpinned detail found in it again would go back to the operator as a new
  // question about code this chunk never wrote.
  return `The chunk's changed files are those this command lists:

    git diff --name-only ${chunk.preMerge}..${tip}

leaving out test files (\`test_globs\` in .sdd/config.toml) and everything under docs/sdd/. Plant edits only in the remaining source files, and in each only in the code the chunk added or changed, which this shows:

    git diff ${chunk.preMerge}..${tip} -- <file>

A file the chunk created is the chunk's throughout. In a file that existed before it, code the chunk left as it found it is not this chunk's to test: plant nothing there, even where an edit would go unnoticed.`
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
Check whether the tests notice breakage in chunk ${chunk.id} of the sdd change \`${CHANGE}\` (${sources()}). Your tree is the change branch with the chunk merged and its tests passing.

${plantWhere(chunk)}

${sabotageCommand()} Run it once on the clean tree first. Report \`baselinePassed\`: true only if it exits 0. If it does not, put its last lines in \`baselineOutput\`, plant nothing and return no edits; otherwise \`baselineOutput\` may be empty.
${mutation}
Describe behaviour in your own words; do not quote a criterion's text (it is recorded in sabotage.json).
Return every edit you planted in \`edits\`, each as {behaviour, caught, crashed}: \`behaviour\` gives the input, the wrong result the edit produces and the right result the spec requires, never quoting code or naming the line; \`caught\` is true only if a test failed; \`crashed\` is true if the suite failed before any test ran (an import or syntax error), which shows nothing about behaviour, with \`caught\` false. Commit nothing, publish no branch, and leave the tree clean.`
}

/** `context`, when given, is a paragraph placed after the list of edits. */
function classifyPrompt(chunk, survivors, context = '') {
  const list = survivors.map((e) => `- ${e.id}: ${e.behaviour}`).join('\n')
  return `You judge edits the test suite did not notice in chunk ${chunk.id} of the sdd change \`${CHANGE}\`. A saboteur planted each edit in the chunk's code, ran the test command, and no test failed. Each is described as behaviour:

${list}
${context ? `\n${context}\n` : ''}
${describeContract()}

The specification is every area file under ${SPEC_DIR}: its criteria, and its \`## Left open on purpose\` section, which names aspects the project deliberately does not pin. Read them, the change note (${notePath()}), the plan (${planPath()}) and the code in the session's checkout. Change nothing: no edits, no commits, no branch switches.

Describe behaviour in your own words; do not quote a criterion's text (\`reason\` and \`question\` are recorded in sabotage.json).
Give one ruling per id, with \`reason\` and \`question\` always present (empty when not asked for):
- \`equivalent\`: the change described alters no result a caller could observe, for any input, or only something a \`## Left open on purpose\` line names. \`reason\` says why, in terms of behaviour (naming the line, if one applies).
- \`unspecified\`: a caller could observe the change, and the specification neither requires nor releases the behaviour it alters: no criterion decides it and no left-open line names it. \`question\` is the question the operator must settle, in plain words (for example, what result a given input should have); \`reason\` may say what was looked at. No test is written; the specification will be amended.
- \`test\`: a criterion requires the behaviour the change breaks. A test will be written for it; \`reason\` may name the criterion.
When in doubt between \`equivalent\` and the others, it is not equivalent; when a criterion can fairly be read to decide the behaviour, it is \`test\`.`
}

/** What a re-classifier is told about the entries it is given (design §7.6). */
function reclassifyContext() {
  return 'An earlier run of this build recorded each of these edits `unspecified`: the specification then neither required nor released what it changes. The specification may have been amended since, and the code may have changed with it; the contract below is what the change holds now. Rule on each again against the specification and the code as it now stands: a `## Left open on purpose` line that names the behaviour makes it `equivalent` (name the line in `reason`); a criterion that decides it makes it `test`; one the specification still does not decide stays `unspecified`. For `test`, also give `behaviour`: a change to the code as it now stands that the specification now forbids, in your own words and never quoting a criterion: the input, the result the specification requires, and the wrong result the change would give. If the criterion requires the very result the earlier edit produced, describe the opposite change, so the planted change always breaks what is now required. For the other rulings, `behaviour` is empty.'
}

/** What the classifier is told when asked only what a left-open line releases. */
function releaseContext() {
  return 'An earlier run of this build recorded each of these edits `unspecified`: the specification then neither required nor released what it changes. The specification has been amended since; the contract below is what the change holds now. Rule `equivalent` on an edit only when a `## Left open on purpose` line now names the behaviour it changes, and name that line in `reason`. Rule `unspecified` on every other edit, with its question as it stands, whether or not a criterion now decides it: those are ruled on again once the build has finished its chunks. Give no `test` ruling here; `behaviour` is empty.'
}

/**
 * The amend commit's prompt: `plan-amend` (criteria were added: append chunks
 * for them, the first numbered `first`) or `record-amend` (no criterion
 * added: left-open lines, or only an edit of the note's prose; append none). Both write the new contract_sha256 into plan.md.
 */
function amendPrompt(first, chunks = []) {
  if (AMEND.redo !== undefined) return scopedAmendPrompt(first, chunks)
  const appending = AMEND.added.length > 0
  const hash = `In ${planPath()}'s frontmatter, replace the \`contract_sha256:\` value with the output of:

    python3 "${input.pluginRoot}/tools/sddcheck.py" contract-hash ${CHANGE}

and change nothing else in the frontmatter.`
  const commit = `Commit ${planPath()} alone with the subject \`chore(${CHANGE}): amend plan\`. Leave the working tree clean.`
  const opening = `You are amending the plan of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push, and edit neither the specification (${SPEC_DIR}) nor the change note (${notePath()}).

${describeContract()}

The change was amended and approved again after ${planPath()} was written, and the amendment ${appending ? 'only adds criteria (and perhaps lines under `## Left open on purpose`)' : 'adds no criterion: it may add lines under `## Left open on purpose` or only edit the change note'}. The plan's existing chunks stand: leave every existing chunk line, its checkbox and its indented lines exactly as they are.`
  if (!appending) {
    return `${opening} The contract changed without adding a criterion, so it asks for no new code: append no chunk.

${hash}

${commit}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
  }
  return `${opening}

These criteria are new since the plan was written:

${AMEND.added.map((c) => `- ${c.id}: ${c.text}`).join('\n')}

Read the change note, the area files they belong to and the codebase, then append to ${planPath()}, after its last chunk, the chunks that build these criteria, numbered on from the last (the first is \`**${first}**\`), each in the plan's format:

    - [ ] **${first}** — <title>
      AC: AC-<area>-<n>, ...
      Interface: <the public signatures this chunk exposes>
      Paths: <the source files that carry this chunk's criteria, and files it is expected to touch>
      Depends on: <chunk ids, existing or appended, or none>

- Every criterion listed above is covered by at least one appended chunk, and an appended chunk covers only criteria listed above. Each appended chunk's \`AC:\` line names, by id, the added criteria it covers; never copy a criterion's text into plan.md.
- \`Interface:\` fixes the public names and signatures the chunk exposes. An implementer and a test writer will work from it separately, neither seeing the other's work, so it must be exact enough for both.
- Every appended chunk's \`Paths:\` names the source files that carry its criteria's behaviour, whether or not the chunk edits them, as well as the files it is expected to touch. \`Depends on:\` names only chunks whose interface this one uses.
- No chunk may change .sdd/config.toml: the gate fails a change that edits it.
- ${goAheadNote()}

${hash}

${commit}

Return \`chunks\`: only the chunks you appended, in plan order, each as {id, title, acs, interface, paths, dependsOn, done: false}, \`head\`: the output of \`git rev-parse HEAD\` after your commit, and \`goAhead\` as above.`
}

/** The record commit of a re-classification: the changed entries, sabotage.json only. */
function recordLedgerPrompt(changed) {
  return `Record re-classified sabotage entries of the sdd change \`${CHANGE}\`. You work in the session's checkout, on the change branch; do not switch branches or push.

In ${changeDir()}/sabotage.json, replace each entry of the \`entries\` array whose \`"id"\` is one of those below with the entry given here, exactly as given (an entry given without a \`question\` has none), and keep every other entry as it is:

${JSON.stringify(changed, null, 2)}

Do not touch ${planPath()} or any other file. Commit sabotage.json alone with the subject \`chore(${CHANGE}): reclassify sabotage entries\`. The gate fails on uncommitted files. ${ownFilesNote()}

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

/** The boundary commit that ends a landed review finding. */
function landPrompt(finding) {
  return `Review finding ${finding.id} of the sdd change \`${CHANGE}\` has landed. You work in the session's checkout, on the change branch; do not switch branches or push, and change no file. Run exactly:

    git commit --allow-empty -m "chore(${CHANGE}): land review finding ${finding.id}"

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}

/** A finished chunk's branch shas, for a kill test on it. */
function branchesPrompt(chunk) {
  return `Report the commits two branches of the sdd change \`${CHANGE}\` point to. You work in the session's checkout; change nothing and never switch branches.

For each, run \`git rev-parse --verify --quiet refs/heads/<branch>\`:

- \`impl\`: ${branchName(chunk, 'impl')}
- \`tests\`: ${branchName(chunk, 'tests')}

Return \`impl\` and \`tests\`: each the command's output, or an empty string when the branch does not exist.`
}

/**
 * How a test writer whose tree is older than the change branch keeps its new
 * files from colliding with what has landed there since. A tests branch is cut
 * from where its chunk (or the change) started, so it holds none of the test
 * files later chunks, kill rounds or review findings added; a new file at a
 * path one of those took is a conflict when the branch is merged, which blocks
 * the run and rewinds the unit. The agent reads the names only: the commit
 * holds the implementation it must not see. `extra` is appended.
 */
function freePathsNote(extra = '') {
  return `The change branch has moved on since your tree was cut, and a file you create at a path taken there cannot be merged. Before you create any file, list the paths taken since:

    git diff --name-only --diff-filter=A HEAD ${tip}

Create no file at a path it lists; choose another name. Read the names only: never open, show or check out a file from that commit, which holds the implementation.${extra}`
}

/** The planted edits of a kill round, one `- <id>: <behaviour>` line each. */
function describeEdits(open) {
  return open.map((e) => `- ${e.id}: ${e.behaviour}`).join('\n')
}

function killTestPrompt(chunk, open, round) {
  const again =
    round > 1
      ? '\nA test added for each of these earlier did not catch its change when it was planted again; pin each behaviour more precisely.\n'
      : ''
  return `${resetTo(chunk.testsHead)}
Add tests to chunk ${chunk.id} of the sdd change \`${CHANGE}\` (${sources()}). Your tree is this chunk's tests branch, without its implementation. Someone changed the chunk's code in each of these ways, one at a time, and no test noticed:

${describeEdits(open)}

For each one, write a test that pins the behaviour the spec requires there, so that the change would fail it.
${again}
${freePathsNote(chunk.done ? ' Chunk ' + chunk.id + ' was finished by an earlier run and later chunks may have changed its test files on the change branch, so put these tests in new files of their own rather than adding to an existing one.' : '')}

Commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${branchName(chunk, 'tests')} HEAD

Return \`branch\` (${branchName(chunk, 'tests')}) and \`summary\`: the commit sha and each test you added, with the id of the change it is for.

${abortNote()}`
}

function verifyKillPrompt(chunk, open) {
  return `${resetTo(tip)}
Your tree is the change branch of the sdd change \`${CHANGE}\` (${sources()}) with chunk ${chunk.id} merged, including tests just added to catch these changes, which the suite earlier failed to notice:

${describeEdits(open)}

${sabotageCommand()} First run it once on the clean tree. Report \`baselinePassed\`: true only if it exits 0; if it does not, plant nothing and return an empty \`caught\`.

${
  chunk.done
    ? `Chunk ${chunk.id} was finished by an earlier run; the changes were planted in its code, which the source files its Paths line names carry (${chunk.paths.join(', ')}).`
    : chunk.sourceChanged === false
    ? `The chunk changed no source file; the changes were planted in the source files its Paths line names (${chunk.paths.join(', ')}).`
    : `The chunk's source files are among those \`git diff --name-only ${chunk.preMerge}..${tip}\` lists.`
} Take the changes one at a time: plant that one change again, and only it, run the same command again, then restore the file (\`git checkout -- <file>\`) and check no tracked changes remain before the next.

Return \`caught\`: the ids of the changes a test failed on while each was in place. A crash before any test runs is not a catch. Commit nothing and publish no branch.`
}

function refsPrompt(chunks) {
  const list = chunks.map((c) => `- ${c.id}: ${branchName(c, 'tests')}`).join('\n')
  return `Report the commit each of these branches of the sdd change \`${CHANGE}\` points to. You work in the session's checkout; change nothing and never switch branches.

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
  // Behaviour the specification does not decide cannot be a behaviour finding:
  // there is no required result for a test to pin. The operator settles it.
  const open = ledger.filter((e) => e.outcome === 'unspecified')
  const unspecified =
    open.length > 0
      ? `
The sabotage check found behaviour the specification does not decide; each is recorded for the operator with its question:

${open.map((e) => `- ${e.id}: ${e.behaviour}\n  Question: ${e.question}`).join('\n')}

Behaviour the specification does not decide, these or any other, is advisory, never a behaviour finding.
`
      : ''
  return `Review the sdd change \`${CHANGE}\` cold. Its spec is the contract below together with the system specification (${SPEC_DIR}); its note is ${notePath()}. The change is everything from ${input.base}, the note's base, where the change branch started, to ${tip}, the change-branch tip:

${describeContract()}

The diff:

    git diff ${input.base}..${tip}

You work in the session's checkout, at that tip. Change nothing, commit nothing, and never switch branches.

Report each finding with its \`kind\`:
- \`behaviour\`: the code does something the spec rules out, or fails to do something it requires. \`claim\` says what is wrong in one sentence. \`behaviour\` gives a concrete input, the result the spec requires (cite the criterion or passage), the result the code produces, and whether you saw that result by running it or worked it out by reading. \`chunk\` names the earliest chunk in ${planPath()} whose code is involved (its id, such as C1).
- \`advisory\`: anything else worth the operator's attention (naming, structure, clarity, a risk you cannot pin to an input). \`behaviour\` and \`chunk\` may be empty.
${unspecified}${settled}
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
A reviewer of the sdd change \`${CHANGE}\` (${sources()}) reports that the code does not do what the spec requires:

${describeFinding(finding)}

${again}
Your tree does not hold the code this is about. Write a test that pins the behaviour the spec requires for this input, so that it fails if the report is right and passes if the code already does what the spec requires.

Put it in one new test file of its own whose name carries \`${file}\` (for example \`test_${file}\` with the project's usual extension), in a place the project's \`test_globs\` (in .sdd/config.toml) collect. Change no existing file.

${freePathsNote()}

Commit with a subject starting \`test(${CHANGE}):\`, then publish with:

    git branch -f ${findingBranch(finding, 'tests')} HEAD

Return \`branch\` (${findingBranch(finding, 'tests')}) and \`summary\`: the commit sha, the test file and the test's name.

${abortNote()}`
}

function findingRunPrompt(finding) {
  const branch = findingBranch(finding, 'tests')
  return `${resetTo(tip)}
Run one new test against the change branch of the sdd change \`${CHANGE}\` (${sources()}). In your worktree, merge the branch that holds it:

    git merge --no-ff -m "chore(${CHANGE}): try ${finding.id} test" ${branch}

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
Fix the sdd change \`${CHANGE}\` (${sources()}). A cold review reported, and a test confirmed, that the code does not do what the spec requires:

${describeFinding(finding)}

${bring}

Make that test and the whole test command (\`${input.testCommand}\`) pass by changing source files only; never change or commit a test file. Commit with a subject starting \`fix(${CHANGE}):\`, then publish with:

    git branch -f ${branchName(unit, 'impl')} HEAD

Return \`branch\` (${branchName(unit, 'impl')}) and \`summary\`: the commit sha, the files you changed, and the test command's last lines and exit status.

${abortNote()}`
}
