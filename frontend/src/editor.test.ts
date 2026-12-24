import test from 'node:test'
import assert from 'node:assert/strict'
import { toImage, clamp, history, edit, undo, redo, persist } from './annotationState.ts'
test('translation and zoom use original pixels', () =>
  assert.deepEqual(toImage({ x: 30, y: 20 }, { x: -10, y: 4 }, 0.5), { x: 80, y: 32 }))
test('clamp moves intact boxes and limits oversized or degenerate dimensions', () => {
  assert.deepEqual(clamp([-1, 90, 120, 20], 100, 100), [0, 80, 100, 20])
  assert.deepEqual(clamp([101, -2, -1, 0], 100, 100), [99, 0, 1, 1])
})
test('history branches clear redo', () => {
  const h = edit(edit(history(1), 2), 3)
  assert.equal(redo(undo(h)).current, 3)
  assert.equal(redo(edit(undo(h), 4)).current, 4)
  assert.equal(undo(undo(undo(h))).current, 1)
})
test('409 retains the original revision and local boxes without retry', async () => {
  const draft = { revision: 2, items: [[1, 2, 3, 4]] }
  let calls = 0
  const result = await persist(draft, async () => {
    calls++
    throw { code: 409, message: 'lama' }
  })
  assert.equal(calls, 1)
  assert.equal(result?.draft, draft)
  assert.equal(result.message, 'lama')
  await assert.rejects(
    persist(draft, async () => {
      throw new Error('offline')
    }),
  )
})
