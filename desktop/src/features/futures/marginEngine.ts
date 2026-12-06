const unit = 10n ** 18n
const hundred = 100n * unit
const mul = (a: bigint, b: bigint) => a * b / unit
const div = (a: bigint, b: bigint) => a * unit / b
const max = (a: bigint, b: bigint) => a > b ? a : b
const min = (a: bigint, b: bigint) => a < b ? a : b
const abs = (a: bigint) => max(a, -a)
const output = (a: bigint) => Number(a) / Number(unit)

export type Decimal = string | number
export type Tier = {cap?: Decimal; rate: Decimal; deduction?: Decimal; maxLeverage?: number}
export type MarginInputs = {
  mode: 'target' | 'percent' | 'amount'
  marginMode: 'cross' | 'isolated'
  side: 'long' | 'short'
  value: Decimal
  available: Decimal
  equity: Decimal
  crossCollateral: Decimal
  crossExposure?: Decimal
  entry: Decimal
  leverage: number
  maxLeverage: number
  tiers: Tier[]
  openFee?: Decimal
  closeFee?: Decimal
  funding?: Decimal
  quantityPrecision?: number
  pricePrecision?: number
  minQuantity?: Decimal
  minNotional?: Decimal
  maxNotional?: Decimal
  maxQuantity?: Decimal
  accountNotional?: Decimal
}

function decimal(value: Decimal, label: string) {
  const match = /^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(String(value).trim())
  if (!match || !(match[2] || match[3])) throw new Error(`Enter a valid ${label}.`)
  const [, sign, whole, fraction = '', exponent = '0'] = match
  const places = 18 + Number(exponent) - fraction.length
  if (Math.abs(places) > 60 || whole.length + fraction.length > 60) throw new Error(`Invalid ${label} precision.`)
  const digits = BigInt(whole + fraction)
  const scaled = places < 0 ? digits / 10n ** BigInt(-places) : digits * 10n ** BigInt(places)
  if (scaled > 10n ** 36n || (digits !== 0n && scaled === 0n)) throw new Error(`Invalid ${label} range.`)
  return sign === '-' ? -scaled : scaled
}

function step(precision = 18) {
  if (!Number.isInteger(precision) || precision < 0 || precision > 18) throw new Error('Invalid contract precision.')
  return 10n ** BigInt(18 - precision)
}

function largestPassing(high: bigint, passes: (value: bigint) => boolean) {
  let low = 0n
  while (low < high) {
    const middle = (low + high + 1n) / 2n
    if (passes(middle)) low = middle
    else high = middle - 1n
  }
  return low
}

