import {useId, useState} from 'react'
import {Tabs} from '../../app/AppShell'
import type {estimateMargin} from './marginEngine'
import {useMarginCalculator, type Request} from './useMarginCalculator'
import './futuresMargin.css'

type Estimate = NonNullable<ReturnType<typeof estimateMargin>['result']>
const fmt = (value: number | null | undefined, digits = 2) =>
  value == null ? '—' : value.toLocaleString(undefined, {maximumFractionDigits: digits})
const cash = (value: number | null | undefined) => value == null ? '—' : `${fmt(value)} USDT`
const percent = (value: number | null | undefined) => value == null ? '—' : `${fmt(value)}%`
const modes = {'Target liquidation': 'target', 'Margin percentage': 'percent', 'Margin amount': 'amount'} as const

function Field({label, value, change, help, disabled = false}: {
  label: string; value: string; change?: (value: string) => void; help?: string; disabled?: boolean
}) {
  return <label title={help}>{label}<input type="number" step="any" value={value} readOnly={!change}
    disabled={disabled} onChange={event => change?.(event.target.value)}/></label>
}

function Plot({title, points, formatX, formatY}: {
  title: string; points: {x: number; y: number}[]; formatX: (value: number) => string; formatY: (value: number) => string
}) {
  const [cursor, setCursor] = useState(0)
  const data = points.filter(point => Number.isFinite(point.x) && Number.isFinite(point.y))
  if (!data.length) return <div className="fm-plot"><h3>{title}</h3><p>Enter a feasible scenario to plot estimates.</p></div>
  const index = Math.min(cursor, data.length - 1)
  const xValues = data.map(point => point.x)
  const yValues = data.map(point => point.y)
  const minX = Math.min(...xValues)
  const maxX = Math.max(...xValues)
  const minY = Math.min(...yValues)
  const maxY = Math.max(...yValues)
  const x = (value: number) => 7 + 346 * (value - minX) / (maxX - minX || 1)
  const y = (value: number) => 102 - 90 * (value - minY) / (maxY - minY || 1)
  return <div className="fm-plot">
    <h3>{title}</h3>
    <svg viewBox="0 0 360 114" role="img" aria-label={title}>
      {[12, 42, 72, 102].map(line => <line key={line} x1="7" x2="353" y1={line} y2={line} className="fm-chart-grid"/>)}
      {minY < 0 && maxY > 0 && <line x1="7" x2="353" y1={y(0)} y2={y(0)} className="fm-chart-zero"/>}
      {data.slice(1).map((point, i) => <line key={i} x1={x(data[i].x)} y1={y(data[i].y)}
        x2={x(point.x)} y2={y(point.y)} className={point.y + data[i].y < 0 ? 'fm-chart-loss' : 'fm-chart-line'}/>)}
      <circle cx={x(data[index].x)} cy={y(data[index].y)} r="4" className="fm-chart-cursor"/>
    </svg>
    <div className="fm-between"><span>{formatX(minX)}</span><span>{formatX(maxX)}</span></div>
    <input aria-label={`Explore ${title}`} type="range" min="0" max={data.length - 1}
      value={index} onChange={event => setCursor(Number(event.target.value))}/>
    <output>{formatX(data[index].x)} · {formatY(data[index].y)}</output>
  </div>
}

