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
//   modules           the top-level source directories or packages to sample
//   testCommand       the project's whole test command
//   head              the session's commit (`git rev-parse HEAD`); a worktree
//                     agent starts at the remote default branch, so every agent
//                     resets to this first (design §12, decision 1)
//   samplesPerModule  edits to plant per module (default 5)
//
// Returns:
//   {modules: [{module, tried, survived, crashed, survivors, error}]}
//     one entry per module, in the order given, never omitted:
//     tried      edits after which the tests ran (caught + survived)
//     survived   edits no test noticed
//     crashed    edits that only crashed the suite before any test ran; they
//                say nothing about behaviour, so they count as neither
//     survivors  the behaviour description of each surviving edit
//     error      null, or why the module could not be measured:
//                'baseline-failed'  the test command does not pass on a clean
//                                   worktree (a virtualenv or build step the
//                                   worktree lacks is the usual cause)
//                'agent-died'       the agent returned no result
//                an errored module has every count 0 and no survivors
// ---------------------------------------------------------------------------

const input = args ?? {}
if (!Array.isArray(input.modules)) throw new Error('baseline: args.modules is required')
for (const key of ['testCommand', 'head']) {
  if (typeof input[key] !== 'string' || input[key] === '') {
    throw new Error(`baseline: args.${key} is required`)
  }
}
const SAMPLES = input.samplesPerModule ?? 5

// The saboteur's report. A baseline that does not pass makes every edit's
// result meaningless, so no edit from such a report is counted.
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
        },
        required: ['behaviour', 'result'],
      },
    },
  },
  required: ['baselinePassed', 'baselineOutput', 'edits'],
}

if (input.modules.length === 0) return {modules: []}

phase('Baseline')

// `parallel` turns a throwing thunk into null, so a call that throws reads as
// a dead agent too: either way the module was not measured.
const reports = await parallel(
  input.modules.map((module) => () =>
    agent(prompt(module), {
      label: `sabotage-baseline:${module}`,
      phase: 'Baseline',
      schema: REPORT,
      agentType: 'sdd:saboteur',
      isolation: 'worktree',
    }),
  ),
)

return {modules: input.modules.map((module, i) => summarise(module, reports[i]))}

/** One module's entry from its saboteur's report (null when the agent died). */
function summarise(module, report) {
  const empty = {module, tried: 0, survived: 0, crashed: 0, survivors: []}
  if (report === null || report === undefined) return {...empty, error: 'agent-died'}
  if (!report.baselinePassed) return {...empty, error: 'baseline-failed'}
  const of = (result) => report.edits.filter((e) => e.result === result)
  const survivors = of('survived').map((e) => e.behaviour)
  return {
    module,
    tried: of('caught').length + survivors.length,
    survived: survivors.length,
    crashed: of('crashed').length,
    survivors,
    error: null,
  }
}

/** The saboteur's job for one module. */
function prompt(module) {
  return `Before anything else, run exactly these two commands in your worktree:

    git reset --hard ${input.head}
    git update-ref refs/worktree/sdd-start HEAD

This is a baseline over existing code, not a chunk of a feature: there is no spec and no chunk diff. Check whether the project's existing tests notice breakage in the module \`${module}\`. Plant edits only in its source files, leaving out test files (\`test_globs\` in .sdd/config.toml, when it exists) and anything else that is not source.

Test command: \`${input.testCommand}\`. Run it once on the clean tree first. Report \`baselinePassed\`: true only if it exits 0. If it does not, put its last lines in \`baselineOutput\`, plant nothing and return no edits; otherwise \`baselineOutput\` may be empty.

Then plant ${SAMPLES} edits, one at a time, spread across the module and across kinds of mistake, each aimed at behaviour the module's callers rely on. After each edit run the test command, record the result and restore the tree before the next one. Report each edit's \`result\`: \`caught\` if a test failed, \`survived\` if the tests ran and none failed, \`crashed\` if the suite failed before any test ran (an import or syntax error), which shows nothing about behaviour.

Return every edit in \`edits\`, each as {behaviour, result}: \`behaviour\` gives the input, the wrong result the edit produces and the right result the code gives now, never quoting code or naming the line. Commit nothing, publish no branch, and leave the tree clean.`
}
