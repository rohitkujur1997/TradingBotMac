import test from 'node:test'
import assert from 'node:assert/strict'
import {channelPrice,timestampToLogical} from '../src/features/structure/chartCoordinates.ts'

test('maps historic anchors and future times without moving an on-chart anchor',()=>{
  const bars=[100,110,120,130].map(start=>({start}))
  assert.equal(timestampToLogical(bars,10,90),-1)
  assert.equal(timestampToLogical(bars,10,110),1)
  assert.equal(timestampToLogical(bars,10,145),4.5)
  assert.equal(timestampToLogical([{start:90},...bars],10,110),2)
})

test('maps observations across a gap by actual chart indices',()=>{
  const bars=[100,110,500,510].map(start=>({start}))
  assert.equal(timestampToLogical(bars,10,500),2)
  assert.equal(timestampToLogical(bars,10,305),1.5)
  assert.equal(timestampToLogical([],10,100),null)
})

test('evaluates a low-priced instrument without display rounding',()=>{
  const channel={lower:.00000105,upper:.00000175,start:100,interval:10,slope:.00000001}
  assert.ok(Math.abs(channelPrice(channel,120,.5)-.00000142)<1e-20)
})
