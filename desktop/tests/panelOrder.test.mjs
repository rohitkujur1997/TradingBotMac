import assert from 'node:assert/strict'
import test from 'node:test'
import {movePanel,normalizePanelOrder} from '../src/layouts/panelOrder.ts'

test('moves side panels across the chart and preserves every panel exactly once',()=>{
  const original=normalizePanelOrder(undefined)
  const moved=movePanel(original,'watch','chart',true)
  assert.deepEqual(moved,['chart','watch','flow','controls'])
  assert.deepEqual(movePanel(moved,'controls','chart',false),['controls','chart','watch','flow'])
  assert.deepEqual(original,['watch','chart','flow','controls'])
})

test('recovers saved order with missing, obsolete or duplicate panel IDs',()=>{
  assert.deepEqual(normalizePanelOrder(['controls','old','controls','chart']),['controls','chart','watch','flow'])
})
