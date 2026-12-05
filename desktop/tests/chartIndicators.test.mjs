import test from 'node:test'
import assert from 'node:assert/strict'
import {movingAverage} from '../src/features/chart/indicators.ts'

test('moving averages seed from a full window and never change prior values with later candles',()=>{
  const bars=[10,12,14,22].map((close,start)=>({close,start}))
  assert.deepEqual(movingAverage(bars,3,false),[{start:2,value:12},{start:3,value:16}])
  assert.deepEqual(movingAverage(bars,3,true),[{start:2,value:12},{start:3,value:17}])
  assert.deepEqual(movingAverage(bars.slice(0,3),3,true),[{start:2,value:12}])
  assert.deepEqual(movingAverage(bars,5,false),[])
  assert.deepEqual(movingAverage(bars,0,false),[])
})
