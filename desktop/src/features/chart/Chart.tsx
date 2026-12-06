import {focusScenarioHorizon} from '../structure/chartCoordinates'
import {intervalMs,overlays} from './chartSettings'
import {movingAverage} from './indicators'
import {useEffect,useRef,useState} from 'react'
import {ColorType, CrosshairMode, LineSeries, LineType, PriceScaleMode, TickMarkType, createChart, createSeriesMarkers, type IChartApi, type Logical, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type UTCTimestamp} from 'lightweight-charts'
import {DrawingTools} from '../../ChartDrawings'
import {addCandles,addVolume,volumePoint} from '../../CandleChart'
import {chartViewport} from '../../ChartViewport'
import {usePreference} from '../../app/AppShell'
import {ChartLiquidity, layerColors, liquidityLabels, nearbyLiquidations, type DepthSnapshot, type LiquidityLayer, type StructureZone, type StructuralGeometry} from '../../ChartLiquidity'
import type {Bar, ChartData} from './chartTypes'
const priceScales = {Linear:PriceScaleMode.Normal,Logarithmic:PriceScaleMode.Logarithmic,Percentage:PriceScaleMode.Percentage}

const n = (value:number|null|undefined, digits=2) => value == null ? '—' : value.toLocaleString(undefined,{maximumFractionDigits:digits})
const cursorDate = new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'medium',timeZone:'Asia/Kolkata'})
const axisTime = new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'})
const axisDay = new Intl.DateTimeFormat('en-GB',{day:'numeric',timeZone:'Asia/Kolkata'})

