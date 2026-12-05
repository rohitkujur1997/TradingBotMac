import test from 'node:test'
import assert from 'node:assert/strict'
import {chartViewport} from '../src/ChartViewport.ts'

test('viewport restores only the selected chart and flushes the range on cleanup', () => {
  const values = new Map([['btc/1m', JSON.stringify({from:120,to:180})]])
  globalThis.localStorage = {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  }
  globalThis.window = {clearTimeout,setTimeout}
  let visible = {from:60,to:240}
  let listener
  const scale = {
    getVisibleRange: () => visible,
    setVisibleRange: range => {visible = range},
    subscribeVisibleLogicalRangeChange: callback => {listener = callback},
    unsubscribeVisibleLogicalRangeChange: callback => {assert.equal(callback, listener); listener = undefined},
  }

  const first = chartViewport({timeScale:()=>scale}, 'btc/1m')
  assert.equal(first.restore(), true)
  assert.deepEqual(visible, {from:120,to:180})
  visible = {from:125,to:175}
  listener()
  first.close()
  assert.equal(listener, undefined)
  assert.deepEqual(JSON.parse(values.get('btc/1m')), visible)

  const next = chartViewport({timeScale:()=>scale}, 'btc/1h')
  assert.equal(next.restore(), false)
  next.close()
})
