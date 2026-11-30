import {IstDateTime} from './IstDateTime'
import {istInput,istStamp} from './backtestTime'
import {type Session} from './Portfolios'
import {GoldReplay,displayBuckets,color as sessionColors,type HistoricalCandle,type VisualRun} from './GoldReplay'
import {EntryDiagnostics,type EntryAudit} from './EntryDiagnostics'
import {exportCsv} from './exportCsv'
import {EquityCurve} from './AnalysisControls'
import {useEffect, useRef, useState} from 'react'
import {CandlestickSeries, LineSeries, LineStyle, createChart, createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type Time, type UTCTimestamp} from 'lightweight-charts'

type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
type Settings = Record<string, string|number|boolean|null>
type Candle = HistoricalCandle
type Audit = EntryAudit & {id:string; session_id?:string; levels?:Profile; profile_available_at?:number;
  execution_policy?:string; entry_id?:string; trade_execution_cost?:number; vah?:number; val?:number; poc?:number; window?:{end:number}; signal_id?:string; time:number; kind:string; side?:number; pnl?:number; price?:number; fill?:number; fee?:number; slippage?:number; spread?:number; reason?:string; stop?:number; target?:number; quantity?:number; trade_pnl?:number}
type Profile = {val:number;vah:number;poc:number}
type SessionWindow = Session & {closed?:boolean;developing?:Profile; developing_at?:number; active?:boolean;previous_same?:{start:number;levels:Profile};
  previous_chronological?:{name:string;start:number;levels:Profile}}
type GoldState = {execution_mode:string; calendar:{sessions?:SessionWindow[];next_observation:number|null;next_profile:number|null;next_signal:number|null;next_close?:number|null;next_evaluation?:number|null;current_session:string;skipped:string|null;reference_markets?:{name:string;regular_hours:string;regular_window:boolean}[]}; market_availability:{status:string;reason:string};timeframe:string;interpretation:string;
  enabled:boolean; market_symbol:string|null; morning_side:number|null; config:Settings; effective_config:Settings; phase:string; local_time:string;
  levels:{side:number; val:number; vah:number; poc:number}|null; confirmation:string|null;
  account:{balance:number; position:{side:number; fill:number; quantity:number; stop:number; target:number; partial:boolean;session_id?:string;family?:string;costs?:{leverage?:number}}|null;
    estimated_margin?:number; entry_notional?:number; return_on_margin?:number; remaining_loss_at_stop?:number; unallocated_wallet_balance?:number; daily_locked?:boolean; daily:number; realized:number; unrealized:number; fees:number; spread:number; slippage:number; funding_pnl:number};
  pending_order?:{signal:{session_name:string;family:string;side:number};intended:number}|null;
  session_activity?:{session:string;family:string;candidates:number;confirmations:number;rejections:number;entries:number;
    targets:number;stops:number;early_exits:number;pnl:number}[];
  events:Audit[]; candles:Candle[]; heartbeat:number|null; last_market_update:number|null;
  context?:{direction:string; range:number; as_of:number}; error:string|null; websocket:boolean; status:string; service:string; funding_status:string; funding_unverified_minutes:number
}
type ReplayRun = {equity_curve:number[];weekday_pnl:Record<string,number>;rejected_signals:Record<string,number>;realized_r:number[];profile_method:string;
  events:Audit[]; sessions:Record<string,{net_pnl:number; trades:number; status:string}>;
  execution?:{confirmed:number;executed:number;rejected:number;expired:number;execution_rate:number|null;
    average_entry_deviation_bps:number|null;average_entry_slippage_bps:number|null;average_delay_ms:number|null};
  account?:{fees:number;funding_pnl:number}; candles:number; gaps:number; blocked:string|null; closed_trades:number; complete_profiles:number;
  win_rate:number|null; profit_factor:number|null; max_drawdown:number; net_pnl:number;
  expectancy:number|null; average_holding_minutes:number|null; max_consecutive_losses:number; ending_equity:number
}
type ReplayResult = {market_symbol:string; baseline:ReplayRun; candidate?:ReplayRun; funding_status:string; holdout:boolean; evaluation_start:number;
  candles?:HistoricalCandle[]; quality?:{available:number;expected:number}; startup?:number;
  walk_forward:{start:number;end:number;windows:{net_pnl:number;closed_trades:number;complete_profiles:number;blocked:string|null}[]}[]}

const number = (value?:number|null) => value == null ? '—' : value.toLocaleString(undefined,{maximumFractionDigits:5})
const timestamp = (value:number|null, zone:string) => value == null ? '—' : new Intl.DateTimeFormat(
  undefined,{dateStyle:'short',timeStyle:'medium',timeZone:zone}).format(value)
const utc = (ms:number) => (ms/1000) as UTCTimestamp

function GoldSessionStrip({sessions}:{sessions:SessionWindow[]}) {
  const [now,setNow]=useState(Date.now)
  useEffect(()=>{const timer=window.setInterval(()=>setNow(Date.now()),1000);return ()=>window.clearInterval(timer)},[])
  const time=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hour12:false})
  return <div className="gold-session-strip" aria-label="Gold sessions">{sessions.map(session=>{
    const minutes=Math.max(0,Math.ceil(((session.active?session.end:session.start)-now)/60000))
    const levels=session.levels??session.developing
    return <section key={session.id} className={session.active?'session-active':undefined} style={{borderTopColor:sessionColors[session.name]}}>
      <div className="gold-session-heading"><strong>{session.name}</strong><span>{session.closed?'Market closed':session.active?'Active':session.start>now?'Upcoming':'Completed'}</span></div>
      <div>{time.format(session.start)}–{time.format(session.end)} IST{minutes>0?' · '+Math.floor(minutes/60)+'h '+minutes%60+'m':''}</div>
      <div className="gold-profile-readout">
        <span>VAH {levels?levels.vah.toFixed(2):'—'}</span><span>POC {levels?levels.poc.toFixed(2):'—'}</span><span>VAL {levels?levels.val.toFixed(2):'—'}</span>
      </div>
      <div>{session.levels?'Finalized':session.developing?'Developing':'Profile unavailable'}
        {session.latest_signal&&' · '+session.latest_signal.family+' '+(session.latest_signal.side===1?'long':'short')}</div>
    </section>
  })}</div>
}

