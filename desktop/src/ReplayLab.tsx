import {usePreference} from './Shell'
import {IstDateTime} from './IstDateTime'
import {candleRange, istInput, istStamp} from './backtestTime'
import {exportCsv} from './exportCsv'
import {useEffect, useMemo, useRef, useState} from 'react'
import {CandlestickSeries, HistogramSeries, LineSeries, createChart, createSeriesMarkers, LineStyle,
  type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type Time, type UTCTimestamp} from 'lightweight-charts'
import {completedBuckets, quote, scenarioStudy, simulate, type Action, type Bar, type Funding, type Ticket} from './replaySimulation'

type Request = <T>(path:string,method?:string,value?:unknown,signal?:AbortSignal)=>Promise<T>
type Event = {execution_type?:string;execution_source?:string;intended_entry?:number;delay_ms?:number;entry_slippage_bps?:number;
  time:number;kind:string;price?:number;pnl?:number;reason?:string;detail?:string|null;target?:number;stop?:number;net_reward_per_unit?:number;closed?:boolean;vah?:number;val?:number;poc?:number}
type Tape = {assumptions?:{capital:number;leverage:number;risk_fraction:number|null;paper_rules?:boolean};symbol:string; interval:string; candles:Bar[]; events:Event[]; funding:Funding[]; funding_status:string;
  quality:{available:number;expected:number;cached_native:number;source:string;gap_count?:number};
  metadata:{maxLongLeverage?:number;maxShortLeverage?:number;tradeMinQuantity?:number;tradeMinUSDT?:number}}
type DrawingPoint = {time:number; price:number; at:number}
type Drawing = {first:DrawingPoint; last:DrawingPoint; type:'Trendline'|'Rectangle'|'Long'|'Short'}
type Fold = {test_start:number;test_end:number;selected:string;baseline_pnl:number;
  evaluation:{net_pnl:number;closed_trades:number;max_drawdown:number}}
type Results = {id:string;folds:Fold[];holdout:Fold;out_of_sample_pnl:number;selection_counts?:Record<string,number>;holdout_delta?:number}
const ticketDefaults:Ticket={side:1,kind:'Market',price:0,stop:0,target:0,sizing:'Risk %',size:.5,
  leverage:3,mode:'Isolated',reserve:70,maintenance:.5,fee:5,slippage:2,spread:1,trailing:0,breakEven:0}
const num=(n:number|undefined)=>n==null?'—':n.toLocaleString(undefined,{maximumFractionDigits:4})
const time=(n:number)=>istInput(n).replace('T',' ')+' IST'
const utc=(n:number)=>(n/1000) as UTCTimestamp
const dateInput=istInput
const storage='binocular.replayLab.v2'
const legacyStorage='binocular.replayLab.v1'

