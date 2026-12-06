import assert from 'node:assert/strict'
import test from 'node:test'
import {estimateMargin} from '../src/features/futures/marginEngine.ts'

const base = {
  mode: 'target', marginMode: 'cross', side: 'long', value: '39000', available: '500',
  equity: '500', crossCollateral: '500', entry: '43900', leverage: 20, maxLeverage: 100,
  tiers: [{rate: '0.5'}],
}
function result(overrides = {}) {
  const estimate = estimateMargin({...base, ...overrides})
  assert.equal(estimate.error, null)
  return estimate.result
}
function near(actual, expected, tolerance = .000001) {
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} differs from ${expected}`)
}

test('reference LONG cross targets keep notional constant across feasible leverages', () => {
  for (const [target, expected] of [['39000', [215.41, 143.60, 43.08, 28.72]], ['38000', [180.21, 120.14, 36.04, 24.03]]]) {
    const at20 = result({value: target})
    const at30 = result({value: target, leverage: 30})
    near(at20.notional, at30.notional)
    near(at20.initialMargin, expected[0], .005)
    near(at30.initialMargin, expected[1], .005)
    near(at20.walletPercent, expected[2], .005)
    near(at30.walletPercent, expected[3], .005)
    near(at20.liquidation, Number(target))
  }
})

test('SHORT cross target and margin amount round-trip with fees and signed funding', () => {
  const options = {side: 'short', openFee: '.02', closeFee: '.05', funding: '-.01'}
  const sizing = result({...options, value: '48900'})
  const inverse = result({...options, mode: 'amount', value: sizing.initialMargin})
  near(inverse.liquidation, 48900)
  near(inverse.notional, sizing.notional)
  assert.ok(sizing.tradingFees > 0)
  assert.ok(sizing.fundingFee < 0)
  assert.ok(sizing.project('40000') > 0)
})

test('margin percentage and amount agree and separate opening power from equity', () => {
  const options = {available: '200', equity: '600', crossCollateral: '450', accountNotional: '1000'}
  const byPercent = result({...options, mode: 'percent', value: '50'})
  const byAmount = result({...options, mode: 'amount', value: '100'})
  near(byPercent.liquidation, byAmount.liquidation)
  near(byPercent.effectiveLeverage, 5)
  near(byPercent.remaining, 100)
  assert.ok(byPercent.liquidation < result({mode: 'amount', value: '100', crossCollateral: '400'}).liquidation)
})

test('isolated collateral ignores wallet equity and targets can require added margin', () => {
  for (const side of ['long', 'short']) {
    const options = {mode: 'amount', marginMode: 'isolated', side, value: '100'}
    const first = result(options)
    const second = result({...options, equity: '10000', crossCollateral: '10000'})
    near(first.liquidation, second.liquidation)
    near(first.exposure, 100)
    near(first.liquidation, side === 'long' ? 43900 * .95 / .995 : 43900 * 1.05 / 1.005)
    const target = side === 'long' ? '39000' : '48900'
    const sized = result({mode: 'target', marginMode: 'isolated', side, value: target})
    near(sized.liquidation, Number(target))
    assert.ok(sized.isolatedExtra > 0)
    near(sized.allocated, 500)
  }
})

test('mark notional chooses maintenance tier and applies deduction', () => {
  const tiers = [{cap: '1000', rate: '.5'}, {cap: '12000', rate: '1', deduction: '5', maxLeverage: 50}]
  const sized = result({tiers, mode: 'amount', value: '200'})
  const markNotional = sized.liquidation * sized.quantity
  near(sized.maintenance, markNotional * .01 - 5)
  assert.equal(sized.maintenanceRate, 1)
  const inverse = result({tiers, value: sized.liquidation})
  near(inverse.initialMargin, 200)
  const low = result({tiers, mode: 'amount', value: '30'})
  assert.equal(low.maintenanceRate, .5)
  const capped = result({tiers, leverage: 75})
  near(capped.notional, 1000)
})

test('precision floors quantity and returns liquidation on the trigger side of the tick', () => {
  const rounded = result({quantityPrecision: 4, pricePrecision: 1, minQuantity: '.0001', minNotional: '5'})
  assert.equal(rounded.quantity, .0981)
  assert.equal(rounded.liquidation, 38998.1)
  const short = result({side: 'short', value: '48900', quantityPrecision: 4, pricePrecision: 1})
  assert.ok(short.liquidation >= 48900)
})

test('target sizing respects available balance and can return no positive LONG trigger', () => {
  const constrained = result({leverage: 5, available: '50'})
  near(constrained.initialMargin, 50)
  assert.equal(constrained.liquidation, null)
  assert.equal(constrained.loss, null)
})

test('invalid inputs, exchange limits, and insufficient margin give actionable errors', () => {
  for (const [overrides, message] of [
    [{value: '45000'}, /LONG/],
    [{side: 'short'}, /SHORT/],
    [{entry: '0'}, /positive/],
    [{available: 'NaN'}, /valid available/],
    [{mode: 'amount', value: '501'}, /exceeds available/],
    [{mode: 'percent', value: '101'}, /exceeds available/],
    [{mode: 'amount', value: '500', openFee: '.1'}, /opening fee/],
    [{leverage: 101}, /contract limit/],
    [{minNotional: '5000'}, /minimum order/],
    [{entry: '43900.01', pricePrecision: 1}, /price precision/],
    [{maxNotional: '100', mode: 'amount', value: '50'}, /notional limit/],
    [{crossCollateral: '0'}, /cross collateral/],
  ]) assert.match(estimateMargin({...base, ...overrides}).error, message)
})
