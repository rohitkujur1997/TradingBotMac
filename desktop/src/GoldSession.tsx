import {IstDateTime} from './IstDateTime'
import {istInput,istStamp} from './backtestTime'
import {SessionMonitor,type Session} from './Portfolios'
import {GoldReplay,type HistoricalCandle,type VisualRun} from './GoldReplay'
import {EntryDiagnostics,type EntryAudit} from './EntryDiagnostics'
import {exportCsv} from './exportCsv'
import {EquityCurve} from './AnalysisControls'
import {useEffect, useRef, useState} from 'react'
import {CandlestickSeries, createChart, createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type Time, type UTCTimestamp} from 'lightweight-charts'

type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
type Settings = Record<string, string|number|boolean>
type Candle = {start:number;interval:number; open:number; high:number; low:number; close:number}
type Audit = EntryAudit & {id:string; signal_id?:string; time:number; kind:string; side?:number; pnl?:number; price?:number; fill?:number; fee?:number; slippage?:number; spread?:number; reason?:string; stop?:number; target?:number; quantity?:number; trade_pnl?:number}
type Profile = {val:number;vah:number;poc:number}
type SessionWindow = Session & {developing?:Profile;previous_same?:{start:number;levels:Profile};
  previous_chronological?:{name:string;start:number;levels:Profile}}
type GoldState = {execution_mode:string; calendar:{sessions?:SessionWindow[];next_observation:number|null;next_profile:number|null;next_signal:number|null;current_session:string;skipped:string|null;reference_markets?:{name:string;regular_hours:string;regular_window:boolean}[]}; market_availability:{status:string;reason:string};timeframe:string;interpretation:string;
  enabled:boolean; market_symbol:string|null; morning_side:number|null; config:Settings; effective_config:Settings; phase:string; local_time:string;
  levels:{side:number; val:number; vah:number; poc:number}|null; confirmation:string|null;
  account:{balance:number; position:{side:number; fill:number; quantity:number; stop:number; target:number; partial:boolean;session_id?:string}|null;
    estimated_margin?:number; daily_locked?:boolean; daily:number; realized:number; unrealized:number; fees:number; spread:number; slippage:number; funding_pnl:number};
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

function GoldChart({data,zone}:{data:GoldState;zone:string}) {
  const host=useRef<HTMLDivElement>(null)
  const chartRef=useRef<IChartApi|null>(null)
  const series=useRef<ISeriesApi<'Candlestick'>|null>(null)
  const markers=useRef<ISeriesMarkersPluginApi<Time>|null>(null)
  const fitted=useRef(false)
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
    fitted.current=false
    return ()=>{chart.remove();chartRef.current=null;series.current=null;markers.current=null}
  },[zone])
  useEffect(()=>{
    const candles=series.current
    if(!candles || !markers.current)return
    candles.setData(data.candles.map(bar=>({...bar,time:utc(bar.start)})))
    const width=data.timeframe==='15m'?900_000:60_000
    const starts=new Set(data.candles.map(bar=>bar.start))
    const markerKinds=['Sweep','Candidate','Confirmed','Entry skipped','Entry','Stop','Target','Early exit','Manual close','Partial']
    const plotted=data.events.flatMap(event=>{
      const start=event.kind==='Entry'&&event.time%width!==0
        ?Math.floor(event.time/width)*width:Math.floor((event.time-1)/width)*width
      if(!starts.has(start)||!markerKinds.includes(event.kind))return []
      const entry=event.kind==='Entry'
      const setup=event.family ? event.family+' '+(event.side===1?'long':'short') : ''
      const text=event.kind==='Confirmed'?setup+' confirmed':event.kind
      return [{time:utc(start),position:event.side===1?'belowBar' as const:'aboveBar' as const,
        shape:entry?(event.side===1?'arrowUp' as const:'arrowDown' as const):'circle' as const,
        color:entry?'#56d6bb':event.kind==='Entry skipped'||event.kind==='Stop'?'#e56d81':'#eeb36b',text}]
    })
    markers.current.setMarkers(plotted.sort((a,b)=>a.time-b.time))
    const levels:[string,number|undefined,string][]=[
      ['VAH',data.levels?.vah,'#6cacf4'],['VAL',data.levels?.val,'#6cacf4'],['POC',data.levels?.poc,'#ffb55a'],
      ['Stop',data.account.position?.stop,'#e56d81'],['Target',data.account.position?.target,'#56d6bb'],
    ]
    const lines=levels.flatMap(([title,price,color])=>price==null?[]:[candles.createPriceLine({title,price,color})])
    if(!fitted.current && data.candles.length){
      chartRef.current?.timeScale().setVisibleLogicalRange({from:Math.max(0,data.candles.length-90),to:data.candles.length+4})
      fitted.current=true
    }
    return ()=>{if(series.current===candles)lines.forEach(line=>candles.removePriceLine(line))}
  },[chartRevision,zone])
  return <div className="chart" ref={host} aria-label="Gold minute candles and session price levels"/>
}

