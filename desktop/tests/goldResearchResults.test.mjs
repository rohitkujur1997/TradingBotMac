import assert from 'node:assert/strict'
import test from 'node:test'
import {leaderboardPage,resultParameters,trainingRanks,validGoldSearchBudget} from '../src/goldResearchResults.ts'

test('Gold training ranks share ties and preserve input order',()=>{
  const rows=[
    {id:8,train:{net:22},validation:{net:-10}},
    {id:2,train:{net:17},validation:{net:100}},
    {id:5,train:{net:22},validation:{net:11}},
  ]
  const ranks=trainingRanks(rows)
  assert.equal(ranks.get(8),1)
  assert.equal(ranks.get(5),1)
  assert.equal(ranks.get(2),3)
  assert.deepEqual(rows.map(row=>row.id),[8,2,5])
})

test('leaderboard paginates ordered results and clamps a shrinking last page',()=>{
  const ordered=Array.from({length:23},(_,index)=>23-index)
  assert.deepEqual(leaderboardPage(ordered,2,10),{
    count:3,page:2,first:11,last:20,rows:[13,12,11,10,9,8,7,6,5,4],
  })
  assert.deepEqual(leaderboardPage(ordered,9,10),{count:3,page:3,first:21,last:23,rows:[3,2,1]})
  assert.deepEqual(leaderboardPage([],2,10),{count:1,page:1,first:0,last:0,rows:[]})
})

test('parameter details use saved run settings and support older Boolean-only results',()=>{
  const config={target_r:2,starting_balance:1000,enforce_min_net_rr:false,sessions:[]}
  const filters={enforce_min_net_rr:true}
  assert.deepEqual(resultParameters(config,filters,{target_r:3}),{
    overrides:[['target_r',3],['enforce_min_net_rr',true]],baseline:[['starting_balance',1000]],
  })
  assert.deepEqual(resultParameters(undefined,filters),{
    overrides:[['enforce_min_net_rr',true]],baseline:[],
  })
})

test('Advanced budget rejects the effective search-space count and accepts sample bounds',()=>{
  for(const value of [0,1.5,513,236196000,NaN])assert.equal(validGoldSearchBudget(value),false)
  for(const value of [1,200,512])assert.equal(validGoldSearchBudget(value),true)
})
