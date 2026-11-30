import test from 'node:test'
import assert from 'node:assert/strict'
import {quote, simulate} from '../src/replaySimulation.ts'

const ticket={side:1,kind:'Market',price:100,stop:95,target:105,sizing:'Base units',size:1,
  leverage:3,mode:'Isolated',reserve:70,maintenance:.5,fee:5,slippage:0,spread:0,trailing:0,breakEven:0}
const bars=[{start:0,interval:60_000,open:100,high:101,low:99,close:100,volume:1},
  {start:60_000,interval:60_000,open:100,high:110,low:90,close:100,volume:1}]
const actions=[{at:1,type:'Submit',ticket}]

test('future candles cannot fill orders or mark equity',()=>{
  assert.equal(simulate(bars,1,actions,1000,[]).position,undefined)
  assert.ok(simulate(bars,1,actions,1000,[]).pending)
  assert.equal(simulate([],1,[],1000,[]).equity,1000)
})

test('stop first on ambiguous candle, with both transaction fees',()=>{
  const result=simulate(bars,2,actions,1000,[])
  assert.deepEqual(result.events.map(event=>event.kind),['Entry','Stop'])
  assert.ok(Math.abs(result.balance-(995-.0975))<1e-9)
})

test('isolated collateral, cross exposure and reserve are separate',()=>{
  const isolated=quote(ticket,1000,100)
  const cross=quote({...ticket,mode:'Cross'},1000,100)
  assert.ok(isolated.liquidation>cross.liquidation)
  assert.equal(isolated.margin,100/3)
  assert.equal(quote({...ticket,reserve:99},1000,100).reason,'Margin reserve would be breached')
})

test('funding is charged once on an open position before manual close',()=>{
  const safe=Array.from({length:4},(_,i)=>({...bars[0],start:i*60_000}))
  const result=simulate(safe,4,[...actions,{at:4,type:'Close'}],1000,[[180_000,100,.001]])
  assert.equal(result.funding,-.1)
  assert.ok(Math.abs(result.balance-999.8)<1e-9)
})

test('higher timeframe hides unfinished buckets and cannot span missing bars',async()=>{
  const {completedBuckets}=await import('../src/replaySimulation.ts')
  assert.deepEqual(completedBuckets(bars,1,2),[])
  assert.equal(completedBuckets(bars,2,2)[0].high,110)
  assert.deepEqual(completedBuckets([bars[0],{...bars[1],start:120_000}],2,2),[])
})

test('isolated funding debits collateral and can force an open-gap liquidation',()=>{
  const isolated={...ticket,leverage:10,fee:0}
  const data=[bars[0],{...bars[0],start:60_000},{...bars[0],start:120_000,open:92,low:92}]
  const orders=[{at:1,type:'Submit',ticket:isolated}]
  const result=simulate(data,3,orders,1000,[[120_000,100,.04]])
  assert.deepEqual(result.events.map(event=>event.kind),['Entry','Funding','Modeled liquidation'])
  const cross=simulate(data,3,[{...orders[0],ticket:{...isolated,mode:'Cross'}}],1000,[[120_000,100,.04]])
  assert.deepEqual(cross.events.map(event=>event.kind),['Entry','Funding','Stop'])
})
