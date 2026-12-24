import test from 'node:test'
import assert from 'node:assert/strict'
import {
  smallestAt,
  gesture,
  sameBoxes,
  toImage,
  clamp,
  history,
  edit,
  undo,
  redo,
  persist,
} from './annotationState.ts'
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

test('smallest box wins regardless of paint order', () => {
  const helmet = { bbox: [10, 10, 20, 20] },
    person = { bbox: [0, 0, 100, 100] }
  const point = { x: 15, y: 15 }
  assert.equal(smallestAt([helmet, person], point), 0)
  assert.equal(smallestAt([person, helmet], point), 1)
  assert.equal(smallestAt([helmet], { x: 9, y: 9 }), -1)
})
test('short movements are clicks even on selected handles', () => {
  const p = { x: 20, y: 10 }
  for (const handle of [true, false]) assert.equal(gesture(p, { x: 22, y: 12 }, 0, 0, handle), 'click')
})
test('only selected boxes can move or resize', () => {
  const p = { x: 0, y: 0 },
    q = { x: 3, y: 0 }
  assert.equal(gesture(p, q, 0, -1, false), 'draw')
  assert.equal(gesture(p, q, -1, -1, false), 'draw')
  assert.equal(gesture(p, q, 1, 0, false), 'draw')
  assert.equal(gesture(p, q, 0, 0, false), 'move')
  assert.equal(gesture(p, q, 1, 0, true), 'resize')
})
test('undo to empty frame leaves no draft and keeps redo', () => {
  const box = { id: '', bbox: [0, 0, 1, 1], source: 'manual' as const, class_id: 'a', score: null }
  const clean = undo(edit(history<(typeof box)[]>([]), [box]))
  assert.ok(sameBoxes(clean.current, []))
  assert.ok(!sameBoxes(redo(clean).current, []))
})
