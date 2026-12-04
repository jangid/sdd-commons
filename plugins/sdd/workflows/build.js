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
//             the arbiter and its rulings are repaired; finally `close:<C>`
//             ticks the chunk in plan.md.
//   Sabotage  (added by the next task) the saboteur and its repairs.
//   Review    (added by the next task) the cold review loop.
//
// Arguments (`args`):
//   feature, base, head  the feature name, the commit the feature branch left
//                        main at, and the feature-branch tip when the run starts
//   testCommand          the project's whole test command
//   mutationCommand      the project's diff-scoped mutation command, or ''
//   pluginRoot           the installed plugin's directory (for sddcheck.py)
//   chunks               null to plan, else [{id, title, acs, interface, paths,
//                        dependsOn, done}]
//   maxAttempts          repair rounds allowed per chunk (default 3)
//   maxReviewRounds      cold-review rounds allowed (default 3)
//
// Returns:
//   {status: 'built' | 'blocked',
//    head,                              the feature-branch tip the run ended at
//    blocked: null | {kind: 'spec' | 'attempts' | 'agent-died' | 'integrity',
//                     where, detail, rewound},
//    chunks: [{id, attempts}],          one entry per chunk this run worked on
//    sabotage: [entry],                 sabotage ledger entries (next task)
//    review: {rounds, confirmed, dropped, advisory}}
//
// The feature-branch tip. A worktree agent does not start at the session's
// commit (it starts at the remote default branch), so every worktree agent is
// told to `git reset --hard` to an explicit target first. Agents that commit on
// the feature branch (plan, merge, replan, close, rewind) run without isolation in the
// session's checkout and each returns the new tip as `head`; the latest one is
// the tip from then on. Of those, only `replan` and `rewind` are told to
// reset: each rewinds the feature branch to the tip before the chunk's merges.
//
// A blocked run leaves the feature branch at the last point no unfinished
// chunk had touched: when the block comes after the chunk's first merge was
// attempted, `rewind:<C>` resets the branch to that chunk's `preMerge` before
// the script returns (`blocked.rewound` says whether it happened).
// ---------------------------------------------------------------------------

const input = args ?? {}
for (const key of ['feature', 'base', 'head', 'testCommand', 'pluginRoot']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`build: args.${key} is required`)
  }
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

// --- Blocking ---------------------------------------------------------------

// Thrown anywhere below to end the run; caught once, at the bottom of the
// main flow, and turned into the `blocked` result. Nothing is dispatched after
// it is thrown, because every dispatch below is awaited in sequence.
class Blocked extends Error {
  constructor(kind, where, detail) {
    super(`${kind} at ${where}: ${detail}`)
    this.kind = kind
    this.where = where
    this.detail = detail
  }
}

// The chunk being landed once its first merge has been attempted, until it
// closes: a block while this is set leaves that chunk's work on the feature
// branch, so the run rewinds to its `preMerge` before returning.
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
// reported (`testsHead`), which is also what a `fix-test` is reset to. Neither
// is ever taken from the agent being checked.
//
// `preMerge` is the tip immediately before a chunk's first merge (and again
// before the first merge after a replan). Merges run one chunk at a time and a
// chunk runs through to `close` before the next chunk's merge starts, so
// everything after `preMerge` on the feature branch belongs to this chunk
// alone; a replan rewinds the feature branch to it, so the redone chunk starts
// from a tree without its failed work, and a block rewinds to it, so a resumed
// run does the same.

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
      agent(j.prompt, {label: j.label, phase: 'Build', schema: j.schema, agentType: j.agentType, isolation: 'worktree'}),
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
 * Run `merge:<C>` and adopt the tip it returns. Blocks on any integrity
 * finding, and on a conflict while merging the tests branch: that branch holds
 * only the test writer's tests on top of the chunk start, so a conflict there
 * means another branch touched those test paths.
 */
