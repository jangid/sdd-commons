// A test harness for Workflow-tool scripts (plugins/sdd/workflows/*.js).
//
// Usage:
//   import { runWorkflow } from './workflow_harness.mjs'
//   const { result, calls } = await runWorkflow(path, { args, agent })
//
// It reproduces the parts of the Workflow runtime a script can observe, so a
// script that misbehaves here would misbehave for real:
//   - `export const meta = {...}` is rewritten to `const meta = {...}` and the
//     body runs as an async function, so a top-level `return` is the result.
//   - The globals are `agent`, `parallel`, `pipeline`, `phase`, `log`, `args`,
//     `budget` and `workflow`.
//   - `parallel(thunks)` never rejects: a thunk that throws yields `null`.
//   - `pipeline(items, ...stages)` runs each item through every stage with
//     `(prevResult, originalItem, index)`; a throwing stage drops the item to `null`.
//   - `Date.now()`, `Math.random()` and argless `new Date()` throw, as they do
//     in the real runtime (they would break resume).
//   - A `schema` passed to `agent()` must be `{type: 'object', properties}` at
//     root with `required` a subset of `properties`, or `agent()` throws.
//   - A non-null stub result must carry every `required` key, and each
//     top-level property present must match its `type` and `enum`, standing in
//     for the runtime's validation of the agent's structured output.
//   - Schema problems are a defect in the test or the script, never something
//     the script should absorb: each is recorded, and `runWorkflow` rejects
//     after the script returns if any occurred, even when the script caught
//     the error or treated the result as a dead agent.
//
// The caller supplies `agent(prompt, opts)`, the stub that answers each agent
// call (usually keyed on `opts.label`). Every call is recorded, in order, in
// `calls` as `{label, prompt, opts}` before the stub is consulted.

import { readFile } from 'node:fs/promises'

// The constructor of `async function` bodies; lets a script's top-level `await`
// and `return` work exactly as in the Workflow runtime.
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor

// The real Date, captured before any script can see the sandboxed one.
const RealDate = Date

/** Throws the same kind of error the runtime raises for non-deterministic calls. */
function nondeterministic(what) {
  throw new Error(`${what} is not available in a workflow script (it would break resume)`)
}

/**
 * A Date stand-in: deterministic uses (`new Date(ms)`, `Date.UTC`, `Date.parse`)
 * work; reading the clock throws.
 */
function SandboxDate(...rest) {
  if (!new.target) nondeterministic('Date()') // called as a function it returns "now"
  if (rest.length === 0) nondeterministic('new Date()')
  return new RealDate(...rest)
}
SandboxDate.prototype = RealDate.prototype
SandboxDate.UTC = RealDate.UTC
SandboxDate.parse = RealDate.parse
SandboxDate.now = () => nondeterministic('Date.now()')

// Math with every member inherited from the real one except `random`.
const SandboxMath = Object.create(Math, {
  random: { value: () => nondeterministic('Math.random()') },
})

/** The problem with `schema`'s root shape, or null when the runtime accepts it. */
function schemaProblem(schema, label) {
  const where = `agent(${JSON.stringify(label)})`
  if (schema === null || typeof schema !== 'object' || schema.type !== 'object') {
    return `${where}: schema root must be {type: 'object', ...}`
  }
  if (schema.properties === null || typeof schema.properties !== 'object') {
    return `${where}: schema root must have properties`
  }
  for (const key of schema.required ?? []) {
    if (!(key in schema.properties)) {
      return `${where}: required key ${JSON.stringify(key)} is not in properties`
    }
  }
  return null
}

/** Whether `value` is of JSON-schema `type`. */
function hasType(value, type) {
  if (type === 'array') return Array.isArray(value)
  if (type === 'object') return value !== null && typeof value === 'object' && !Array.isArray(value)
  if (type === 'integer') return Number.isInteger(value)
  return typeof value === type // string, number, boolean
}