function ReplayChart({bars, count, events, levels, height, drawings, onDraw,onProtect,comparison}:{
  bars:Bar[];count:number;events:Event[];levels:{title:string;price:number;color:string}[];height:number;drawings:Drawing[];onDraw:(point:{time:number;price:number})=>void;onProtect?:(level:string,price:number)=>void;comparison?:Bar[]}) {
  const host=useRef<HTMLDivElement>(null)
  const drag=useRef<{title:string;pointer:number}|null>(null)
  const [dragPrice,setDragPrice]=useState<number|null>(null)
  const chart=useRef<IChartApi|null>(null)
  const candles=useRef<ISeriesApi<'Candlestick'>|null>(null)
  const volume=useRef<ISeriesApi<'Histogram'>|null>(null)
  const secondary=useRef<ISeriesApi<'Candlestick'>|null>(null)
  const markers=useRef<ISeriesMarkersPluginApi<Time>|null>(null)
  const prior=useRef({bars:[] as Bar[],count:0})
  useEffect(()=>{
    if(!host.current)return
    const view=createChart(host.current,{autoSize:true,layout:{background:{color:'#111b29'},textColor:'#b3c5dc'},
      grid:{vertLines:{color:'#1d2b3d'},horzLines:{color:'#1d2b3d'}},
      localization:{timeFormatter:(value:Time)=>typeof value==='number'?time(value*1000):String(value)},
      timeScale:{timeVisible:true,rightOffset:4,tickMarkFormatter:(value:Time,type:number)=>{
        if(typeof value!=='number')return null
        const local=istInput(value*1000)
        return type<3?local.slice(5,10):local.slice(11)
      }}})
    chart.current=view
    candles.current=view.addSeries(CandlestickSeries,{upColor:'#50d9ba',downColor:'#fa718d',borderVisible:false,
      wickUpColor:'#50d9ba',wickDownColor:'#fa718d'})
    volume.current=view.addSeries(HistogramSeries,{priceFormat:{type:'volume'},priceLineVisible:false,lastValueVisible:false},1)
    view.panes()[1].setHeight(78)
    markers.current=createSeriesMarkers(candles.current,[])
    return ()=>{view.remove();chart.current=null;candles.current=null;volume.current=null;prior.current={bars:[],count:0}}
  },[])
  const showComparison=comparison!==undefined
  useEffect(()=>{
    const view=chart.current
    if(!view||!showComparison)return
    const series=view.addSeries(CandlestickSeries,{upColor:'#50d9ba',downColor:'#fa718d',
      borderVisible:false,wickUpColor:'#50d9ba',wickDownColor:'#fa718d'},2)
    secondary.current=series
    view.panes()[2].setHeight(130)
    return ()=>{
      if(chart.current===view)view.removeSeries(series)
      secondary.current=null
    }
  },[showComparison])
  useEffect(()=>{
    if(comparison)secondary.current?.setData(comparison.map(bar=>({...bar,time:utc(bar.start)})))
  },[comparison])
  useEffect(()=>{
    const candle=candles.current, histogram=volume.current
    if(!candle||!histogram)return
    const draw=(bar:Bar)=>({...bar,time:utc(bar.start)})
    const vol=(bar:Bar)=>({time:utc(bar.start),value:bar.volume,color:bar.close>=bar.open?'#327b70':'#8e4b62'})
    const old=prior.current
    if(old.bars===bars && count>=old.count && count-old.count<=25) {
      for(let i=old.count;i<count;i++) {candle.update(draw(bars[i]));histogram.update(vol(bars[i]))}
      chart.current?.timeScale().scrollToRealTime()
    } else {
      candle.setData(bars.slice(0,count).map(draw));histogram.setData(bars.slice(0,count).map(vol))
      chart.current?.timeScale().setVisibleLogicalRange({from:Math.max(-1,count-110),to:count+3})
    }
    prior.current={bars,count}
  },[bars,count])
  useEffect(()=>{
    const starts=new Set(bars.slice(0,count).map(bar=>bar.start))
    const width=bars[0]?.interval??1
    markers.current?.setMarkers(events.flatMap(event=>{
      const stamp=Math.floor((event.time-1)/width)*width
      if(!starts.has(stamp) || event.kind==='Profile frozen')return []
      return [{time:utc(stamp),position:'aboveBar' as const,shape:'circle' as const,
        color:event.kind.includes('Stop')?'#fa718d':'#64c9ec',text:event.kind}]
    }).sort((a,b)=>a.time-b.time))
  },[bars,count,events])
  useEffect(()=>{
    const series=candles.current
    if(!series)return
    const lines=levels.filter(level=>level.price>0).map(level=>series.createPriceLine(
      {...level,price:drag.current?.title===level.title&&dragPrice!==null?dragPrice:level.price,
        lineStyle:LineStyle.Dashed,axisLabelVisible:true}))
    return ()=>{for(const line of lines)series.removePriceLine(line)}
  },[levels,dragPrice])
  useEffect(()=>{
    const view=chart.current
    const candle=candles.current
    if(!view||!candle)return
    const click:Parameters<IChartApi['subscribeClick']>[0]=event=>{
      if(!event.point||typeof event.time!=='number')return
      const price=candle.coordinateToPrice(event.point.y)
      if(price!=null && price>0)onDraw({time:event.time*1000,price})
    }
    view.subscribeClick(click)
    return ()=>view.unsubscribeClick(click)
  },[onDraw])
  useEffect(()=>{
    const view=chart.current
    if(!view)return
    const series=drawings.flatMap(drawing=>{
      const [a,b]=[drawing.first,drawing.last].sort((a,b)=>a.time-b.time)
      if(a.time===b.time)return []
      const pairs=drawing.type==='Trendline'?[[a.price,b.price]]:drawing.type==='Rectangle'?
        [[a.price,a.price],[b.price,b.price]]:[[a.price,a.price],[b.price,b.price],[a.price*2-b.price,a.price*2-b.price]]
      return pairs.map(([first,last],index)=>{
        const line=view.addSeries(LineSeries,{color:drawing.type==='Long'||drawing.type==='Short'?
          (index===0?'#8fd4f1':(first-a.price)*(drawing.type==='Long'?1:-1)>0?'#50d9ba':'#fa718d'):'#a9a3f7',
          lineWidth:1,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false})
        line.setData([{time:utc(a.time),value:first},{time:utc(b.time),value:last}])
        return line
      })
    })
    return ()=>{if(chart.current===view)for(const line of series)view.removeSeries(line)}
  },[drawings])
  return <div ref={host} style={{height}} aria-label="Replay price and volume chart"
    onPointerDownCapture={e=>{
      if(!onProtect||e.pointerType!=='mouse'||e.button!==0)return
      const y=e.clientY-e.currentTarget.getBoundingClientRect().top
      const level=levels.find(level=>{
        const coordinate=candles.current?.priceToCoordinate(level.price)
        return ['Stop','Target'].includes(level.title)&&coordinate!=null&&Math.abs(coordinate-y)<=7
      })
      if(level){e.preventDefault();e.stopPropagation();e.currentTarget.setPointerCapture(e.pointerId)
        drag.current={title:level.title,pointer:e.pointerId};setDragPrice(level.price)}
    }}
    onPointerMove={e=>{
      if(drag.current?.pointer!==e.pointerId)return
      const price=candles.current?.coordinateToPrice(e.clientY-e.currentTarget.getBoundingClientRect().top)
      if(price&&price>0)setDragPrice(price)
    }}
    onPointerUp={e=>{
      const active=drag.current
      if(active?.pointer!==e.pointerId)return
      const price=candles.current?.coordinateToPrice(e.clientY-e.currentTarget.getBoundingClientRect().top)
      drag.current=null;setDragPrice(null)
      if(price&&price>0)onProtect?.(active.title,price)
    }}
    onPointerCancel={()=>{drag.current=null;setDragPrice(null)}}/>
}