async function merge(chunk) {
  const label = `merge:${chunk.id}`
  const result = await dispatch(label, mergePrompt(chunk), {phase: 'Build', schema: MERGE})
  tip = result.head
  chunk.testsHead = result.testsHead
  if (result.integrityViolations.length > 0) {
    throw new Blocked('integrity', label, result.integrityViolations.join('\n'))
  }
  // Every later test repair is reset to this sha; without it there is no
  // target, so the merge did not do its job.
  if (result.testsHead === '') {
    throw new Blocked('agent-died', label, `the merge reported no sha for ${branchName(chunk, 'tests')}`)
  }
  if (result.conflict && result.conflictBranch !== 'impl') {
    const paths = result.conflictPaths.join(', ')
    throw new Blocked('integrity', label, `conflict merging ${branchName(chunk, 'tests')}: ${paths}`)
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
 * Land one chunk whose implementer and test writer have run: merge, repair
 * until the merge is clean and the tests pass or the attempts run out, then
 * close. Returns nothing; any failure it cannot settle throws Blocked.
 */
async function land(chunk) {
  const entry = {id: chunk.id, attempts: 0}
  chunkLog.push(entry)
  chunk.preMerge = tip
  landing = chunk
  let result = await merge(chunk)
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
  const closed = await dispatch(`close:${chunk.id}`, closePrompt(chunk, []), {phase: 'Build', schema: HEAD})
  tip = closed.head
  landing = null // closed: nothing of this chunk is left to undo
}

/**
 * After a block, rewind the feature branch past the unfinished chunk's work.
 * Returns whether it was rewound; a dead rewind agent does not raise a second
 * block, it adds the command to `block.detail` for the operator to run.
 */
async function rewind(block) {
  if (landing === null) return false // nothing merged for an unfinished chunk
  const chunk = landing
  let result = null
  try {
    result = await agent(rewindPrompt(chunk), {label: `rewind:${chunk.id}`, phase: 'Build', schema: HEAD})
  } catch {
    result = null
  }
  const command = `git reset --hard ${chunk.preMerge}`
  if (result === null || result === undefined) {
    block.detail += `\nThe feature branch still holds ${chunk.id}'s unfinished work; rewind it with: ${command}`
    return false
  }
  // A rewind that ended anywhere but the sha it was given did not do its job;
  // the tip stays the last one trusted, and the operator gets the command.
  if (result.head !== chunk.preMerge) {
    block.detail += `\nThe rewind reported the feature branch at ${result.head}, not ${chunk.preMerge}; check it and rewind it with: ${command}`
    return false
  }
  tip = result.head
  return true
}

// --- Later phases (filled in by the next task) -------------------------------

/** The sabotage check over the built chunks; returns ledger entries. */
async function sabotage(built) {
  phase('Sabotage')
  return []
}

/** The cold review loop; returns its counts and findings. */
async function review() {
  phase('Review')
  return {rounds: 0, confirmed: [], dropped: [], advisory: []}
}

// --- Main flow --------------------------------------------------------------

const EMPTY_REVIEW = {rounds: 0, confirmed: [], dropped: [], advisory: []}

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

  phase('Build')
  const built = []
  for (const group of schedule) {
    log(`wave: ${group.map((c) => c.id).join(', ')}`)
    await dispatchWork(group)
    // Merges run one chunk at a time: each starts from wherever the previous
    // one left the tip, so no two agents commit on the feature branch at once.
    for (const chunk of group) {
      await land(chunk)
      built.push(chunk)
    }
  }

  const ledger = await sabotage(built)
  const reviewed = await review()
  return {status: 'built', head: tip, blocked: null, chunks: chunkLog, sabotage: ledger, review: reviewed}
} catch (err) {
  if (!(err instanceof Blocked)) throw err // a bug in this script: fail loudly
  log(`blocked (${err.kind}) at ${err.where}`)
  const rewound = await rewind(err)
  return {
    status: 'blocked',
    head: tip,
    blocked: {kind: err.kind, where: err.where, detail: err.detail, rewound},
    chunks: chunkLog,
    sabotage: [],
    review: EMPTY_REVIEW,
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

function branchName(chunk, kind) {
  return `sdd/${FEATURE}/${chunk.id}/${kind}`
}

/** How a worktree agent stops when it cannot do the job within its role. */
function abortNote() {
  return 'If you cannot do this job without breaking your role\'s rules, commit and publish nothing and return `aborted: true` with the reason in `reason`. Otherwise return `aborted: false` and an empty `reason`.'
}

/** The two commands every worktree agent runs first (design §12, decision 1). */
function resetTo(target) {
  return [
    'Before anything else, run exactly these two commands in your worktree:',
    '',
    `    git reset --hard ${target}`,
    '    git update-ref refs/worktree/sdd-start HEAD',
    '',
  ].join('\n')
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
  const check = (role, start, kind) =>
    `    python3 "${input.pluginRoot}/tools/sddcheck.py" test-integrity --role ${role} --start ${start} --head ${branchName(chunk, kind)}`
  return `You merge chunk ${chunk.id} of the sdd feature \`${FEATURE}\` onto the feature branch. You work in the session's checkout, on the feature branch, from the repository root; do not switch branches or push, and never edit a test file.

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

Leave the working tree clean. Return \`head\`: the output of \`git rev-parse HEAD\` when you finish.`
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

function rewindPrompt(chunk) {
  // Non-isolated and told to reset, like replan: it discards only the work of
  // the chunk being landed, which is everything after its preMerge.
  return `The build of the sdd feature \`${FEATURE}\` has stopped while chunk ${chunk.id} was unfinished. You work in the session's checkout, on the feature branch; do not switch branches or push. Discard the chunk's unfinished work by running exactly:

    git reset --hard ${chunk.preMerge}

Return \`head\`: the output of \`git rev-parse HEAD\` afterwards.`
}

/**
 * The close prompt. `entries` are this chunk's sabotage ledger entries; they
 * are recorded in the same commit as the tick (empty until the sabotage check
 * is added).
 */
function closePrompt(chunk, entries) {
  const ledger =
    entries.length === 0
      ? ''
      : `
Add these entries to the \`entries\` array of docs/sdd/${FEATURE}/sabotage.json (create it as {"entries": []} if it does not exist), keeping the entries already there:

${JSON.stringify(entries, null, 2)}
`
  return `Close chunk ${chunk.id} of the sdd feature \`${FEATURE}\`. You work in the session's checkout, on the feature branch; do not switch branches or push.

In ${planPath()}, change the line \`- [ ] **${chunk.id}**\` to \`- [x] **${chunk.id}**\` and change nothing else in the file.
${ledger}
Commit with the subject \`chore(${FEATURE}): close ${chunk.id}\`. Then run \`git status --porcelain\`: it must print nothing, because the gate fails on uncommitted files; commit or remove anything you left behind.

Return \`head\`: the output of \`git rev-parse HEAD\` after your commit.`
}