/** The ways a stub's non-null result breaks its schema (top level only). */
function resultProblems(schema, result, label) {
  if (result === null || result === undefined) return [] // an agent that died
  const who = `stub for ${JSON.stringify(label)}`
  const problems = []
  for (const key of schema.required ?? []) {
    if (!(key in result)) problems.push(`${who} lacks required key ${JSON.stringify(key)}`)
  }
  for (const [key, prop] of Object.entries(schema.properties)) {
    if (!(key in result)) continue
    if (prop.type !== undefined && !hasType(result[key], prop.type)) {
      problems.push(`${who}: property ${JSON.stringify(key)} should be ${prop.type}`)
    } else if (prop.enum !== undefined && !prop.enum.includes(result[key])) {
      problems.push(`${who}: property ${JSON.stringify(key)} should be one of ${JSON.stringify(prop.enum)}`)
    }
  }
  return problems
}

/**
 * Run the workflow script at `scriptPath` with stubbed agents.
 *
 * @param {string} scriptPath path to the script file
 * @param {{args?: any, agent: (prompt: string, opts: object) => any,
 *          budget?: object, workflow?: Function}} options
 * @returns {Promise<{result: any, calls: Array<{label: string, prompt: string, opts: object}>,
 *                    phases: string[], logs: string[]}>}
 */
export async function runWorkflow(scriptPath, { args, agent, budget, workflow } = {}) {
  const source = await readFile(scriptPath, 'utf8')
  if (!/^export const meta\s*=/m.test(source)) {
    throw new Error(`${scriptPath}: a workflow script must begin with export const meta = {...}`)
  }
  const body = source.replace(/^export const meta\s*=/m, 'const meta =')

  const calls = []
  const phases = []
  const logs = []
  const violations = [] // schema problems, reported after the script returns

  // The recording wrapper around the caller's stub.
  const agentGlobal = async (prompt, opts = {}) => {
    calls.push({ label: opts.label, prompt, opts })
    if (opts.schema !== undefined) {
      const problem = schemaProblem(opts.schema, opts.label)
      if (problem) {
        violations.push(problem)
        throw new Error(problem) // the runtime throws at agent() too
      }
    }
    const result = await agent(prompt, opts)
    // A bad result is still returned, so the script runs on as it would have;
    // the run fails afterwards, whatever the script made of it.
    if (opts.schema !== undefined) violations.push(...resultProblems(opts.schema, result, opts.label))
    return result
  }

  // A barrier that never rejects; a throwing thunk yields null.
  const parallel = (thunks) =>
    Promise.all(thunks.map((thunk) => Promise.resolve().then(thunk).catch(() => null)))

  // Each item runs through every stage independently; a throw drops it to null.
  const pipeline = (items, ...stages) =>
    Promise.all(
      items.map(async (item, index) => {
        let prev = item
        try {
          for (const stage of stages) prev = await stage(prev, item, index)
          return prev
        } catch {
          return null
        }
      }),
    )

  const budgetGlobal = budget ?? { total: null, spent: () => 0, remaining: () => Infinity }
  const workflowGlobal =
    workflow ??
    (() => {
      throw new Error('workflow() is not stubbed in this test')
    })

  // `Date` and `Math` are parameters, so they shadow the real globals inside the body.
  const run = new AsyncFunction(
    'agent', 'parallel', 'pipeline', 'phase', 'log', 'args', 'budget', 'workflow', 'Date', 'Math',
    body,
  )
  // A script that throws after a schema problem is reported by the problem:
  // that is the cause, the script's error only its consequence.
  const report = () => new Error(`schema violations in ${scriptPath}:\n${violations.join('\n')}`)
  let result
  try {
    result = await run(
      agentGlobal,
      parallel,
      pipeline,
      (title) => phases.push(title),
      (msg) => logs.push(msg),
      args,
      budgetGlobal,
      workflowGlobal,
      SandboxDate,
      SandboxMath,
    )
  } catch (err) {
    if (violations.length > 0) throw report()
    throw err
  }
  if (violations.length > 0) throw report()
  return { result, calls, phases, logs }
}
