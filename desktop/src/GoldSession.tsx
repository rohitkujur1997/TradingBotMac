import {StructuralAnalysis} from './features/structure/StructuralAnalysis'
import {goldFamilies,goldFamilyLabel} from './goldFamilies'
import type {ReactNode} from 'react'
import {GoldPresetSelector,GoldStrategyLibrary,goldPresetSelectionKey,type GoldPreset} from './GoldPresets'
import {GoldPaperPerformance,GoldPerformance,type GoldPerformanceGroup} from './GoldPerformance'
import {TerminalDialog} from './TerminalDialog'
import {GoldOptimization} from './GoldOptimization'
import {IstDateTime} from './IstDateTime'
import {istInput,istStamp} from './backtestTime'
import {type Session} from './Portfolios'
import {GoldTradingChart,color as sessionColors,type HistoricalCandle,type VisualRun,type HistoricalEvent,type Window as ProfileWindow} from './GoldReplay'
import {EntryDiagnostics,type EntryAudit} from './EntryDiagnostics'
import {exportCsv} from './exportCsv'
import {EquityCurve} from './AnalysisControls'
import {useCallback, useEffect, useMemo, useState} from 'react'

type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
type Settings = Record<string, string|number|boolean|null>
type Candle = HistoricalCandle
type Audit = EntryAudit & {id:string; session_id?:string; levels?:Profile; profile_available_at?:number;
  execution_policy?:string; entry_id?:string; trade_execution_cost?:number; vah?:number; val?:number; poc?:number; window?:{end:number}; signal_id?:string; time:number; kind:string; side?:number; pnl?:number; price?:number; fill?:number; fee?:number; slippage?:number; spread?:number; reason?:string; stop?:number; target?:number; quantity?:number; trade_pnl?:number}
type Profile = {val:number;vah:number;poc:number}
type SessionWindow = Session & {execution_enabled?:boolean;closed:boolean;enabled:boolean;local_date:string;developing?:Profile; developing_at?:number; active?:boolean;previous_same?:{start:number;levels:Profile};
  previous_chronological?:{name:string;start:number;levels:Profile}}
