export const meta = {
  name: 'baseline',
  description: 'Measure how well a project\'s existing tests notice planted behaviour changes: one saboteur per source module, each in its own worktree.',
  whenToUse: 'Launched by the sdd:migrate skill as its optional last step. Not for direct use.',
  phases: [
    {title: 'Baseline'},
  ],
}

// ---------------------------------------------------------------------------
// The sdd baseline sabotage pass.
//
// One-off, report only (design §8.2). For every module, one `sdd:saboteur`
// agent runs concurrently in its own worktree, reset to the session's commit:
// it runs the test command once on the clean tree, then plants a sample of
// small behaviour-changing edits in the module's existing source, one at a
// time, and reports which ones no test noticed. The result is information
// about where the existing tests are thin, not a threshold: nothing compares
// against it. This script commits and publishes nothing and returns data
// only; the sdd:migrate skill writes `docs/sdd/baseline.md` from it.
//
// Arguments (`args`):
//   modules           the top-level source directories or packages to sample;
//                     a module named twice is sampled once
//   testCommand       the project's whole test command
//   head              the session's commit (`git rev-parse HEAD`); a worktree
//                     agent starts at the remote default branch, so every agent
//                     resets to this first (design §12, decision 1)
//   samplesPerModule  edits to plant per module, a positive integer (default 5)
//
// Returns:
//   {modules: [{module, tried, survived, crashed, possiblyEquivalent, survivors,
//               possiblyEquivalentSurvivors, error}]}
//     one entry per distinct module, in the order given, never omitted:
//     tried               edits after which the tests ran (caught, survived
//                         and possibly equivalent)
//     survived            edits no test noticed that do change behaviour
//     crashed             edits that only crashed the suite before any test
//                         ran; they say nothing about behaviour, so they count
//                         as neither caught nor survived
//     possiblyEquivalent  unnoticed edits the saboteur judged possibly unable
//                         to change any observable result; kept apart from
//                         `survived` so they do not read as thin tests
//     survivors, possiblyEquivalentSurvivors
//                         the behaviour description of each such edit
//     error               null, or why the module was not measured:
//       'baseline-failed'   the test command does not pass on a clean worktree
//                           (a virtualenv or build step the worktree lacks is
//                           the usual cause); every count is 0
//       'agent-died'        the agent returned no result; every count is 0
//       'nothing-measured'  the baseline passed but no edit ran the tests
//                           (none planted, or all crashed): `tried` is 0, and
//                           0 survivors must not read as fully protected
// ---------------------------------------------------------------------------

const input = args ?? {}
if (!Array.isArray(input.modules)) throw new Error('baseline: args.modules is required')
for (const key of ['testCommand', 'head']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`baseline: args.${key} is required`)
  }
}
const SAMPLES = input.samplesPerModule ?? 5
if (!Number.isInteger(SAMPLES) || SAMPLES < 1) {
  throw new Error('baseline: args.samplesPerModule must be a positive integer')
}
const MODULES = [...new Set(input.modules)]

// The saboteur's report. A baseline that does not pass makes every edit's
// result meaningless, so no edit from such a report is counted. An edit the
// saboteur marks `possiblyEquivalent` may change no observable result.
const REPORT = {
  type: 'object',
  properties: {
    baselinePassed: {type: 'boolean'},
    baselineOutput: {type: 'string'},
    edits: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          behaviour: {type: 'string'},
          result: {type: 'string', enum: ['caught', 'survived', 'crashed']},
          possiblyEquivalent: {type: 'boolean'},
        },
        required: ['behaviour', 'result', 'possiblyEquivalent'],
      },
    },
  },
  required: ['baselinePassed', 'baselineOutput', 'edits'],
}

if (MODULES.length === 0) return {modules: []}

phase('Baseline')

// `parallel` turns a throwing thunk into null, so a call that throws reads as
// a dead agent too: either way the module was not measured.
const reports = await parallel(
  MODULES.map((module) => () =>
    agent(prompt(module), {
      label: `sabotage-baseline:${module}`,
      phase: 'Baseline',
      schema: REPORT,
      agentType: 'sdd:saboteur',
      isolation: 'worktree',
    }),
  ),
)

return {modules: MODULES.map((module, i) => summarise(module, reports[i]))}

/** One module's entry from its saboteur's report (null when the agent died). */
function summarise(module, report) {
  const empty = {module, tried: 0, survived: 0, crashed: 0, possiblyEquivalent: 0, survivors: [], possiblyEquivalentSurvivors: []}
  if (report === null || report === undefined) return {...empty, error: 'agent-died'}
  if (!report.baselinePassed) return {...empty, error: 'baseline-failed'}
  const of = (result) => report.edits.filter((e) => e.result === result)
  const unnoticed = of('survived')
  const survivors = unnoticed.filter((e) => !e.possiblyEquivalent).map((e) => e.behaviour)
  const equivalent = unnoticed.filter((e) => e.possiblyEquivalent).map((e) => e.behaviour)
  const tried = of('caught').length + unnoticed.length
  return {
    module,
    tried,
    survived: survivors.length,
    crashed: of('crashed').length,
    possiblyEquivalent: equivalent.length,
    survivors,
    possiblyEquivalentSurvivors: equivalent,
    error: tried === 0 ? 'nothing-measured' : null,
  }
}

/** The saboteur's job for one module. */
function prompt(module) {
  // The same preamble as build.js. There is no feature here, so everything at
  // head counts as existing before it: head is the base as well as the start.
  return `Before anything else, run exactly these three commands in your worktree:

    git reset --hard ${input.head}
    git update-ref refs/worktree/sdd-start HEAD
    git update-ref refs/worktree/sdd-base ${input.head}

This is a baseline over existing code, not a chunk of a feature: there is no spec and no chunk diff. Check whether the project's existing tests notice breakage in the module \`${module}\`. Plant edits only in its source files, leaving out test files (\`test_globs\` in .sdd/config.toml, when it exists) and anything else that is not source.

Test command: \`${input.testCommand}\`. Run it once on the clean tree first. Report \`baselinePassed\`: true only if it exits 0. If it does not, put its last lines in \`baselineOutput\`, plant nothing and return no edits; otherwise \`baselineOutput\` may be empty.

Then plant ${SAMPLES} edits, one at a time, spread across the module and across kinds of mistake, each aimed at behaviour the module's callers rely on. After each edit run the test command, record the result and restore the tree before the next one. Report each edit's \`result\`: \`caught\` if a test failed, \`survived\` if the tests ran and none failed, \`crashed\` if the suite failed before any test ran (an import or syntax error), which shows nothing about behaviour.

Return every edit in \`edits\`, each as {behaviour, result, possiblyEquivalent}: \`behaviour\` gives the input, the wrong result the edit produces and the right result the code gives now, never quoting code or naming the line; \`possiblyEquivalent\` is true only for an edit you judge cannot change any observable result, with why in \`behaviour\`. Commit nothing, publish no branch, and leave the tree clean.`
}