export default function ReplayLab({request,symbol,interval,strategy,advanced,onStrategy,watchlist}:{
  request:Request;symbol:string;interval:string;strategy:string;advanced:boolean;onStrategy:(id:string)=>void;watchlist:string[]}) {
  const today=Math.floor((Date.now()+330*60000)/86400000)*86400000-330*60000
  const yesterday=today-86400000
  const [start,setStart]=useState(dateInput(yesterday)),[end,setEnd]=useState(dateInput(yesterday+86400000))
  const [market,setMarket]=useState(symbol),[tf,setTf]=useState(interval),[capital,setCapital]=useState(1000),[leverage,setLeverage]=useState(1)
  const [paperRules,setPaperRules]=useState(true)
  const [entryPolicy,setEntryPolicy]=useState('')
  const choice=strategy
  const [mode,setMode]=useState<'strategy'|'manual'>('strategy')
  const [contracts,setContracts]=useState<string[]>([])
  const [contractStatus,setContractStatus]=useState('')
  useEffect(()=>{
    if(choice!=='binocular')return
    const controller=new AbortController()
    void request<{symbol:string}[]>('contracts','GET',undefined,controller.signal).then(rows=>{
      if(controller.signal.aborted)return
      setContracts(rows.map(row=>row.symbol).filter(value=>value?.endsWith('-USDT')).sort())
      setContractStatus('')
    }).catch(()=>{if(!controller.signal.aborted)setContractStatus('Exchange list unavailable. You can type the full contract symbol.')})
    return ()=>controller.abort()
  },[request,choice])
  const effectiveTf=choice==='binocular'?tf:choice==='gold_asian_reversal'?'1m':'15m'
  const range=candleRange(start,end,effectiveTf)
  const validRange=Number.isFinite(range.start)&&range.start<range.end&&range.end<=Date.now()
  const adjusted=validRange&&(range.start!==istStamp(start)||range.end!==istStamp(end))
  const executionMinutes=Number(effectiveTf.slice(0,-1))*({m:1,h:60,d:1440}[effectiveTf.slice(-1)]??1)
  const nativeMinutes=effectiveTf==='10m'?5:effectiveTf==='45m'?15:executionMinutes
  const supportsDays=(days:number)=>days*1440/nativeMinutes+250*executionMinutes/nativeMinutes<=12_000
  const [tape,setTape]=useState<Tape|null>(null),[cursor,setCursor]=useState(1),[origin,setOrigin]=useState(1)
  const [playing,setPlaying]=useState(false),[speed,setSpeed]=useState(1)
  const [height,setHeight]=usePreference('binocular.replay.height',520)
  const [split,setSplit]=usePreference('binocular.replay.split',false)
  const [initial,setInitial]=useState(1000),[ticket,setTicket]=useState(ticketDefaults)
  const [actions,setActions]=useState<Action[]>([]),[note,setNote]=useState('')
  const [bookmarks,setBookmarks]=useState<{at:number;text:string}[]>([])
  const [lines,setLines]=useState<{title:string;price:number;color:string;at:number}[]>([])
  const [drawings,setDrawings]=useState<Drawing[]>([])
  const [drawType,setDrawType]=useState<Drawing['type']|''>('')
  const [firstPoint,setFirstPoint]=useState<DrawingPoint|null>(null)
  const [multiplier,setMultiplier]=usePreference('binocular.replay.multiplier',1)
  const [scenarioRows,setScenarioRows]=useState<ReturnType<typeof scenarioStudy>>([])
  const [results,setResults]=useState<Results|null>(null)
  const [windows,setWindows]=useState({train:100,test:40,holdout:40,embargo:0,expanding:false})
  const [message,setMessage]=useState(''),[busy,setBusy]=useState(false)
  const flight=useRef<AbortController|null>(null)
  useEffect(()=>()=>flight.current?.abort(),[])
  const bars=tape?.candles
  const tapeMinutes=bars?.length?bars[0].interval/60_000:executionMinutes
  const limit=bars?.length||1
  const upper=useMemo(()=>multiplier>1?completedBuckets(bars||[],cursor,multiplier):[],[bars,cursor,multiplier])
  const bar=bars?.[cursor-1]
  const visibleDrawings=useMemo(()=>drawings.filter(drawing=>drawing.first.at<=cursor&&drawing.last.at<=cursor),[drawings,cursor])
  const stamp=bar?bar.start+bar.interval:0
  const ledger=useMemo(()=>simulate(bars||[],cursor,actions,initial,tape?.funding||[]),[bars,cursor,actions,initial,tape])
  const shown=useMemo(()=>tape?.events.filter(event=>event.time<=stamp)||[],[tape,stamp])
  const strategyTotals=useMemo(()=>shown.reduce((totals,event)=>({
    pnl:totals.pnl+(event.pnl??0), closed:totals.closed+Number(!!event.closed),
    skipped:totals.skipped+Number(event.kind==='Entry skipped'),
    opened:totals.opened+Number(['Entry','LONG','SHORT'].includes(event.kind))
  }),{pnl:0,closed:0,skipped:0,opened:0}),[shown])
  const chartEvents=useMemo(()=>[...(mode==='manual'?ledger.events:shown)].sort((a,b)=>a.time-b.time),[shown,ledger.events,mode])
  const latestProfileEvent=[...shown].reverse().find(event=>event.kind==='Profile frozen'||event.kind==='Session start')
  const profile=latestProfileEvent?.kind==='Profile frozen'?latestProfileEvent:null
  const levels=[...lines.filter(line=>line.at<=cursor)]
  if(profile&&bar&&stamp-profile.time<=86400000)
    for(const key of ['vah','val','poc'] as const) if(profile[key]) levels.push({title:key.toUpperCase(),price:profile[key],color:'#eaba68',at:cursor})
  if(mode==='manual' && ledger.position) for(const [title,price,color] of [
    ['Entry',ledger.position.entry,'#8fd4f1'],['Stop',ledger.position.stop,'#fa718d'],
    ['Target',ledger.position.target,'#50d9ba'],['Estimated liquidation',ledger.position.liquidation,'#f2ab64']
  ] as const) levels.push({title,price,color,at:cursor})
  const price=ticket.kind==='Market'?bar?.close:ticket.price
  const estimate=price?quote(ticket,ledger.equity,price,ledger.dailyLoss):null
  const exchangeMax=Number(ticket.side===1?tape?.metadata.maxLongLeverage:tape?.metadata.maxShortLeverage)
  const cap=exchangeMax>0?exchangeMax:25
  const minimum=tape?.metadata.tradeMinQuantity || 0
  const minUSDT=tape?.metadata.tradeMinUSDT || 0
  const ticketError=ticket.leverage>cap?'Above the available leverage limit':
    estimate && (estimate.quantity<minimum || estimate.notional<minUSDT)?'Below the reported contract minimum':estimate?.reason

  async function load(walk=false) {
    const contract=market.trim().toUpperCase()
    if(!validRange){setMessage('Choose a past date range that contains at least one complete candle.');return}
    if(choice==='binocular'&&!/^[A-Z0-9-]{2,50}-USDT$/.test(contract)){
      setMessage('Select or enter a BingX contract such as BTC-USDT.');return
    }
    if(!Number.isFinite(capital)||capital<1||capital>1e9||!Number.isFinite(leverage)||leverage<1||leverage>20){
      setMessage('Enter capital from 1 to 1 billion USDT and leverage from 1× to 20×.');return
    }
    flight.current?.abort()
    const controller=new AbortController()
    flight.current=controller
    setPlaying(false);setBusy(true);setMessage('');setScenarioRows([])
    const params=new URLSearchParams({symbol:choice==='binocular'?contract:'NCCOGOLD2USD-USDT',interval:effectiveTf,strategy:choice,
      start:String(range.start),end:String(range.end),capital:String(capital),leverage:String(leverage),
      paper_rules:String(choice==='binocular'&&mode==='strategy'&&paperRules)})
    if(entryPolicy&&choice==='binocular'&&paperRules&&mode==='strategy')params.set('entry_policy',entryPolicy)
    if(walk) for(const [key,value] of Object.entries(windows))params.set(key,String(value))
    try {
      if(walk){
        const result=await request<Results>('research/replay?'+params,'GET',undefined,controller.signal)
        if(!controller.signal.aborted)setResults(result)
      }
      else {
        const result=await request<Tape>('research/replay?'+params,'GET',undefined,controller.signal)
        if(controller.signal.aborted)return
        setTape(result);setActions([]);setBookmarks([]);setLines([]);setDrawings([]);setFirstPoint(null);setResults(null);setCursor(mode==='strategy'?result.candles.length:1);setOrigin(1)
      }
    } catch(error) {if(!controller.signal.aborted)setMessage(String(error))}
    finally {if(flight.current===controller)setBusy(false)}
  }
  function jump() {
    const next=tape?.events.find(event=>event.time>stamp && /long|short|sweep|confirmed|entry|target|exit|stop/i.test(event.kind))
    if(next&&bars) {const index=bars.findIndex(row=>row.start+row.interval>=next.time);if(index!==-1)setCursor(index+1)}
  }
  useEffect(()=>{
    if(!playing||cursor>=limit)return
    const timer=window.setTimeout(()=>setCursor(value=>Math.min(value+1,limit)),1000/speed)
    return ()=>window.clearTimeout(timer)
  },[playing,cursor,limit,speed])
  useEffect(()=>{
    const key=(event:KeyboardEvent)=>{
      if(!bars||event.altKey||event.ctrlKey||event.metaKey||document.activeElement?.closest('input,select,textarea,button,[contenteditable]'))return
      if(event.code==='Space'){event.preventDefault();setPlaying(value=>!value)}
      if(event.code==='ArrowRight'){event.preventDefault();setPlaying(false);setCursor(value=>Math.min(value+1,limit))}
      if(event.code==='ArrowLeft'){event.preventDefault();setPlaying(false);setCursor(value=>Math.max(value-1,1))}
    }
    window.addEventListener('keydown',key)
    return ()=>window.removeEventListener('keydown',key)
  },[limit,bars])
  function act(type:Action['type']) {
    if(type==='Submit' && tape && tape.quality.available<tape.quality.expected){
      setMessage('Manual fills require contiguous completed candles.');return
    }
    setPlaying(false)
    setScenarioRows([])
    setActions(previous=>[...previous.filter(action=>action.at<=cursor),
      {at:cursor,type,...(type==='Submit'?{ticket:{...ticket}}:type==='Adjust'?{stop:ticket.stop,target:ticket.target}:{})}])
  }
  function save() {
    try {
      localStorage.setItem(storage,JSON.stringify({tape,cursor,origin,market,tf,choice,start,end,actions,bookmarks,lines,drawings,initial,ticket,capital,leverage}))
      setMessage('Replay saved on this device.')
    } catch {setMessage('Replay could not be saved. Local storage may be full.')}
  }
  function cancelLoad() {
    flight.current?.abort()
    flight.current=null
    setBusy(false)
  }
  function restore() {
    try {
      const current=localStorage.getItem(storage)
      const raw=current??localStorage.getItem(legacyStorage)
      if(!raw){setMessage('No saved replay on this device.');return}
      const data=JSON.parse(raw)
      cancelLoad()
      setPlaying(false);setResults(null);setTape(data.tape);setCursor(data.cursor);setOrigin(data.origin)
      setMarket(data.market);setTf(data.tf);onStrategy(data.choice);setStart(current?data.start:istInput(Date.parse(data.start+'Z')));setEnd(current?data.end:istInput(Date.parse(data.end+'Z')))
      setActions(data.actions);setBookmarks(data.bookmarks);setLines(data.lines);setDrawings(data.drawings||[]);setFirstPoint(null);setInitial(data.initial);setTicket(data.ticket);setCapital(data.capital??1000);setLeverage(data.leverage??1)
      setMessage(current?'Replay restored.':'Older replay restored. Run the backtest again to apply capital and leverage.')
    } catch {setMessage('Saved replay could not be restored.')}
  }

  return <section className="panel settings replay-lab">
    <h2>Strategy backtest and replay</h2>
    <div className="actions" aria-label="Research mode">
      <button aria-pressed={mode==='strategy'} onClick={()=>{setMode('strategy');setPlaying(false);if(bars)setCursor(limit)}}>Strategy backtest</button>
      <button aria-pressed={mode==='manual'} onClick={()=>{setMode('manual');setPlaying(false);if(bars)setCursor(origin)}}>Manual practice</button>
    </div>
    <p>{mode==='strategy'?'Choose a market and date range to see the strategy’s simulated results. Play the chart to inspect how trades unfolded.':
      'Place your own simulated orders and step through historical candles. The practice balance and trades are separate from the strategy results.'}</p>
    <div className="fields">
      {choice==='binocular'?<label>BingX contract<input list="backtest-contracts" value={market}
        onChange={e=>setMarket(e.target.value.toUpperCase())} placeholder="Type a symbol, e.g. BTC-USDT"/>
        <datalist id="backtest-contracts">{[...new Set([...watchlist,...contracts])].map(value=><option key={value} value={value}/>)}</datalist>
      </label>:<label>BingX contract<input readOnly value="Gold (XAUUSDT)"/></label>}
      <label>Execution timeframe<select disabled={choice!=='binocular'} value={effectiveTf} onChange={e=>setTf(e.target.value)}>
        {['1m','3m','5m','10m','15m','30m','45m','1h','2h','4h','6h','8h','12h','1d'].map(value=><option key={value}>{value}</option>)}
      </select></label>
      <IstDateTime label="Start" value={start} onChange={value=>setStart(value)}/>
      <IstDateTime label="End" value={end} onChange={value=>setEnd(value)}/>
      {mode==='strategy' && <>
        {choice==='binocular' && <label>Execution model<select value={paperRules?'paper':'historical'} onChange={e=>{cancelLoad();setTape(null);setResults(null);setPaperRules(e.target.value==='paper')}}>
          <option value="paper">Binocular paper limits</option><option value="historical">Historical equity sizing</option>
        </select></label>}
        {choice==='binocular'&&paperRules&&<label>Entry policy<select value={entryPolicy} onChange={event=>setEntryPolicy(event.target.value)}>
          <option value="">Saved paper policy</option>{['LEGACY','LIMIT','MARKET','SMART_HYBRID'].map(policy=><option key={policy}>{policy}</option>)}
        </select></label>}
        <label>Starting capital (USDT)<input type="number" min="1" value={capital} onChange={e=>setCapital(+e.target.value)}/></label>
        <label>{choice==='binocular'?'Position leverage':'Leverage cap'}<input type="number" min="1" max="20" step="0.1"
          value={leverage} onChange={e=>setLeverage(+e.target.value)}/></label>
      </>}
    </div>
    {choice!=='binocular' && <p>The baseline uses its saved Gold symbol and execution timeframe.</p>}
    {choice==='binocular' && contractStatus && <p>{contractStatus}</p>}
    {adjusted && <p>Complete candles inside your range run from {time(range.start)} to {time(range.end)}.</p>}
    <div className="actions">
      <button type="button" onClick={()=>{setStart(istInput(today-86400000));setEnd(istInput(today))}}>Yesterday</button>
      {[7,30,90].map(days=><button type="button" key={days} disabled={!supportsDays(days)}
        title={!supportsDays(days)?'Range exceeds the native candle request budget':undefined}
        onClick={()=>{setStart(istInput(today-days*86400000));setEnd(istInput(today))}}>Last {days} days</button>)}
      <button className="primary" onClick={()=>void load()} disabled={busy}>{mode==='strategy'?'Run backtest':'Load practice chart'}</button>
      {busy && <button onClick={()=>flight.current?.abort()}>Cancel request</button>}
      {(advanced||mode==='manual') && <><button disabled={!tape||busy} onClick={save}>Save replay</button><button disabled={busy} onClick={restore}>Restore replay</button></>}
    </div>
    {busy && <p role="status">Loading completed candles or evaluating research windows…</p>}
    {message && <p role="status">{message}</p>}
    {tape && bars && <>
      {mode==='strategy' && tape.assumptions && <div className="notice">
        <strong>{tape.symbol} · {tape.interval}</strong> · {time(bars[0].start)} to {time(bars[limit-1].start+bars[limit-1].interval)}<br/>
        Starting capital {num(tape.assumptions.capital)} USDT · {num(tape.assumptions.leverage)}× {tape.assumptions.risk_fraction===null?'position leverage':'leverage cap'}<br/>
        {tape.assumptions.paper_rules?'Uses saved paper limits with the selected starting capital and leverage. Funding is excluded to match the running Binocular paper ledger.':tape.assumptions.risk_fraction===null?'Binocular sizes each entry from simulated equity at the selected leverage. This single-contract backtest excludes exposure from other positions and BingX minimum order sizes.':
          `Gold sizes entries for ${num(tape.assumptions.risk_fraction*100)}% risk per trade, subject to the leverage cap. Raising the cap can leave P&L unchanged when risk sizing sets the quantity.`} {' '}
        {tape.assumptions.paper_rules?'Strategy P&L includes modeled fees, spread and slippage.':'Strategy P&L includes modeled costs and available funding.'} The strategy backtest does not model exchange liquidation.
      </div>}
      <p>{tape.symbol} · {tape.interval} · {tape.quality.available}/{tape.quality.expected} completed candles · {tape.quality.source}. {tape.funding_status}.</p>
      {tape.quality.available<tape.quality.expected && <p role="status">{tape.quality.gap_count??1} missing candle ranges. Reload a contiguous range for manual fills and paper-rule studies.</p>}
      <div className="actions">
        <button onClick={()=>{if(cursor===limit){setCursor(origin);setPlaying(true)}else setPlaying(!playing)}}>{playing&&cursor<limit?'Pause':cursor===limit?'Play from start':'Play'}</button>
        {mode==='strategy' && cursor<limit && <button onClick={()=>{setPlaying(false);setCursor(limit)}}>Show final result</button>}
        <button onClick={()=>{setPlaying(false);setCursor(origin)}}>Reset cursor</button>
        <button disabled={cursor<=1} onClick={()=>{setPlaying(false);setCursor(cursor-1)}}>Previous candle</button>
        <button disabled={cursor>=limit} onClick={()=>{setPlaying(false);setCursor(cursor+1)}}>Next candle</button>
        {(advanced||mode==='manual') && <button onClick={()=>setOrigin(cursor)}>Start here</button>}
        {mode==='strategy' && <button disabled={cursor>=limit} onClick={()=>{setPlaying(false);jump()}}>Next strategy event</button>}
        <label>Speed <select value={speed} onChange={e=>setSpeed(+e.target.value)}>{[1,2,5,10,25,50].map(value=><option key={value} value={value}>{value}×</option>)}</select></label>
        <label>Replay candle <input type="range" min={1} max={limit} value={cursor} onChange={e=>{setPlaying(false);setCursor(+e.target.value)}}/></label>
        <label>Display timeframe <select value={multiplier} onChange={e=>setMultiplier(+e.target.value)}>
          {[...new Set([1,...[5,15,60].map(minutes=>minutes/tapeMinutes).filter(value=>value>1&&Number.isInteger(value)),multiplier])].map(value=>
            <option key={value} value={value}>{value===1?`Execution (${tape.interval})`:`${value*tapeMinutes} min`}</option>)}</select></label>
        {advanced && <>
        {multiplier>1&&<label>Compare timeframes <input type="checkbox" checked={split} onChange={e=>setSplit(e.target.checked)}/></label>}
        <label>Chart height <input type="range" min={320} max={820} value={height} onChange={e=>setHeight(+e.target.value)}/></label></>}
      </div>
      <div className={mode==='manual'?'replay-grid':undefined}>
        <div><p>{stamp?time(stamp):'—'} · candle {cursor}/{limit}</p>
          <ReplayChart bars={multiplier===1||split?bars:upper} count={multiplier===1||split?cursor:upper.length} comparison={multiplier>1&&split?upper:undefined} events={chartEvents} levels={levels} height={height} drawings={visibleDrawings}
            onProtect={mode==='manual'&&ledger.position?(level,price)=>{
              const position=ledger.position
              if(!position||!bar)return
              const stop=level==='Stop'?price:position.stop
              const target=level==='Target'?price:position.target
              const side=ledger.side
              if(side===undefined||(bar.close-stop)*side<=0||(target-bar.close)*side<=0||(stop-position.stop)*side<0){
                setMessage('Keep protection on the correct side of price and only tighten the stop.');return
              }
              setPlaying(false);setScenarioRows([]);setMessage('')
              setActions(previous=>[...previous.filter(action=>action.at<=cursor),{at:cursor,type:'Adjust',stop,target}])
            }:undefined} onDraw={point=>{
            if(!drawType)return
            const selected={...point,at:cursor}
            if(!firstPoint){setFirstPoint(selected);return}
            if(firstPoint.time===selected.time)return
            setDrawings([...drawings,{first:firstPoint,last:selected,type:drawType}]);setFirstPoint(null);setDrawType('')
          }}/>
          {multiplier>1 && !upper.length && <p>No complete higher-timeframe candle is visible yet.</p>}
          {(advanced||mode==='manual') && <><div className="actions"><input aria-label="Bookmark annotation" placeholder="Bookmark annotation" value={note} onChange={e=>setNote(e.target.value)}/>
            <button onClick={()=>{setBookmarks([...bookmarks,{at:cursor,text:note.trim()||time(stamp)}]);setNote('')}}>Bookmark</button>
            <button onClick={()=>bar&&setLines([...lines,{title:note.trim()||'Price line',price:bar.close,color:'#8f9cf3',at:cursor}])}>Mark close</button>
            <label>Drawing <select value={drawType} onChange={e=>{setFirstPoint(null);setDrawType(e.target.value as typeof drawType)}}>
              <option value="">Off</option>{['Trendline','Rectangle','Long','Short'].map(value=><option key={value}>{value}</option>)}</select></label>
            {!!drawings.length && <button onClick={()=>setDrawings(drawings.slice(0,-1))}>Undo drawing</button>}
            {!!lines.length && <button onClick={()=>setLines(lines.slice(0,-1))}>Remove last line</button>}
          </div>
          {drawType && <p>{firstPoint?'Select the second price on a different candle.':'Select the first price on the chart.'}</p>}
          <div className="actions">{bookmarks.map((item,index)=><button key={index} onClick={()=>{setPlaying(false);setCursor(item.at)}}>{item.text}</button>)}</div></>}
        </div>
        {mode==='manual' && <details open><summary>Your practice order</summary>
          <div className="fields">
            <label>Practice balance (USDT)<input type="number" min={1} value={initial} disabled={!!actions.length} onChange={e=>setInitial(+e.target.value)}/></label>
            <label>Direction<select value={ticket.side} onChange={e=>setTicket({...ticket,side:+e.target.value as 1|-1})}><option value={1}>Long</option><option value={-1}>Short</option></select></label>
            <label>Order<select value={ticket.kind} onChange={e=>setTicket({...ticket,kind:e.target.value as Ticket['kind']})}>{['Market','Limit','Stop'].map(value=><option key={value}>{value}</option>)}</select></label>
            <label>Size by<select value={ticket.sizing} onChange={e=>setTicket({...ticket,sizing:e.target.value as Ticket['sizing']})}>{['Risk %','USDT','Base units'].map(value=><option key={value}>{value}</option>)}</select></label>
            {([['size','Size'],['stop','Stop loss'],['target','Take profit'],...(ticket.kind==='Market'?[]:[['price','Trigger price']]),
              ...(advanced?[['leverage','Leverage'],['reserve','Unallocated %'],['maintenance','Assumed maintenance %'],['fee','Fee bps'],
                ['spread','Spread bps'],['slippage','Slippage bps'],['trailing','Trailing distance'],['breakEven','Break-even at R']]:[])] as [keyof Ticket,string][]).map(([key,label])=>
              <label key={key}>{label}<input type="number" min={0} step="any" value={ticket[key]} onChange={e=>setTicket({...ticket,[key]:+e.target.value})}/></label>)}
            {advanced && <label>Margin mode<select value={ticket.mode} onChange={e=>setTicket({...ticket,mode:e.target.value as Ticket['mode']})}><option>Isolated</option><option>Cross</option></select></label>}
          </div>
          <div className="actions">
            <button disabled={!!ticketError||!estimate||!!ledger.position||!!ledger.pending||cursor===limit} onClick={()=>act('Submit')}>Place simulated order</button>
            <button disabled={!ledger.pending} onClick={()=>act('Cancel')}>Cancel order</button>
            <button disabled={!ledger.position || !(ticket.stop>0&&ticket.target>0)} onClick={()=>act('Adjust')}>Apply stop and target</button>
            <button disabled={!ledger.position} onClick={()=>act('Half')}>Close half</button>
            <button disabled={!ledger.position} onClick={()=>act('Close')}>Close position</button>
          </div>
          {ticketError && <p role="status">{ticketError}</p>}
          <p>Equity {num(ledger.equity)} · Realized {num(ledger.balance-initial)} · Unrealized {num(ledger.equity-ledger.balance)} USDT</p>
          <p>Fees {num(ledger.fees)} · Funding P&L {num(ledger.funding)} · Margin used {num(ledger.position?.margin||0)}</p>
          {estimate && <p>Initial margin {num(estimate.margin)} · Free after entry {num(estimate.free)} · Planned stop loss {num(estimate.planned)} · Estimated liquidation {num(estimate.liquidation)}</p>}
          <p>Modeled liquidation uses a flat maintenance assumption and one position. Cross collateral can be consumed. Options data is unavailable.</p>
        </details>}
      </div>
      <details open><summary>{mode==='strategy'?'Strategy trade timeline':'Practice order timeline'}</summary>
        {mode==='strategy' && <><p>Strategy realized P&amp;L through cursor <strong>{num(strategyTotals.pnl)} USDT</strong> ·
          {' '}{strategyTotals.opened} opened · {strategyTotals.closed} closed · {strategyTotals.skipped} skipped</p>
        {strategyTotals.opened===0 && <p>No strategy entries have filled through this candle. Sweeps and confirmations alone do not produce P&amp;L.</p>}</>}
        <table><thead><tr><th>IST</th><th>Source</th><th>Event</th><th>Price</th><th>P&amp;L (USDT)</th><th>Reason</th></tr></thead>
          <tbody>{(mode==='strategy'?shown.map(event=>({...event,source:'Strategy'})):ledger.events.map(event=>({...event,source:'Manual',reason:undefined,detail:undefined,stop:undefined,target:undefined,net_reward_per_unit:undefined,execution_type:undefined,execution_source:undefined,intended_entry:undefined,delay_ms:undefined,entry_slippage_bps:undefined})))
            .sort((a,b)=>a.time-b.time).slice(-40).reverse().map((event,index)=><tr key={index}>
              <td>{time(event.time)}</td><td>{event.source}</td><td>{event.kind}</td><td>{num(event.price)}</td>
              <td>{num(event.pnl)}</td><td>{event.execution_type
                ?`${event.execution_type} · ${event.execution_source} · Intended ${num(event.intended_entry)} · ${num(event.delay_ms)} ms · ${num(event.entry_slippage_bps)} bps slippage`
                :event.detail||event.reason||'—'}
                {event.kind==='Entry skipped' && event.net_reward_per_unit!=null && <small className="replay-skip-details">
                  Stop {num(event.stop)} · Target {num(event.target)} · Net reward per unit {num(event.net_reward_per_unit)} USDT
                </small>}
              </td></tr>)}</tbody></table>
      </details>
      {advanced && mode==='manual' && <details><summary>Historical leverage scenarios</summary>
        <p>Compare the manual order sequence through this cursor. Modeled single-position results use the selected cost and maintenance settings.</p>
        <button disabled={!actions.length || playing} onClick={()=>setScenarioRows(scenarioStudy(bars,cursor,actions,initial,tape.funding,cap))}>Compare saved order actions</button>
        {!!scenarioRows.length && <button onClick={()=>exportCsv('replay-leverage-scenarios.csv',scenarioRows)}>Export scenarios</button>}
        {!!scenarioRows.length && <table><thead><tr><th>Mode / reserve</th><th>Leverage</th><th>P&amp;L</th><th>Drawdown</th><th>Peak margin</th><th>Worst exit</th><th>Entries</th><th>Liquidations</th><th>Shortfalls</th><th>Fees</th><th>Funding P&amp;L</th></tr></thead>
          <tbody>{scenarioRows.map(row=><tr key={row.mode+row.reserve+':'+row.leverage}>
            <td>{row.mode} / {row.reserve}%</td><td>{row.leverage}×</td><td>{num(row.net)}</td><td>{num(row.drawdown)}</td><td>{num(row.utilization*100)}%</td><td>{num(row.worst)}</td><td>{row.entries}</td><td>{row.liquidations}</td><td>{row.shortfalls}</td><td>{num(row.fees)}</td><td>{num(row.funding)}</td>
          </tr>)}</tbody></table>}
      </details>}
      {advanced && mode==='manual' && estimate && <details><summary>Leverage and reserve feasibility at this candle</summary>
        <table><thead><tr><th>Mode</th><th>Reserve</th><th>Lowest feasible</th><th>Rejected leverage and reason</th></tr></thead>
          <tbody>{(['Isolated','Cross'] as const).flatMap(mode=>[50,60,70,80,90].map(reserve=>{
            const candidates=[1,2,3,5,10,15,20,25].filter(value=>value<=cap).map(leverage=>({
              leverage,...quote({...ticket,mode,reserve,leverage},ledger.equity,price!,ledger.dailyLoss)
            }))
            const feasible=candidates.find(candidate=>!candidate.reason)
            return <tr key={mode+reserve}><td>{mode}</td><td>{reserve}%</td><td>{feasible?feasible.leverage+'×':'Skip trade'}</td>
              <td>{candidates.filter(item=>item.reason).map(item=>item.leverage+'× '+item.reason).join(' · ')||'—'}</td></tr>
          }))}</tbody></table>
      </details>}
    </>}
    {advanced && mode==='strategy' && <details><summary>Walk-forward research</summary>
      <p>Candidate selection uses training net P&amp;L. The final holdout is evaluated separately and never changes the paper strategy.</p>
      <div className="fields">{(['train','test','embargo','holdout'] as const).map(key=>
        <label key={key}>{key} candles<input type="number" min={key==='embargo'?0:20} value={windows[key]} onChange={e=>setWindows({...windows,[key]:+e.target.value})}/></label>)}
        <label><input type="checkbox" checked={windows.expanding} onChange={e=>setWindows({...windows,expanding:e.target.checked})}/> Expanding training</label>
      </div>
      <button disabled={busy} onClick={()=>void load(true)}>Run walk-forward</button>
      {results && <><p>Experiment {results.id} · Fold P&amp;L {num(results.out_of_sample_pnl)} USDT</p>
        {results.selection_counts && <p>Training selections {Object.entries(results.selection_counts).map(([label,count])=>label+' '+count).join(' · ')}. Holdout difference from baseline {num(results.holdout_delta)} USDT.</p>}
        <table><thead><tr><th>Window</th><th>Start IST</th><th>Selected</th><th>Net P&amp;L</th><th>Baseline</th><th>Trades</th></tr></thead>
          <tbody>{[...results.folds,results.holdout].map((fold,index)=><tr key={fold.test_start}>
            <td>{index===results.folds.length?'Final holdout':index+1}</td><td>{time(fold.test_start)}</td>
            <td>{fold.selected}</td><td>{num(fold.evaluation.net_pnl)}</td><td>{num(fold.baseline_pnl)}</td><td>{fold.evaluation.closed_trades}</td>
          </tr>)}</tbody></table></>}
    </details>}
  </section>
}