type GoldState = {execution_mode:string;pending_activation_waiting_for_position?:boolean;pending_configuration_revision?:string;configuration_revision?:string; calendar:{sessions?:SessionWindow[];next_observation:number|null;next_profile:number|null;next_signal:number|null;next_close?:number|null;next_evaluation?:number|null;next_trade_evaluation?:number|null;current_session:string;skipped:string|null;reference_markets?:{name:string;regular_hours:string;regular_window:boolean}[]}; market_availability:{status:string;reason:string};timeframe:string;interpretation:string;
  enabled:boolean; market_symbol:string|null; morning_side:number|null; config:Settings; effective_config:Settings; phase:string; local_time:string;
  levels:{side:number; val:number; vah:number; poc:number}|null; confirmation:string|null;
  account:{balance:number; estimated_liquidation_price?:number|null; position:{side:number; fill:number; quantity:number; stop:number; target:number; partial:boolean;session_id?:string;family?:string;costs?:{leverage?:number}}|null;
    estimated_margin?:number; margin_mode?:string; reserved_margin?:number; position_collateral_equity?:number; entry_notional?:number; return_on_margin?:number; remaining_loss_at_stop?:number; unallocated_wallet_balance?:number; daily_locked?:boolean; daily:number; realized:number; unrealized:number; fees:number; spread:number; slippage:number; funding_pnl:number};
  pending_order?:{signal:{session_name:string;family:string;side:number};intended:number}|null;
  session_activity?:{session:string;family:string;candidates:number;confirmations:number;rejections:number;entries:number;
    targets:number;stops:number;early_exits:number;pnl:number}[];
  events:Audit[]; candles:Candle[]; heartbeat:number|null; last_market_update:number|null;
  market_structure?:Record<string,{end:number|null;trend:number|null;
    high?:{price:number;label:string};low?:{price:number;label:string}}>;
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

function GoldSessionStrip({sessions,position,events}:{sessions:SessionWindow[];position:GoldState['account']['position'];events:Audit[]}) {
  const [now,setNow]=useState(Date.now)
  useEffect(()=>{const timer=window.setInterval(()=>setNow(Date.now()),1000);return ()=>window.clearInterval(timer)},[])
  const time=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hour12:false})
  return <div className="gold-session-strip" aria-label="Gold sessions">{sessions.map(session=>{
    const minutes=Math.max(0,Math.ceil(((session.active?session.end:session.start)-now)/60000))
    const frozen=events.find(event=>event.kind==='Profile frozen'&&event.session_name===session.name
      && event.vah!=null&&event.val!=null&&event.poc!=null)
    const current=session.levels??session.developing
    const reference=frozen?{vah:frozen.vah!,val:frozen.val!,poc:frozen.poc!}:session.previous_same?.levels
    const levels=current??reference
    const referenceTime=frozen?.time??session.previous_same?.start
    const profileStatus=session.levels?'Finalized':session.developing?'Developing':
      session.phase==='Data unavailable'?'Current profile unavailable · missing candles':
      session.start>now?'Profile builds after opening':'Current profile unavailable'
    return <section key={session.id} className={session.active?'session-active':undefined} style={{borderTopColor:sessionColors[session.name]}}>
      <div className="gold-session-heading"><strong>{session.name}</strong><span>{session.closed?'Market closed':!session.enabled?'Calendar disabled':session.active?'Market active':session.start>now?'Upcoming':'Completed'}</span></div>
      <div>{time.format(session.start)}–{time.format(session.end)} IST{minutes>0?' · '+Math.floor(minutes/60)+'h '+minutes%60+'m':''}</div>
      <div className="gold-profile-readout">
        <span>VAH {levels?levels.vah.toFixed(2):'—'}</span><span>POC {levels?levels.poc.toFixed(2):'—'}</span><span>VAL {levels?levels.val.toFixed(2):'—'}</span>
      </div>
      <div>{profileStatus}</div>
      {!current&&reference&&referenceTime!=null&&
        <div>Reference only · {timestamp(referenceTime,'Asia/Kolkata')} IST</div>}
      {session.active&&<div>{session.execution_enabled?'Paper execution enabled':'Paper execution disabled · monitoring only'}</div>}
      {[...new Set(['breakout','reversal',...Object.keys(session.latest_by_family??{})])].map(family=>{
        const signal=session.latest_by_family?.[family]
        return <div key={family}>{goldFamilyLabel(family)} · {signal?(signal.side===1?'Long':'Short'):'—'}</div>
      })}
      {position?.session_id?.split(':')[0]===session.name&&<div>Open {position.side===1?'long':'short'} position</div>}
    </section>
  })}</div>
}

