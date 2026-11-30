import {IstDateTime} from './IstDateTime'
import {istStamp} from './backtestTime'
import {exportCsv} from './exportCsv'
import {EquityCurve} from './AnalysisControls'
import {useEffect, useRef, useState} from 'react'
import {CandlestickSeries, createChart, createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type Time, type UTCTimestamp} from 'lightweight-charts'

type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
type Settings = Record<string, string|number|boolean>
type Candle = {start:number;interval:number; open:number; high:number; low:number; close:number}
type Audit = {id:string; time:number; kind:string; side?:number; pnl?:number; price?:number; fill?:number; fee?:number; slippage?:number; spread?:number; reason?:string; stop?:number; target?:number; quantity?:number; trade_pnl?:number}
type SessionWindow = {id:string; name:string; start:number; freeze:number; end:number; phase:string;
  levels?:{val:number; vah:number; poc:number}; previous_same?:{start:number}; previous_chronological?:{name:string; start:number}}
type GoldState = {execution_mode:string; calendar:{sessions?:SessionWindow[];next_observation:number|null;next_profile:number|null;next_signal:number|null;current_session:string;skipped:string|null;reference_markets?:{name:string;regular_hours:string;regular_window:boolean}[]}; market_availability:{status:string;reason:string};timeframe:string;interpretation:string;
  enabled:boolean; market_symbol:string|null; morning_side:number|null; config:Settings; effective_config:Settings; phase:string; local_time:string;
  levels:{side:number; val:number; vah:number; poc:number}|null; confirmation:string|null;
  account:{balance:number; position:{side:number; fill:number; quantity:number; stop:number; target:number; partial:boolean}|null;
    estimated_margin?:number; daily_locked?:boolean; daily:number; realized:number; unrealized:number; fees:number; spread:number; slippage:number; funding_pnl:number};
  events:Audit[]; candles:Candle[]; heartbeat:number|null; last_market_update:number|null;
  context?:{direction:string; range:number; as_of:number}; error:string|null; websocket:boolean; status:string; service:string; funding_status:string; funding_unverified_minutes:number
}
type ReplayRun = {equity_curve:number[];weekday_pnl:Record<string,number>;rejected_signals:Record<string,number>;realized_r:number[];profile_method:string;
  events:Audit[]; sessions:Record<string,{net_pnl:number; trades:number; status:string}>;
  candles:number; gaps:number; blocked:string|null; closed_trades:number; complete_profiles:number;
  win_rate:number|null; profit_factor:number|null; max_drawdown:number; net_pnl:number;
  expectancy:number|null; average_holding_minutes:number|null; max_consecutive_losses:number; ending_equity:number
}
type ReplayResult = {market_symbol:string; baseline:ReplayRun; candidate?:ReplayRun; funding_status:string; holdout:boolean; evaluation_start:number;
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
    markers.current.setMarkers(data.events.filter(event=>starts.has(event.time-width) && ['Sweep','Confirmed','Entry'].includes(event.kind))
      .reverse().map(event=>({time:utc(event.time-width),position:event.side===1?'belowBar':'aboveBar',
        shape:event.kind==='Entry'?(event.side===1?'arrowUp':'arrowDown'):'circle',
        color:event.kind==='Sweep'?'#ffb55a':'#56d6bb',text:event.kind})))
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
  return <div className="table-wrap"><table><thead><tr>
    {['Time','Event','Side','Quantity','Price','Fill','Stop','Target','P&L','Trade P&L','Fee','Slippage','Spread','Reason'].map(label=><th key={label}>{label}</th>)}
  </tr></thead><tbody>{events.map(event=><tr key={event.id} className={event.id===highlighted?'notification-highlight':undefined}
    ref={event.id===highlighted?node=>{if(node)node.scrollIntoView({block:'nearest'})}:undefined}>
    <td>{timestamp(event.time,zone)}</td><td>{event.kind}</td><td>{event.side===1?'Long':event.side===-1?'Short':'—'}</td>
    <td>{number(event.quantity)}</td><td>{number(event.price)}</td><td>{number(event.fill)}</td>
    <td>{number(event.stop)}</td><td>{number(event.target)}</td><td>{number(event.pnl)}</td>
    <td>{number(event.trade_pnl)}</td><td>{number(event.fee)}</td>
    <td>{number(event.slippage)}</td><td>{number(event.spread)}</td><td>{event.reason ?? '—'}</td>
  </tr>)}</tbody></table></div>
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
  const [range,setRange]=useState({start:'',end:'',candidateStart:isNY?'09:30':'05:15',candidateEnd:isNY?'11:00':'05:30',compare:true,holdout:false,variants:isNY})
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
      if(!controller.signal.aborted)timer=window.setTimeout(refresh,5000)
    }
    void refresh()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,endpoint,busy])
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
  return <section className="panel settings">
    <h2>{title}</h2>
    <p>{data.interpretation} · {data.execution_mode}</p>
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
      {unified && <div className="table-wrap"><table><thead><tr><th>Session</th><th>Status</th><th>Open (IST)</th>
        <th>Freeze (IST)</th><th>Close (IST)</th><th>VAL</th><th>POC</th><th>VAH</th><th>Previous same session</th><th>Previous across sessions</th></tr></thead>
        <tbody>{data.calendar.sessions?.map(session=><tr key={session.id}><td>{session.name}</td><td>{session.phase}</td>
          <td>{timestamp(session.start,zone)}</td><td>{timestamp(session.freeze,zone)}</td><td>{timestamp(session.end,zone)}</td>
          <td>{number(session.levels?.val)}</td><td>{number(session.levels?.poc)}</td><td>{number(session.levels?.vah)}</td>
          <td>{timestamp(session.previous_same?.start ?? null,zone)}</td>
          <td>{session.previous_chronological ? session.previous_chronological.name+' · '+timestamp(session.previous_chronological.start,zone) : '—'}</td>
        </tr>)}</tbody></table></div>}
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
      <GoldChart data={data} zone={zone}/>
      <h3>Session and paper events</h3><AuditTable events={data.events} zone={zone} highlighted={highlightedEvent}/>
    </>}
    {view==='Workspace' && advanced && <button aria-expanded={workspaceSettings} onClick={()=>setWorkspaceSettings(!workspaceSettings)}>
      {workspaceSettings?'Hide strategy settings':'Strategy settings'}</button>}
    {advanced && (view==='Strategy'||(view==='Workspace' && workspaceSettings)) && <>
      <p>Changes take effect at the next session after any open position closes. Starting balance applies to a new ledger.</p>
      <div className="fields">{Object.entries(settings).filter(([key])=>!unified || !['sessions','news_blackouts','symbol','timezone','observation_start','profile_start','profile_end','signal_end','trend_bps','allow_same_candle','confirmation_closes'].includes(key)).filter(([key])=>!isNY || !['trend_bps','allow_same_candle','confirmation_closes','atr_buffer'].includes(key)).map(([key,value])=><label key={key}>{labels[key] ?? key.replaceAll('_',' ')}
        {key==='profile_variant'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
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
      <div className="fields">
        <IstDateTime label="Start" value={range.start} onChange={value=>setRange({...range,start:value})}/>
        <IstDateTime label="End" value={range.end} onChange={value=>setRange({...range,end:value})}/>
        {!unified && <label>Compare candidate window<input type="checkbox" checked={range.compare} onChange={e=>setRange({...range,compare:e.target.checked})}/></label>}
        <label>Final third of complete session windows<input type="checkbox" checked={range.holdout}
          onChange={e=>setRange({...range,holdout:e.target.checked})}/></label>
        {isNY && <label>Compare opening range and previous session<input type="checkbox" checked={range.variants}
          onChange={e=>setRange({...range,variants:e.target.checked})}/></label>}
        {!unified && range.compare && !range.variants && <>
          <label>Candidate profile start<input type="time" value={range.candidateStart} onChange={e=>setRange({...range,candidateStart:e.target.value})}/></label>
          <label>Candidate profile end<input type="time" value={range.candidateEnd} onChange={e=>setRange({...range,candidateEnd:e.target.value})}/></label>
        </>}
      </div>
      <button disabled={busy || !range.start || !range.end} onClick={()=>void runReplay()}>{busy?'Loading historical minutes…':'Run Gold replay'}</button>
      {replay && <><p>{replay.market_symbol} · {replay.funding_status}</p><ReplayDetails title={isNY && range.variants?'Completed opening range':'Saved window'} run={replay.baseline} zone={zone}/>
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