function Summary({result, entry, digits, asset, short}: {result: Estimate; entry: number; digits: number; asset: string; short: boolean}) {
  const metrics = [
    ['Initial margin', cash(result.initialMargin), 'Entry notional divided by selected leverage.'],
    ['Wallet allocated', percent(result.walletPercent), 'Allocated collateral divided by available wallet margin.'],
    ['Remaining balance', cash(result.remaining), 'Available margin after collateral and the estimated opening fee.'],
    ['Position notional', cash(result.notional), 'Base asset quantity multiplied by the entry price.'],
    ['Asset quantity', `${fmt(result.quantity, 18)} ${asset}`, 'Position quantity after rounding down to contract precision.'],
    ['Selected leverage', `${result.leverage}×`, 'Leverage used to determine initial margin.'],
    ['Effective account leverage', `${fmt(result.effectiveLeverage)}×`, 'Existing gross notional plus simulated notional, divided by account equity.'],
    ['Maintenance margin', `${cash(result.maintenance)} · ${percent(result.maintenanceRate)}`, 'Maintenance at estimated liquidation, or at entry if there is no positive trigger.'],
    ['Trading fees', cash(result.tradingFees), 'Opening fee plus estimated closing fee at liquidation, or at entry if there is no positive trigger.'],
    ['Estimated funding cost', cash(result.fundingFee), 'Signed cumulative funding applied to entry notional. Negative means a credit.'],
    ['Potential loss at trigger', cash(result.loss), 'Estimated net P&L loss for the new position at the modeled trigger, including trading fees and funding.'],
    ['Modeled collateral at risk', cash(result.exposure), 'Eligible cross collateral or allocated isolated collateral. Execution losses may differ.'],
  ]
  return <>
    <div className="fm-hero">
      <div><span>Estimated liquidation price</span><strong className="red">{result.liquidation == null ? 'No positive trigger' : `${fmt(result.liquidation, digits)} USDT`}</strong></div>
      <div><span>Distance to liquidation</span><strong>{cash(result.distance)} · {percent(result.distancePercent)}</strong></div>
    </div>
    <div className="fm-bars">
      <div><div className="fm-between"><span>Margin allocation</span><b>{percent(result.walletPercent)}</b></div>
        <progress aria-label="Margin allocation" max={100} value={result.walletPercent}/></div>
      {result.liquidation != null && <div className={short ? 'fm-price-short' : undefined}>
        <div className="fm-between fm-price-endpoints"><span className="red">Liquidation {fmt(result.liquidation, digits)}</span><span>Entry {fmt(entry, digits)}</span></div>
        <div className="fm-price-range" aria-hidden="true"/>
      </div>}
    </div>
    <dl className="fm-metrics">{metrics.map(([label, value, help]) => <div key={label}>
      <dt title={help} tabIndex={0}>{label}</dt><dd>{value}</dd>
    </div>)}</dl>
    {result.extrapolatedTier && <p className="fm-notice">The trigger exceeds the highest published maintenance tier. The estimate extends the last tier.</p>}
    {result.isolatedExtra > 0 && <p className="fm-notice">Isolated target requires {cash(result.isolatedExtra)} of additional margin. Total collateral is {cash(result.allocated)}.</p>}
  </>
}

function Outcomes({result, entry, side, price}: {result: Estimate; entry: number; side: number; price: (value: number) => string}) {
  const [stop, setStop] = useState('')
  const [take, setTake] = useState('')
  const project = (target: string) => {
    try { return result.project(target) } catch { return null }
  }
  const samples = [...new Set(Array.from({length: 21}, (_, index) => price(entry * (.8 + index * .02))))]
  const projection = samples.flatMap(value => {
    const net = project(value)
    return net == null ? [] : [{x: Number(value), y: net}]
  })
  const stopValid = Number(stop) > 0 && side * (Number(stop) - entry) < 0 &&
    (result.liquidation == null || side * (Number(stop) - result.liquidation) > 0)
  const takeValid = Number(take) > 0 && side * (Number(take) - entry) > 0
  const loss = stopValid ? project(stop) : null
  const profit = takeValid ? project(take) : null
  return <>
    <Plot title="P&L projection" points={projection} formatX={value => fmt(value, 8)} formatY={cash}/>
    <details className="fm-section fm-outcomes"><summary>Stop-loss and take-profit</summary>
      <div className="fm-fields"><Field label="Stop price" value={stop} change={setStop}/><Field label="Take-profit price" value={take} change={setTake}/></div>
      <p>Net at stop <strong className="red">{cash(loss)}</strong> · Net at target <strong className={profit != null && profit >= 0 ? 'green' : 'red'}>{cash(profit)}</strong> · Risk/reward <strong>{loss != null && loss < 0 && profit != null && profit > 0 ? `1 : ${fmt(profit / -loss)}` : '—'}</strong></p>
      {((stop && loss == null) || (take && profit == null)) && <p className="red">Use valid contract prices. The stop must be between entry and liquidation, and the target must be on the profitable side of entry.</p>}
    </details>
    <details className="fm-section"><summary>Net P&L at price scenarios</summary>
      <table><thead><tr><th>Exit price</th><th>Net P&amp;L</th><th>Liquidation boundary</th></tr></thead><tbody>
        {projection.filter((_, index) => index % 2 === 0).map(point => <tr key={point.x}><td>{fmt(point.x, 8)}</td>
          <td className={point.y >= 0 ? 'green' : 'red'}>{cash(point.y)}</td>
          <td>{result.liquidation != null && side * (point.x - result.liquidation) <= 0 ? 'At or beyond trigger' : 'Before trigger'}</td></tr>)}
      </tbody></table>
    </details>
  </>
}

