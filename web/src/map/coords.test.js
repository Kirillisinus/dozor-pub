import { test } from 'node:test'
import assert from 'node:assert/strict'
import { clamp01, fromMap, toMap } from './coords.js'

const SIZES = [
  [4000, 2500],
  [2500, 4000],
  [1000, 1000],
]

test('углы плана', () => {
  for (const [w, h] of SIZES) {
    assert.deepEqual(toMap(0, 0, w, h), [h, 0])
    assert.deepEqual(toMap(1, 1, w, h), [0, w])
    assert.deepEqual(toMap(0.5, 0.5, w, h), [h / 2, w / 2])
  }
})

test('обратимость', () => {
  for (const [w, h] of SIZES) {
    for (const [x, y] of [[0.1, 0.9], [0.5, 0.5], [0.33, 0.07], [1, 0]]) {
      const [lat, lng] = toMap(x, y, w, h)
      const back = fromMap(lat, lng, w, h)
      assert.ok(Math.abs(back.x - x) < 1e-9)
      assert.ok(Math.abs(back.y - y) < 1e-9)
    }
  }
})

test('точки за краем плана', () => {
  const [w, h] = SIZES[0]
  assert.deepEqual(fromMap(-100, w + 500, w, h), { x: 1, y: 1 })
  assert.deepEqual(fromMap(h + 100, -50, w, h), { x: 0, y: 0 })
})

test('clamp01', () => {
  assert.equal(clamp01(-0.2), 0)
  assert.equal(clamp01(1.7), 1)
  assert.equal(clamp01(0.4), 0.4)
})