function GoldChart({data,zone,request,unified,highlighted}:{data:GoldState;zone:string;request:Request;unified:boolean;highlighted?:string}) {
  const host=useRef<HTMLDivElement>(null)
  const chartRef=useRef<IChartApi|null>(null)
  const series=useRef<ISeriesApi<'Candlestick'>|null>(null)
  const markers=useRef<ISeriesMarkersPluginApi<Time>|null>(null)
  const fitted=useRef(false)
  const [markerFilter,setMarkerFilter]=useState('Executed trades')
  const [familyFilter,setFamilyFilter]=useState('')
  const [activity,setActivity]=useState('Signals')
  const [profileMode,setProfileMode]=useState('active')
  const [visible,setVisible]=useState(Object.keys(sessionColors))
  const [width,setWidth]=useState(60000)
  const [historical,setHistorical]=useState<{candles:Candle[];events:Audit[]}|null>(null)
  const [past,setPast]=useState(false)
  const [developing,setDeveloping]=useState(false)
  const [previous,setPrevious]=useState(false)
  const [selected,setSelected]=useState<Audit>()
  const [related,setRelated]=useState<Audit[]>([])
  const detailRequest=useRef(0)
  const chartJump=useRef(0)
  const olderRequest=useRef<(range:{from:number}|null)=>void>(()=>{})
  const [chartError,setChartError]=useState('')
  const [loading,setLoading]=useState(false)
  const source=historical?.candles??data.candles
  const tape=unified&&width>60000?displayBuckets(source,width):source
  const events=historical?.events??data.events
  const windows=(data.calendar.sessions??[]).filter(session=>
    visible.includes(session.name)&&(profileMode==='active'||profileMode==='auto'?session.active:session.name===profileMode))
  const current=profileMode==='auto'?windows.slice(-1):windows
  const profilesRevision=JSON.stringify(current)
  const inspectMarker=useRef<(id:string)=>void>(()=>{})
  inspectMarker.current=id=>{const event=events.find(row=>row.id===id);if(event)inspect(event)}
  async function loadChart(end:number, append=false){
    setLoading(true);setChartError('')
    try {
      const page=await request<{candles:Candle[]}>('gold/unified/history/candles?end='+end)
      if(!page.candles.length)throw new Error('No candles are available for this interval.')
      const query='&start='+page.candles[0].start+'&end='+end
      const [signals,profiles]=await Promise.all([
        request<{events:Audit[]}>('gold/unified/history?limit=200'+query),
        request<{events:Audit[]}>('gold/unified/history?kind=Profile+frozen'+query),
      ])
      const next=[...new Map([...profiles.events,...signals.events].map(event=>[event.id,event])).values()]
      fitted.current=false
      setHistorical(old=>append?{candles:[...page.candles,...(old?.candles??data.candles)],
        events:[...next,...(old?.events??data.events)]}:{candles:page.candles,events:next})
      setPast(true)
    } catch(e){setChartError(String(e))}
    finally{setLoading(false)}
  }
  olderRequest.current=range=>{
    const first=source[0]?.start
    if(unified&&range&&range.from < -5&&!loading&&first!=null&&chartJump.current!==first){
      chartJump.current=first
      void loadChart(first,true)
    }
  }
  function inspect(event:Audit){
    setSelected(event);setRelated([]);fitted.current=false
    const requestId=++detailRequest.current
    if(unified)void request<Audit[]>('gold/unified/history/detail?id='+encodeURIComponent(event.id)).then(rows=>{
      if(detailRequest.current===requestId)setRelated(rows)
    }).catch(()=>{})

    if(event.time<(source[0]?.start??Infinity)||event.time>(source.at(-1)?.start??0)+60000)
      void loadChart(event.time+120*60000)
  }
  const position=data.account.position
  const chartRevision=[data.candles[0]?.start,data.candles.at(-1)?.start,data.events[0]?.id,
    data.levels?.val,data.levels?.vah,data.levels?.poc,position?.stop,position?.target].join(':')
  useEffect(()=>{
    if(!host.current)return
    const tickTime=new Intl.DateTimeFormat(undefined,{hour:'2-digit',minute:'2-digit',timeZone:zone})
    const chart=createChart(host.current,{autoSize:true,layout:{background:{color:'#111722'},textColor:'#aebbd0'},
      grid:{vertLines:{color:'#202a39'},horzLines:{color:'#202a39'}},
      localization:{timeFormatter:(time:Time)=>typeof time==='number'?timestamp(time*1000,zone):String(time)},
      timeScale:{timeVisible:true,tickMarkFormatter:(time:Time)=>typeof time==='number'?tickTime.format(time*1000):null}})
    chartRef.current=chart
    const candles=chart.addSeries(CandlestickSeries)
    series.current=candles
    markers.current=createSeriesMarkers(candles,[])
    chart.timeScale().subscribeVisibleLogicalRangeChange(range=>olderRequest.current(range))
    chart.subscribeClick(event=>{if(typeof event.hoveredObjectId==='string')inspectMarker.current(event.hoveredObjectId)})
    fitted.current=false
    return ()=>{chart.remove();chartRef.current=null;series.current=null;markers.current=null}
  },[zone])
  useEffect(()=>{
    const candles=series.current
    if(!candles || !markers.current)return
    candles.setData(tape.map(bar=>({...bar,time:utc(bar.start)})))
    const interval=unified?width:data.timeframe==='15m'?900_000:60_000
    const starts=new Set(tape.map(bar=>bar.start))
    const fills=['Entry','Stop','Target','Early exit','Manual close','Partial']
    const markerKinds=markerFilter==='Executed trades'?fills:markerFilter==='Rejected'?['Entry skipped','Expired','Entry expired']:
      [...fills,'Sweep','Candidate','Confirmed','Entry skipped','Entry pending','Expired','Entry expired']
    const plotted=events.flatMap(event=>{
      const start=event.kind==='Entry'&&event.time%interval!==0
        ?Math.floor(event.time/interval)*interval:Math.floor((event.time-1)/interval)*interval
      if(!starts.has(start)||!markerKinds.includes(event.kind)||(familyFilter && event.family!==familyFilter))return []
      const entry=event.kind==='Entry'
      const setup=event.family ? event.family+' '+(event.side===1?'long':'short') : ''
      const text=event.kind==='Confirmed'?setup+' confirmed':event.kind
      return [{id:event.id,time:utc(start),position:event.side===1?'belowBar' as const:'aboveBar' as const,
        shape:entry?(event.side===1?'arrowUp' as const:'arrowDown' as const):'circle' as const,
        color:entry?(event.side===1?'#56d6bb':'#e56d81'):event.kind==='Entry skipped'||event.kind==='Stop'?'#e56d81':'#eeb36b',text:entry||event.kind==='Stop'||event.kind==='Target'?text:undefined}]
    })
    markers.current.setMarkers(plotted.sort((a,b)=>a.time-b.time))
    const levels:[string,number|undefined,string][]=[
      ['VAH',(unified?undefined:data.levels?.vah),'#6cacf4'],['VAL',(unified?undefined:data.levels?.val),'#6cacf4'],['POC',(unified?undefined:data.levels?.poc),'#ffb55a'],
      ['Stop',(historical?undefined:data.account.position?.stop),'#e56d81'],['Target',(historical?undefined:data.account.position?.target),'#56d6bb'],
    ]
    const lines=levels.flatMap(([title,price,color])=>price==null?[]:[candles.createPriceLine({title,price,color})])
    const chart=chartRef.current
    const profileLines:ISeriesApi<'Line'>[]=[]
    function draw(name:string, profile:Profile, available:number, end:number, suffix='') {
      const bars=tape.filter(bar=>bar.start>=available&&bar.start<end)
      if(!chart||!visible.includes(name)||!bars.length)return
      for(const level of ['vah','poc','val'] as const){
        const line=chart.addSeries(LineSeries,{title:name+' '+level.toUpperCase()+' · '+new Intl.DateTimeFormat('en-IN',{timeZone:zone,day:'numeric',month:'short'}).format(available)+suffix,
          color:sessionColors[name]??'#9ba9c1',lineStyle:level==='poc'||suffix?LineStyle.Dashed:LineStyle.Solid,
          lineWidth:suffix===' (SIGNAL)'?3:1,pointMarkersVisible:bars.length===1,priceLineVisible:false})
        line.setData(bars.map(bar=>({time:utc(bar.start),value:profile[level]})))
        profileLines.push(line)
      }
    }
    if(unified&&!historical)for(const session of current){
      if(session.levels)draw(session.name,session.levels,session.freeze,session.end)
      if(developing&&session.developing&&session.developing_at!=null)
        draw(session.name,session.developing,session.developing_at,session.end,' (DEV)')
      if(previous&&session.previous_chronological?.levels)
        draw(session.previous_chronological.name,session.previous_chronological.levels,session.start,session.end,' (PRIOR)')
    }
    if(unified&&past)for(const event of events){
      if(event.kind!=='Profile frozen'||event.vah==null||event.poc==null||event.val==null||!event.window)continue
      const name=event.session_name??event.session_id?.split(':')[0]
      const invalid=events.find(row=>row.kind==='Profile invalidated'&&row.session_id===event.session_id&&row.time>=event.time)
      if(name&&(historical||!current.some(session=>session.id===event.session_id)))
        draw(name,{vah:event.vah,poc:event.poc,val:event.val},event.time,Math.min(event.window.end,invalid?.time??event.window.end))
    }
    if(unified&&selected?.levels&&selected.session_name){
      const available=selected.profile_available_at??events.find(event=>event.kind==='Profile frozen'&&event.session_id===selected.session_id)?.time
        ??data.calendar.sessions?.find(session=>session.id===selected.session_id)?.freeze
      if(available!=null)draw(selected.session_name,selected.levels,available,selected.time+interval,' (SIGNAL)')
    }
    if(!fitted.current && tape.length){
      const near=selected?tape.findIndex(bar=>bar.start+interval>=selected.time):-1
      chart?.timeScale().setVisibleLogicalRange(near>=0?{from:Math.max(0,near-40),to:near+40}:
        {from:Math.max(0,tape.length-90),to:tape.length+4})
      fitted.current=true
    }
    return ()=>{if(series.current===candles){
      lines.forEach(line=>candles.removePriceLine(line))
      profileLines.forEach(line=>chart?.removeSeries(line))
    }}
  },[chartRevision,zone,width,profilesRevision,visible,previous,past,developing,historical,selected,profileMode,markerFilter,familyFilter])
  return <>
    {unified&&<div className="gold-chart-toolbar">
      <strong>{data.market_symbol??String(data.effective_config.symbol)}</strong>
      <span className="gold-last-price">{number(tape.at(-1)?.close)}</span>
      <div className="gold-timeframes" role="group" aria-label="Chart timeframe">
        {[1,5,15,60].map(value=><button key={value} aria-pressed={width===value*60000}
          onClick={()=>{setWidth(value*60000);fitted.current=false}}>{value===60?'1h':value+'m'}</button>)}
      </div>
      <details className="gold-overlay-menu"><summary>Overlays</summary><div className="actions">
        <label>Profiles <select value={profileMode} onChange={e=>setProfileMode(e.target.value)}>
          <option value="active">All active sessions</option><option value="auto">Auto</option>
          {Object.keys(sessionColors).map(name=><option key={name}>{name}</option>)}</select></label>
        {Object.entries(sessionColors).map(([name,color])=><label key={name} style={{color}}>
          <input type="checkbox" checked={visible.includes(name)} onChange={()=>setVisible(old=>old.includes(name)?old.filter(value=>value!==name):[...old,name])}/>{name}</label>)}
        <label><input type="checkbox" checked={previous} onChange={e=>setPrevious(e.target.checked)}/>Previous sessions</label>
        <label><input type="checkbox" checked={past} onChange={e=>setPast(e.target.checked)}/>Historical profiles</label>
        <label><input type="checkbox" checked={developing} onChange={e=>setDeveloping(e.target.checked)}/>Developing profiles</label>
        <label>Markers <select value={markerFilter} onChange={e=>setMarkerFilter(e.target.value)}>
          {['Executed trades','All events','Rejected'].map(item=><option key={item}>{item}</option>)}</select></label>
        <label>Setup <select value={familyFilter} onChange={e=>setFamilyFilter(e.target.value)}>
          <option value="">All setups</option><option value="breakout">Breakout</option><option value="reversal">Reversal</option></select></label>
        <button disabled={loading||!source.length} onClick={()=>void loadChart(source[0].start,true)}>Load older candles</button>
      </div></details>
      {historical&&<button onClick={()=>{setHistorical(null);setSelected(undefined);fitted.current=false}}>Return to live</button>}
    </div>}
    {chartError&&<p role="alert">{chartError}</p>}
    <div className="chart" ref={host} aria-label="Gold candles and session price levels"/>
    {selected&&<><p>{selected.session_name} · {selected.session_id} · {selected.kind} · {timestamp(selected.time,zone)}</p>
      {selected.levels&&<p>Original profile · VAH {number(selected.levels.vah)} · POC {number(selected.levels.poc)} · VAL {number(selected.levels.val)}</p>}
      {selected.execution_policy&&<p>Policy {selected.execution_policy}</p>}
      <EntryDiagnostics event={related.find(row=>row.signal_id===selected.signal_id&&row.kind==='Entry skipped')??selected}/>
      {related.length>1&&<ul>{related.map(row=><li key={row.id}>{timestamp(row.time,zone)} · {row.kind}
        {row.fill!=null&&' · Fill '+number(row.fill)}{row.trade_pnl!=null&&' · Net P&L '+number(row.trade_pnl)+' USDT'}
        {row.trade_execution_cost!=null&&' · Simulated execution costs '+number(row.trade_execution_cost)+' USDT'}
        {row.reason&&' · '+row.reason}</li>)}</ul>}</>}
    {unified&&<div className="gold-activity">
      <div className="terminal-tabs" role="group" aria-label="Gold activity">
        {['Signals','Executions','Rejected','Saved history'].map(item=><button key={item} aria-pressed={item===activity}
          onClick={()=>setActivity(item)}>{item}</button>)}
      </div>
      {activity==='Saved history'?<GoldHistory request={request} zone={zone} inspect={inspect} open/>:
        <AuditTable zone={zone} highlighted={highlighted} inspect={inspect} events={data.events.filter(event=>activity==='Signals'
          ? ['Candidate','Confirmed','Entry pending','Expired'].includes(event.kind)
          :activity==='Rejected'?['Entry skipped','Entry expired','Expired'].includes(event.kind)
          :['Entry','Stop','Target','Early exit','Manual close','Partial'].includes(event.kind))}/>}
    </div>}
  </>

}