function AuditTable({events,zone,highlighted}:{events:Audit[];zone:string;highlighted?:string}) {
  const [selected,setSelected]=useState<string>()
  const inspected=events.find(event=>event.id===(selected??highlighted))
  const decision=inspected?.kind==='Confirmed'&&inspected.signal_id
    ?events.find(event=>event.signal_id===inspected.signal_id&&['Entry','Entry skipped','Entry pending','Entry expired'].includes(event.kind))
    :undefined
  return <>{inspected&&<EntryDiagnostics event={decision??inspected}/>}<div className="table-wrap"><table><thead><tr>
    {['Time','Event','Side','Quantity','Price','Fill','Stop','Target','P&L','Trade P&L','Fee','Slippage','Spread','Reason'].map(label=><th key={label}>{label}</th>)}
  </tr></thead><tbody>{events.map(event=><tr key={event.id} className={event.id===highlighted?'notification-highlight':undefined}
    ref={event.id===highlighted?node=>{if(node)node.scrollIntoView({block:'nearest'})}:undefined}>
    <td>{timestamp(event.time,zone)}</td><td>{(event.diagnostics||event.net_risk_per_unit!=null||event.reason_code)?
      <button aria-pressed={inspected?.id===event.id} onClick={()=>setSelected(event.id)}>{event.kind}</button>:event.kind}</td><td>{event.side===1?'Long':event.side===-1?'Short':'—'}</td>
    <td>{number(event.quantity)}</td><td>{number(event.price)}</td><td>{number(event.fill)}</td>
    <td>{number(event.stop)}</td><td>{number(event.target)}</td><td>{number(event.pnl)}</td>
    <td>{number(event.trade_pnl)}</td><td>{number(event.fee)}</td>
    <td>{number(event.slippage)}</td><td>{number(event.spread)}</td><td>{event.reason ?? '—'}</td>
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
  const currentMinute=Math.floor(Date.now()/60_000)*60_000
  const [capital,setCapital]=useState(1000)
  const [session,setSession]=useState('all')
  const [family,setFamily]=useState('both')
  const [entryPolicy,setEntryPolicy]=useState('SMART_HYBRID')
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
    if(unified){query.set('capital',String(capital));query.set('session',session);query.set('family',family);if(entryPolicy)query.set('entry_policy',entryPolicy)}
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
  const metrics={
    'Local session time':data.local_time,'Session timezone':zone,'Morning direction':data.morning_side==null?'—':data.morning_side===1?'Bullish':data.morning_side===-1?'Bearish':'Neutral',
    'VAH':number(data.levels?.vah),'VAL':number(data.levels?.val),'POC':number(data.levels?.poc),
    'Confirmation':data.confirmation ?? '—','Balance':number(data.account.balance),
    'Daily realized P&L':number(data.account.daily),'Cumulative realized P&L':number(data.account.realized),
    'Unrealized P&L':number(data.account.unrealized),'Cumulative fees':number(data.account.fees),
    'Cumulative slippage':number(data.account.slippage),'Cumulative spread cost':number(data.account.spread),
    'Funding P&L':number(data.account.funding_pnl),'Virtual position':position?(position.side===1?'Long':'Short')+' · '+number(position.quantity):'—',
    'Estimated margin':number(data.account.estimated_margin),'Entry fill':number(position?.fill),'Stop-loss':number(position?.stop),'Take-profit':position?.partial?'Partial filled':number(position?.target),
    'Last market-data update':timestamp(data.last_market_update,zone),'Worker heartbeat':timestamp(data.heartbeat,zone),
    'BingX contract':data.market_symbol ?? '—','Background service':data.service==='launchd'?'LaunchAgent':'Manual backend','Funding':data.funding_status,'Unverified funding minutes':data.funding_unverified_minutes,
  }
  return <section className="panel settings gold-wide">
    <h2>{view==='Replay'?title+' backtest':title}</h2>
    {view!=='Replay'&&<p>{data.interpretation} · {data.execution_mode}</p>}
    {error && <p role="alert">{error}</p>}
    {pollError && <p role="status">{pollError}</p>}
    {view==='Workspace' && <>
      <div className="actions"><strong>{String(data.effective_config.symbol)} · {data.timeframe} · Paper</strong>
        <button hidden={!unified} className="primary" disabled={busy || data.status==='Emergency stop'} onClick={()=>void save(data.config,canStart)}>
          {canStart?'Start Gold paper trading':data.status==='Emergency stop'?'Emergency stop active':'Pause Gold paper trading'}
        </button></div>
      <dl className="levels">
        <div><dt>Market availability</dt><dd>{data.market_availability.status}</dd></div>
        <div><dt>Session</dt><dd>{data.calendar.current_session}</dd></div>
        <div><dt>Next observation (IST)</dt><dd>{timestamp(data.calendar.next_observation,'Asia/Kolkata')}</dd></div>
        <div><dt>Next profile (IST)</dt><dd>{timestamp(data.calendar.next_profile,'Asia/Kolkata')}</dd></div>
        <div><dt>Next signal window (IST)</dt><dd>{timestamp(data.calendar.next_signal,'Asia/Kolkata')}</dd></div>
      </dl>
      {unified && <SessionMonitor embedded sessions={data.calendar.sessions??[]} position={position??undefined}/>}
      {unified && <details><summary>Session profiles</summary><div className="table-wrap"><table><thead><tr>
        {['Session','Freeze (IST)','Opening VAH / VAL / POC','Developing VAH / VAL / POC',
          'Previous same session','Previous chronological session'].map(label=><th key={label}>{label}</th>)}
        </tr></thead><tbody>{data.calendar.sessions?.map(session=>{
          const profile=(levels?:Profile)=>levels?`${levels.vah.toFixed(2)} / ${levels.val.toFixed(2)} / ${levels.poc.toFixed(2)}`:'—'
          return <tr key={session.id}><td>{session.name}</td><td>{timestamp(session.freeze,zone)}</td>
            <td>{profile(session.levels)}</td><td>{profile(session.developing)}</td>
            <td>{profile(session.previous_same?.levels)}</td><td>{session.previous_chronological?.name} {profile(session.previous_chronological?.levels)}</td>
          </tr>
        })}</tbody></table></div></details>}
      {!unified && data.calendar.reference_markets?.length ? <details><summary>Gold futures reference hours</summary><ul>
        {data.calendar.reference_markets.map(market=><li key={market.name}>{market.name} · {market.regular_hours} · {market.regular_window?'Inside regular hours':'Outside regular hours'}</li>)}
      </ul></details> : null}
      {data.calendar.skipped && <p role="status">{data.calendar.skipped}</p>}
      <p title={data.market_availability.reason} role="status">{data.status} · {data.phase} · {data.websocket?'WebSocket connected':'REST reconciliation'}</p>
      {data.error && <p role="status">{data.error}</p>}
      <p>{data.effective_config.profile_mode==='trade_level'?'Trade-level profile unavailable':'OHLCV-estimated profile'}</p>
      <dl className="levels">{Object.entries(metrics).filter(([label])=>(!isNY && !unified) || label!=='Morning direction').map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      {unified && data.context && <p>Last completed hourly candle · {data.context.direction} · range {number(data.context.range)} · {timestamp(data.context.as_of,zone)}</p>}
      {data.account.daily_locked && <p role="status">Daily loss lockout active until the next UTC trading day</p>}
      {unified&&<dl className="levels">
        <div><dt>Breakout policy</dt><dd>{String(data.effective_config.breakout_execution)}</dd></div>
        <div><dt>Reversal policy</dt><dd>{String(data.effective_config.reversal_execution)}</dd></div>
        <div><dt>Latest candidate</dt><dd>{data.events.find(event=>event.kind==='Candidate')?.family??'—'}</dd></div>
        <div><dt>Latest rejection</dt><dd>{data.events.find(event=>event.kind==='Entry skipped')?.reason??'—'}</dd></div>
        <div><dt>Pending paper entry</dt><dd>{data.pending_order
          ? [data.pending_order.signal.session_name,data.pending_order.signal.family,number(data.pending_order.intended)].join(' · ')
          : 'None'}</dd></div>
      </dl>}
      <GoldChart data={data} zone={zone}/>
      {unified&&data.session_activity&&<details><summary>Session activity · latest {data.events.length} paper events</summary>
        <div className="table-wrap"><table><thead><tr>{['Session','Setup','Candidates','Confirmed','Rejected','Entries','TP','SL','Early exits','Net P&L (USDT)'].map(label=><th key={label}>{label}</th>)}</tr></thead>
          <tbody>{data.session_activity.map(row=><tr key={row.session+row.family}>
            <td>{row.session}</td><td>{row.family}</td><td>{row.candidates}</td><td>{row.confirmations}</td>
            <td>{row.rejections}</td><td>{row.entries}</td><td>{row.targets}</td><td>{row.stops}</td>
            <td>{row.early_exits}</td><td>{row.pnl.toFixed(2)}</td></tr>)}</tbody></table></div></details>}
      <details open={highlightedEvent!=null}><summary>Session and paper events</summary><AuditTable events={data.events} zone={zone} highlighted={highlightedEvent}/></details>
    </>}
    {view==='Workspace' && advanced && <button aria-expanded={workspaceSettings} onClick={()=>setWorkspaceSettings(!workspaceSettings)}>
      {workspaceSettings?'Hide strategy settings':'Strategy settings'}</button>}
    {advanced && (view==='Strategy'||(view==='Workspace' && workspaceSettings)) && <>
      <p>Changes take effect at the next session after any open position closes. Starting balance applies to a new ledger.</p>
      <div className="fields">{Object.entries(settings).filter(([key])=>!unified || !['sessions','news_blackouts','symbol','timezone','observation_start','profile_start','profile_end','signal_end','trend_bps','allow_same_candle','confirmation_closes'].includes(key)).filter(([key])=>!isNY || !['trend_bps','allow_same_candle','confirmation_closes','atr_buffer'].includes(key)).map(([key,value])=><label key={key}>{labels[key] ?? key.replaceAll('_',' ')}
        {key.endsWith('_execution')?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          {['LEGACY','LIMIT','MARKET','SMART_HYBRID'].map(policy=><option key={policy}>{policy}</option>)}
        </select>:key==='profile_variant'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="opening_range">Completed opening range</option><option value="previous_session">Previous completed session</option>
        </select>:key==='profile_mode'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="ohlcv_estimated">OHLCV estimated</option><option value="trade_level">Require complete trades</option>
        </select>:typeof value==='boolean'?<input type="checkbox" checked={value} onChange={e=>setDraft({...settings,[key]:e.target.checked})}/>
          :<input type={typeof value==='number'?'number':['observation_start','profile_start','profile_end','signal_end'].includes(key)?'time':'text'}
            step={typeof value==='number'?'any':undefined} value={value} onChange={e=>setDraft({...settings,[key]:typeof value==='number'?e.target.valueAsNumber:e.target.value})}/>}
      </label>)}</div>
      <button disabled={busy || !draft} onClick={()=>void save(settings,data.enabled)}>Save Gold settings</button>
    </>}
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
