import {paperQuoteEstimate} from './uiModel'
import {DrawingTools} from './ChartDrawings'
import {addCandles,addVolume,volumePoint} from './CandleChart'
import {LiveMarketStatus,LiveOrderFlow,useLiveMarket,type MarketSnapshot} from './LiveMarket'
import {useMarketHistory} from './MarketHistory'
import {chartViewport} from './ChartViewport'
import {TerminalDialog} from './TerminalDialog'
import {IstDateTime} from './IstDateTime'
import {lazy, Suspense, useEffect, useMemo, useRef, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {ColorType, CrosshairMode, LineSeries, LineType, TickMarkType, createChart, createSeriesMarkers, type IChartApi, type Logical, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type UTCTimestamp} from 'lightweight-charts'
import {Shell, Tabs, usePreference} from './Shell'
import {EquityCurve, RiskCalculator} from './AnalysisControls'
import {ChartLiquidity, layerColors, liquidityLabels, nearbyLiquidations, type DepthSnapshot, type LiquidityLayer, type StructureZone} from './ChartLiquidity'
import {LiquidityMap} from './LiquidityMap'
import {istStamp} from './backtestTime'
import {exportCsv} from './exportCsv'
import './style.css'
import './researchTheme.css'

const ReplayLab=lazy(()=>import('./ReplayLab'))
const PaperReset=lazy(()=>import('./PaperReset').then(module=>({default:module.PaperReset})))

const GoldSession=lazy(()=>import('./GoldSession').then(module=>({default:module.GoldSession})))
const Portfolios=lazy(()=>import('./Portfolios').then(module=>({default:module.Portfolios})))
const NotificationSettings=lazy(()=>import('./NotificationSettings').then(module=>({default:module.NotificationSettings})))

type Signal = {time:number; side:number; price:number; stop:number; targets:number[]}
type Row = {price?:number; symbol:string; interval:string; time:number; trend:string; status:string; rsi:number|null; adx:number|null; active:Signal|null}
type Ticker = {symbol:string;price:number;change:number;volume:number;close_time:number}
type Watch = {symbols:string[]; intervals:string[]; subscription_limit:number}
type Config = Record<string, string|number|boolean|number[]>
type PaperOrder = {id:string; time:number; side?:number; fee_rate?:number; stop?:number; symbol:string; interval:string; state:string; signal_price:number; fill_price:number; exit_fill?:number; quantity:number; pnl:number}
type Account = {balance:number; realized:number; unrealized:number; exposure:number; active_risk:number; positions:PaperOrder[]; orders:PaperOrder[]}
type State = {combined:{equity:number;positions:number;available_balance:number}; latest_candle:number|null; bingx_connected:boolean; subscriptions?:number; account:Account; mode:string; risk:Record<string,number|string>; status:string; emergency_stop:boolean; rows:Row[]; logs:string[]; watchlist:Watch; strategy:Config; intervals:string[]}
type Bar = {event?:{state:string; signal:Signal; price:number}|null;
  rsi?:number|null; adx?:number|null; plus_di?:number|null; minus_di?:number|null; atr?:number|null;
  interval?:number; previous_daily_close?:number|null; expected_move?:number|null; support?:number|null; resistance?:number|null; start:number; open:number; high:number; low:number; close:number; volume?:number; ema_fast:number|null; ema_slow:number|null; ema_major:number|null; vwap:number|null}
type ChartData = {series:Bar[]; active:Signal|null; preview:Bar|null; rejection?:{reason:string;time:number}}
type BingXPosition = {symbol:string; positionSide?:string; positionAmt?:string; avgPrice?:string; unrealizedProfit?:string; positionId?:string}
type BingXSnapshot = {positions:BingXPosition[]; balances:unknown; open_orders:unknown; position_mode:unknown}
type Metrics = Record<string, number|null>
type ReplayRun = {metrics:Metrics;series:Bar[];trades:{time:number;state:string;pnl:number;fees:number;funding:number}[];equity_curve:number[]}
type Replay = {optimization?:{parameter:string;candidate_runs:{value:number;metrics:Metrics}[];winner:number|null;validation?:Metrics;test?:Metrics};liquidity_study?:{covered:number;candidates:number;variants:Record<string,Metrics>|null}; enabled:ReplayRun; disabled:ReplayRun; indicator:string; funding_available:boolean; walk_forward:{start:number; end:number; metrics:Record<string,Metrics>}[]}
const apiBase = import.meta.env?.DEV ? '' : 'http://127.0.0.1:8765'
async function api<T>(url:string, method='GET', value?:unknown, signal?:AbortSignal):Promise<T> {
  const response = await fetch(apiBase + '/api/' + url, {
    method, signal, headers:{'Content-Type':'application/json'}, body:value === undefined ? undefined : JSON.stringify(value),
  })
  const result = await response.json().catch(() => null)
  if (!result) throw new Error(`The local service returned HTTP ${response.status} without data.`)
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : JSON.stringify(result.detail))
  return result as T
}
const n = (value:number|null|undefined, digits=2) => value == null ? '—' : value.toLocaleString(undefined,{maximumFractionDigits:digits})
const derivedFeeds: Record<string, string> = {'10m':'5m', '45m':'15m'}
const intervalUnits: Record<string, number> = {m: 60_000, h: 3_600_000, d: 86_400_000}
const intervalMs = (interval: string) => Number(interval.slice(0, -1)) * intervalUnits[interval.slice(-1)]
const candleClose = (row: Row) => row.time + intervalMs(row.interval)
const stamp = (time:number) => new Date(time).toLocaleString([], {dateStyle:'short',timeStyle:'short'})
const cursorDate = new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'medium',timeZone:'Asia/Kolkata'})
const axisTime = new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'})
const axisDay = new Intl.DateTimeFormat('en-GB',{day:'numeric',timeZone:'Asia/Kolkata'})

function candlesSinceSignal(row: Row, signal: Signal) {
  return Math.max(0, Math.round((row.time - signal.time) / intervalMs(row.interval)))
}

function signalAge(row: Row, signal: Signal) {
  const count = candlesSinceSignal(row, signal)
  return count === 0 ? 'Latest closed candle' : `${count} candle${count === 1 ? '' : 's'} ago`
}

function justConfirmed(row: Row) {
  return row.status === 'CONFIRMED' && row.active !== null
    && row.time === row.active.time + intervalMs(row.interval)
}

function scannerPriority(row: Row) {
  if (justConfirmed(row)) return 0
  if (row.active && row.status === 'CONFIRMED') return 1
  if (row.status === 'EARLY EXIT') return 2
  if (row.status === 'WAIT') return 3
  return 4
}

function TradeState({row}: {row: Row}) {
  const direction = row.active ? (row.active.side === 1 ? 'Long' : 'Short') : null
  const detail = justConfirmed(row) ? 'Confirmed · Hold'
    : row.status === 'LONG' || row.status === 'SHORT' ? 'Active' : row.status.toLowerCase()
  return <span className="trade-state">
    {direction && <strong className={direction === 'Long' ? 'green' : 'red'}>{direction}</strong>}
    <span>{detail}</span>
    {row.active && <small className="signal-age">{signalAge(row, row.active)}</small>}
  </span>
}

const exitStates = ['EARLY EXIT', 'STOP LOSS', 'TARGET HIT', 'REVERSAL']
const overlays = [
  {key:'ema_fast', label:'Fast EMA', color:'#54cce6'},
  {key:'ema_slow', label:'Slow EMA', color:'#e8b162'},
  {key:'ema_major', label:'Major EMA', color:'#718bfc'},
  {key:'vwap', label:'VWAP', color:'#c783fa'},
  {key:'previous_daily_close', label:'Previous daily close', color:'#a0adbd'},
  {key:'support', label:'Support', color:'#58deb7'},
  {key:'resistance', label:'Resistance', color:'#fa7187'},
] as const

function strategyStats(bars: Bar[], targetR: number) {
  const exits = bars.flatMap(bar=>bar.event && exitStates.includes(bar.event.state) ? [bar.event] : [])
  const returns = exits.map(event=>{
    if (event.state === 'STOP LOSS') return -1
    if (event.state === 'TARGET HIT' && Number.isFinite(targetR)) return targetR
    const risk = Math.abs(event.signal.price - event.signal.stop)
    return risk > 0 ? event.signal.side * (event.price - event.signal.price) / risk : 0
  })
  const wins = returns.filter(value=>value>0).length
  const losses = returns.filter(value=>value<0).length
  return {closed:exits.length, wins, losses, breakeven:exits.length - wins - losses,
    early:exits.filter(event=>event.state==='EARLY EXIT').length,
    netR:returns.reduce((sum,value)=>sum+value,0)}
}