function GoldHistory({request,zone,inspect,open}:{request:Request;zone:string;inspect:(event:Audit)=>void;open?:boolean}) {
  const [range,setRange]=useState('today')
  const [dates,setDates]=useState({start:'',end:''})
  const [filters,setFilters]=useState({session:'',family:'',side:'',kind:'',policy:''})
  const [rows,setRows]=useState<Audit[]>([])
  const [next,setNext]=useState<number|null>(null)
  const [search,setSearch]=useState('')
  const [status,setStatus]=useState('')
  const [busy,setBusy]=useState(false)
  async function load(append=false){
    setBusy(true);setStatus('')
    try{
      const params=new URLSearchParams(append?search:undefined)
      if(!append){
        const midnight=Math.floor((Date.now()+19_800_000)/86_400_000)*86_400_000-19_800_000
        if(range==='custom'){
          const from=istStamp(dates.start), to=istStamp(dates.end)
          if(!Number.isFinite(from)||!Number.isFinite(to)||from>=to)throw new Error('Choose a valid custom IST date range.')
          params.set('start',String(from));params.set('end',String(to))
        }else if(range!=='all'){
          const days=range==='yesterday'?1:range==='7'?6:range==='30'?29:0
          params.set('start',String(midnight-days*86_400_000))
          if(range==='yesterday')params.set('end',String(midnight))
        }
        for(const [key,value] of Object.entries(filters))if(value)params.set(key,value)
        setSearch(params.toString())
      }
      if(append&&next!=null)params.set('before',String(next))
      const page=await request<{events:Audit[];next_before:number|null}>('gold/unified/history?'+params)
      setRows(old=>append?[...old,...page.events]:page.events)
      setNext(page.next_before)
      if(!page.events.length)setStatus('No saved events match these filters.')
    }catch(e){setStatus(String(e))}
    finally{setBusy(false)}
  }
  return <details open={open}><summary>Saved Gold paper history</summary>
    <div className="actions">
      <label>Date range <select value={range} onChange={e=>setRange(e.target.value)}>
        {Object.entries({today:'Today',yesterday:'Yesterday',7:'Last 7 days',30:'Last 30 days',all:'All available history',custom:'Custom range'}).map(([key,label])=>
          <option key={key} value={key}>{label}</option>)}</select></label>
      {range==='custom'&&(['start','end'] as const).map(key=><label key={key}>{key} (IST)
        <input type="datetime-local" value={dates[key]} onChange={e=>setDates({...dates,[key]:e.target.value})}/></label>)}
      {(Object.entries({session:Object.keys(sessionColors),family:['breakout','reversal'],side:['1','-1'],
        kind:['Candidate','Confirmed','Entry skipped','Entry pending','Entry expired','Entry','Stop','Target','Early exit','Profile frozen'],
        policy:['LEGACY','LIMIT','MARKET','SMART_HYBRID']}) as [keyof typeof filters,string[]][]).map(([key,choices])=>
        <label key={key}>{key} <select value={filters[key]} onChange={e=>setFilters({...filters,[key]:e.target.value})}>
          <option value="">All</option>{choices.map(value=><option key={value} value={value}>
            {key==='side'?(value==='1'?'Long':'Short'):value}</option>)}</select></label>)}
      <button disabled={busy} onClick={()=>void load()}>Search saved events</button>
    </div>
    <p>Recorded paper events. Older records may lack policy or reference profile details.</p>
    {status&&<p role="status">{status}</p>}
    {rows.length>0&&<div className="table-wrap"><table>
      <thead><tr>{['Time (IST)','Session','Setup','Status','Reason'].map(label=><th key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(row=><tr key={row.id}><td><button onClick={()=>inspect(row)}>{timestamp(row.time,zone)}</button></td>
        <td>{row.session_name??row.session_id?.split(':')[0]??'—'}</td><td>{row.family} {row.side===1?'Long':row.side===-1?'Short':''}</td>
        <td>{row.kind}</td><td>{row.reason??'—'}</td></tr>)}</tbody></table></div>}
    {next!=null&&<button disabled={busy} onClick={()=>void load(true)}>Load older events</button>}
  </details>
}

function AuditTable({events,zone,highlighted,inspect}:{events:Audit[];zone:string;highlighted?:string;inspect?:(event:Audit)=>void}) {
  const [selected,setSelected]=useState<Audit>()
  const [descending,setDescending]=useState(true)
  if(!events.length)return <p className="gold-empty">No events in this view.</p>
  return <>{selected&&<EntryDiagnostics event={selected}/>}<div className="table-wrap gold-tape"><table><thead><tr>
    {['Time (IST)','Session','Setup / side','Status','Proposed','Fill','SL','TP','Gross R','Net R','Net P&L','Reason'].map(label=><th key={label}>{label==='Time (IST)'?<button
      onClick={()=>setDescending(!descending)}>{label} {descending?'↓':'↑'}</button>:label}</th>)}
  </tr></thead><tbody>{[...events].sort((a,b)=>descending?b.time-a.time:a.time-b.time).map(event=><tr key={event.id} className={highlighted===event.id?'notification-highlight':undefined}>
    <td><button onClick={()=>inspect?inspect(event):setSelected(event)}>{timestamp(event.time,zone)}</button></td>
    <td>{event.session_name??event.session_id?.split(':')[0]??'—'}</td>
    <td>{event.family} <span className={event.side===1?'green':event.side===-1?'red':undefined}>{event.side===1?'Long':event.side===-1?'Short':''}</span></td>
    <td>{event.kind}</td><td>{number(event.diagnostics?.intended_entry??event.price)}</td><td>{number(event.fill)}</td>
    <td>{number(event.stop??event.diagnostics?.stop)}</td><td>{number(event.target??event.diagnostics?.target)}</td>
    <td>{number(event.diagnostics?.gross_rr)}</td><td>{number(event.diagnostics?.net_rr)}</td>
    <td>{number(event.trade_pnl)}</td><td>{event.reason??'—'}</td>
  </tr>)}</tbody></table></div></>
}

function ReplayDetails({run,title,zone}:{run:ReplayRun;title:string;zone:string}) {
  const stats = {
    'Candles':run.candles,'Data gaps':run.gaps,'Complete profiles':run.complete_profiles,
    'Closed trades':run.closed_trades,'Win rate (%)':run.win_rate==null?null:run.win_rate*100,
    'Profit factor':run.profit_factor,'Max drawdown':run.max_drawdown,'Net realized P&L':run.net_pnl,
    'Ending equity':run.ending_equity,'Average hold (min)':run.average_holding_minutes,'Expectancy':run.expectancy,'Consecutive losses':run.max_consecutive_losses,
  }
  return <section><h3>{title}</h3>
    {run.blocked && <p role="status">{run.blocked}</p>}
    <dl className="levels">{Object.entries(stats).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{number(value)}</dd></div>)}</dl>
    <div className="table-wrap"><table><thead><tr><th>Session</th><th>Coverage</th><th>Closed trades</th><th>Net P&L</th></tr></thead>
      <tbody>{Object.entries(run.sessions).map(([day,row])=><tr key={day}><td>{day}</td><td>{row.status}</td>
        <td>{row.trades}</td><td>{number(row.net_pnl)}</td></tr>)}</tbody></table></div>
    <p>{run.profile_method}</p>
    <EquityCurve values={run.equity_curve}/>
    <details><summary>Weekday P&L, rejected signals and realized R</summary>
      <dl className="levels">{Object.entries(run.weekday_pnl).map(([label,pnl])=>
        <div key={label}><dt>{label}</dt><dd>{number(pnl)}</dd></div>)}</dl>
      <ul>{Object.entries(run.rejected_signals).map(([reason,count])=><li key={reason}>{reason} · {count}</li>)}</ul>
      <p>{run.realized_r.length ? run.realized_r.map(value=>number(value)+' R').join(' · ') : 'No closed trades with measured risk.'}</p>
    </details>
    <button disabled={!run.events.length} onClick={()=>exportCsv(title.toLowerCase().replaceAll(' ','-')+'.csv',run.events)}>Export execution audit</button>
    <details><summary>Execution audit</summary><AuditTable events={run.events} zone={zone}/></details>
  </section>
}