export default function FuturesMargin({request}: {request: Request}) {
  const state = useMarginCalculator(request)
  const {form, update, context, input, calculate} = state
  const {result, error} = calculate()
  const listId = useId()
  const entry = Number(input.entry)
  const digits = input.pricePrecision ?? 8
  const comparison = state.targets.map(target => ({target, ...calculate({mode: 'target', value: target})}))
  const sensitivity = Array.from({length: 20}, (_, index) => {
    const x = (index + 1) * 5
    const y = calculate({mode: 'percent', value: x}).result?.liquidation
    return y == null ? [] : [{x, y}]
  }).flat()
  const updateSlider = (value: string) => {
    update('percent', value)
    update('mode', 'percent')
  }

  return <section className="futures-margin" aria-labelledby="futures-margin-title">
    <header className="fm-header"><div><h1 id="futures-margin-title">Futures Margin &amp; Liquidation</h1>
      <p>BingX USDT perpetuals · Scenario estimates</p></div><button onClick={state.reset}>Reset reference scenario</button></header>
    <Tabs label="Calculation mode" items={Object.keys(modes)} selected={Object.keys(modes).find(key => modes[key as keyof typeof modes] === form.mode) ?? ''}
      onChange={key => update('mode', modes[key as keyof typeof modes])}/>
    <div className="fm-workspace">
      <section className="fm-section fm-inputs" aria-label="Scenario inputs">
        <h2>Scenario</h2>
        <div className="fm-fields">
          <label>Trading pair<input list={listId} maxLength={37} value={form.symbol} onChange={event => update('symbol', event.target.value)}/></label>
          <datalist id={listId}>{[...new Set(['BTC-USDT', 'ETH-USDT', 'XAU-USDT', ...state.contracts.map(row => row.symbol)])].map(symbol => <option key={symbol} value={symbol}/>)}</datalist>
          <Field label="Entry price (USDT)" value={String(input.entry)} change={value => update('entry', value)} disabled={state.useMark}/>
          <label>Direction<select className={form.side === 'long' ? 'green' : 'red'} value={form.side} onChange={event => update('side', event.target.value as typeof form.side)}><option value="long">LONG</option><option value="short">SHORT</option></select></label>
          <label>Margin mode<select value={form.marginMode} onChange={event => update('marginMode', event.target.value as typeof form.marginMode)}><option value="cross">Cross</option><option value="isolated">Isolated</option></select></label>
          <Field label="Available margin (USDT)" value={state.available} change={value => update('available', value)} disabled={!!context} help="Funds available to open a new position."/>
          <Field label="Account equity (USDT)" value={context?.equity ?? form.equity} change={value => update('equity', value)} disabled={!!context} help="Total equity including unrealized P&L. Blank uses available margin."/>
        </div>
        <div className="fm-actions"><label><input type="checkbox" checked={state.useMark} onChange={event => state.setUseMark(event.target.checked)}/> Use live mark price</label>
          <button onClick={() => void state.connect()} disabled={state.busy || !state.contract}>{state.busy ? 'Reading…' : context ? 'Refresh BingX snapshot' : 'Read BingX account'}</button>
          {context && <button onClick={state.clearAccount}>Use manual balance</button>}
          <label><input type="checkbox" checked={state.applyRules} disabled={!state.contract || !!context || state.useMark}
            onChange={event => state.setApplyRules(event.target.checked)}/> Apply BingX contract rules</label>
        </div>
        {context && <p className="fm-muted">Account equity {cash(Number(context.equity))} · Snapshot {new Date(context.timestamp).toLocaleTimeString('en-IN', {timeZone: 'Asia/Kolkata'})} IST</p>}
        {state.accountError && <p className="red" role="status">{state.accountError}</p>}
        <div className="fm-fields">
          {form.mode === 'target' && <Field label="Target liquidation price (USDT)" value={form.target} change={value => update('target', value)}/>}
          {form.mode === 'amount' && <Field label="Initial margin amount (USDT)" value={form.amount} change={value => update('amount', value)}/>}
          <label>Leverage <b>{state.leverage}×</b><input aria-label="Leverage" type="range" min="1" max={Math.max(1, state.maxLeverage || 1)} value={state.leverage}
            onChange={event => update('leverage', Number(event.target.value))}/></label>
          <Field label="Initial margin (%)" value={form.mode === 'percent' ? form.percent : String(result?.walletPercent.toFixed(4) ?? '')} change={updateSlider} help="Editing allocation switches to Margin percentage mode."/>
          <label>Margin allocation slider<input aria-label="Margin allocation slider" type="range" min="0" max="100" step=".1"
            value={form.mode === 'percent' ? Number(form.percent) || 0 : result?.walletPercent ?? 0} onChange={event => updateSlider(event.target.value)}/></label>
        </div>
        <details className="fm-options"><summary>Maintenance, fees and limits</summary>
          <div className="fm-fields">
            {form.marginMode === 'cross' && <Field label="Eligible cross collateral (USDT)" value={context?.crossCollateral ?? form.collateral} disabled={!!context}
              change={value => update('collateral', value)} help="Collateral supporting this scenario after other obligations. Blank uses account equity."/>}
            {!context?.tiers && <Field label="Maintenance margin (%)" value={form.rate} change={value => update('rate', value)}/>}
            {!state.knownLimit && <Field label="Manual leverage limit" value={form.manualMax} change={value => update('manualMax', value)}/>}
            <Field label="Opening fee (%)" value={form.openFee} change={value => update('openFee', value)}/>
            <Field label="Closing fee (%)" value={form.closeFee} change={value => update('closeFee', value)}/>
            <Field label="Funding cost (%)" value={form.funding} change={value => update('funding', value)} help="Cumulative cost as a percentage of entry notional. Use a negative value for a credit."/>
          </div>
          <div className="fm-actions">
            {state.takerFee != null && <button onClick={() => { update('openFee', state.takerFee!); update('closeFee', state.takerFee!) }}>Use BingX taker fees</button>}
            {state.market?.connected && !state.market.stale && state.market.funding && <button onClick={() => update('funding',
              ((state.market?.funding?.rate ?? 0) * 100 * (form.side === 'long' ? 1 : -1)).toFixed(8))}>Use one reported funding period</button>}
          </div>
          {context?.tiers && <p>{context.tiers.length} BingX maintenance tiers loaded, including deductions.</p>}
        </details>
        <p className="fm-muted">{state.publicError || (state.applyRules ? 'BingX contract precision and order minimums applied.' : 'Manual scenario uses unrounded sizing and an assumed leverage limit.')}</p>
        {!context?.tiers && <p className="fm-muted">Single-tier estimate using the manual maintenance rate.</p>}
      </section>
      <section className="fm-section fm-results" aria-label="Calculation results">
        <h2>Position estimate</h2>
        {form.marginMode === 'cross' && <p className="fm-notice">Cross margin can expose your entire eligible futures wallet balance.</p>}
        {!!context?.crossPositions && form.marginMode === 'cross' && <p className="fm-notice">{context.crossPositions} existing cross position(s) affect this estimate. Their marks and maintenance are held at snapshot values.</p>}
        {error && <p className="red fm-error" role="status">{error}</p>}
        {result && <Summary result={result} entry={entry} digits={digits} asset={state.symbol.split('-')[0]} short={form.side === 'short'}/>}
        <p className="fm-muted">Opening fee {form.openFee || '—'}% · Closing fee {form.closeFee || '—'}% · Funding {form.funding || '—'}%</p>
        <p className="fm-muted">Liquidation is an estimate. BingX may use different account state, risk tiers, fees or execution prices.</p>
      </section>
    </div>
    <div className="fm-charts">
      {result && <Outcomes result={result} entry={entry} side={form.side === 'long' ? 1 : -1} price={state.price}/>}
      <Plot title="Liquidation sensitivity to margin allocation" points={sensitivity} formatX={percent} formatY={value => `${fmt(value, digits)} USDT`}/>
    </div>
    <section className="fm-section fm-table">
      <h2>Leverage comparison</h2>
      {form.mode === 'target' && <p className="fm-muted">Each row maximizes size within the liquidation target and available limits. A binding constraint can move the estimate farther from entry.</p>}
      <div className="table-wrap"><table><thead><tr><th>Leverage</th><th>Required margin</th><th>Wallet percentage</th><th>Position size</th><th>Est. liquidation</th><th>Remaining balance</th></tr></thead>
        <tbody>{state.comparison.map(({level, result: row, error: message}) => <tr key={level} className={state.leverage === level ? 'fm-selected' : ''}>
          <td><button aria-pressed={state.leverage === level} onClick={() => update('leverage', level)}>{level}×</button></td>
          {row ? <><td>{cash(row.allocated)}</td><td>{percent(row.walletPercent)}</td><td>{cash(row.notional)}</td><td>{row.liquidation == null ? 'No positive trigger' : fmt(row.liquidation, digits)}</td><td>{cash(row.remaining)}</td></> : <td colSpan={5}>{message}</td>}
        </tr>)}</tbody></table></div>
      {!state.comparison.length && <p className="fm-muted">No comparison leverage fits the current limit.</p>}
    </section>
    <section className="fm-section fm-table">
      <h2>Target liquidation comparison</h2>
      <div className="table-wrap"><table><thead><tr><th>Target liquidation</th><th>Required margin</th><th>Wallet percentage</th><th>Maximum position</th><th>Est. liquidation</th></tr></thead>
        <tbody>{comparison.map(({target, result: row, error: message}) => <tr key={target}>
          <td><button onClick={() => { update('target', target); update('mode', 'target') }}>{fmt(Number(target), digits)}</button></td>
          {row ? <><td>{cash(row.allocated)}</td><td>{percent(row.walletPercent)}</td><td>{cash(row.notional)}</td><td>{row.liquidation == null ? 'No positive trigger' : fmt(row.liquidation, digits)}</td></> : <td colSpan={4}>{message}</td>}
        </tr>)}</tbody></table></div>
    </section>
  </section>
}
