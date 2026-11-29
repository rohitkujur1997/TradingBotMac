import test from 'node:test'
import assert from 'node:assert/strict'
import {candleRange, istInput, istStamp} from '../src/backtestTime.ts'

test('IST dates round trip independently of the system timezone',()=>{
  const value='2026-11-23T05:30'
  assert.equal(istStamp(value),Date.UTC(2026,10,23))
  assert.equal(istInput(istStamp(value)),value)
})

test('date range includes only complete timeframe-aligned candles',()=>{
  assert.deepEqual(candleRange('2026-11-23T05:32','2026-11-23T06:01','15m'),
    {start:Date.UTC(2026,10,23,0,15),end:Date.UTC(2026,10,23,0,30)})
})
