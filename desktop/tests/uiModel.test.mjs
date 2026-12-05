import assert from 'node:assert/strict'
import {test} from 'node:test'
import {canConfirmReset,tableWindow,csvText,paperQuoteEstimate} from '../src/uiModel.ts'

test('reset cannot be confirmed without a prepared ticket and exact phrase',()=>{
  assert.equal(canConfirmReset(undefined,'RESET PAPER',false),false)
  assert.equal(canConfirmReset('ready','RESET PAPER ',false),false)
  assert.equal(canConfirmReset('ready','RESET PAPER',true),false)
  assert.equal(canConfirmReset('ready','RESET PAPER',false),true)
})

test('virtual window leaves full scroll height and bounds the visible rows',()=>{
  const rows=1000,height=300,rowHeight=36
  for(const scrollTop of [0,360,35_712]){
    const result=tableWindow(rows,scrollTop,height,rowHeight)
    assert.ok(result.end-result.start<20)
    assert.equal(result.top+result.bottom+(result.end-result.start)*rowHeight,rows*rowHeight)
    assert.ok(result.end<=rows)
  }
})

test('CSV export quotes text and neutralizes spreadsheet formula strings',()=>{
  assert.equal(csvText([{label:'=3+1',pnl:-2},{label:'say "hi"',pnl:0}]),
    '"label","pnl"\r\n"\'=3+1","-2"\r\n"say ""hi""","0"')
})

test('paper quote estimates use the exit side and reject stale or unrelated books',()=>{
  const market={symbol:'BTC-USDT',maxAge:5000,quote:{bid:99,ask:101,time:10_000}}
  const position={symbol:'BTC-USDT',side:1,quantity:2,fill_price:100,fee_rate:.001}
  assert.deepEqual(paperQuoteEstimate(position,market,11_000),{price:99,pnl:-2.398})
  assert.deepEqual(paperQuoteEstimate({...position,side:-1},market,11_000),{price:101,pnl:-2.402})
  assert.equal(paperQuoteEstimate(position,market,15_001),undefined)
  assert.equal(paperQuoteEstimate({...position,symbol:'ETH-USDT'},market,11_000),undefined)
})