const labels:Record<string,string> = {
  value_area:'Value area fraction', trend_bps:'Morning trend threshold (bps)', atr_buffer:'Stop buffer (ATR)',
  risk_fraction:'Risk fraction per trade', daily_loss_fraction:'Daily loss fraction', partial_fraction:'Partial exit fraction (0 disables)',
  trailing_atr:'Trailing stop distance (ATR, 0 disables)', signal_end:'Last eligible minute boundary',
}

const goldSettingSections:Record<string,string[]> = {
  'Trading account':['starting_balance','leverage'],
  'Position sizing':['margin_fraction','max_margin_usdt','risk_fraction'],
  'Execution':['breakout_execution','reversal_execution','fee_bps','spread_bps','slippage_bps',
    'max_entry_deviation_bps','max_entry_atr','max_entry_spread_bps','max_entry_slippage_bps','max_entry_age_ms','quote_age_ms'],
  'Risk management':['min_reward_risk','daily_loss_fraction','max_drawdown','max_trades','loss_streak_limit','loss_cooldown_minutes','break_even_r'],
  'Strategy confirmation':['confirmation_minutes','signal_family','session_filter','target_r','atr_period','atr_buffer'],
  'Volume profile':['profile_mode','value_area','profile_variant','tick'],
  'Position management':['partial_fraction','trailing_atr'],
}

