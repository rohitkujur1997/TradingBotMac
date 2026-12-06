import {useEffect, useState} from 'react'
import {useLiveMarket} from '../../LiveMarket'
import {estimateMargin, type Decimal, type MarginInputs, type Tier} from './marginEngine'

export type Request = <T>(path: string, method?: string, value?: unknown, signal?: AbortSignal) => Promise<T>

type Contract = {
  symbol: string
  status?: number
  quantityPrecision: number
  pricePrecision: number
  maxLongLeverage: number
  maxShortLeverage: number
  tradeMinQuantity: Decimal
  tradeMinUSDT: Decimal
  takerFeeRate?: Decimal
}

type Context = {
  available: string
  equity: string
  crossCollateral: string
  crossExposure: string
  accountNotional: string
  crossPositions: number
  sameContract: boolean
  crossError: string | null
  tiers: Tier[] | null
  leverage: {
    maxLongLeverage?: number; maxShortLeverage?: number
    longLeverage?: number; shortLeverage?: number
    availableLongVol?: Decimal; availableShortVol?: Decimal
  } | null
  takerFee: string | null
  timestamp: string
}

const reference = {
  symbol: 'BTC-USDT', available: '500', equity: '', collateral: '', entry: '43900',
  mode: 'target' as MarginInputs['mode'], marginMode: 'cross' as MarginInputs['marginMode'],
  side: 'long' as MarginInputs['side'], leverage: 20, target: '39000', percent: '40', amount: '200',
  rate: '0.5', openFee: '0', closeFee: '0', funding: '0', manualMax: '100',
}
const leverageSteps = [5, 10, 15, 20, 25, 30, 40, 50, 75, 100]
const normalize = (symbol: string) => symbol.trim().toUpperCase().replace(/-?USDT$/, '-USDT')

