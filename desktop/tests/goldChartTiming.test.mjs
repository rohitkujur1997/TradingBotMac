import assert from 'node:assert/strict'
import test from 'node:test'
import {availableAt,eventBucket,profileBucketRange} from '../src/goldChartTiming.ts'

test('Gold profile buckets begin after publication and stop before invalidation',()=>{
  assert.deepEqual(profileBucketRange(61_000,240_000,60_000),{start:120_000,stop:180_000})
  assert.deepEqual(profileBucketRange(60_000,60_000,60_000),{start:60_000,stop:0})
})

test('Gold replay delays the first modeled opening fill until that candle is revealed',()=>{
  const entry={kind:'Entry',execution_type:'MARKET',time:60_000,observed_at:120_000}
  assert.equal(availableAt(entry,60_000),false)
  assert.equal(availableAt(entry,120_000),true)
  assert.equal(eventBucket(entry,60_000),60_000)
  assert.equal(eventBucket({kind:'Target',time:120_000},60_000),60_000)
})
