import assert from 'node:assert/strict'
import { test } from 'node:test'
import { placeText, roomAt } from './rooms.js'

const big = { name: 'этаж', x1: 0, y1: 0, x2: 1, y2: 1 }
const small = { name: 'каб.', x1: 0.2, y1: 0.2, x2: 0.4, y2: 0.4 }

test('точка в помещении: выбирается наименьшее', () => {
  assert.equal(roomAt([big, small], 0.3, 0.3), small)
  assert.equal(roomAt([big, small], 0.8, 0.8), big)
})

test('точка вне помещений', () => {
  assert.equal(roomAt([small], 0.8, 0.8), null)
  assert.equal(roomAt([], 0.5, 0.5), null)
})

test('место установки', () => {
  assert.equal(placeText('Этаж 1', 'каб. 101', 'вручную'), 'Этаж 1, каб. 101')
  assert.equal(placeText('Этаж 1', null, 'вручную'), 'вручную')
  assert.equal(placeText(null, null, ''), null)
})