function calculate(input: MarginInputs) {
  const available = decimal(input.available, 'available balance')
  const equity = decimal(input.equity, 'account equity')
  const cross = decimal(input.crossCollateral, 'eligible cross collateral')
  const crossExposure = decimal(input.crossExposure ?? input.crossCollateral, 'cross exposure')
  const entry = decimal(input.entry, 'entry price')
  const value = decimal(input.value, input.mode === 'target' ? 'target price' : 'margin allocation')
  const open = decimal(input.openFee ?? 0, 'opening fee') / 100n
  const close = decimal(input.closeFee ?? 0, 'closing fee') / 100n
  const funding = decimal(input.funding ?? 0, 'funding cost') / 100n
  const existing = decimal(input.accountNotional ?? 0, 'existing notional')
  const minQuantity = decimal(input.minQuantity ?? 0, 'minimum quantity')
  const maxQuantity = input.maxQuantity == null ? null : decimal(input.maxQuantity, 'maximum quantity')
  const minNotional = decimal(input.minNotional ?? 0, 'minimum notional')
  const quantityStep = step(input.quantityPrecision)
  const priceStep = step(input.pricePrecision)
  const long = input.side === 'long'
  const isolated = input.marginMode === 'isolated'
  const direction = long ? 1n : -1n
  if (available <= 0n || equity <= 0n || entry <= 0n || value <= 0n) throw new Error('Balance, equity, entry and the selected input must be positive.')
  if (!isolated && cross <= 0n) throw new Error('Eligible cross collateral must be positive.')
  if (existing < 0n || minQuantity < 0n || minNotional < 0n) throw new Error('Contract minimums and existing exposure must be non-negative.')
  if (entry % priceStep || (input.mode === 'target' && value % priceStep)) throw new Error('Use the contract’s price precision.')
  if (!Number.isInteger(input.leverage) || input.leverage < 1 || input.leverage > input.maxLeverage) throw new Error('Leverage exceeds the contract limit.')
  if (open < 0n || close < 0n || open >= unit || close >= unit || abs(funding) >= unit) throw new Error('Fee rates must be below 100%, with signed funding between −100% and 100%.')
  const leverage = BigInt(input.leverage)
  const tiers = input.tiers.map(tier => ({
    cap: tier.cap == null ? null : decimal(tier.cap, 'tier cap'),
    rate: decimal(tier.rate, 'maintenance rate') / 100n,
    deduction: decimal(tier.deduction ?? 0, 'maintenance deduction'),
    maxLeverage: tier.maxLeverage,
  }))
  let previousCap = 0n
  let previousRate = 0n
  let previousDeduction = 0n
  if (!tiers.length) throw new Error('Enter a maintenance margin rate.')
  for (const [index, tier] of tiers.entries()) {
    if (tier.rate < previousRate || tier.rate + close >= unit || tier.deduction < 0n ||
        (tier.cap == null ? index !== tiers.length - 1 : tier.cap <= previousCap) ||
        abs(mul(previousCap, tier.rate - previousRate) - tier.deduction + previousDeduction) > unit / 100n) {
      throw new Error('Invalid maintenance margin tiers.')
    }
    previousRate = tier.rate
    previousDeduction = tier.deduction
    if (tier.cap != null) previousCap = tier.cap
  }
  const tierAt = (notional: bigint) => tiers.find(tier => tier.cap == null || notional <= tier.cap) ?? tiers[tiers.length - 1]
  const maintenance = (notional: bigint) => {
    const tier = tierAt(notional)
    return max(0n, mul(notional, tier.rate) - tier.deduction)
  }
  const initial = (notional: bigint) => (notional + leverage - 1n) / leverage
  const budgetCost = (notional: bigint) => initial(notional) + mul(notional, open)
  let cap = input.maxNotional == null ? null : decimal(input.maxNotional, 'maximum notional')
  for (const tier of tiers) {
    if (tier.maxLeverage != null && input.leverage > tier.maxLeverage) {
      const previousCap = tiers[tiers.indexOf(tier) - 1]?.cap ?? 0n
      cap = cap == null ? previousCap : min(cap, previousCap)
      break
    }
    if (tier.cap != null && tier === tiers.at(-1)) cap = cap == null ? tier.cap : min(cap, tier.cap)
  }
  const target = input.mode === 'target' ? value : null
  if (target != null && direction * (entry - target) <= 0n) throw new Error(long ? 'A LONG liquidation target must be below entry.' : 'A SHORT liquidation target must be above entry.')

  const pnl = (q: bigint, price: bigint) => direction * mul(q, price - entry)
  const requiredCollateral = (q: bigint, price: bigint) => {
    const notional = mul(q, entry)
    const markNotional = mul(q, price)
    return maintenance(markNotional) + mul(markNotional, close) + mul(notional, funding + (isolated ? 0n : open)) - pnl(q, price)
  }

  let quantity: bigint
  if (target != null) {
    const affordable = div(available * leverage, entry)
    const high = (maxQuantity == null ? affordable : min(affordable, maxQuantity)) / quantityStep
    quantity = quantityStep * largestPassing(high, lots => {
      const q = lots * quantityStep
      const notional = mul(q, entry)
      if (cap != null && notional > cap) return false
      if (isolated) return max(initial(notional), requiredCollateral(q, target)) + mul(notional, open) <= available
      return budgetCost(notional) <= available && requiredCollateral(q, target) <= cross
    })
  } else {
    const allocation = input.mode === 'percent' ? div(mul(value, available), hundred) : value
    if ((input.mode === 'percent' && value > hundred) || allocation > available) throw new Error('Initial margin exceeds available balance.')
    quantity = div(allocation * leverage, entry) / quantityStep * quantityStep
  }

  const notional = mul(quantity, entry)
  if (quantity <= 0n || quantity < minQuantity || notional < minNotional) throw new Error('Position is below the minimum order size or cannot fit the available balance and limits.')
  if (maxQuantity != null && quantity > maxQuantity) throw new Error('Position exceeds BingX available quantity at the current account leverage.')
  if (cap != null && notional > cap) throw new Error('Position exceeds the notional limit for this leverage.')

  const initialMargin = initial(notional)
  const openingFee = mul(notional, open)
  const fundingFee = mul(notional, funding)
  // Isolated collateral belongs to this position. A target can require a manual top-up.
  const isolatedExtra = isolated && target != null ? max(0n, requiredCollateral(quantity, target) - initialMargin) : 0n
  const allocated = initialMargin + isolatedExtra
  if (allocated + openingFee > available) throw new Error('Available balance must cover initial margin and the opening fee.')
  const collateral = isolated ? allocated : cross
  const safeAt = (price: bigint) => requiredCollateral(quantity, price) < collateral
  if (!safeAt(entry)) throw new Error('Position has insufficient collateral at entry.')

  let liquidation: bigint | null = null
  if (long && !safeAt(0n)) {
    const lastUnsafe = largestPassing(entry / priceStep, tick => !safeAt(tick * priceStep))
    if (lastUnsafe > 0n) liquidation = lastUnsafe * priceStep
  }
  if (!long) {
    const start = entry / priceStep
    let end = start * 2n
    while (safeAt(end * priceStep)) end *= 2n
    liquidation = (start + largestPassing(end - start, tick => safeAt((start + tick) * priceStep)) + 1n) * priceStep
  }
  const mark = liquidation ?? entry
  const markNotional = mul(quantity, mark)
  const lastCap = tiers.at(-1)?.cap
  const closingFee = mul(markNotional, close)
  const netAt = (price: bigint) => pnl(quantity, price) - openingFee - fundingFee - mul(mul(quantity, price), close)
  const distance = liquidation == null ? null : abs(entry - liquidation)
  return {
    quantity: output(quantity), notional: output(notional), initialMargin: output(initialMargin),
    isolatedExtra: output(isolatedExtra), allocated: output(allocated),
    walletPercent: output(div(allocated, available) * 100n),
    remaining: output(available - allocated - openingFee), leverage: input.leverage,
    effectiveLeverage: output(div(notional + existing, equity)),
    liquidation: liquidation == null ? null : output(liquidation),
    distance: distance == null ? null : output(distance),
    distancePercent: distance == null ? null : output(div(distance, entry) * 100n),
    maintenance: output(maintenance(markNotional)), maintenanceRate: output(tierAt(markNotional).rate * 100n),
    tradingFees: output(openingFee + closingFee), fundingFee: output(fundingFee),
    loss: liquidation == null ? null : output(max(0n, -netAt(liquidation))),
    exposure: output(isolated ? allocated : max(0n, crossExposure)),
    extrapolatedTier: lastCap != null && markNotional > lastCap,
    project(price: Decimal) {
      const markPrice = decimal(price, 'exit price')
      if (markPrice <= 0n || markPrice % priceStep) throw new Error('Use a positive exit price at the contract’s price precision.')
      return output(netAt(markPrice))
    },
  }
}

export function estimateMargin(input: MarginInputs) {
  try { return {result: calculate(input), error: null} }
  catch (error) {
    if (error instanceof Error) return {result: null, error: error.message}
    throw error
  }
}