export function Chart({data,emptyText,liquidity,interval,enabled,toggleLayer,openLiquidityMap,viewportKey}:{
  viewportKey?:string;
  data:ChartData|null;emptyText:string;liquidity?:{book:DepthSnapshot|null;zones:StructureZone[];error:string;analysis?:StructuralGeometry;pricePrecision?:number};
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
  const [scaleMode,setScaleMode] = usePreference<keyof typeof priceScales>('binocular.chart.scale','Linear')
  const [indicatorQuery,setIndicatorQuery] = useState('')
  const [average,setAverage] = usePreference('binocular.chart.average',{type:'Off',period:20,color:'#d8ae65'})
  const averageKey = `${average.type}:${average.period}:${average.color}`
  const [visible,setVisible] = usePreference<string[]>('binocular.chart.indicators',[])
  const resetZoom = useRef<(() => void) | null>(null)
  const jumpToSignal = useRef<(() => void) | null>(null)
  const signal = data?.active
  const signalIndex = signal ? data.series.findIndex(bar => bar.start === signal.time) : -1
  const ready = !!data?.series.length
  const [decimals,setDecimals] = usePreference('binocular.chart.decimals','Auto')
  const [fitLiquidations,setFitLiquidations] = usePreference('binocular.chart.fit_estimates',false)
  const [markerMode,setMarkerMode] = usePreference('binocular.chart.markers','Compact')
  const [tradeLevels,setTradeLevels] = usePreference('binocular.chart.trade_levels',false)
  const chartStyle = markerMode + ':' + tradeLevels + ':' + averageKey
  const close = data?.series.at(-1)?.close ?? 0
  const instrumentPrecision=Number(liquidity?.pricePrecision)
  const precision = decimals==='Auto' ?
    (Number.isInteger(instrumentPrecision)&&instrumentPrecision>=0&&instrumentPrecision<=12?instrumentPrecision:
      close>=1000?2:close>=1?4:close>=.01?6:close>=.0001?8:12) : Number(decimals)
  const nearest = nearbyLiquidations(liquidity?.book??null)
  useEffect(()=>{
    if (!host.current || !ready) return
    const chart = createChart(host.current,{autoSize:true,layout:{background:{type:ColorType.Solid,color:'#0b0e11'},textColor:'#a5b3c7'},
      grid:{vertLines:{visible:false},horzLines:{color:'#252b33'}},crosshair:{mode:CrosshairMode.Normal,vertLine:{color:'#626c78'}},
      timeScale:{timeVisible:interval!=='1d',borderColor:'#252b33',rightOffset:4,
        tickMarkFormatter:(stamp:number|string|object,type:TickMarkType)=>{
          if(typeof stamp!=='number' || interval==='1d')return null
          if(type===TickMarkType.Time || type===TickMarkType.TimeWithSeconds)return axisTime.format(stamp*1000)
          return type===TickMarkType.DayOfMonth ? axisDay.format(stamp*1000) : null
        }},
      rightPriceScale:{borderColor:'#252b33',scaleMargins:{top:.13,bottom:.13}}})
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
    chartRef.current?.priceScale('right').applyOptions({mode:priceScales[scaleMode]??PriceScaleMode.Normal})
  },[ready,interval,viewportKey,scaleMode])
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
      if (prior.preview && prior.preview.start!==preview?.start) {candles.pop(1);volumeRef.current?.pop(1)}
      if (preview) {candles.update(point(preview));volumeRef.current?.update(volumePoint(preview))}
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
    if(average.type!=='Off'&&Number.isInteger(average.period)&&average.period>=2&&average.period<=500){
      const line=addLine('moving-average',{color:average.color,lineWidth:1,
        title:`${average.type} ${average.period}`,priceLineVisible:false,lastValueVisible:false})
      line.setData(movingAverage(settled,average.period,average.type==='EMA').map(point=>({
        time:time(point.start),value:point.value,
      })))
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
  },[data, signal, signalIndex, visible, precision, chartStyle, markerMode, tradeLevels,average])
  useEffect(()=>{
    const completed=data?.series??[]
    const bars=data?.preview && data.preview.start>(completed.at(-1)?.start??0) ? [...completed,data.preview] : completed
    const overlay=liquidityOverlay.current
    if(overlay){
      overlay.update(liquidity?.book??null,liquidity?.zones??[],bars,
        interval ? intervalMs(interval) : 0,enabled??[],fitLiquidations,liquidity?.analysis)
      const next=overlay.coverage()
      setCoverage(current=>current.book===next.book && current.estimates===next.estimates ? current : next)
    }
  },[liquidity?.book,liquidity?.zones,liquidity?.analysis,data?.series,data?.preview?.start,interval,enabled,fitLiquidations])
  return <>
    {viewportKey&&<DrawingTools chart={chartRef} series={candlesRef} ready={ready} storageKey={viewportKey}/>}
    <details className="chart-overlay-menu"><summary>Indicators and overlays</summary>
    <div className="chart-tools" role="group" aria-label="Chart overlays">
      <input type="search" aria-label="Find indicator" placeholder="Find indicator" value={indicatorQuery}
        onChange={event=>setIndicatorQuery(event.target.value)}/>
      {overlays.filter(({label})=>label.toLowerCase().includes(indicatorQuery.trim().toLowerCase())).map(({key,label,color})=><button key={key} aria-pressed={visible.includes(key)}
        onClick={()=>setVisible(current=>current.includes(key) ? current.filter(value=>value!==key) : [...current,key])}>
        <i style={{background:color}}/>{label}
      </button>)}
      <button aria-pressed={visible.includes('expected_range')} onClick={()=>setVisible(current=>
        current.includes('expected_range') ? current.filter(key=>key!=='expected_range') : [...current,'expected_range'])}>Expected range</button>

      {(!indicatorQuery||['sma','ema','moving average'].some(label=>label.includes(indicatorQuery.toLowerCase().trim())))&&<>
        <label>Moving average <select value={average.type} onChange={event=>setAverage({...average,type:event.target.value})}>
          <option>Off</option><option>SMA</option><option>EMA</option>
        </select></label>
        {average.type!=='Off'&&<>
          <label>Period <input type="number" min={2} max={500} value={average.period}
            onChange={event=>setAverage({...average,period:Number(event.target.value)})}/></label>
          <label>Color <input type="color" value={average.color}
            onChange={event=>setAverage({...average,color:event.target.value})}/></label>
        </>}
      </>}
      <label>Price scale <select value={scaleMode} onChange={event=>setScaleMode(event.target.value as keyof typeof priceScales)}>
        {Object.keys(priceScales).map(mode=><option key={mode}>{mode}</option>)}</select></label>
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
      {liquidity.analysis?.scenarios?.some(plan=>plan.horizon)&&<button onClick={()=>{
        const horizon=Math.max(...(liquidity.analysis?.scenarios??[]).map(plan=>plan.horizon??0))
        if(interval&&horizon)focusScenarioHorizon(chartRef.current,data?.series??[],intervalMs(interval),horizon)
      }}>Focus scenarios</button>}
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