export function useMarginCalculator(request: Request) {
  const [form, setForm] = useState(reference)
  const [contracts, setContracts] = useState<Contract[]>([])
  const [publicError, setPublicError] = useState('')
  const [useMark, setUseMark] = useState(false)
  const [applyRules, setApplyRules] = useState(false)
  const [snapshot, setSnapshot] = useState<{symbol: string; context: Context} | null>(null)
  const [accountError, setAccountError] = useState('')
  const [busy, setBusy] = useState(false)
  const [accountRequest, setAccountRequest] = useState<AbortController | null>(null)
  const symbol = normalize(form.symbol)
  const contract = contracts.find(row => row.symbol === symbol)
  const context = snapshot?.symbol === symbol ? snapshot.context : null
  const market = useLiveMarket(useMark && contract ? symbol : undefined, '1m')
  const livePrice = market?.connected && !market.stale ? market.mark?.price : undefined

  useEffect(() => {
    const controller = new AbortController()
    void request<Contract[]>('contracts', 'GET', undefined, controller.signal).then(rows => {
      setContracts(rows.filter(row => row.symbol.endsWith('-USDT') && row.status !== 0))
    }).catch(() => {
      if (!controller.signal.aborted) setPublicError('BingX contract metadata unavailable. Manual assumptions are active.')
    })
    return () => controller.abort()
  }, [request])

  useEffect(() => () => accountRequest?.abort(), [accountRequest])

  function clearAccount() {
    accountRequest?.abort()
    setSnapshot(null)
    setAccountError('')
    setBusy(false)
  }

  function update<K extends keyof typeof form>(key: K, value: typeof form[K]) {
    if (key === 'symbol') {
      clearAccount()
      setApplyRules(true)
    }
    setForm(current => ({...current, [key]: value}))
  }

  function reset() {
    clearAccount()
    setUseMark(false)
    setApplyRules(false)
    setForm(reference)
  }

  async function connect() {
    accountRequest?.abort()
    const controller = new AbortController()
    setAccountRequest(controller)
    setBusy(true)
    setAccountError('')
    try {
      const account = await request<Context>(`futures-margin/context/${encodeURIComponent(symbol)}`, 'POST', undefined, controller.signal)
      if (!controller.signal.aborted) {
        setSnapshot({symbol, context: account})
        setApplyRules(true)
        const taker = account.takerFee ?? publicTaker
        if (taker != null) setForm(current => ({...current, openFee: taker, closeFee: taker}))
      }
    } catch (error) {
      if (!controller.signal.aborted) setAccountError(error instanceof Error ? error.message : 'Account snapshot unavailable.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const publicTaker = contract?.takerFeeRate == null ? null : String(Number(contract.takerFeeRate) * 100)
  const rules = applyRules || context || useMark ? contract : undefined
  const tierLimit = form.side === 'long' ? context?.leverage?.maxLongLeverage : context?.leverage?.maxShortLeverage
  const contractLimit = form.side === 'long' ? rules?.maxLongLeverage : rules?.maxShortLeverage
  const knownLimits = [tierLimit, contractLimit].filter((limit): limit is number => Number.isInteger(limit) && Number(limit) > 0)
  const maxLeverage = knownLimits.length ? Math.min(...knownLimits) : Number(form.manualMax)
  const validLimit = Number.isInteger(maxLeverage) && maxLeverage >= 1 && maxLeverage <= 1000
  const leverage = Math.min(form.leverage, validLimit ? maxLeverage : 1)
  const available = context?.available ?? form.available
  const equity = context?.equity ?? (form.equity || form.available)
  const pricePrecision = rules?.pricePrecision
  const entry = useMark ? livePrice?.toFixed(pricePrecision ?? 8) ?? '' : form.entry
  const input: MarginInputs = {
    side: form.side, mode: form.mode, marginMode: form.marginMode, leverage, maxLeverage,
    available, equity, crossCollateral: context?.crossCollateral ?? (form.collateral || equity),
    accountNotional: context?.accountNotional, crossExposure: context?.crossExposure,
    entry, value: form[form.mode], tiers: context?.tiers ?? [{rate: form.rate}],
    openFee: form.openFee, closeFee: form.closeFee, funding: form.funding,
    quantityPrecision: rules?.quantityPrecision, pricePrecision,
    minQuantity: rules?.tradeMinQuantity, minNotional: rules?.tradeMinUSDT,
  }
  const blocking = context?.sameContract ? 'The selected contract already has a position. Use a different pair or model a manual scenario.'
    : form.marginMode === 'cross' && context?.crossError ? context.crossError
    : !/^[A-Z0-9]+-USDT$/.test(symbol) ? 'Enter a USDT futures pair, such as BTCUSDT.'
    : !validLimit ? 'Enter a whole-number leverage limit from 1 to 1000.'
    : useMark && livePrice == null ? 'Waiting for a fresh BingX mark price. Switch to manual entry to work offline.' : null
  const currentLeverage = form.side === 'long' ? context?.leverage?.longLeverage : context?.leverage?.shortLeverage
  const availableQuantity = form.side === 'long' ? context?.leverage?.availableLongVol : context?.leverage?.availableShortVol
  const calculate = (overrides: Partial<MarginInputs> = {}) => blocking ?
    {result: null, error: blocking} : estimateMargin({
      ...input, ...overrides,
      maxQuantity: (overrides.leverage ?? leverage) === Number(currentLeverage) && availableQuantity !== ''
        ? availableQuantity : undefined,
    })
  const comparison = leverageSteps.filter(level => validLimit && level <= maxLeverage)
    .map(level => ({level, ...calculate({leverage: level})}))
  const price = (value: number) => value.toFixed(pricePrecision ?? 8)
  const entryNumber = Number(entry)
  const side = form.side === 'long' ? 1 : -1
  const targets = [...new Set([.02, .05, .1, .15, .2].map(gap => price(entryNumber * (1 - side * gap))))]

  return {
    form, update, reset, contract, contracts, symbol, maxLeverage, knownLimit: knownLimits.length > 0, leverage,
    available, equity, input, context, connect, clearAccount, busy, accountError, publicError,
    useMark, setUseMark, applyRules: !!rules, setApplyRules, market, livePrice, price, comparison, targets, calculate,
    takerFee: context?.takerFee ?? publicTaker,
  }
}