function LiveGoldChart({data,request,highlighted,overview,sessionPanel}:{data:GoldState;request:Request;highlighted?:string;overview:ReactNode;sessionPanel:ReactNode}) {
  const [past,setPast]=useState<{rows:Candle[];events:HistoricalEvent[]}>({rows:[],events:[]})
  const loadOlder=useCallback(async (before:number)=>{
    const {candles,before:start}=await request<{candles:Candle[];before:number}>(
      'gold/unified/history/candles?minutes=600&end='+before)
    if(!candles.length)throw new Error('No earlier Gold candles are available for this interval.')
    const events=await loadChartEvents(request,Math.max(0,start-86_400_000),before)
    setPast(old=>({rows:[...candles,...old.rows],events:[...events,...old.events]}))
  },[request])
  const [currentHistory,setCurrentHistory]=useState<HistoricalEvent[]>([])
  const first=data.candles[0]?.start
  const last=data.candles.at(-1)?.start
  const pageEnd=last==null?undefined:Math.floor(last/900000)*900000+900000
  const pageStart=first==null?undefined:Math.floor(first/3600000)*3600000
  useEffect(()=>{
    if(pageStart==null||pageEnd==null)return
    const controller=new AbortController()
    void loadChartEvents(request,Math.max(0,pageStart-86_400_000),pageEnd,controller.signal)
      .then(setCurrentHistory).catch(()=>{})
    return ()=>controller.abort()
  },[pageStart,pageEnd,request])
  const rows=useMemo(()=>[...new Map([...past.rows,...data.candles].map(row=>[row.start,row])).values()]
    .sort((a,b)=>a.start-b.start),[past.rows,data.candles])
  const run=useMemo<VisualRun>(()=>{
    const events=[...new Map([...past.events,...currentHistory,...data.events].map(row=>[row.id,row as HistoricalEvent])).values()]
      .sort((a,b)=>a.time-b.time||a.id.localeCompare(b.id))
    const windows=new Map<string,ProfileWindow>()
    for(const event of events)if(event.window?.id)windows.set(event.window.id,event.window)
    for(const session of data.calendar.sessions??[])windows.set(session.id,session as ProfileWindow)
    return {events,session_instances:[...windows.values()],equity_points:[],breakdown:[],configuration_id:''}
  },[data.calendar.sessions,data.events,currentHistory,past.events])
  const loadStructure=useCallback((symbol:string, interval:string, query:string, signal:AbortSignal)=>
    request<{analysis:import('./ChartLiquidity').StructuralGeometry}>(`liquidity/${symbol}/${interval}/structure?${query}`,'GET',undefined,signal),[request])
  return <GoldTradingChart rows={rows} run={run} market={data.market_symbol??String(data.effective_config.symbol)}
    cutoff={0} summary={{}} initialEquity={data.account.balance} loadOlder={loadOlder} highlighted={highlighted}
    overview={overview} sessionPanel={sessionPanel} loadStructure={loadStructure} performance={<GoldPaperPerformance request={request}/>}/>
}

async function loadChartEvents(request:Request,start:number,end:number,signal?:AbortSignal){
  const events:HistoricalEvent[]=[]
  let before:number|null=null
  do{
    const page:{events:HistoricalEvent[];next_before:number|null}=await request(
      'gold/unified/history?limit=200&start='+start+'&end='+end+(before==null?'':'&before='+before),'GET',undefined,signal)
    events.push(...page.events)
    before=page.next_before
  }while(before!=null&&!signal?.aborted)
  return events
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
  enforce_min_net_rr:'Enforce Minimum Net R:R', min_reward_risk:'Minimum Net R:R',
  enforce_session_risk_limit:'Enforce Session Risk Limit', require_positive_net_reward:'Require Positive Net Reward',
  max_trades:'Maximum entries per UTC ledger day', sizing_mode:'Position sizing',
  fixed_margin_usdt:'Fixed margin target (USDT)', max_margin_usdt:'Maximum margin cap (USDT)',
  equity_sizing_fraction:'Equity allocation fraction',
  value_area:'Value area fraction', trend_bps:'Morning trend threshold (bps)', atr_buffer:'Stop buffer (ATR)',
  risk_fraction:'Risk fraction per trade', daily_loss_fraction:'Daily loss fraction', partial_fraction:'Partial exit fraction (0 disables)',
  trailing_atr:'Trailing stop distance (ATR, 0 disables)', signal_end:'Last eligible minute boundary',
}