export function GoldSession({request,view,variant,advanced,highlightedEvent}:{request:Request;view:'Workspace'|'Strategy'|'Replay';variant:'asian'|'ny'|'unified';advanced:boolean;highlightedEvent?:string}) {
  const isNY=variant==='ny'
  const unified=variant==='unified'
  const endpoint=unified?'gold/unified':isNY?'gold/ny':'gold'
  const title=unified?'Unified Gold Trading Engine':isNY?'Gold New York Breakout':'Gold Asian Reversal'
  const [data,setData]=useState<GoldState|null>(null)
  const [draft,setDraft]=useState<Settings|null>(null)
  const [error,setError]=useState('')
  const [pollError,setPollError]=useState('')
  const [busy,setBusy]=useState(false)
  const [workspaceSettings,setWorkspaceSettings]=useState(false)
  const [settingsSection,setSettingsSection]=useState("Trading account")
  const currentMinute=Math.floor(Date.now()/60_000)*60_000
  const [capital,setCapital]=useState(1000)
  const [session,setSession]=useState('all')
  const [family,setFamily]=useState('both')
  const [entryPolicy,setEntryPolicy]=useState('SMART_HYBRID')
  const [confirmationMinutes,setConfirmationMinutes]=useState('')
  const [range,setRange]=useState({start:istInput(currentMinute-7*86_400_000),end:istInput(currentMinute),candidateStart:isNY?'09:30':'05:15',candidateEnd:isNY?'11:00':'05:30',compare:true,holdout:false,variants:isNY})
  const [replay,setReplay]=useState<ReplayResult|null>(null)
  useEffect(()=>{
    if(busy)return
    const controller=new AbortController()
    let timer:number
    const refresh=async()=>{
      try {
        const result=await request<GoldState>(endpoint,'GET',undefined,controller.signal)
        if(!controller.signal.aborted){setData(result);setPollError('')}
      } catch(e) {
        if(!controller.signal.aborted)setPollError(String(e))
      }
      if(!controller.signal.aborted && view!=='Replay')timer=window.setTimeout(refresh,5000)
    }
    void refresh()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,endpoint,busy,view])
  async function save(config:Settings,enabled:boolean) {
    setBusy(true);setError('')
    try {setData(await request<GoldState>(endpoint,'PUT',{config,enabled}));setDraft(null)}
    catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  async function runReplay() {
    setBusy(true);setError('');setReplay(null)
    const query=new URLSearchParams({
      start:String(istStamp(range.start)),end:String(istStamp(range.end)),holdout:String(range.holdout),
    })
    if(unified){query.set('capital',String(capital));query.set('session',session);query.set('family',family);if(entryPolicy)query.set('entry_policy',entryPolicy);if(confirmationMinutes)query.set('confirmation_minutes',confirmationMinutes)}
    if(isNY && range.variants)query.set('compare_variants','true')
    else if(!unified && range.compare){
      query.set('candidate_profile_start',range.candidateStart)
      query.set('candidate_profile_end',range.candidateEnd)
    }
    try {setReplay(await request<ReplayResult>(endpoint+'/replay?'+query))}
    catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  if(!data)return <p role="status">{pollError || 'Loading Gold session…'}</p>
  const settings=draft ?? data.config
  const zone=unified?'Asia/Kolkata':String(data.effective_config.timezone)
  const position=data.account.position
  const canStart=!data.enabled || data.status==='Worker stopped'
  return <section className={view==='Workspace'?'gold-desk':'panel settings gold-wide'}>
    {view!=='Workspace'&&<h2>{view==='Replay'?title+' backtest':title}</h2>}
    {error && <p role="alert">{error}</p>}
    {pollError && <p role="status">{pollError}</p>}
    {view==='Workspace' && <>
      <div className="gold-desk-title">
        <span className={data.enabled?'gold-runtime online':'gold-runtime'}>{data.status}</span>
        <span>Paper · {String(data.effective_config.leverage)}× leverage</span>
        <button disabled={busy || data.status==='Emergency stop'} onClick={()=>void save(data.config,canStart)}>
          {canStart?'Start paper trading':'Pause paper trading'}
        </button>
        <button aria-expanded={workspaceSettings} onClick={()=>setWorkspaceSettings(!workspaceSettings)}>Strategy settings</button>
      </div>
      <div className="gold-summary">{Object.entries({
        'Wallet (USDT)':data.account.balance,'Available (USDT)':data.account.unallocated_wallet_balance,
        'Margin used (USDT)':data.account.estimated_margin,'Net P&L (USDT)':data.account.realized+data.account.unrealized,
      }).map(([label,value])=><div key={label}><span>{label}</span><strong className={label.startsWith('Net')&&value?(value>0?'green':'red'):undefined}>
        {value==null?'—':value.toFixed(2)}</strong></div>)}</div>
      <GoldSessionStrip sessions={data.calendar.sessions??[]}/>
      {data.error&&<p role="status">{data.error}</p>}
      {data.account.daily_locked&&<p role="status">Daily loss lockout active until the next UTC trading day</p>}
      <div className="gold-desk-grid">
        <section className="gold-chart-panel"><GoldChart data={data} zone={zone} request={request} unified={unified} highlighted={highlightedEvent}/></section>
        <div className="gold-inspector" aria-label="Gold inspector">
          <section><h3>Active position</h3>{position?<dl>
            <dt>Side</dt><dd className={position.side===1?'green':'red'}>{position.side===1?'Long':'Short'}</dd>
            <dt>Session</dt><dd>{position.session_id?.split(':')[0]??'—'}</dd>
            <dt>Setup</dt><dd>{position.family??'—'}</dd>
            <dt>Average entry</dt><dd>{number(position.fill)}</dd>
            <dt>Last completed price</dt><dd>{number(data.candles.at(-1)?.close)}</dd>
            <dt>Leverage</dt><dd>{position.costs?.leverage==null?'—':position.costs.leverage+'×'}</dd>
            <dt>Notional / margin</dt><dd>{number(data.account.entry_notional)} / {number(data.account.estimated_margin)}</dd>
            <dt>Unrealized P&L</dt><dd>{number(data.account.unrealized)} USDT</dd>
            <dt>Return on margin</dt><dd>{data.account.return_on_margin==null?'—':number(data.account.return_on_margin*100)+'%'}</dd>
            <dt>SL / TP</dt><dd>{number(position.stop)} / {number(position.target)}</dd>
            <dt>Loss at stop (est.)</dt><dd>{number(data.account.remaining_loss_at_stop)} USDT</dd>
          </dl>:<p>No open paper position.</p>}</section>
          <section><h3>Pending entry</h3><p>{data.pending_order
            ? [data.pending_order.signal.session_name,data.pending_order.signal.family,number(data.pending_order.intended)].join(' · ')
            : 'No pending orders.'}</p></section>
          <section><h3>Next evaluation</h3><p>{timestamp(data.calendar.next_evaluation??data.calendar.next_signal,zone)}</p>
            <p>{data.market_availability.status}</p></section>
          <section><h3>Recent activity</h3>{data.events.filter(event=>['Confirmed','Entry skipped','Entry','Stop','Target','Early exit'].includes(event.kind))
            .slice(0,4).map(event=><p key={event.id}>{timestamp(event.time,zone)} · {event.session_name??'Gold'} · {event.kind}</p>)}
            {!data.events.some(event=>['Confirmed','Entry skipped','Entry','Stop','Target','Early exit'].includes(event.kind))&&<p>No recent execution activity.</p>}
          </section>
        </div>
      </div>
    </>}
    {(view==='Strategy'||(view==='Workspace' && workspaceSettings)) && <dialog open className="strategy-drawer" aria-label="Gold strategy settings">
      {view==='Workspace'&&<button onClick={()=>setWorkspaceSettings(false)}>Close settings</button>}
      <p>Try Smart Hybrid in paper replay to compare protected market fills and cost-viable limits. Saved Gold policies take effect at the next UTC trading day after any open position closes.</p>
      <div className="terminal-tabs" role="group" aria-label="Gold settings categories">
        {[...Object.keys(goldSettingSections),'Advanced'].map(group=><button key={group}
          aria-pressed={settingsSection===group} onClick={()=>setSettingsSection(group)}>{group}</button>)}
      </div>
      <div className="fields">{Object.entries(settings).filter(([key])=>!unified || !['sessions','news_blackouts','symbol','timezone','observation_start','profile_start','profile_end','signal_end','trend_bps','allow_same_candle','confirmation_closes'].includes(key)).filter(([key])=>!isNY || !['trend_bps','allow_same_candle','confirmation_closes','atr_buffer'].includes(key)).filter(([key])=>settingsSection==='Advanced'? !Object.values(goldSettingSections).some(items=>items.includes(key)):goldSettingSections[settingsSection]?.includes(key)).map(([key,value])=><label key={key}>{labels[key] ?? key.replaceAll('_',' ')}
        {key==='max_margin_usdt'?<input type="number" min="0.01" step="any" value={value===null?'':String(value)}
          onChange={e=>setDraft({...settings,[key]:e.target.value===''?null:e.target.valueAsNumber})}/>
        :key==='confirmation_minutes'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:Number(e.target.value)})}>
          {[1,5,15].map(minutes=><option key={minutes} value={minutes}>{minutes} min</option>)}
        </select>:key.endsWith('_execution')?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          {['LEGACY','LIMIT','MARKET','SMART_HYBRID'].map(policy=><option key={policy}>{policy}</option>)}
        </select>:key==='profile_variant'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="opening_range">Completed opening range</option><option value="previous_session">Previous completed session</option>
        </select>:key==='profile_mode'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="ohlcv_estimated">OHLCV estimated</option><option value="trade_level">Require complete trades</option>
        </select>:typeof value==='boolean'?<input type="checkbox" checked={value} onChange={e=>setDraft({...settings,[key]:e.target.checked})}/>
          :<input type={typeof value==='number'?'number':['observation_start','profile_start','profile_end','signal_end'].includes(key)?'time':'text'}
            step={typeof value==='number'?'any':undefined} value={value??''} onChange={e=>setDraft({...settings,[key]:typeof value==='number'?e.target.valueAsNumber:e.target.value})}/>}
      </label>)}</div>
      <button disabled={busy || !draft} onClick={()=>void save(settings,data.enabled)}>Save Gold settings</button>
    </dialog>}
    {view==='Replay' && <>
      <div className="fields backtest-fields">
        {unified&&<><label>Instrument<input value="NCCOGOLD2USD-USDT" readOnly/></label>
          <label>Initial wallet (USDT)<input type="number" min="1" value={capital} onChange={event=>setCapital(+event.target.value)}/></label>
          <label>Session<select value={session} onChange={event=>setSession(event.target.value)}>{['all','Sydney','Tokyo','London','New York'].map(name=>
            <option key={name} value={name}>{name==='all'?'All sessions':name}</option>)}</select></label>
          <label>Setup<select value={family} onChange={event=>setFamily(event.target.value)}>
            <option value="both">Both</option><option value="breakout">Breakout only</option><option value="reversal">Reversal only</option>
          </select></label></>}
        {(['start','end'] as const).map(key=>unified?<label key={key}>{key} (IST)
          <input type="datetime-local" value={range[key]} onChange={event=>setRange({...range,[key]:event.target.value})}/></label>:
          <IstDateTime key={key} label={key==='start'?'Start':'End'} value={range[key]} onChange={value=>setRange({...range,[key]:value})}/>)}
        {!unified && <label>Compare candidate window<input type="checkbox" checked={range.compare} onChange={e=>setRange({...range,compare:e.target.checked})}/></label>}

        {isNY && <label>Compare opening range and previous session<input type="checkbox" checked={range.variants}
          onChange={e=>setRange({...range,variants:e.target.checked})}/></label>}
        {!unified && range.compare && !range.variants && <>
          <label>Candidate profile start<input type="time" value={range.candidateStart} onChange={e=>setRange({...range,candidateStart:e.target.value})}/></label>
          <label>Candidate profile end<input type="time" value={range.candidateEnd} onChange={e=>setRange({...range,candidateEnd:e.target.value})}/></label>
        </>}
      </div>
      <div className="actions"><button onClick={()=>setRange({...range,start:istInput(currentMinute-7*86_400_000),end:istInput(currentMinute)})}>Last 7 days</button>
        <button disabled title="The current history request is limited to seven days">Last 30 days</button>
        <button disabled title="The current history request is limited to seven days">Last 90 days</button>
      </div>
      {unified&&<label>Backtest execution policy <select value={entryPolicy} onChange={event=>setEntryPolicy(event.target.value)}>
        <option value="">Saved strategy policies</option>{['LEGACY','LIMIT','MARKET','SMART_HYBRID'].map(policy=><option key={policy}>{policy}</option>)}
      </select></label>}
      <details><summary>Advanced validation</summary>
        {unified&&<label>Follow-through confirmation <select value={confirmationMinutes} onChange={event=>setConfirmationMinutes(event.target.value)}>
          <option value="">Saved strategy setting</option>
          {[1,5,15].map(minutes=><option key={minutes} value={minutes}>{minutes} min</option>)}
        </select></label>}
        <label><input type="checkbox" checked={range.holdout} onChange={e=>setRange({...range,holdout:e.target.checked})}/>
          Evaluate from the final third of complete {unified?'UTC days':'strategy windows'}</label>
        <p>Runs saved parameters on the tail of the range. Earlier data is excluded from the evaluated run, and no parameters are fitted.</p>
      </details>
      <button disabled={busy || !range.start || !range.end} onClick={()=>void runReplay()}>{busy?'Loading historical minutes…':'Run backtest'}</button>
      {replay && unified && replay.candles && <><p>{replay.quality?.available}/{replay.quality?.expected} completed minute candles · {replay.funding_status} · {replay.baseline.profile_method}</p>
        <GoldReplay rows={replay.candles} run={replay.baseline as ReplayRun & VisualRun} market={replay.market_symbol} cutoff={replay.evaluation_start} initialEquity={replay.baseline.equity_curve[0]}
          summary={{'Initial equity (USDT)':number(replay.baseline.equity_curve[0]),'Ending equity (USDT)':number(replay.baseline.ending_equity),
            'Net realized P&L (USDT)':number(replay.baseline.net_pnl),
            'Net equity return':((replay.baseline.ending_equity/replay.baseline.equity_curve[0]-1)*100).toFixed(2)+'%',
            'Fees (USDT)':number(replay.baseline.account?.fees),'Funding (USDT)':number(replay.baseline.account?.funding_pnl),
            'Closed trades':number(replay.baseline.closed_trades),
            'Confirmed signals':number(replay.baseline.execution?.confirmed),'Executed signals':number(replay.baseline.execution?.executed),
            'Expired entries':number(replay.baseline.execution?.expired),'Rejected entries':number(replay.baseline.execution?.rejected),
            'Execution rate':replay.baseline.execution?.execution_rate==null?'—':(replay.baseline.execution.execution_rate*100).toFixed(2)+'%',
            'Average entry deviation (bps)':number(replay.baseline.execution?.average_entry_deviation_bps),
            'Average modeled slippage (bps)':number(replay.baseline.execution?.average_entry_slippage_bps),
            'Average modeled delay (ms)':number(replay.baseline.execution?.average_delay_ms),
            'Win rate':replay.baseline.win_rate==null?'—':(replay.baseline.win_rate*100).toFixed(2)+'%',
            'Profit factor':number(replay.baseline.profit_factor),'Expectancy (USDT)':number(replay.baseline.expectancy),
            'Max drawdown (USDT)':number(replay.baseline.max_drawdown),'Consecutive losses':number(replay.baseline.max_consecutive_losses),
            'Sample size':replay.baseline.closed_trades<30?'Fewer than 30 closed trades':'30 or more closed trades'}}/>
      </>}
      {replay && !unified && <><p>{replay.market_symbol} · {replay.funding_status}</p><ReplayDetails title={isNY && range.variants?'Completed opening range':'Saved window'} run={replay.baseline} zone={zone}/>
        {replay.holdout && <p>Holdout from {timestamp(replay.evaluation_start,zone)}</p>}
        {replay.walk_forward.length>0 && <details>
          <summary>Fixed-window chronological folds</summary>
          <div className="table-wrap"><table><thead><tr><th>Session start</th><th>Window</th><th>Complete profiles</th><th>Closed trades</th><th>Net P&L</th></tr></thead>
            <tbody>{replay.walk_forward.flatMap(fold=>fold.windows.map((row,index)=><tr key={fold.start+':'+index}>
              <td>{timestamp(fold.start,zone)}</td><td>{index?'Candidate':'Saved'}</td>
              <td>{row.blocked?'Blocked':row.complete_profiles}</td><td>{row.closed_trades}</td><td>{number(row.net_pnl)}</td>
            </tr>))}</tbody></table></div>
        </details>}
        {replay.candidate && <ReplayDetails title={isNY && range.variants?'Previous completed session':'Candidate window'} run={replay.candidate} zone={zone}/>}</>}
    </>}
  </section>
}
