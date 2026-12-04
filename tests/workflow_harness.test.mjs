// Tests for the Workflow-script harness itself: the build tests trust it only
// as far as it reproduces the runtime's documented semantics.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { runWorkflow } from './workflow_harness.mjs'

const META = "export const meta = {name: 't', description: 'd', phases: [{title: 'P'}]}\n"

/** Write a script body (after the meta line) to a temp file and run it. */
async function run(body, options = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'wf-harness-'))
  const path = join(dir, 'script.js')
  await writeFile(path, META + body)
  return runWorkflow(path, { agent: async () => null, ...options })
}

test('top-level return is the result and args reach the script', async () => {
  const { result } = await run('return {got: args.x, meta: meta.name}', { args: { x: 7 } })
  assert.deepEqual(result, { got: 7, meta: 't' })
})

test('agent calls are recorded in order with label, prompt and opts', async () => {
  const { result, calls } = await run(
    "const a = await agent('p1', {label: 'one'}); const b = await agent('p2', {label: 'two'}); return [a, b]",
    { agent: async (prompt, opts) => `${opts.label}:${prompt}` },
  )
  assert.deepEqual(result, ['one:p1', 'two:p2'])
  assert.deepEqual(calls.map((c) => [c.label, c.prompt]), [['one', 'p1'], ['two', 'p2']])
  assert.equal(calls[0].opts.label, 'one')
})

test('parallel yields null for a throwing thunk and never rejects', async () => {
  const { result } = await run(
    "return await parallel([async () => 1, async () => { throw new Error('x') }, () => 3])",
  )
  assert.deepEqual(result, [1, null, 3])
})

test('pipeline passes (prev, item, index) and drops a throwing item to null', async () => {
  const { result } = await run(`
    return await pipeline([1, 2, 3],
      (prev, item, i) => prev * 10 + i,
      (prev, item) => { if (item === 2) throw new Error('drop'); return [prev, item] })`)
  assert.deepEqual(result, [[10, 1], null, [32, 3]])
})

test('Date.now, Math.random and argless new Date throw; deterministic uses work', async () => {
  await assert.rejects(run('return Date.now()'), /Date\.now\(\) is not available/)
  await assert.rejects(run('return Math.random()'), /Math\.random\(\) is not available/)
  await assert.rejects(run('return new Date()'), /new Date\(\) is not available/)
  await assert.rejects(run('return Date()'), /Date\(\) is not available/)
  const { result } = await run('return [new Date(0).toISOString(), Math.max(1, 2)]')
  assert.deepEqual(result, ['1970-01-01T00:00:00.000Z', 2])
})

test('phase and log are recorded', async () => {
  const { phases, logs } = await run("phase('P'); log('hello'); return null")
  assert.deepEqual(phases, ['P'])
  assert.deepEqual(logs, ['hello'])
})

test('a malformed schema makes agent() throw', async () => {
  await assert.rejects(
    run("return await agent('p', {label: 'x', schema: {type: 'array'}})"),
    /schema root must be/,
  )
  await assert.rejects(
    run("return await agent('p', {label: 'x', schema: {type: 'object', properties: {a: {}}, required: ['b']}})"),
    /required key "b" is not in properties/,
  )
})

test('a stub result missing a required key fails; null (a dead agent) passes', async () => {
  const schema = "{type: 'object', properties: {a: {type: 'string'}}, required: ['a']}"
  await assert.rejects(
    run(`return await agent('p', {label: 'x', schema: ${schema}})`, { agent: async () => ({}) }),
    /lacks required key "a"/,
  )
  const { result } = await run(`return await agent('p', {label: 'x', schema: ${schema}})`)
  assert.equal(result, null)
})

test('a schema violation fails the run even when the script swallows it', async () => {
  // The script treats every result as fine; a dead-agent path would hide the
  // stub's mistake, so the harness must reject after the script returns.
  const schema = "{type: 'object', properties: {a: {type: 'string'}}, required: ['a']}"
  await assert.rejects(
    run(`try { await agent('p', {label: 'x', schema: ${schema}}) } catch {} ; return 'ok'`, { agent: async () => ({}) }),
    /lacks required key "a"/,
  )
  await assert.rejects(
    run("try { await agent('p', {label: 'x', schema: {type: 'array'}}) } catch {} ; return 'ok'"),
    /schema root must be/,
  )
})

test('top-level property types and enums are checked', async () => {
  const schema = `{type: 'object', properties: {
    s: {type: 'string'}, b: {type: 'boolean'}, a: {type: 'array'}, o: {type: 'object'},
    n: {type: 'number'}, e: {type: 'string', enum: ['x', 'y']}}}`
  const call = (result) => run(`await agent('p', {label: 'x', schema: ${schema}}); return 'ok'`, { agent: async () => result })
  await assert.rejects(call({ s: 1 }), /property "s" should be string/)
  await assert.rejects(call({ b: 'true' }), /property "b" should be boolean/)
  await assert.rejects(call({ a: {} }), /property "a" should be array/)
  await assert.rejects(call({ o: [] }), /property "o" should be object/)
  await assert.rejects(call({ n: '1' }), /property "n" should be number/)
  await assert.rejects(call({ e: 'z' }), /property "e" should be one of/)
  const { result } = await call({ s: 's', b: false, a: [], o: {}, n: 1, e: 'y' })
  assert.equal(result, 'ok')
})

test('a script without export const meta is rejected', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'wf-harness-'))
  const path = join(dir, 'bad.js')
  await writeFile(path, 'return 1')
  await assert.rejects(runWorkflow(path, { agent: async () => null }), /must begin with export const meta/)
})