function StrategyDetails({data,row,config,cashRisk,onReplay}:{
  data:ChartData|null; row:Row|undefined; config:Config|undefined;
  cashRisk:number|undefined; onReplay:()=>void;
}) {
  const [tab,setTab] = useState<'Overview'|'Performance'|'Indicators'>('Overview')
  const bars = data?.series ?? []
  const latest = bars.at(-1)
  const signal = data?.active
  const targetIndex = Number(config?.exit_target ?? 2) - 1
  const targetR = Array.isArray(config?.targets) ? config.targets[targetIndex] ?? 2 : 2
  const stats = strategyStats(bars,targetR)
  const lastEvent = bars.slice().reverse().find(bar=>bar.event)
  const price = (value:number|null|undefined) => n(value,8)
  const stopDistance = signal ? Math.abs(signal.stop - signal.price) : null
  const fields = tab==='Overview' ? [
    ['Trend',row?.trend ?? '—'], ['Position',signal && row ? <TradeState row={{...row,active:signal}}/> : 'Flat'],
    ['Signal candle closed',signal && row ? stamp(signal.time+intervalMs(row.interval)) : '—'],
    ['Entry',price(signal?.price)], ['Stop',price(signal?.stop)],
    ['Target 1',price(signal?.targets[0])], ['Target 2',price(signal?.targets[1])], ['Target 3',price(signal?.targets[2])],
    ['Risk per unit',price(stopDistance)], ['Paper cash risk limit',cashRisk === undefined ? '—' : `${n(cashRisk)} USDT`],
    ['Risk-only size estimate',cashRisk !== undefined && stopDistance ? n(cashRisk/stopDistance,6) : '—'],
    ['Last event',lastEvent?.event && row ? `${lastEvent.event.state} · ${stamp(lastEvent.start+intervalMs(row.interval))}` : '—'],
  ] : tab==='Performance' ? [
    ['Win rate',stats.closed ? `${n(100*stats.wins/stats.closed,1)}%` : '—'],
    ['Simulated net R',stats.closed ? `${n(stats.netR)} R` : '—'],
    ['Closed calls',stats.closed], ['Wins',stats.wins], ['Losses',stats.losses],
    ['Early exits',stats.early], ['Breakevens',stats.breakeven],
  ] : [
    ['RSI',n(latest?.rsi,1)], ['ADX',n(latest?.adx,1)],
    ['+DI',n(latest?.plus_di,1)], ['−DI',n(latest?.minus_di,1)], ['ATR',price(latest?.atr)],
    ...overlays.map(({key,label})=>[label,price(latest?.[key])]),
    ['HV expected move',latest?.expected_move == null ? '—' : `±${price(latest.expected_move)}`],
    ['Expected low',latest?.previous_daily_close != null && latest.expected_move != null ? price(latest.previous_daily_close-latest.expected_move) : '—'],
    ['Expected high',latest?.previous_daily_close != null && latest.expected_move != null ? price(latest.previous_daily_close+latest.expected_move) : '—'],
  ]
  return <section className="panel strategy-details">
    <div className="panel-title"><div><h2>Strategy dashboard</h2><p>{row ? `${row.symbol} · ${row.interval}` : 'Select a market'}</p></div>
      <button onClick={onReplay} disabled={!row}>Open replay</button></div>
    <div className="detail-tabs" role="group" aria-label="Strategy dashboard view">
      {(['Overview','Performance','Indicators'] as const).map(label=><button key={label} aria-pressed={tab===label}
        onClick={()=>setTab(label)}>{label}</button>)}
    </div>
    {data?.rejection && <p role="status">Last paper rejection · {data.rejection.reason} · {stamp(data.rejection.time)}</p>}
    {latest ? <>
      {tab==='Performance' && <p className="metric-scope">Strategy simulation across {bars.length} loaded closed candles, before fees, funding and slippage.</p>}
      <dl className="levels detail-grid">{fields.map(([key,value])=><div key={String(key)}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    </> : <p className="metric-scope">Indicator details will appear when this market has loaded.</p>}
  </section>
}

function Chart({data,emptyText,liquidity,interval,enabled,toggleLayer,openLiquidityMap,viewportKey}:{
  viewportKey?:string;
  data:ChartData|null;emptyText:string;liquidity?:{book:DepthSnapshot|null;zones:StructureZone[];error:string};
  interval?:string;enabled?:LiquidityLayer[];toggleLayer?:(layer:LiquidityLayer)=>void;openLiquidityMap?:()=>void
}) {
  const host = useRef<HTMLDivElement>(null)
  const [cursorReadout,setCursorReadout] = useState<{price:number;time:number;bar?:Bar}|null>(null)
  const liquidityOverlay = useRef<ChartLiquidity|null>(null)
  const [coverage,setCoverage] = useState({book:0,estimates:0})
  const [barCoverage,setBarCoverage] = useState({book:0,estimates:0})
  const chartRef = useRef<IChartApi|null>(null)
  const viewport = useRef<ReturnType<typeof chartViewport>|null>(null)
  const volumeRef=useRef<ISeriesApi<'Histogram'>|null>(null)
  const candlesRef = useRef<ISeriesApi<'Candlestick'>|null>(null)
  const markersRef = useRef<ISeriesMarkersPluginApi<import("lightweight-charts").Time>|null>(null)
  const lines = useRef(new Map<string,ISeriesApi<'Line'>>())
  const previous = useRef<{series:Bar[]; preview:Bar|null; chartStyle:string; visible:string[]}|null>(null)
  const [visible,setVisible] = useState<string[]>([])
  const resetZoom = useRef<(() => void) | null>(null)
  const jumpToSignal = useRef<(() => void) | null>(null)
  const signal = data?.active
  const signalIndex = signal ? data.series.findIndex(bar => bar.start === signal.time) : -1
  const ready = !!data?.series.length
  const [decimals,setDecimals] = usePreference('binocular.chart.decimals','Auto')
  const [fitLiquidations,setFitLiquidations] = usePreference('binocular.chart.fit_estimates',false)
  const [markerMode,setMarkerMode] = usePreference('binocular.chart.markers','Compact')
  const [tradeLevels,setTradeLevels] = usePreference('binocular.chart.trade_levels',false)
  const chartStyle = markerMode + ':' + tradeLevels
  const close = data?.series.at(-1)?.close ?? 0
  const precision = decimals==='Auto' ? (close>=1000?2:close>=1?4:close>=.01?6:8) : Number(decimals)
  const nearest = nearbyLiquidations(liquidity?.book??null)
  useEffect(()=>{
    if (!host.current || !ready) return
    const chart = createChart(host.current,{autoSize:true,layout:{background:{type:ColorType.Solid,color:'#111a28'},textColor:'#a5b3c7'},
      grid:{vertLines:{visible:false},horzLines:{color:'#1e2a3b'}},crosshair:{mode:CrosshairMode.Normal,vertLine:{visible:false,labelVisible:false}},
      timeScale:{timeVisible:interval!=='1d',borderColor:'#26364c',rightOffset:4,
        tickMarkFormatter:(stamp:number|string|object,type:TickMarkType)=>{
          if(typeof stamp!=='number' || interval==='1d')return null
          if(type===TickMarkType.Time || type===TickMarkType.TimeWithSeconds)return axisTime.format(stamp*1000)
          return type===TickMarkType.DayOfMonth ? axisDay.format(stamp*1000) : null
        }},
      rightPriceScale:{borderColor:'#26364c',scaleMargins:{top:.13,bottom:.13}}})
    const candles = addCandles(chart)
    volumeRef.current=addVolume(chart)
    chartRef.current=chart
    candlesRef.current=candles
    liquidityOverlay.current=new ChartLiquidity()
    candles.attachPrimitive(liquidityOverlay.current)
    markersRef.current=createSeriesMarkers(candles,[],{autoScale:false})
    const scale=chart.timeScale()
    viewport.current=viewportKey?chartViewport(chart,viewportKey):null
    const crosshair:Parameters<IChartApi['subscribeCrosshairMove']>[0] = ({point})=>{
      const bars=previous.current?.series
      if(!point || !bars?.length){setCursorReadout(null);return}
      const closest=scale.coordinateToLogical(point.x)
      const price=candles.coordinateToPrice(point.y)
      if(closest==null||price==null){setCursorReadout(null);return}
      const center=scale.logicalToCoordinate(closest)
      const next=scale.logicalToCoordinate((closest+1) as Logical)
      if(center==null||next==null||next===center){setCursorReadout(null);return}
      const logical=closest+(point.x-center)/(next-center)
      const index=Math.round(logical)
      const bar=bars[index] ?? (index===bars.length ? previous.current?.preview : null)
      if(!bar){setCursorReadout(null);return}
      setCursorReadout({price,time:bar.start,bar})
      if(liquidityOverlay.current)setBarCoverage(liquidityOverlay.current.coverage(bar.start))
    }
    chart.subscribeCrosshairMove(crosshair)
    return ()=>{
      chart.unsubscribeCrosshairMove(crosshair)
      viewport.current?.close();viewport.current=null
      chart.remove()
      liquidityOverlay.current=null
      chartRef.current=null; candlesRef.current=null; volumeRef.current=null; markersRef.current=null
      previous.current=null; lines.current.clear(); resetZoom.current=null; jumpToSignal.current=null
    }
  },[ready,interval,viewportKey])
  useEffect(()=>{
    const priceFormat = {type:'price' as const,precision,minMove:10**-precision}
    candlesRef.current?.applyOptions({priceFormat})
    for(const line of lines.current.values()) line.applyOptions({priceFormat})
  },[ready,precision])
  useEffect(() => {
    const chart=chartRef.current, candles=candlesRef.current
    if (!chart || !candles || !data?.series.length) return
    const time = (start:number) => Math.floor(start/1000) as UTCTimestamp
    const settled = data.series
    const preview = data.preview && data.preview.start > settled[settled.length - 1].start ? data.preview : null
    const bars = preview ? [...settled,preview] : settled
    const point = (bar:Bar) => ({time:time(bar.start), open:bar.open, high:bar.high, low:bar.low, close:bar.close})
    const prior=previous.current
    previous.current={series:settled,preview,visible,chartStyle}
    if (prior?.series===settled && prior.visible===visible && prior.chartStyle===chartStyle) {
      if (preview) {candles.update(point(preview));volumeRef.current?.update(volumePoint(preview))}
      else if (prior.preview) {candles.pop(1);volumeRef.current?.pop(1)}
      return
    }
    const previousRange=chart.timeScale().getVisibleLogicalRange()
    const firstPrior=prior?.series[0].start
    const prepended=firstPrior===undefined?-1:settled.findIndex(bar=>bar.start===firstPrior)
    const shifted=(prepended>=0?-prepended:Math.max(0,prior?.series.findIndex(bar=>bar.start===settled[0].start)??0))
    const following=!!previousRange && !!prior && previousRange.to>=prior.series.length-1
    const rightShift=following && prior
      ? settled.length+(preview?1:0)-prior.series.length-(prior.preview?1:0)
      : -shifted
    const append = prior && prior.series.length <= settled.length && prior.series.every((old,index)=>{
      const next=settled[index]
      return old.start===next.start&&old.open===next.open&&old.high===next.high&&old.low===next.low&&
        old.close===next.close&&old.volume===next.volume
    })
    if(append){
      if(prior.preview){candles.pop(1);volumeRef.current?.pop(1)}
      for(let index=prior.series.length;index<bars.length;index++){
        candles.update(point(bars[index]));volumeRef.current?.update(volumePoint(bars[index]))
      }
    }else{
      candles.setData(bars.map(point))
      volumeRef.current?.setData(bars.map(volumePoint))
    }
    const currentLines=new Set<string>()
    const addLine = (key:string,options:Parameters<typeof chart.addSeries<'Line'>>[1]) => {
      currentLines.add(key)
      const formatted={...options,autoscaleInfoProvider:()=>null,
        priceFormat:{type:'price' as const,precision,minMove:10**-precision}}
      const existing=lines.current.get(key)
      if(existing){existing.applyOptions(formatted);return existing}
      const line=chart.addSeries(LineSeries,formatted)
      lines.current.set(key,line)
      return line
    }
    for (const {key,color} of overlays) {
      if (!visible.includes(key)) continue
      const stepped = ['previous_daily_close','support','resistance'].includes(key)
      const line = addLine(key,{color,lineWidth:1,priceLineVisible:false,lastValueVisible:false,
        lineType:stepped ? LineType.WithSteps : LineType.Simple,crosshairMarkerVisible:false})
      line.setData(settled.flatMap(b=>b[key] == null ? [] : [{time:time(b.start),value:b[key]}]))
    }
    if (visible.includes('expected_range')) {
      for (const [factor,color] of [[1,'#58deb7'],[-1,'#fa7187']] as const) {
        const line = addLine('range:'+factor,{color,lineWidth:1,lineType:LineType.WithSteps,
          priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false})
        line.setData(settled.flatMap(bar=>bar.previous_daily_close == null || bar.expected_move == null ? []
          : [{time:time(bar.start),value:bar.previous_daily_close + factor*bar.expected_move}]))
      }
    }
    const markers: SeriesMarker<UTCTimestamp>[] = settled.flatMap<SeriesMarker<UTCTimestamp>>(bar => {
      const event = bar.event
      if (!event || markerMode==='Off' || (markerMode==='Compact' && event.state==='CONFIRMED')) return []
      const isLong = event.signal.side === 1
      const direction = isLong ? 'LONG' : 'SHORT'
      const position = isLong ? 'belowBar' : 'aboveBar'
      const at = time(bar.start)
      switch (event.state) {
        case 'LONG':
        case 'SHORT':
          return [{time: at, position, shape: isLong ? 'arrowUp' : 'arrowDown',
            color: isLong ? '#58deb7' : '#fa7187', text: direction}]
        case 'CONFIRMED':
          return [{time: at, position, shape: 'circle', color: '#58deb7', text: 'HOLD'}]
        case 'EARLY EXIT':
          return [{time: at, position: isLong ? 'aboveBar' : 'belowBar', shape: 'circle',
            color: '#ffb74d', text: `EXIT ${direction}`}]
        case 'STOP LOSS':
          return [{time: at, position, shape: 'square', color: '#fa7187', text: 'STOP LOSS'}]
        case 'TARGET HIT':
          return [{time: at, position, shape: 'square', color: '#58deb7', text: 'TARGET HIT'}]
        case 'REVERSAL':
          return [{time: at, position, shape: 'circle', color: '#ffb74d', text: 'REVERSAL EXIT'}]
        default:
          return []
      }
    })
    markersRef.current?.setMarkers(markerMode==='Compact'
      ? markers.map(({text:_,...marker})=>({...marker,size:.7})) : markers)

    jumpToSignal.current=null
    if (signal && signalIndex >= 0) {
      jumpToSignal.current = () => chart.timeScale().setVisibleLogicalRange({
        from: Math.max(-1, signalIndex - 15),
        to: signalIndex + 25,
      })
    }

    if (tradeLevels && signal) {
      const span = bars.filter(bar => bar.start >= signal.time)
      const levels: [number, string, string][] = [[signal.price, 'Entry', '#ffffff'], [signal.stop, 'Stop', '#fa7187']]
      signal.targets.forEach((price, index) => levels.push([price, `T${index + 1}`, '#43d7a9']))
      levels.forEach(([value, title, color]) => {
        const line = addLine('trade:'+title, {color, title, lineWidth: 1,
          lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
          pointMarkersVisible: span.length === 1})
        line.setData(span.map(bar => ({time: time(bar.start), value})))
      })
    }
    for(const [key,line] of lines.current){
      if(!currentLines.has(key)){chart.removeSeries(line);lines.current.delete(key)}
    }
    resetZoom.current = () => {
      chart.priceScale('right').applyOptions({autoScale:true})
      chart.timeScale().setVisibleLogicalRange({from:Math.max(0,bars.length-64),to:bars.length+4})
    }
    if (!prior) {if (!viewport.current?.restore()) resetZoom.current()}
    else if (previousRange) chart.timeScale().setVisibleLogicalRange({
      from:previousRange.from+rightShift,to:previousRange.to+rightShift,
    })
  },[data, signal, signalIndex, visible, precision, chartStyle, markerMode, tradeLevels])
  useEffect(()=>{
    const completed=data?.series??[]
    const bars=data?.preview && data.preview.start>(completed.at(-1)?.start??0) ? [...completed,data.preview] : completed
    const overlay=liquidityOverlay.current
    if(overlay){
      overlay.update(liquidity?.book??null,liquidity?.zones??[],bars,
        interval ? intervalMs(interval) : 0,enabled??[],fitLiquidations)
      const next=overlay.coverage()
      setCoverage(current=>current.book===next.book && current.estimates===next.estimates ? current : next)
    }
  },[liquidity?.book,liquidity?.zones,data?.series,data?.preview?.start,interval,enabled,fitLiquidations])
  return <>
    {viewportKey&&<DrawingTools chart={chartRef} series={candlesRef} ready={ready} storageKey={viewportKey}/>}
    <details className="chart-overlay-menu"><summary>Indicators and overlays</summary>
    <div className="chart-tools" role="group" aria-label="Chart overlays">
      {overlays.map(({key,label,color})=><button key={key} aria-pressed={visible.includes(key)}
        onClick={()=>setVisible(current=>current.includes(key) ? current.filter(value=>value!==key) : [...current,key])}>
        <i style={{background:color}}/>{label}
      </button>)}
      <button aria-pressed={visible.includes('expected_range')} onClick={()=>setVisible(current=>
        current.includes('expected_range') ? current.filter(key=>key!=='expected_range') : [...current,'expected_range'])}>Expected range</button>

      <label>Price decimals <select value={decimals} onChange={e=>setDecimals(e.target.value)}>
        {['Auto','2','4','6','8','10'].map(value=><option key={value}>{value}</option>)}</select></label>
      <label>Signal markers <select value={markerMode} onChange={e=>setMarkerMode(e.target.value)}>
        {['Compact','Labels','Off'].map(value=><option key={value}>{value}</option>)}</select></label>
      <button aria-pressed={tradeLevels} onClick={()=>setTradeLevels(!tradeLevels)}>Active trade levels</button>
    </div>
    </details>
    {liquidity && <div className="chart-tools desk-liquidity-tools" role="group" aria-label="Chart liquidity layers">
      {(Object.keys(liquidityLabels) as LiquidityLayer[]).map(layer=><button key={layer}
        aria-pressed={enabled?.includes(layer)??false} onClick={()=>toggleLayer?.(layer)}>
        <i style={{background:layerColors[layer]}}/>{liquidityLabels[layer]}</button>)}
      {enabled?.includes('liquidations') && <button aria-pressed={fitLiquidations}
        onClick={()=>{setFitLiquidations(!fitLiquidations);chartRef.current?.priceScale('right').applyOptions({autoScale:true})}}>Fit estimated levels</button>}
      {openLiquidityMap && <button onClick={openLiquidityMap}>Open Liquidity Map</button>}
      <span role="status">{liquidity.error || (liquidity.book ? `Depth · ${liquidity.book.status}` : 'Connecting depth…')}</span>
    </div>}
    {liquidity && enabled?.length ? <div className="liquidation-readout">
      {enabled.includes('book') && <span className="depth-key">Bids <i/> · Asks <i/> · {coverage.book} sampled {interval} candles</span>}
      {enabled.includes('liquidations') && <span>Estimated liquidation activity · {coverage.estimates} sampled {interval} candles</span>}
      {enabled.includes('structure') && <span className="structure-key">Swing highs <i/> · Swing lows <i/> · Sweeps end at the closing candle</span>}
      {enabled.includes('liquidations') && nearest.map(level=><span key={level.side}>Live est. {level.side} <strong>{level.price.toFixed(precision)}</strong></span>)}
    </div> : null}
    <div className="chart-cursor-readout">{cursorReadout ? <>
      <span>Cursor price <strong>{cursorReadout.price.toFixed(precision)}</strong></span>
      <span>Candle open <strong>{cursorDate.format(cursorReadout.time)} IST</strong></span>
      {cursorReadout.bar && <span>O <strong>{n(cursorReadout.bar.open,precision)}</strong> H <strong>{n(cursorReadout.bar.high,precision)}</strong> L <strong>{n(cursorReadout.bar.low,precision)}</strong> C <strong>{n(cursorReadout.bar.close,precision)}</strong></span>}
      {cursorReadout.bar?.event && <span><strong>{cursorReadout.bar.event.state}</strong></span>}
      {cursorReadout.bar && liquidity && enabled?.includes('book') && <span>Depth samples <strong>{barCoverage.book}</strong></span>}
      {cursorReadout.bar && liquidity && enabled?.includes('liquidations') && <span>Estimate samples <strong>{barCoverage.estimates}</strong></span>}
    </> : <span>{interval==='1d' ? 'Daily candles · UTC' : 'Chart time · IST'}</span>}</div>
    <div className="chart" ref={host}>{!data?.series.length && <p>{emptyText}</p>}</div>
    {ready && <div className="chart-tools chart-viewport"><button onClick={()=>{
      setFitLiquidations(false)
      resetZoom.current?.()
    }}>Fit candles</button><button onClick={()=>chartRef.current?.timeScale().scrollToRealTime()}>Return to live</button></div>}
    {signal && <div className="chart-origin">{signalIndex >= 0
      ? <button onClick={()=>jumpToSignal.current?.()}>Go to signal candle</button>
      : <span>The signal candle is outside the loaded chart history.</span>}</div>}
  </>
}

function PaperRows({items,market}:{items:PaperOrder[];market?:{symbol:string;quote:MarketSnapshot['quote'];maxAge:number}}) {
  if (!items.length) return <p className="metric-scope">No paper records.</p>
  const now=Date.now()
  return <table><thead><tr><th>Time</th><th>Contract</th><th>State</th><th>Quantity</th><th>Entry</th>
    {market?<><th>Stop</th><th>Bid/ask mark</th><th>Est. P&amp;L at quote</th></>:<><th>Exit</th><th>P&amp;L</th></>}</tr></thead>
    <tbody>{items.map(item=>{
      const estimate=market?paperQuoteEstimate(item,market,now):undefined
      return <tr key={item.id}><td>{stamp(item.time)}</td><td>{item.symbol}</td><td>{item.state}</td>
        <td>{n(item.quantity,8)}</td><td>{n(item.fill_price,8)}</td>
        {market?<><td>{n(item.stop,8)}</td><td>{n(estimate?.price,8)}</td><td title="Top-of-book estimate with entry and exit fees">{n(estimate?.pnl)}</td></>
          :<><td>{n(item.exit_fill,8)}</td><td>{n(item.pnl)}</td></>}</tr>
    })}</tbody></table>
}
function ExchangeOrders({orders}:{orders:unknown}) {
  const payload = orders && typeof orders==='object' && 'orders' in orders ? orders.orders : orders
  const records = Array.isArray(payload) ? payload as Record<string,unknown>[] : []
  if (!records.length) return <p className="metric-scope">No open orders returned.</p>
  const fields = ['symbol','side','type','status','price','origQty']
  return <table><thead><tr>{['Contract','Side','Type','Status','Price','Quantity'].map(field=><th key={field}>{field}</th>)}</tr></thead>
    <tbody>{records.map((record,index)=><tr key={index}>{fields.map(field=><td key={field}>{String(record[field]??'—')}</td>)}</tr>)}</tbody></table>
}
function useDeskLiquidity(symbol:string|undefined, interval:string|undefined, includeHeatmap:boolean, includeStructure:boolean) {
  const minutes=interval ? Math.min(10080,Math.max(20,Math.ceil(64*intervalMs(interval)/60_000))) : 20
  const bookPath=symbol ? `liquidity/${symbol}${includeHeatmap?`?minutes=${minutes}`:'?latest=true'}` : null
  const structurePath=symbol && interval && includeStructure ? `liquidity/${symbol}/${interval}/structure` : null
  const [depth,setDepth] = useState<{path:string;book:DepthSnapshot|null;error:string}|null>(null)
  const [structure,setStructure] = useState<{path:string;zones:StructureZone[]}|null>(null)
  useEffect(()=>{
    if(!bookPath)return
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      try {
        const book=await api<DepthSnapshot>(bookPath,'GET',undefined,controller.signal)
        if(!controller.signal.aborted)setDepth({path:bookPath,book,error:''})
      } catch{
        if(!controller.signal.aborted)setDepth({path:bookPath,book:null,error:'Depth unavailable'})
      }
      if(!controller.signal.aborted)timer=window.setTimeout(load,includeHeatmap?5000:3000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[bookPath,includeHeatmap])

  useEffect(()=>{
    if(!structurePath)return
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      try {
        const result=await api<{zones:StructureZone[]}>(structurePath,'GET',undefined,controller.signal)
        if(!controller.signal.aborted)setStructure({path:structurePath,zones:result.zones})
      } catch {
        if(!controller.signal.aborted)setStructure({path:structurePath,zones:[]})
      }
      if(!controller.signal.aborted)timer=window.setTimeout(load,30_000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[structurePath])
  return {book:depth?.path===bookPath?depth.book:null,zones:structure?.path===structurePath?structure.zones:[],
    error:depth?.path===bookPath?depth.error:''}
}

function DeskLiquidity({book,error,detailed,showMap}:{book:DepthSnapshot|null;error:string;detailed:boolean;showMap:()=>void}) {
  const latest=book?.book.at(-1)
  const share=book?.bid_share
  return <section className="panel settings"><h2>{detailed?'Visible depth':'Liquidity imbalance'}</h2>
    <p>{error || book?.status || 'Connecting'}</p>
    <p>Bid share {share==null?'—':`${n(share*100,1)}%`}</p>
    <p>Strongest bid {n(book?.walls.bids?.[0],8)} · ask {n(book?.walls.asks?.[0],8)}</p>
    {detailed && latest && book?.status==='Live' && <table><thead><tr><th>Bid</th><th>Quantity</th><th>Ask</th><th>Quantity</th></tr></thead><tbody>
      {latest.bids.slice(0,8).map(([bid,quantity],index)=><tr key={bid}><td>{n(bid,8)}</td><td>{n(quantity,8)}</td><td>{n(latest.asks[index]?.[0],8)}</td><td>{n(latest.asks[index]?.[1],8)}</td></tr>)}</tbody></table>}
    <button onClick={showMap}>Enable chart overlays</button></section>
}

function LiquidityPreferences({symbols}:{symbols:string[]}) {
  const [settings,setSettings] = useState<{symbols:string[];retention_hours:number;leverage_weights:Record<string,number>;maintenance_pct:number;half_life_seconds:number}|null>(null)
  const [notice,setNotice] = useState('')
  const [busy,setBusy] = useState(false)
  const [diagnostics,setDiagnostics] = useState<Record<string,unknown>|null>(null)
  useEffect(()=>{
    void api<NonNullable<typeof settings>>('liquidity-settings').then(setSettings).catch(error=>setNotice(error.message))
  },[])
  async function save() {
    setBusy(true)
    try {setSettings(await api('liquidity-settings','PUT',settings));setNotice('Recording preferences saved')}
    catch(error) {setNotice(error instanceof Error ? error.message : 'Could not save recording preferences')}
    finally {setBusy(false)}
  }
  return <section className="panel settings"><h2>Background liquidity recording</h2>
    <p>Select up to two contracts to record while the backend is running. Clear the selection to stop recording.</p>
    {settings && <><div className="checks">{[...new Set([...settings.symbols,...symbols])].map(symbol=><label key={symbol}>
      <input type="checkbox" checked={settings.symbols.includes(symbol)}
        disabled={!settings.symbols.includes(symbol) && settings.symbols.length>=2}
        onChange={event=>setSettings({...settings,symbols:event.target.checked?[...settings.symbols,symbol]:settings.symbols.filter(item=>item!==symbol)})}/>{symbol}</label>)}</div>
    <label>Retention hours <input type="number" min="1" max="168" value={settings.retention_hours}
      onChange={e=>setSettings({...settings,retention_hours:Number(e.target.value)})}/></label>
    <h2>Liquidation scenario model</h2>
    <div className="fields">
      {Object.entries(settings.leverage_weights).map(([level,weight])=><label key={level}>{level}× weight <input type="number" min="0" max="100" value={weight}
        onChange={e=>setSettings({...settings,leverage_weights:{...settings.leverage_weights,[level]:Number(e.target.value)}})}/></label>)}
      <label>Assumed maintenance margin % <input type="number" min="0" max=".9" step=".01" value={settings.maintenance_pct}
        onChange={e=>setSettings({...settings,maintenance_pct:Number(e.target.value)})}/></label>
      <label>Activity half-life (seconds) <input type="number" min="5" max="180" value={settings.half_life_seconds}
        onChange={e=>setSettings({...settings,half_life_seconds:Number(e.target.value)})}/></label>
    </div>
    <button disabled={busy || settings.retention_hours<1 || settings.retention_hours>168} onClick={()=>void save()}>Save recording preferences</button></>}
    <button onClick={()=>void api<Record<string,unknown>>('diagnostics').then(setDiagnostics).catch(error=>setNotice(error.message))}>Read diagnostics</button>
    {diagnostics && <dl className="levels">{Object.entries(diagnostics).map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{Array.isArray(value)?value.join(', ')||'—':typeof value==='object'&&value!==null?JSON.stringify(value):String(value)}</dd></div>)}</dl>}
    {notice && <p role="status">{notice}</p>}</section>
}

function App() {
  const [deskLayers,setDeskLayers] = usePreference<LiquidityLayer[]>('binocular.desk.layers',['book','liquidations','structure'])
  const [deskView,setDeskView] = usePreference('binocular.desk.chart_view','Price')
  const [sideTab,setSideTab] = useState('Scanner')
  const [blotterTab,setBlotterTab] = useState('Positions')
  const [blotterOpen,setBlotterOpen] = usePreference('binocular.blotter.open',true)
  const [blotterHeight,setBlotterHeight] = usePreference('binocular.blotter.height',175)
  const [chartWidth,setChartWidth] = usePreference('binocular.chart.width',69)
  const [wideChart,setWideChart] = useState(false)
  const [advanced,setAdvanced] = usePreference('binocular.ui.advanced',false)
  const [pane,setPane] = useState('Workspace')
  const [binocularSettings,setBinocularSettings]=useState(false)
  const [replaySelection,setReplaySelection]=useState(0)
  const [alertResource,setAlertResource]=useState<string>()
  const [savedStrategy,setStrategyView] = usePreference('binocular.strategy.view','binocular')
  const strategyView = savedStrategy==='gold_unified' ? savedStrategy : 'binocular'
  const goldSelected = strategyView!=='binocular'
  const unifiedSelected = strategyView==='gold_unified'
  const [state,setState] = useState<State|null>(null)
  const [error,setError] = useState('')
  const [serviceUnavailable,setServiceUnavailable] = useState(false)
  const [selected,setSelected] = usePreference<Pick<Row,'symbol'|'interval'>|null>('binocular.market',null)
  const [chartState,setChart] = useState<{symbol:string;interval:string;data:ChartData}>()
  const [watch,setWatch] = useState<Watch|null>(null)
  const [config,setConfig] = useState<Config|null>(null)
  const [tickers,setTickers] = useState<Record<string,Ticker>>({})
  const [marketSort,setMarketSort] = useState<'symbol'|'price'|'change'|'volume'>('symbol')
  const [marketDirection,setMarketDirection] = useState(1)
  const [symbols,setSymbols] = useState<string[]>([])
  const [scannerQuery,setScannerQuery] = useState('')
  const [timeframe,setTimeframe] = useState('All')
  const [activeOnly,setActiveOnly] = useState(false)
  const [signalSide,setSignalSide] = useState('All')
  const [favorites,setFavorites] = usePreference<string[]>('binocular.favorites',[])
  const [watchGroups,setWatchGroups] = usePreference<Record<string,Watch>>('binocular.watchgroups',{})
  const [groupName,setGroupName] = useState('')
  const [saving,setSaving] = useState(false)
  const [feedback,setFeedback] = useState('')
  const [query,setQuery] = useState('')
  const [results,setResults] = useState<Replay|null>(null)
  const [out,setOut] = useState(true)
  const [replaySettings,setReplaySettings] = useState({start:'',end:'',equity:1000,fee_bps:5,slippage_bps:2,spread_bps:0,include_funding:true,test_liquidity:false,liquidity_threshold:.55,optimize:false})
  const [cursor,setCursor] = useState(0)
  const [playing,setPlaying] = useState(false)
  const [speed,setSpeed] = useState(4)
  const [profileName,setProfileName] = useState('')
  const [profiles,setProfiles] = usePreference<Record<string,{version:number;config:Config}>>('binocular.profiles',{})
  const [configGroup,setConfigGroup] = useState('General')
  const [busy,setBusy] = useState(false)
  const [limits,setLimits] = useState<Record<string,number|string>|null>(null)
  const [exchangePositions,setExchangePositions] = useState<BingXPosition[]|null>(null)
  const [account,setAccount] = useState<BingXSnapshot|null>(null)
  const active = selected && state?.watchlist.symbols.includes(selected.symbol)
    && state.watchlist.intervals.includes(selected.interval) ? selected : state?.rows[0] ?? null
  const symbol = active?.symbol ?? state?.watchlist.symbols[0]
  const interval = active?.interval ?? state?.watchlist.intervals[0]
  const chart=chartState&&chartState.symbol===symbol&&chartState.interval===interval?chartState.data:null
  const liquiditySide=sideTab==='Liquidity insights'
  const showLiquidity=deskView==='Liquidity'
  const deskLiquidity=useDeskLiquidity(['Workspace','Strategy'].includes(pane) && (liquiditySide || showLiquidity) ? symbol : undefined,interval,
    showLiquidity && (deskLayers.includes('book') || deskLayers.includes('liquidations')),
    (liquiditySide || showLiquidity) && deskLayers.includes('structure'))
  function toggleDeskLayer(layer:LiquidityLayer) {
    setDeskLayers(current=>current.includes(layer)?current.filter(value=>value!==layer):[...current,layer])
  }
  const report = (e:unknown) => setError(e instanceof Error ? e.message : String(e))
  useEffect(()=>{
    const controller=new AbortController()
    let timer:number
    const refresh=async()=>{
      window.clearTimeout(timer)
      if(document.hidden || controller.signal.aborted)return
      try {
        const result=await api<State>('state','GET',undefined,controller.signal)
        if(!controller.signal.aborted){setState(result);setServiceUnavailable(false)}
      } catch {
        if(!controller.signal.aborted)setServiceUnavailable(true)
      }
      if(!controller.signal.aborted)timer=window.setTimeout(refresh,pane==='Workspace'?2500:8000)
    }
    void refresh()
    document.addEventListener('visibilitychange',refresh)
    return ()=>{
      controller.abort();window.clearTimeout(timer);document.removeEventListener('visibilitychange',refresh)
    }
  },[pane])
  const row = state?.rows.find(r=>r.symbol===symbol && r.interval===interval)
  useEffect(()=>{
    if(pane!=='Watchlist')return
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      try {
        const data=await api<Ticker[]>('market-tickers','GET',undefined,controller.signal)
        if(!controller.signal.aborted)setTickers(Object.fromEntries(data.map(row=>[row.symbol,row])))
      } catch {/* Candle data remains available while BingX statistics are unavailable. */}
      if(!controller.signal.aborted)timer=window.setTimeout(load,30_000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[pane])
  const desk=pane==='Workspace'
  const liveMarket=useLiveMarket(desk?symbol:undefined,interval)
  const history=useMarketHistory(desk?symbol:undefined,interval,liveMarket?.preview?.start,liveMarket?.connected)
  const completedChart=useMemo(()=>{
    if(!desk||!history.rows?.length)return chart
    const analytics=new Map(chart?.series.map(bar=>[bar.start,bar]))
    return {...chart,active:chart?.active??null,preview:null,series:history.rows.map(bar=>{
      const indicator=analytics.get(bar.start)
      return {ema_fast:null,ema_slow:null,ema_major:null,vwap:null,...indicator,...bar}
    })}
  },[desk,history.rows,chart])
  const livePreview=liveMarket?.connected&&!liveMarket.stale?liveMarket.preview:null
  const liveChart=useMemo(()=>desk&&completedChart?{...completedChart,preview:livePreview
    ? {...livePreview,ema_fast:null,ema_slow:null,ema_major:null,vwap:null}:null}:completedChart,
    [desk,completedChart,livePreview])
  useEffect(()=>{
    if(!symbol || !interval || row?.time === undefined || !['Workspace','Strategy','Order history'].includes(pane)) return
    const controller = new AbortController()
    const market={symbol,interval}
    const path = `chart/${symbol}/${interval}`
    async function load() {
      try {
        const full = await api<ChartData>(path, 'GET', undefined, controller.signal)
        if (!controller.signal.aborted) setChart({...market,data:full})
      } catch(e) {if (!controller.signal.aborted) report(e)}
    }
    void load()
    return ()=>controller.abort()
  },[symbol,interval,row?.time,state?.strategy.indicator,pane,goldSelected])
  async function change(path:string, method:string, value?:unknown) {
    setError('')
    setFeedback('')
    setSaving(true)
    try {
      const result=await api<State>(path,method,value)
      setState(result)
      if(path==='strategy'){setConfig(result.strategy);setLimits(result.risk);setBinocularSettings(false)}
      if (method === 'PUT') setFeedback('Changes saved')
    } catch(e) {
      report(e)
    } finally {
      setSaving(false)
    }
  }
  async function readAccount() {
    setBusy(true)
    setError('')
    try {
      const result = await api<BingXSnapshot>('account/read','POST')
      setAccount(result)
      setExchangePositions(result.positions)
    } catch (error) {
      setAccount(null)
      setExchangePositions(null)
      report(error)
    } finally {
      setBusy(false)
    }
  }
  const accountAuthorized=account!==null
  useEffect(()=>{
    if(!accountAuthorized||pane!=='Connection')return
    const controller=new AbortController()
    let timer:number
    const refresh=async()=>{
      if(!document.hidden){
        try {
          const result=await api<BingXSnapshot>('account/read','POST',{},controller.signal)
          if(!controller.signal.aborted){setAccount(result);setExchangePositions(result.positions)}
        } catch {/* A manual refresh can show account errors. */}
      }
      if(!controller.signal.aborted)timer=window.setTimeout(refresh,60_000)
    }
    timer=window.setTimeout(refresh,60_000)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[accountAuthorized,pane])
  useEffect(()=>{
    const limit=results?.enabled.series.length ?? 0
    if(!playing || cursor>=limit){if(playing)setPlaying(false);return}
    const timer=window.setTimeout(()=>setCursor(current=>Math.min(limit,current+1)),1000/speed)
    return ()=>window.clearTimeout(timer)
  },[playing,cursor,speed,results])

  async function runReplay() {
    if(!symbol || !interval) return
    setBusy(true);setError('');setPlaying(false)
    const settings=new URLSearchParams({out_of_sample:String(out), equity:String(replaySettings.equity),
      fee_bps:String(replaySettings.fee_bps), slippage_bps:String(replaySettings.slippage_bps), spread_bps:String(replaySettings.spread_bps), include_funding:String(replaySettings.include_funding),
      test_liquidity:String(replaySettings.test_liquidity), liquidity_threshold:String(replaySettings.liquidity_threshold), optimize:String(replaySettings.optimize)})
    if(replaySettings.start) settings.set('start_at',String(istStamp(replaySettings.start)))
    if(replaySettings.end) settings.set('end_at',String(istStamp(replaySettings.end)))
    try {const result=await api<Replay>(`backtest/${symbol}/${interval}?${settings}`);setResults(result);setCursor(result.enabled.series.length)}
    catch(error){report(error)}
    finally{setBusy(false)}
  }

  function navigate(name:string,portfolio?:string) {
    setAlertResource(undefined)
    if(name==='Replay' && portfolio)setStrategyView(portfolio)
    if(name==='Strategy' && portfolio==='gold_unified')name='Unified Gold'
    setPane(name==='Portfolio overview'?'Overview':name)
    setFeedback('')
    if(name==='Watchlist' && state) {
      setWatch(state.watchlist)
      void api<{symbol:string}[]>('contracts').then(items=>setSymbols(items.map(item=>item.symbol).filter(s=>s.endsWith('-USDT')))).catch(report)
    }
    if(name==='Strategy' && state) setConfig(state.strategy)
    if(name==='Execution limits' && state) setLimits(state.risk)
  }
  useEffect(()=>{
    if(!('__TAURI_INTERNALS__' in window))return
    let active=true
    let inFlight=false
    async function readLink(){
      if(!active||inFlight||document.visibilityState!=='visible')return
      inFlight=true
      try {
        const link=await api<{pane?:string;scope?:string;resource?:string}>('notifications/mac/navigation','POST',{})
        if(!active||!link.pane)return
        if(link.pane==='Replay' && link.scope==='gold_unified')setStrategyView(link.scope)
        setAlertResource(link.resource)
        setPane(['Gold Asian','Gold New York'].includes(link.pane)?'Trade history':link.pane)
        setFeedback('')
      } catch { /* The dashboard already reports backend connectivity. */ }
      finally {inFlight=false}
    }
    void readLink()
    const timer=window.setInterval(readLink,3000)
    window.addEventListener('focus',readLink)
    return ()=>{active=false;window.clearInterval(timer);window.removeEventListener('focus',readLink)}
  },[])
  const configFields:Record<string,string[]> = {
    General:['setup','direction','cooldown','follow_through'],
    Trend:['fast','slow','major','use_vwap','use_major'],
    Momentum:['rsi_length','rsi_long','rsi_short','adx_length','adx_min','use_volume','volume_length'],
    'Entry and exit':['breakout','pivot','atr_length','atr_multiple','targets','exit_target'],
    Advanced:['tick','hv_length','move_days','indian_session'],
  }
  const rows = state?.rows ?? []
  const visibleRows = rows.filter(item => item.symbol.includes(scannerQuery.trim().toUpperCase())
    && (timeframe === 'All' || item.interval === timeframe) && (!activeOnly || item.active)
    && (signalSide === 'All' || item.active?.side === (signalSide==='Long'?1:-1)))
    .sort((a,b)=>scannerPriority(a)-scannerPriority(b)
      || (a.active && b.active ? candlesSinceSignal(a,a.active)-candlesSinceSignal(b,b.active) : 0)
      || b.time-a.time
      || a.symbol.localeCompare(b.symbol) || intervalMs(a.interval)-intervalMs(b.interval))
  const subscriptions = watch ? watch.symbols.length
    * new Set(watch.intervals.map(interval=>derivedFeeds[interval] ?? interval)).size : 0
  const watchlistProblem = watch && (
    !watch.symbols.length || !watch.intervals.length ? 'Select at least one pair and one timeframe.'
    : watch.symbols.length > 32 ? 'Select up to 32 pairs.'
    : watch.intervals.length > 12 ? 'Select up to 12 timeframes.'
    : subscriptions > 64 ? 'This selection needs more than 64 feeds. Remove pairs or timeframes to save.'
    : watch.subscription_limit < 1 || watch.subscription_limit > 64 || !Number.isInteger(watch.subscription_limit)
      ? 'Enter a feed limit between 1 and 64.' : null
  )
  const recentCalls = (chart?.series ?? []).filter(bar=>bar.event).slice(-25).reverse()
  const running = !!state && !['Paused','Emergency stop'].includes(state.status)
  return <Shell research={pane==='Replay'&&unifiedSelected} page={pane==='Telegram'?'Notifications':pane} navigate={navigate} status={<>
    <span><i className={state?.bingx_connected?'status-dot online':'status-dot'}/> BingX · {state?.bingx_connected?'Connected':'Offline'}</span>
    <span className="badge">{state?.mode==='Paper'?'Paper mode':'Scanner mode'}</span>
    <span>Virtual equity <strong>{state?n(state.combined.equity)+' USDT':'—'}</strong></span>
    <span>Available <strong>{state?n(state.combined.available_balance)+' USDT':'—'}</strong></span>
    <span>{state?.combined.positions ?? 0} open</span>
    <button className="danger emergency" disabled={!state||saving} onClick={()=>void change('scanner/'+(state?.emergency_stop?'reset':'stop'),'POST')}>{state?.emergency_stop?'Clear emergency stop':'Emergency stop'}</button>
  </>}>
      {error && <div role="alert" className="error">{error}<button onClick={()=>setError('')}>Dismiss</button></div>}
      {feedback && <div className="notice" role="status">{feedback}</div>}
      {serviceUnavailable && <div className="notice" role="status">Reconnecting to the local backend…</div>}
      {!state && !error && !serviceUnavailable && <div className="notice" role="status">Loading the local terminal…</div>}
      {pane==='Liquidity map' && state && <LiquidityMap symbols={state.watchlist.symbols} initialSymbol={symbol} initialInterval={interval} request={api}/>}
      {pane==='Replay' && <div className={unifiedSelected?'research-strategy-picker':'actions'}><label>Backtest strategy <select value={strategyView} onChange={event=>{setStrategyView(event.target.value);setReplaySelection(value=>value+1)}}>
        <option value="binocular">Binocular</option><option value="gold_unified">Unified Gold</option>
      </select></label></div>}
      {pane==='Replay' && !unifiedSelected && <Suspense fallback={<p>Loading Replay Lab…</p>}>
        <ReplayLab key={replaySelection} request={api} onStrategy={setStrategyView} watchlist={state?.watchlist.symbols??[]} symbol={symbol || 'BTC-USDT'} interval={interval || '15m'} strategy={strategyView} advanced={advanced}/>
      </Suspense>}
      {pane==='Unified Gold' && <Suspense fallback={<p>Loading Gold…</p>}>
        <GoldSession request={api} variant="unified" advanced={advanced} highlightedEvent={alertResource} view="Workspace"/>
      </Suspense>}
      {['Workspace','Strategy'].includes(pane) && <>
        <div className="actions">
          {pane==='Strategy'&&<>
            <strong>{state?.status??'Loading'} · {state?.watchlist.symbols.length??0} tracked contracts</strong>
            <span>Realized P&L {n(state?.account.realized)} USDT</span>
            <button aria-expanded={binocularSettings} onClick={()=>setBinocularSettings(!binocularSettings)}>Strategy settings</button>
          </>}
          <button className="primary" disabled={!state||saving||state.emergency_stop} onClick={()=>void change('scanner/'+(running?'pause':'start'),'POST')}>{running?'Pause scanner':'Start scanner'}</button>
          <button disabled={!state||saving} onClick={()=>void change('scanner/'+(state?.mode==='Paper'?'scan':'paper'),'POST')}>{state?.mode==='Paper'?'Switch to scanner':'Switch to paper'}</button>

        </div>
        {state?.logs.length && ['Degraded','REST polling'].includes(state.status) ? <div className="notice" role="status">{state.logs.at(-1)} <button onClick={()=>navigate('System log')}>View system log</button></div> : null}
        <div className={wideChart ? "desk-grid desk-expanded" : "desk-grid"} style={{gridTemplateColumns:wideChart?'minmax(0,1fr)':`minmax(0,${chartWidth}fr) minmax(275px,${100-chartWidth}fr)`}}>
          <section className="panel chart-panel">
            <div className="panel-title"><div><h2>{symbol ?? 'Price chart'} <span className="timeframe-label">{n(liveMarket?.price ?? (liveChart?.preview ?? liveChart?.series.at(-1))?.close,8)}</span></h2><p><LiveMarketStatus market={liveMarket}/></p></div><div className="chart-heading-actions">{row && <TradeState row={row}/>}<button aria-pressed={wideChart} onClick={()=>setWideChart(!wideChart)}>{wideChart?'Split view':'Expand chart'}</button></div></div>
            <div className="desk-chart-controls"><label>Instrument <select value={symbol??''} onChange={e=>{if(interval)setSelected({symbol:e.target.value,interval})}}>
              {state?.watchlist.symbols.map(item=><option key={item}>{item}</option>)}</select></label><label>Timeframe <select value={interval??''} onChange={e=>{if(symbol)setSelected({symbol,interval:e.target.value})}}>{state?.watchlist.intervals.map(item=><option key={item}>{item}</option>)}</select></label>
            <div className="chart-view-switch" role="group" aria-label="Chart view">
              {['Price','Liquidity'].map(view=><button key={view} aria-pressed={deskView===view} onClick={()=>setDeskView(view)}>{view}</button>)}
            </div>
            {!wideChart && <details className="desk-options"><summary>Layout</summary>
              <label>Chart width <input aria-label="Chart panel width" type="range" min="45" max="78" value={chartWidth} onChange={e=>setChartWidth(Number(e.target.value))}/></label>
            </details>}
            {desk&&<button disabled={!history.loadOlder} onClick={history.loadOlder}>Older candles</button>}
            </div>
            {desk&&history.message&&<p role="status">{history.message}</p>}
            <Chart key={symbol+':'+interval} data={liveChart} viewportKey={desk&&symbol&&interval?'binocular.viewport.desk.'+symbol+'.'+interval:undefined} liquidity={showLiquidity?deskLiquidity:undefined} interval={interval}
              openLiquidityMap={()=>navigate('Liquidity map')} enabled={showLiquidity?deskLayers:undefined} toggleLayer={toggleDeskLayer} emptyText={desk||running?'Loading completed BingX candles…':'Start the scanner to load BingX candles.'}/>
          </section>
          <div className="desk-side">
          <Tabs items={desk?['Scanner','Strategy insights','Order book','Recent trades','Liquidity insights']:['Scanner','Strategy insights','Liquidity insights']} selected={sideTab} onChange={setSideTab} label="Desk analysis"/>
          {sideTab==='Strategy insights' && <StrategyDetails data={chart} row={row} config={state?.strategy} cashRisk={state?Number(state.risk.cash_risk):undefined}
            onReplay={()=>{setResults(null);navigate('Replay')}}/>}
          {desk&&(sideTab==='Order book'||sideTab==='Recent trades')&&<LiveOrderFlow market={liveMarket} trades={sideTab==='Recent trades'}/>}
          {sideTab==='Liquidity insights' && <DeskLiquidity {...deskLiquidity} detailed={false} showMap={()=>{setDeskLayers(['book','liquidations','structure']);setDeskView('Liquidity')}}/>}
          {sideTab==='Scanner' &&           <section className="panel scanner">
            <div className="panel-title"><div><h2>Market scanner</h2><p>{visibleRows.length} of {rows.length} streams</p></div><button onClick={()=>navigate('Watchlist')}>Edit watchlist</button></div>
            <div className="scanner-tools">
              <input type="search" aria-label="Filter scanner by contract" placeholder="Find a contract" value={scannerQuery} onChange={e=>setScannerQuery(e.target.value)}/>
              <select aria-label="Filter scanner by timeframe" value={timeframe} onChange={e=>setTimeframe(e.target.value)}><option value="All">All timeframes</option>{state?.watchlist.intervals.map(value=><option key={value}>{value}</option>)}</select>
              <select aria-label="Signal direction" value={signalSide} onChange={e=>setSignalSide(e.target.value)}>{['All','Long','Short'].map(side=><option key={side}>{side}</option>)}</select>
              <label><input type="checkbox" checked={activeOnly} onChange={e=>setActiveOnly(e.target.checked)}/> Active calls</label>
            </div>
            {visibleRows.length ? <div className="scanner-table"><table><thead><tr>{['Contract','TF','Price','Strategy state','Trend','RSI','ADX','Closed'].map(h=><th key={h} scope="col">{h}</th>)}</tr></thead><tbody>
              {visibleRows.map(r=><tr className={symbol===r.symbol&&interval===r.interval?'active':''} key={r.symbol+r.interval}>
                <td><button aria-pressed={symbol===r.symbol&&interval===r.interval} aria-label={`Show ${r.symbol} ${r.interval} chart`} onClick={()=>setSelected(r)}>{r.symbol}</button></td>
                <td>{r.interval}</td><td>{n(r.price,8)}</td><td><TradeState row={r}/></td><td>{r.trend}</td><td>{n(r.rsi,1)}</td><td>{n(r.adx,1)}</td><td>{new Date(candleClose(r)).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</td>
              </tr>)}
            </tbody></table></div> : <p className="scanner-empty">{rows.length?'No streams match these filters.':running?'Waiting for the first historical candles.':'Start the scanner to see your watchlist.'}</p>}
          </section>}
          </div>
        </div>
        <section className="panel desk-blotter">
          <div className="blotter-header">
            <button aria-expanded={blotterOpen} onClick={()=>setBlotterOpen(!blotterOpen)}>{blotterOpen?'Collapse activity':'Expand activity'}</button>
            {blotterOpen && <><Tabs items={['Positions','Open orders','Order history','Strategy events','Risk overview']} selected={blotterTab} onChange={setBlotterTab} label="Desk activity"/>
              <input aria-label="Activity panel height" type="range" min="100" max="370" value={blotterHeight} onChange={e=>setBlotterHeight(Number(e.target.value))}/></>}
          </div>
          {blotterOpen && <div className="blotter-body" style={{height:blotterHeight}}>
            {blotterTab==='Positions' && <PaperRows items={state?.account.positions??[]} market={desk&&symbol?{symbol,quote:liveMarket?.quote??null,maxAge:Number(state?.risk.quote_age_ms??5000)}:undefined}/>}
            {blotterTab==='Open orders' && <button disabled={busy} onClick={()=>void readAccount()}>Read BingX open orders</button>}
            {blotterTab==='Open orders' && account && <ExchangeOrders orders={account.open_orders}/>}
            {blotterTab==='Order history' && <PaperRows items={state?.account.orders??[]}/>}
            {blotterTab==='Strategy events' && <table><thead><tr><th>Candle</th><th>Event</th><th>Signal price</th></tr></thead><tbody>{recentCalls.map(bar=><tr key={bar.start}><td>{stamp(bar.start)}</td><td>{bar.event?.state}</td><td>{n(bar.event?.signal.price,8)}</td></tr>)}</tbody></table>}
            {blotterTab==='Risk overview' && <dl className="levels"><div><dt>Exposure</dt><dd>{n(state?.account.exposure)} USDT</dd></div><div><dt>Active cash risk</dt><dd>{n(state?.account.active_risk)} USDT</dd></div><div><dt>Per-trade limit</dt><dd>{n(Number(state?.risk.cash_risk))} USDT</dd></div></dl>}
          </div>}
        </section>
      </>}
      {pane==='Order history' && state && <section className="panel settings">
        <h2>{'Paper order history'}</h2>
        <div className="tiles">{([['Balance',state.account.balance],['Realized P&L',state.account.realized],['Unrealized P&L',state.account.unrealized],['Active cash risk',state.account.active_risk]] as const).map(([label,amount])=><article key={label}>{label}<strong>{n(amount)} USDT</strong></article>)}</div>
        <table><thead><tr>{['Time','Contract','Timeframe','State','Signal','Entry fill','Exit fill','Quantity','P&L'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{state.account.orders.map(order=><tr key={order.id} className={order.id===alertResource?'notification-highlight':undefined}
          ref={order.id===alertResource?node=>{if(node)node.scrollIntoView({block:'nearest'})}:undefined}><td>{stamp(order.time)}</td><td>{order.symbol}</td><td>{order.interval}</td><td>{order.state}</td><td>{n(order.signal_price,8)}</td><td>{n(order.fill_price,8)}</td><td>{n(order.exit_fill,8)}</td><td>{n(order.quantity,8)}</td><td>{n(order.pnl)}</td></tr>)}</tbody></table>
        {pane==='Order history' && !state.account.orders.length && <div className="notice" role="status">
          {state.mode==='Scanner'
            ? 'Scanner mode records strategy calls. Switch to Paper to record simulated fills from eligible new calls.'
            : 'No paper fills recorded yet. A new call must pass your paper risk limits before it appears here.'}
          {state.mode==='Scanner' && <button disabled={saving || state.emergency_stop} onClick={()=>void change('scanner/paper','POST')}>Switch to paper</button>}
        </div>}
      </section>}
      {pane==='Order history' && state && <section className="panel settings additional">
        <h2>Recent strategy calls</h2>
        <div className="fields">
          <label>Contract<select value={symbol ?? ''} onChange={e=>setSelected({symbol:e.target.value, interval:interval ?? state.watchlist.intervals[0]})}>{state.watchlist.symbols.map(value=><option key={value}>{value}</option>)}</select></label>
          <label>Timeframe<select value={interval ?? ''} onChange={e=>{if(symbol)setSelected({symbol,interval:e.target.value})}}>{state.watchlist.intervals.map(value=><option key={value}>{value}</option>)}</select></label>
        </div>
        {recentCalls.length ? <table><thead><tr><th>Candle closed</th><th>Direction</th><th>Event</th><th>Signal price</th></tr></thead>
          <tbody>{recentCalls.map(bar=>bar.event && <tr key={bar.start}><td>{stamp(bar.start + intervalMs(interval ?? ''))}</td><td>{bar.event.signal.side===1?'Long':'Short'}</td><td>{bar.event.state}</td><td>{n(bar.event.signal.price,8)}</td></tr>)}</tbody></table>
          : <p>{chart ? 'No strategy events in the loaded candles.' : 'Start the scanner to load calls for this market.'}</p>}
      </section>}
      {pane==='Watchlist' && watch && <section className="panel settings"><h2>Tracked contracts</h2>
        <input aria-label="Search contracts" placeholder="Search BingX contracts" value={query} onChange={e=>setQuery(e.target.value)}/>
        <div className="watch-actions">
          <button onClick={()=>{const filtered=symbols.filter(item=>item.includes(query.trim().toUpperCase())).slice(0,32);setWatch({...watch,symbols:[...new Set([...watch.symbols,...filtered])].slice(0,32)})}}>Select filtered (up to 32)</button>
          <label>Saved group <select value="" onChange={e=>{const group=watchGroups[e.target.value];if(group)setWatch(group)}}><option value="">Load group</option>{Object.keys(watchGroups).sort().map(name=><option key={name}>{name}</option>)}</select></label>
          <input aria-label="Watchlist group name" placeholder="Group name" value={groupName} onChange={e=>setGroupName(e.target.value)}/>
          <button disabled={!groupName.trim() || !!watchlistProblem} onClick={()=>{const name=groupName.trim();setWatchGroups({...watchGroups,[name]:watch});setGroupName('')}}>Save group</button>
        </div>
        <div className="scanner-table watch-table"><table><thead><tr><th>Watch</th><th>Favorite</th>{(['symbol','price','change','volume'] as const).map((key,index)=><th key={key}
          aria-sort={marketSort===key?(marketDirection>0?'ascending':'descending'):'none'}><button onClick={()=>{setMarketDirection(marketSort===key?-marketDirection:key==='symbol'?1:-1);setMarketSort(key)}}>
          {['Contract','Last price','24h change','24h volume (USDT)'][index]}</button></th>)}<th>Last candle close</th><th>Strategy</th><th>Timeframe</th></tr></thead>
          <tbody>{[...new Set([...watch.symbols,...symbols])].filter(item=>item.includes(query.trim().toUpperCase()))
            .sort((a,b)=>{
              const rank=Number(favorites.includes(b))-Number(favorites.includes(a))
              if(rank)return rank
              if(marketSort==='symbol')return marketDirection*a.localeCompare(b)
              const first=tickers[a]?.[marketSort],second=tickers[b]?.[marketSort]
              if(first==null || second==null)return Number(first==null)-Number(second==null) || a.localeCompare(b)
              return marketDirection*(first-second) || a.localeCompare(b)
            }).map(item=>{
              const stream=rows.find(row=>row.symbol===item && row.interval===interval) ?? rows.find(row=>row.symbol===item)
              return <tr key={item}><td><input type="checkbox" aria-label={`Watch ${item}`} checked={watch.symbols.includes(item)}
                onChange={e=>setWatch({...watch,symbols:e.target.checked?[...watch.symbols,item]:watch.symbols.filter(value=>value!==item)})}/></td>
                <td><button aria-label={`Favorite ${item}`} aria-pressed={favorites.includes(item)} onClick={()=>setFavorites(favorites.includes(item)?favorites.filter(value=>value!==item):[...favorites,item])}>{favorites.includes(item)?'★':'☆'}</button></td>
                <td>{state?.watchlist.symbols.includes(item) ? <button onClick={()=>{setStrategyView('binocular');setSelected({symbol:item,interval:stream?.interval??state.watchlist.intervals[0]});navigate('Workspace')}}>{item}</button> : item}</td>
                <td>{n(tickers[item]?.price??stream?.price,8)}</td><td>{tickers[item]?`${n(tickers[item].change,2)}%`:'—'}</td><td>{n(tickers[item]?.volume,0)}</td><td>{stream?stamp(candleClose(stream)):'—'}</td><td>{stream?.status??'—'}</td><td>{stream?.interval??'—'}</td></tr>
            })}</tbody></table></div>
        <div className="watch-actions" aria-label="Timeframe presets">
          <button onClick={()=>setWatch({...watch,intervals:['1m','5m','15m']})}>Intraday</button>
          <button onClick={()=>setWatch({...watch,intervals:['15m','1h','4h']})}>Swing</button>
        </div>
        <h2>Timeframes</h2><div className="checks">{state?.intervals.map(s=><label key={s}><input type="checkbox" checked={watch.intervals.includes(s)} onChange={e=>setWatch({...watch,intervals:e.target.checked?[...watch.intervals,s]:watch.intervals.filter(v=>v!==s)})}/>{s}</label>)}</div>
        <label>Subscription limit <input type="number" min="1" max="64" value={watch.subscription_limit} onChange={e=>setWatch({...watch,subscription_limit:Number(e.target.value)})}/></label>
        <p role="status">{watch.symbols.length} pairs · {watch.intervals.length} timeframes · <strong>{subscriptions} feeds needed</strong> · {watch.subscription_limit} allowed</p>
        {watchlistProblem && <p role="alert">{watchlistProblem}</p>}
        <button disabled={saving || !!watchlistProblem} onClick={()=>{
          const settings = {...watch, subscription_limit:Math.max(watch.subscription_limit,subscriptions)}
          setWatch(settings)
          setSelected(null)
          setTimeframe('All')
          void change('watchlist','PUT',settings)
        }}>{subscriptions > watch.subscription_limit && !watchlistProblem ? `Raise limit to ${subscriptions} and save` : 'Save watchlist'}</button>
      </section>}
      {pane==='Strategy' && binocularSettings && config && <TerminalDialog title="Binocular strategy settings" subtitle="Binocular · Paper trading"
        dirty={!!state&&JSON.stringify(config)!==JSON.stringify(state.strategy)}
        onClose={()=>{if(state)setConfig(state.strategy);setBinocularSettings(false)}}
        footer={<button className="primary" disabled={saving} onClick={()=>void change('strategy','PUT',config)}>Save changes</button>}>
        <div className="watch-actions">
          <select aria-label="Load strategy profile" value="" onChange={e=>{const profile=profiles[e.target.value];if(profile && state){setConfig({...state.strategy,...Object.fromEntries(Object.entries(profile.config).filter(([key])=>key!=='indicator' && key in state.strategy))});setConfigGroup('General')}}}><option value="">Load saved profile</option>{Object.keys(profiles).sort().map(name=><option key={name}>{name}</option>)}</select>
          <input aria-label="Profile name" placeholder="Profile name" value={profileName} onChange={e=>setProfileName(e.target.value)}/>
          <button disabled={!profileName.trim()} onClick={()=>{setProfiles({...profiles,[profileName.trim()]:{version:1,config}});setProfileName('')}}>Save profile draft</button>
          <button onClick={()=>void api<Config>('strategy/defaults').then(value=>{setConfig(value);setConfigGroup('General')}).catch(report)}>Load defaults</button>
        </div>
        <Tabs items={Object.keys(configFields)} selected={configGroup} onChange={setConfigGroup} label="Strategy settings"/>
        <div className="fields">{Object.entries(config).filter(([key])=>configFields[configGroup]?.includes(key)).map(([key,value])=><label key={key}>{key.replaceAll('_',' ')}
        {typeof value==='boolean'?<input type="checkbox" checked={value} onChange={e=>setConfig({...config,[key]:e.target.checked})}/>:
          ['setup','direction'].includes(key)?<select value={String(value)} onChange={e=>setConfig({...config,[key]:e.target.value})}>
          {({setup:['Breakout','EMA reclaim'],direction:['Both','Long only','Short only']}[key]??[]).map(v=><option key={v}>{v}</option>)}</select>:
          Array.isArray(value)?<span className="targets">{value.map((v,i)=><input key={i} aria-label={'Target '+(i+1)} type="number" min=".1" step=".1" value={v} onChange={e=>setConfig({...config,[key]:value.map((old,j)=>j===i?Number(e.target.value):old)})}/>)}</span>:
          <input type="number" step="any" value={String(value)} onChange={e=>setConfig({...config,[key]:Number(e.target.value)})}/>}
        </label>)}</div></TerminalDialog>}
      {pane==='Replay' && unifiedSelected && <Suspense fallback={<p>Loading Gold study…</p>}><GoldSession request={api}
        key={strategyView} variant="unified" advanced={advanced} view="Replay"/></Suspense>}
      {pane==='Replay' && advanced && !unifiedSelected && <details className="panel settings"><summary>Advanced replay studies</summary>
        {!goldSelected && <p>The original follow-through comparison uses one contract unit per trade. Its starting capital is the equity-curve baseline.</p>}
      {!goldSelected && <section className="panel settings"><h2>Replay market</h2>
        <div className="fields">
          <label>Contract<select value={symbol ?? ''} onChange={e=>{setSelected({symbol:e.target.value,interval:interval ?? '5m'});setResults(null)}}>{state?.watchlist.symbols.map(value=><option key={value}>{value}</option>)}</select></label>
          <label>Timeframe<select value={interval ?? ''} onChange={e=>{if(symbol)setSelected({symbol,interval:e.target.value});setResults(null)}}>{state?.watchlist.intervals.map(value=><option key={value}>{value}</option>)}</select></label>
        </div>
        <div className="fields">
          <IstDateTime label="Start" value={replaySettings.start} onChange={value=>setReplaySettings({...replaySettings,start:value})}/>
          <IstDateTime label="End" value={replaySettings.end} onChange={value=>setReplaySettings({...replaySettings,end:value})}/>
          {(['equity','fee_bps','slippage_bps','spread_bps'] as const).map(key=><label key={key}>{{equity:'Starting capital',fee_bps:'Commission (bps)',slippage_bps:'Slippage (bps)',spread_bps:'Full spread (bps)'}[key]}
            <input type="number" min={key==='equity'?1:0} step="any" value={replaySettings[key]} onChange={e=>setReplaySettings({...replaySettings,[key]:Number(e.target.value)})}/></label>)}
        </div>
        <label><input type="checkbox" checked={replaySettings.include_funding} onChange={e=>setReplaySettings({...replaySettings,include_funding:e.target.checked})}/> Include available historical funding</label>
        <label><input type="checkbox" checked={out} onChange={e=>setOut(e.target.checked)}/> Evaluate final 30% with historical warmup</label>
        <label><input type="checkbox" checked={replaySettings.test_liquidity} onChange={e=>setReplaySettings({...replaySettings,test_liquidity:e.target.checked})}/> Test recorded depth confirmation</label>
        {replaySettings.test_liquidity && <label>Minimum directional depth share <input type="number" min=".5" max="1" step=".01"
          value={replaySettings.liquidity_threshold} onChange={e=>setReplaySettings({...replaySettings,liquidity_threshold:Number(e.target.value)})}/></label>}
        <label><input type="checkbox" checked={replaySettings.optimize} onChange={e=>setReplaySettings({...replaySettings,optimize:e.target.checked})}/> Test a small parameter grid on the training window</label>
        <button disabled={busy||!symbol||!interval} onClick={()=>void runReplay()}>{busy?'Running…':'Compare follow-through'}</button>
        {results?.liquidity_study && <p role="status">Recorded depth covered {results.liquidity_study.covered} of {results.liquidity_study.candidates} candidate signals.
          {!results.liquidity_study.variants && ' A comparison requires a fresh archived snapshot at every candidate.'}</p>}
        {results?.liquidity_study?.variants && <table><thead><tr><th>Replay variant</th><th>Net P&L</th><th>Win rate</th><th>Trades</th></tr></thead>
          <tbody>{Object.entries(results.liquidity_study.variants).map(([label,metrics])=><tr key={label}><td>{label.replaceAll('_',' ')}</td><td>{n(metrics.net_pnl)}</td>
          <td>{metrics.win_rate==null?'—':`${n(metrics.win_rate*100,1)}%`}</td><td>{n(metrics.closed_trades,0)}</td></tr>)}</tbody></table>}
        {results?.optimization && <><h2>Parameter study</h2>
          <p>Training ranks {results.optimization.parameter.replaceAll('_',' ')}. Validation and test windows evaluate the selected setting once.</p>
          <table><thead><tr><th>Parameter value</th><th>Training P&L</th><th>Training trades</th></tr></thead>
            <tbody>{results.optimization.candidate_runs.map(run=><tr key={run.value}><td>{run.value}</td><td>{n(run.metrics.net_pnl)}</td><td>{n(run.metrics.closed_trades,0)}</td></tr>)}</tbody></table>
          {results.optimization.winner == null ? <p>No candidate reached three closed training trades.</p>
            : <p>Selected {results.optimization.winner} · Validation {n(results.optimization.validation?.net_pnl)} USDT · Test {n(results.optimization.test?.net_pnl)} USDT</p>}</>}
        {results && !results.funding_available && <p>Funding data was unavailable for this replay.</p>}
        {results && <table><thead><tr><th>Metric</th><th>Enabled</th><th>Disabled</th></tr></thead><tbody>{Object.entries(results.enabled.metrics).map(([key,value])=><tr key={key}><td>{key.replaceAll('_',' ')}</td><td>{n(value,4)}</td><td>{n(results.disabled.metrics[key],4)}</td></tr>)}</tbody></table>}
      </section>}
      {!goldSelected && results && <section className="panel settings"><h2>Replay timeline</h2>
        <div className="watch-actions"><button onClick={()=>{if(cursor>=results.enabled.series.length)setCursor(1);setPlaying(!playing)}}>{playing?'Pause':'Play'}</button>
          <button disabled={cursor>=results.enabled.series.length} onClick={()=>{setPlaying(false);setCursor(cursor+1)}}>Step</button>
          <label>Speed <select value={speed} onChange={e=>setSpeed(Number(e.target.value))}>{[1,4,12].map(value=><option key={value} value={value}>{value} bars/sec</option>)}</select></label>
          <input aria-label="Replay candle" type="range" min="1" max={Math.max(1,results.enabled.series.length)} value={cursor} onChange={e=>{setPlaying(false);setCursor(Number(e.target.value))}}/></div>
        <Chart key={results.indicator} data={{series:results.enabled.series.slice(0,cursor),active:null,preview:null}} emptyText="No replay candles" interval={interval}/>
        <button disabled={!results.enabled.trades.length} onClick={()=>exportCsv('binocular-replay.csv',results.enabled.trades)}>
          Export replay trades</button>
        <EquityCurve values={results.enabled.equity_curve}/>
        <h2>Completed trades</h2>
        {results.enabled.trades.length ? <table><thead><tr><th>Time</th><th>Exit</th><th>P&L</th><th>Fees</th><th>Funding</th></tr></thead>
          <tbody>{results.enabled.trades.map((trade,index)=><tr key={index}><td>{stamp(trade.time)}</td><td>{trade.state}</td><td>{n(trade.pnl)}</td><td>{n(trade.fees)}</td><td>{n(trade.funding)}</td></tr>)}</tbody></table> : <p>No completed trades.</p>}
      </section>}
      {!goldSelected && !!results?.walk_forward.length && <section className="panel settings additional"><h2>Walk-forward windows</h2>
        <table><thead><tr><th>Evaluation start</th><th>Evaluation end</th><th>Net P&L enabled</th><th>Net P&L disabled</th></tr></thead>
        <tbody>{results.walk_forward.map(result=><tr key={result.start}><td>{stamp(result.start)}</td><td>{stamp(result.end)}</td><td>{n(result.metrics.enabled.net_pnl)}</td><td>{n(result.metrics.disabled.net_pnl)}</td></tr>)}</tbody></table>
      </section>}
      </details>}
      {pane==='Risk calculator' && <RiskCalculator request={api}/>}

      {['Overview','Engines','Positions','Portfolio overview','System health','Pending orders','Trade history','Signals','Rejected signals'].includes(pane) && <Suspense fallback={<p>Loading portfolios…</p>}><Portfolios request={api} view={pane} navigate={navigate}/></Suspense>}
      {pane==='Paper reset' && <Suspense fallback={<p>Loading reset…</p>}><PaperReset request={api}/></Suspense>}
      {(pane==='Notifications' || pane==='Telegram') && <Suspense fallback={<p>Loading notification settings…</p>}><NotificationSettings request={api} tab={pane==='Telegram'?'telegram':'mac'} onTab={tab=>navigate(tab==='telegram'?'Telegram':'Notifications')}/></Suspense>}
      {pane==='Preferences' && <><button aria-pressed={advanced} onClick={()=>setAdvanced(!advanced)}>{advanced?'Hide advanced controls':'Show advanced controls'}</button><LiquidityPreferences symbols={state?.watchlist.symbols??[]}/></>}
      {pane==='Execution limits' && !advanced && <section className="panel settings"><h2>Execution limits</h2><p>Paper risk and execution assumptions are in Advanced mode.</p><button onClick={()=>setAdvanced(true)}>Show execution limits</button></section>}
      {pane==='Execution limits' && advanced && limits && <section className="panel settings additional"><h2>Paper execution limits</h2>
        <div className="fields">{Object.entries(limits).map(([key,value])=><label key={key}>{({max_drawdown:'maximum realized drawdown (fraction)',partial_fraction:'partial exit fraction',trailing_pct:'trailing distance (%)'} as Record<string,string>)[key]??key.replaceAll('_',' ')}{key==='entry_policy'?<select value={value} onChange={e=>setLimits({...limits,[key]:e.target.value})}>
          {['LEGACY','LIMIT','MARKET','SMART_HYBRID'].map(policy=><option key={policy}>{policy}</option>)}
        </select>:<input type="number" min={["fee_bps","spread_bps","slippage_bps","partial_fraction","trailing_pct","break_even_r","loss_streak_limit"].includes(key)?0:.001} step="any" value={value} onChange={e=>setLimits({...limits,[key]:Number(e.target.value)})}/>}</label>)}</div>
        <button disabled={saving} onClick={()=>void change('risk','PUT',limits)}>Save execution limits</button></section>}
      {pane==='Connection' && <section className="panel settings"><h2>BingX read-only account</h2>
        <p>Read balances, positions, open orders and position mode using the API credentials in macOS Keychain.</p>
        <button disabled={busy} onClick={()=>void readAccount()}>{busy?'Reading…':'Read account snapshot'}</button>
        {account!=null && <>
          <h3>Open BingX orders</h3><ExchangeOrders orders={account.open_orders}/>
          {exchangePositions&&<details><summary>BingX positions</summary><div className="table-wrap"><table><thead><tr>
            {['Contract','Side','Quantity','Average entry','Unrealized P&L'].map(label=><th key={label}>{label}</th>)}
          </tr></thead><tbody>{exchangePositions.map((position,index)=><tr key={position.positionId??index}>
            <td>{position.symbol}</td><td>{position.positionSide}</td><td>{position.positionAmt}</td><td>{position.avgPrice}</td><td>{position.unrealizedProfit}</td>
          </tr>)}</tbody></table></div></details>}
          <details><summary>Read-only account data</summary><pre>{JSON.stringify(account,null,2)}</pre></details>
        </>}
      </section>}
      {pane==='System log' && <section className="panel settings"><h2>Scanner errors</h2>{state?.logs.length ? state.logs.map((log,i)=><pre key={i}>{log}</pre>) : <p>No scanner errors recorded.</p>}</section>}
  </Shell>
}
createRoot(document.getElementById('root')!).render(<App/>)