const goldSettingSections:Record<string,string[]> = {
  'General':['starting_balance','profile_mode','value_area','profile_variant','tick','bins'],
  'Execution':['sizing_mode','fixed_margin_usdt','equity_sizing_fraction','margin_fraction','max_margin_usdt','leverage','margin_mode','fee_bps','spread_bps','slippage_bps','max_entry_spread_bps','max_entry_slippage_bps','quote_age_ms'],
  'Signals':['confirmation_minutes','signal_family','pivot_strength','target_r','atr_period','atr_buffer','enforce_min_net_rr','min_reward_risk','require_positive_net_reward'],
  'Risk management':['risk_fraction','daily_loss_fraction','max_drawdown','loss_streak_limit','loss_cooldown_minutes','enforce_session_risk_limit','max_trades'],
  'Exits':['break_even_r','partial_fraction','trailing_atr'],
  'Sessions':['session_filter','observation_start','profile_start','profile_end','signal_end'],
  'Notifications':['sync_alert_seconds'],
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
  const [settingsSection,setSettingsSection]=useState("General")
  const currentMinute=Math.floor(Date.now()/60_000)*60_000
  const [capital,setCapital]=useState(1000)
  const [replayLeverage,setReplayLeverage]=useState('')
  const [session,setSession]=useState('all')
  const [family,setFamily]=useState('both')
  const [customPeriod,setCustomPeriod]=useState(false)
  const [workspacePage,setWorkspacePage]=useState('Workspace')
  const showLibrary=workspacePage==='Strategy Library'
  const showStructure=workspacePage==='Structural Analysis'
  const [savedPresets,setSavedPresets]=useState<GoldPreset[]>([])
  const [loadedResult,setLoadedResult]=useState<{run:string;id:number}>()
  const [loadedPreset,setLoadedPreset]=useState(()=>localStorage.getItem(goldPresetSelectionKey)??'')
  function loadPreset(item:GoldPreset) {
    setLoadedResult(undefined)
    setLoadedPreset(item.id)
    localStorage.setItem(goldPresetSelectionKey,item.id)
  }
  useEffect(()=>{
    if(view!=='Replay'||!unified)return
    void request<GoldPreset[]>('gold/unified/presets').then(setSavedPresets).catch(()=>{})
  },[request,view,unified])
  const [backtestMode,setBacktestMode]=useState<'single'|'optimization'|'saved'>('single')
  const [entryFilters,setEntryFilters]=useState('saved')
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
    try {setData(await request<GoldState>(endpoint,'PUT',{config,enabled}));setDraft(null);setWorkspaceSettings(false)}
    catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  async function runReplay() {
    setBusy(true);setError('');setReplay(null)
    const query=new URLSearchParams({
      start:String(istStamp(range.start)),end:String(istStamp(range.end)),holdout:String(range.holdout),
    })
    if(unified&&loadedResult){
      query.set('source_run',loadedResult.run);query.set('source_result',String(loadedResult.id))
    }else if(unified&&loadedPreset){
      const item=savedPresets.find(item=>item.id===loadedPreset)
      if(item){query.set('preset_id',item.id);query.set('preset_revision',String(item.revision))}
    }
    if(unified&&replayLeverage)query.set('leverage',replayLeverage)
    if(unified){query.set('capital',String(capital));query.set('session',session);query.set('family',family);query.set('entry_filters',entryFilters);if(confirmationMinutes)query.set('confirmation_minutes',confirmationMinutes)}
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
  const research=view==='Replay'&&unified
  const replayUsesSnapshot=!!loadedResult||savedPresets.some(item=>item.id===loadedPreset)
  const preset=[7,30,90,180].find(days=>istStamp(range.end)-istStamp(range.start)===days*86_400_000)
  return <section className={view==='Workspace'?(showLibrary||showStructure?'gold-desk':'gold-desk gold-desk-viewport'):research?'research-workspace':'panel settings gold-wide'}>
    {view!=='Workspace'&&!research&&<h2>{view==='Replay'?title+' backtest':title}</h2>}
    {error && <p role="alert">{error}</p>}
    {pollError && <p role="status">{pollError}</p>}
    {view==='Workspace'&&unified&&<div className="terminal-tabs" role="group" aria-label="Gold workspace">
      {['Workspace','Structural Analysis','Strategy Library'].map(page=><button key={page} aria-pressed={workspacePage===page}
        onClick={()=>setWorkspacePage(page)}>{page}</button>)}
    </div>}
    {view==='Workspace'&&unified&&showLibrary&&<GoldStrategyLibrary request={request} current={data.config}
      onLoaded={item=>{loadPreset(item);setWorkspacePage('Workspace')}}
      onApplied={()=>void request<GoldState>(endpoint).then(setData).catch(error=>setError(String(error)))}/>}
    {view==='Workspace'&&showStructure&&<StructuralAnalysis symbol={String(data.effective_config.symbol)} request={request}/>}
    {view==='Workspace'&&!showStructure&&!showLibrary&&data.pending_configuration_revision&&<p role="status">
      Effective · {String(data.effective_config.leverage)}× · {String(data.effective_config.session_filter)} / {String(data.effective_config.signal_family)}.{' '}
      Saved · {String(data.config.leverage)}× · {String(data.config.session_filter)} / {String(data.config.signal_family)}.{' '}
      {data.pending_activation_waiting_for_position?'Applies on the next completed minute after the open position closes.':'Applies on the next completed minute.'}
    </p>}
    {view==='Workspace' && !showStructure && !showLibrary && <>
      <div className="gold-desk-title">
        <span className={data.enabled?'gold-runtime online':'gold-runtime'}>{data.status}</span>
        <span>Paper · {data.account.margin_mode??'cross'} · {String(data.effective_config.leverage)}× leverage</span>
        <button disabled={busy || data.status==='Emergency stop'} onClick={()=>void save(data.config,canStart)}>
          {canStart?'Start paper trading':'Pause paper trading'}
        </button>
        <button aria-expanded={workspaceSettings} onClick={()=>setWorkspaceSettings(!workspaceSettings)}>Strategy settings</button>
      </div>
      <div className="gold-summary">{Object.entries({
        'Wallet (USDT)':data.account.balance,'Available (USDT)':data.account.unallocated_wallet_balance,
        'Margin reserved (USDT)':data.account.reserved_margin,'Net P&L (USDT)':data.account.realized+data.account.unrealized,
      }).map(([label,value])=><div key={label}><span>{label}</span><strong className={label.startsWith('Net')&&value?(value>0?'green':'red'):undefined}>
        {value==null?'—':value.toFixed(2)}</strong></div>)}</div>
      {data.error&&<p role="status">{data.error}</p>}
      {data.account.daily_locked&&<p role="status">Daily loss lockout active until the next UTC trading day</p>}
      <section className="gold-chart-panel"><LiveGoldChart data={data} request={request} highlighted={highlightedEvent}
        sessionPanel={<GoldSessionStrip sessions={data.calendar.sessions??[]} position={position} events={data.events}/>}
        overview={<div className="gold-inspector" aria-label="Gold inspector">
          {data.market_structure&&Object.entries(data.market_structure).map(([frame,structure])=>structure.end&&<section key={frame}>
            <h3>{frame==='primary'?'15m structure':'1h structure'}</h3>
            <dl><dt>Regime</dt><dd>{structure.trend===1?'Bullish':structure.trend===-1?'Bearish':'Undetermined'}</dd>
              <dt>Confirmed high {structure.high?.label}</dt><dd>{number(structure.high?.price)}</dd>
              <dt>Confirmed low {structure.low?.label}</dt><dd>{number(structure.low?.price)}</dd>
              <dt>As of</dt><dd>{timestamp(structure.end,'Asia/Kolkata')}</dd></dl>
          </section>)}
          <section><h3>Active position</h3>{position?<dl>
            <dt>Side</dt><dd className={position.side===1?'green':'red'}>{position.side===1?'Long':'Short'}</dd>
            <dt>Session</dt><dd>{position.session_id?.split(':')[0]??'—'}</dd>
            <dt>Setup</dt><dd>{position.family??'—'}</dd>
            <dt>Average entry</dt><dd>{number(position.fill)}</dd>
            <dt>Last completed price</dt><dd>{number(data.candles.at(-1)?.close)}</dd>
            {data.account.estimated_liquidation_price!=null&&<><dt>Estimated liquidation</dt><dd>{data.account.estimated_liquidation_price.toFixed(2)}</dd></>}
            <dt>Leverage</dt><dd>{position.costs?.leverage==null?'—':position.costs.leverage+'×'}</dd>
            <dt>Notional / margin</dt><dd>{number(data.account.entry_notional)} / {number(data.account.estimated_margin)}</dd>
            <dt>Position collateral equity</dt><dd>{number(data.account.position_collateral_equity)} USDT</dd>
            <dt>Unrealized P&L</dt><dd>{number(data.account.unrealized)} USDT</dd>
            <dt>Return on margin</dt><dd>{data.account.return_on_margin==null?'—':number(data.account.return_on_margin*100)+'%'}</dd>
            <dt>SL / TP</dt><dd>{number(position.stop)} / {number(position.target)}</dd>
            <dt>Loss at stop (est.)</dt><dd>{number(data.account.remaining_loss_at_stop)} USDT</dd>
          </dl>:<p>No open paper position.</p>}</section>
          <section><h3>Next evaluation</h3>
            <p>Market analysis · {timestamp(data.calendar.next_evaluation??null,zone)} IST</p>
            <p>Eligible trade evaluation · {timestamp(data.calendar.next_trade_evaluation??null,zone)} IST</p>
            <p>{data.market_availability.status}</p></section>
          <section><h3>Recent activity</h3>{data.events.filter(event=>['Confirmed','Monitoring only','Entry skipped','Entry','Stop','Target','Early exit','Liquidation'].includes(event.kind))
            .slice(0,4).map(event=><p key={event.id}>{timestamp(event.time,zone)} · {event.session_name??'Gold'} · {event.kind}</p>)}
            {!data.events.some(event=>['Confirmed','Monitoring only','Entry skipped','Entry','Stop','Target','Early exit','Liquidation'].includes(event.kind))&&<p>No recent execution activity.</p>}
          </section>
        </div>}/>
      </section>
    </>}
    {(view==='Strategy'||view==='Workspace')&&workspaceSettings && <TerminalDialog title="Gold strategy settings" subtitle="Unified Gold · Paper trading"
      dirty={!!draft&&JSON.stringify(draft)!==JSON.stringify(data.config)}
      onClose={()=>{setDraft(null);setWorkspaceSettings(false)}}
      footer={<button className="primary" disabled={busy||!draft} onClick={()=>void save(settings,data.enabled)}>Save changes</button>}>
      {error&&<p role="alert">{error}</p>}
      <p>Gold uses market entry. Strategy changes apply on the next completed minute when no paper position is open.</p>
      <div className="strategy-settings-layout">
      <div className="terminal-tabs strategy-settings-nav" role="group" aria-label="Gold settings categories">
        {[...Object.keys(goldSettingSections),'Advanced'].map(group=><button key={group}
          aria-pressed={settingsSection===group} onClick={()=>setSettingsSection(group)}>{group}</button>)}
      </div>
      <div className="strategy-settings-section"><h3>{settingsSection}</h3>
      {settingsSection==='Execution'&&<p>Market execution · Paper leverage 1–75×. Margin targets remain subject to wallet and risk caps.</p>}
      <div className="fields">{Object.entries(settings).filter(([key])=>!unified||(key!=='min_reward_risk'||settings.enforce_min_net_rr===true)
        &&(key!=='max_trades'||settings.enforce_session_risk_limit===true)).filter(([key])=>(key!=='fixed_margin_usdt'||settings.sizing_mode==='fixed_margin')
          &&(key!=='equity_sizing_fraction'||settings.sizing_mode==='equity_fraction')).filter(([key])=>!unified || !['sessions','news_blackouts','symbol','timezone','observation_start','profile_start','profile_end','signal_end','trend_bps','allow_same_candle','confirmation_closes'].includes(key)).filter(([key])=>!isNY || !['trend_bps','allow_same_candle','confirmation_closes','atr_buffer'].includes(key)).filter(([key])=>settingsSection==='Advanced'? !Object.values(goldSettingSections).some(items=>items.includes(key)):goldSettingSections[settingsSection]?.includes(key)).map(([key,value])=><label key={key}>{labels[key] ?? key.replaceAll('_',' ')}
        {key==='max_margin_usdt'?<input type="number" min="0.01" step="any" value={value===null?'':String(value)}
          onChange={e=>setDraft({...settings,[key]:e.target.value===''?null:e.target.valueAsNumber})}/>
        :key==='confirmation_minutes'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:Number(e.target.value)})}>
          {[1,5,15].map(minutes=><option key={minutes} value={minutes}>{minutes} min</option>)}
        </select>:key==='signal_family'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          {Object.entries(goldFamilies).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>:key==='sizing_mode'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="risk">Risk-based</option><option value="fixed_margin">Fixed margin target</option><option value="equity_fraction">Percentage of equity</option>
        </select>:key==='margin_mode'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="cross">Cross · Gold paper wallet</option><option value="isolated">Isolated · Position collateral</option>
        </select>:key==='profile_variant'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="opening_range">Completed opening range</option><option value="previous_session">Previous completed session</option>
        </select>:key==='profile_mode'?<select value={String(value)} onChange={e=>setDraft({...settings,[key]:e.target.value})}>
          <option value="ohlcv_estimated">OHLCV estimated</option><option value="trade_level">Require complete trades</option>
        </select>:typeof value==='boolean'?<input type="checkbox" checked={value} onChange={e=>setDraft({...settings,[key]:e.target.checked})}/>
          :<input type={typeof value==='number'?'number':['observation_start','profile_start','profile_end','signal_end'].includes(key)?'time':'text'}
            min={unified&&key==='leverage'?1:undefined} max={unified&&key==='leverage'?75:undefined}
            step={typeof value==='number'?'any':undefined} value={value??''} onChange={e=>setDraft({...settings,[key]:typeof value==='number'?e.target.valueAsNumber:e.target.value})}/>}
      </label>)}</div></div></div>
    </TerminalDialog>}
    {view==='Replay' && <>
      {research&&<>
        <div className="research-subheading"><p>Gold Engine / Strategy research</p><span className="research-status">Paper</span></div>
        <div className="research-tabs" role="group" aria-label="Gold backtesting mode">
          {([['single','Single Backtest'],['optimization','Filter Optimization'],['saved','Saved Runs']] as const).map(([mode,label])=>
            <button key={mode} aria-pressed={backtestMode===mode} onClick={()=>setBacktestMode(mode)}>{label}</button>)}
        </div>
        <GoldPresetSelector presets={savedPresets} value={savedPresets.some(item=>item.id===loadedPreset)?loadedPreset:''}
          onChange={id=>{setLoadedResult(undefined);setLoadedPreset(id);localStorage.setItem(goldPresetSelectionKey,id)}}/>
        {loadedResult&&<p>Backtest configuration #{loadedResult.id} from an optimization run <button onClick={()=>setLoadedResult(undefined)}>Clear</button></p>}
        <div hidden={backtestMode==='single'}>
          <GoldOptimization request={request} config={data.config} savedMode={backtestMode==='saved'}
            options={{start:istStamp(range.start),end:istStamp(range.end),capital,session,family,
              confirmation_minutes:confirmationMinutes?Number(confirmationMinutes):undefined}}
            historical={<><label>Historical period<select value={customPeriod?'custom':preset??'custom'} onChange={event=>{
              const days=Number(event.target.value)
              if(days){setCustomPeriod(false);setRange({...range,start:istInput(currentMinute-days*86_400_000),end:istInput(currentMinute)})}
              else setCustomPeriod(true)
            }}><option value="custom">Custom dates (IST)</option>{[7,30,90,180].map(days=><option key={days} value={days}>Last {days} days</option>)}</select></label></>}
            sessions={<label>Trading sessions<select value={session} onChange={event=>setSession(event.target.value)}>{['all','Sydney','Tokyo','London','New York'].map(name=>
              <option key={name} value={name}>{name==='all'?'All four sessions':name}</option>)}</select></label>}
            balance={<label>Starting balance (USDT)<input type="number" min="1" value={capital} onChange={event=>setCapital(+event.target.value)}/></label>}
            setup={<label>Signal family<select value={family} onChange={event=>setFamily(event.target.value)}>
              {Object.entries(goldFamilies).map(([id,label])=><option key={id} value={id}>{label}</option>)}
            </select></label>}
            advancedFields={<>
              {(['start','end'] as const).map(key=><label key={key}>{key==='start'?'Start (IST)':'End (IST)'}
                <input type="datetime-local" value={range[key]} onChange={event=>setRange({...range,[key]:event.target.value})}/></label>)}
              <label>Follow-through confirmation<select value={confirmationMinutes} onChange={event=>setConfirmationMinutes(event.target.value)}>
                <option value="">Saved strategy setting</option>{[1,5,15].map(minutes=><option key={minutes} value={minutes}>{minutes} min</option>)}
              </select></label>
            </>} customDates={customPeriod||!preset}
            preset={savedPresets.find(item=>item.id===loadedPreset)}
            onSaved={item=>setSavedPresets(old=>[...old.filter(previous=>previous.id!==item.id),item])}
            onLoadResult={(run,id)=>{setLoadedPreset('');setLoadedResult({run,id});setBacktestMode('single')}}
            onApplied={filters=>setData(current=>current?{...current,config:{...current.config,...filters}}:current)}/>
        </div>
      </>}
      {(!research||backtestMode==='single')&&<>
      <div className={research?'research-card research-single':undefined} style={research?undefined:{display:'contents'}}>
      {research&&<h2>Backtest configuration</h2>}
      <div className="fields backtest-fields">
        {unified&&!replayUsesSnapshot&&<><label>Instrument<input value="NCCOGOLD2USD-USDT" readOnly/></label>
          <label>Paper leverage (×)<input type="number" min="1" max="75" step="any" placeholder="Saved setting"
            value={replayLeverage} onChange={event=>setReplayLeverage(event.target.value)}/></label>
          <label>Initial wallet (USDT)<input type="number" min="1" value={capital} onChange={event=>setCapital(+event.target.value)}/></label>
          <label>Session<select value={session} onChange={event=>setSession(event.target.value)}>{['all','Sydney','Tokyo','London','New York'].map(name=>
            <option key={name} value={name}>{name==='all'?'All sessions':name}</option>)}</select></label>
          <label>Setup<select value={family} onChange={event=>setFamily(event.target.value)}>
            {Object.entries(goldFamilies).map(([id,label])=><option key={id} value={id}>{label}</option>)}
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
      <div className="actions">{[7].map(days=>
        <button key={days} onClick={()=>setRange({...range,start:istInput(currentMinute-days*86_400_000),end:istInput(currentMinute)})}>Last {days} days</button>)}</div>
        {unified&&!replayUsesSnapshot&&<label>Follow-through confirmation <select value={confirmationMinutes} onChange={event=>setConfirmationMinutes(event.target.value)}>
          <option value="">Saved strategy setting</option>
          {[1,5,15].map(minutes=><option key={minutes} value={minutes}>{minutes} min</option>)}
        </select></label>}
      <details><summary>Advanced validation</summary>
        {unified&&!replayUsesSnapshot&&<label>Paper entry filters <select value={entryFilters} onChange={event=>setEntryFilters(event.target.value)}>
          <option value="saved">Saved Gold settings</option><option value="on">All filters on</option>
          <option value="off">All filters off</option>
        </select></label>}
        <label><input type="checkbox" checked={range.holdout} onChange={e=>setRange({...range,holdout:e.target.checked})}/>
          Evaluate from the final third of complete {unified?'UTC days':'strategy windows'}</label>
        <p>Runs saved parameters on the tail of the range. Earlier data is excluded from the evaluated run, and no parameters are fitted.</p>
      </details>
      <button disabled={busy || !range.start || !range.end} onClick={()=>void runReplay()}>{busy?'Loading historical minutes…':'Run backtest'}</button>
      </div>
      {replay && unified && replay.candles && <><p>{replay.quality?.available}/{replay.quality?.expected} completed minute candles · {replay.funding_status} · {replay.baseline.profile_method}</p>
        <GoldTradingChart rows={replay.candles} run={replay.baseline as ReplayRun & VisualRun} market={replay.market_symbol} cutoff={replay.evaluation_start} initialEquity={replay.baseline.equity_curve[0]}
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
      {!!(replay.baseline as ReplayRun & VisualRun).breakdown?.length&&<GoldPerformance
        groups={(replay.baseline as ReplayRun & VisualRun).breakdown as GoldPerformanceGroup[]} net={replay.baseline.net_pnl}/>}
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
    </>}
  </section>
}
