import {Fragment,useEffect,useState} from 'react'
import {Tabs} from '../../app/AppShell'
import {IstDateTime} from '../../IstDateTime'
import {istInput,istStamp} from '../../backtestTime'
import {ProviderAccess} from './FineAlgoSettings'
import {ProgressChart} from './ProgressChart'
import {display,explainFineAlgoError,ist,labels,score,tally,tone,useFineAlgo,type Activity,type Analytics,type Bot,type Check,type Delivery,
  type History,type HistoryPair,type Overview,type Pair,type Request,type Settings} from './data'
import './finealgo.css'

const empty:Bot[]=[]
const id=(bot:string,symbol:string)=>JSON.stringify([bot,symbol])
const distinct=(values:string[])=>[...new Set(values)].sort()

function Filter({label,value,items,change}:{label:string;value:string;items:string[];change:(value:string)=>void}) {
  return <label>{label}<select value={value} onChange={event=>change(event.target.value)}>
    <option value="">All</option>{items.map(item=><option key={item}>{item}</option>)}
  </select></label>
}

const views=['Live Scanner','Bot Explorer','Pair History','Activity Timeline','Historical Analytics','Notification History'] as const
type View = typeof views[number]
const connections:Record<string,string> = {
  provider_policy:'Provider permission required',provider_access_denied:'Provider access denied',
  provider_unavailable:'Provider unavailable',provider_rate_limited:'Rate limited',
  invalid_response:'Invalid provider response',database_error:'Database error',
}
const telegramLabels:Record<string,string> = {
  sent:'Delivered',failed:'Delivery failed',pending:'Queued',ready:'Ready',private_chat_required:'Private chat required',
  token_missing:'Token missing',disabled:'Disabled',expired:'Delivery expired',cancelled:'Cancelled',
}

function ProviderStatus({overview,showDeliveries}:{overview:Overview;showDeliveries:()=>void}) {
  const {health,snapshot,snapshots,telegram}=overview
  const [clock,setClock]=useState(()=>Date.now()/1000)
  useEffect(()=>{
    const timer=window.setInterval(()=>setClock(Date.now()/1000),1000)
    return ()=>window.clearInterval(timer)
  },[])
  const bots=Object.values(snapshot?.bots??{})
  const pairs=bots.flatMap(bot=>bot.pairs)
  const seconds=Math.max(0,Math.ceil((health.due??health.next_scan??0)-clock))
  const connected=health.enabled&&health.status==='online'&&health.authorized&&!health.code
  const status=health.code?connections[health.code]??health.code:!health.enabled?'Monitoring disabled':
    health.fetching?'Fetching snapshot':connected?'Connected':'Waiting for first scan'
  const next=connected?(seconds?`${Math.floor(seconds/60)}m ${String(seconds%60).padStart(2,'0')}s`:'Awaiting update'):'—'
  return <>
    <div className="ai-status">
      <section className="ai-status-group" aria-label="Connection">
        <h2>Connection</h2>
        <strong className={connected?'green':health.code?'ai-attention':''}>{status}</strong>
        <dl>
          <div><dt>Monitoring</dt><dd>{health.enabled?'Enabled':'Disabled'}</dd></div>
          <div><dt>Provider engine</dt><dd>{snapshot?(snapshot.online?'Online at last scan':'Offline at last scan'):'Unknown'}</dd></div>
        </dl>
      </section>
      <section className="ai-status-group" aria-label="Scan coverage">
        <h2>Scan coverage</h2>
        <strong title={health.due?ist(health.due):undefined}>{next==='—'?'No scan scheduled':`Next scan · ${next}`}</strong>
        <dl>
          <div><dt>Last successful scan</dt><dd>{ist(health.last_scan!=null?health.last_scan/1e6:health.last_success)}</dd></div>
          <div><dt>Tracked setups</dt><dd>{bots.length} bots · {pairs.length} pairs · {pairs.filter(pair=>pair.state==='RUNNING').length} running</dd></div>
          <div><dt>Historical snapshots</dt><dd>{display(snapshots)}{overview.observations!=null&&` · ${display(overview.observations)} pair observations`}</dd></div>
        </dl>
      </section>
      <section className="ai-status-group" aria-label="Telegram">
        <h2>Telegram</h2>
        <strong className={telegram.status==='failed'?'red':telegram.status==='sent'?'green':''}>{telegramLabels[telegram.status]??telegram.status}</strong>
        <dl><div><dt>Last delivery</dt><dd>{ist(telegram.last_sent)}</dd></div></dl>
        <button className="ai-text-button" onClick={showDeliveries}>View delivery history</button>
      </section>
    </div>
    {health.reason&&<p className="ai-diagnostic" role="status">{health.reason}
      {health.authorized&&health.enabled&&!health.blocked&&health.due?` Next retry ${ist(health.due)}.`:''}</p>}
    {health.diagnostics&&<details className="ai-diagnostics">
      <summary>FineAlgo request diagnostics</summary>
      <dl>
        {overview.backend&&<div><dt>Backend version</dt><dd>Binocular {overview.backend.version} · FineAlgo API {overview.backend.finealgo_api} · PID {overview.backend.pid}</dd></div>}
        <div><dt>Next scheduled request</dt><dd>{health.authorized&&health.enabled&&!health.blocked&&health.due?ist(health.due):'—'}</dd></div>
        <div><dt>Request</dt><dd>{health.diagnostics.request_method} {health.diagnostics.request_url}</dd></div>
        <div><dt>Last request</dt><dd>{health.diagnostics.last_requested==null?'No request recorded':ist(health.diagnostics.last_requested)}</dd></div>
        <div><dt>HTTP status</dt><dd>{health.diagnostics.http_status??'No HTTP response recorded'}</dd></div>
        <div><dt>Response content type</dt><dd>{health.diagnostics.content_type??'—'}</dd></div>
        <div><dt>Local permission check</dt><dd>{health.diagnostics.permission_configured?'Approval recorded':'No approval recorded'} · {health.diagnostics.permission_setting}</dd></div>
        <div><dt>Monitoring configuration</dt><dd>{health.diagnostics.monitoring_enabled?'Enabled':'Disabled'} · Telegram reports {health.diagnostics.reports_enabled?`every ${health.diagnostics.report_frequency} min`:'disabled'}</dd></div>
        <div><dt>Background worker</dt><dd>{health.worker_running?'Running':'Stopped'} · {health.diagnostics.worker_state.replaceAll('_',' ')}</dd></div>
        {health.diagnostics.reason&&<div><dt>Reason</dt><dd>{health.diagnostics.reason}</dd></div>}
      </dl>
    </details>}
    {telegram.error&&<p className="ai-diagnostic" role="status">Telegram delivery · {telegram.error}</p>}
  </>
}

function BotCards({bots,active,select}:{bots:Bot[];active:string;select:(bot:string)=>void}) {
  return <div className="ai-bots">{bots.map(bot=>{
    const counts=bot.pairs.reduce<Record<string,number>>((values,pair)=>{
      values[pair.state]=(values[pair.state]??0)+1
      if(pair.trend)values[pair.trend]=(values[pair.trend]??0)+1
      return values
    },{})
    const scores=bot.pairs.map(score).filter((value):value is number=>value!==null)
    const mean=scores.length?scores.reduce((sum,value)=>sum+value,0)/scores.length:null
    return <button key={bot.id} aria-pressed={active===bot.id} onClick={()=>select(bot.id)}>
      <strong className="ai-bot-name">{bot.icon} {bot.name}</strong>
      <small>{bot.timeframe||'—'} · {bot.pairs.length} tracked · {bot.style||'—'}</small>
      <span>{counts.LOOKING??0} looking · {counts.PAUSED??0} paused · {counts.RUNNING??0} running</span>
      <span><span className="green">↑ {counts.UP??0}</span> · <span className="red">↓ {counts.DOWN??0}</span> · {bot.pairs.length-(counts.UP??0)-(counts.DOWN??0)} unknown</span>
      <span>{mean==null?'Conditions unavailable':`${mean.toFixed(0)}% average conditions passed`}</span>
      {mean!=null&&<progress max="100" value={mean} aria-label={bot.name+' average conditions passed'}/>}
      <small>Provider live {bot.live.closed??'—'} closed · 1y backtest {bot.bt.y1??'—'}</small>
    </button>
  })}</div>
}

function Comparison({current,previous}:{current:Pair;previous?:Pair|null}) {
  const old=new Map(previous?.checks.map(check=>[check.id,check]))
  const latest=new Map(current.checks.map(check=>[check.id,check]))
  const keys=[...new Set([...latest.keys(),...old.keys()])]
  const value=(check?:Check)=>check?<span className={check.ok==null?'':check.ok?'green':'red'}>
    {check.ok==null?'Unknown':check.ok?'✓ Pass':'✕ Fail'}{check.text&&<small>{check.text}</small>}</span>:<span>—</span>
  return <>
    <p>Previous {tally(previous)} · {previous?.state??'—'} · Current {tally(current)} · {current.state}
      {current.restricted&&' · 🔒 Entry and exit details are member-restricted'}</p>
    <div className="ai-checks">{keys.map(key=><article key={key}>
      <h3>{(latest.get(key)??old.get(key))?.label}</h3>
      <div><div><b>Previous</b>{value(old.get(key))}</div><div><b>Current</b>{value(latest.get(key))}</div></div>
    </article>)}</div>
    {!keys.length&&<p>No public checks in this observation.</p>}
  </>
}

function pairChanges(current:Pair,previous:Pair|null) {
  if(!previous)return 'First recorded observation'
  const changes:string[]=[]
  if(previous.source_state!==current.source_state)changes.push(`${previous.source_state} → ${current.source_state}`)
  if(previous.passed!==current.passed||previous.total!==current.total)changes.push(`Conditions ${tally(previous)} → ${tally(current)}`)
  if(previous.trend!==current.trend)changes.push(`Trend ${previous.trend??'—'} → ${current.trend??'—'}`)
  if(previous.side!==current.side&&!current.restricted)changes.push('Public direction changed')
  const earlier=new Map(previous.checks.map(check=>[check.id,check]))
  const later=new Map(current.checks.map(check=>[check.id,check]))
  const changed=[...new Set([...earlier.keys(),...later.keys()])].filter(key=>{
    const old=earlier.get(key),next=later.get(key)
    return !old||!next||old.ok!==next.ok||old.text!==next.text||old.label!==next.label
  }).length
  if(changed)changes.push(`${changed} check${changed===1?'':'s'} changed`)
  if(previous.price!==current.price)changes.push('Price changed')
  return changes.join(' · ')||'No changes'
}

function PairHistory({request,bot,symbol,range,stamp}:{request:Request;bot:string;symbol:string;range:string;stamp:number}) {
  const [cursors,setCursors]=useState<number[]>([])
  const [expanded,setExpanded]=useState<number|null>(null)
  const before=cursors.at(-1)
  const params=new URLSearchParams(range)
  params.set('bot',bot)
  params.set('symbol',symbol)
  params.set('limit','100')
  if(before!=null)params.set('before',String(before))
  const history=useFineAlgo<History>(request,`finealgo/history?${params}`,before==null?stamp:0)
  if(history?.error)return <p role="alert">{history.error}</p>
  if(!history?.value)return <p role="status">Loading pair history…</p>
  const {rows,next_before:next,preceding}=history.value
  return <>
    {!rows.length&&<p>No matching historical observations.</p>}
    {!!rows.length&&<>
      <p>Newest first. Charts cover this page of observations. Trend and direction belong to the timestamp shown.</p>
      <div className="ai-history-charts">
        <div><h3>Condition progression</h3><ProgressChart rows={rows}/></div>
        <div><h3>Observed price</h3><ProgressChart rows={rows} metric="price"/></div>
      </div>
      <div className="table-wrap"><table>
        <thead><tr>{['Scan (IST)','Observed price','State','Public direction','Observed trend','Conditions','Checks','Changes'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{rows.map((row,index)=>{
          const earlier=rows[index+1]??preceding??null
          return <Fragment key={row.stamp}>
            <tr><td>{ist(row.stamp/1e6)}</td><td>{display(row.price)}</td><td>{row.source_state}</td>
              <td>{row.restricted?'Restricted':row.side??'—'}</td><td className={tone(row.trend)}>{row.trend??'—'}</td>
              <td>{tally(row)}</td><td><button aria-expanded={expanded===row.stamp}
                onClick={()=>setExpanded(expanded===row.stamp?null:row.stamp)}>{row.checks.length} public checks</button></td>
              <td className="ai-change-cell">{pairChanges(row,earlier)}</td></tr>
            {expanded===row.stamp&&<tr className="ai-history-detail"><td colSpan={8}>
              <p>Scan {ist(row.stamp/1e6)} · Retrieved {ist(row.retrieved)} · 24h change {row.chg24==null?'—':display(row.chg24)+'%'}</p>
              {earlier&&<p>Preceding observation {ist(earlier.stamp/1e6)}</p>}
              <Comparison current={row} previous={earlier}/>
            </td></tr>}
          </Fragment>
        })}</tbody>
      </table></div>
    </>}
    <div className="ai-controls ai-pairs" aria-label="Pair history pages">
      <button disabled={!cursors.length} onClick={()=>{setCursors(value=>value.slice(0,-1));setExpanded(null)}}>Newer page</button>
      <span>Page {cursors.length+1} · {rows.length} observations</span>
      <button disabled={next==null} onClick={()=>{if(next!=null){setCursors(value=>[...value,next]);setExpanded(null)}}}>Older page</button>
    </div>
  </>
}

export default function AnalystIntelligence({request,openSettings}:{request:Request;openSettings:()=>void}) {
  const [tab,setTab]=useState<View>('Live Scanner')
  const [reload,setReload]=useState(0)
  const overview=useFineAlgo<Overview>(request,'finealgo/overview',reload,6000)
  const [providerOpen,setProviderOpen]=useState(false)
  const config=useFineAlgo<Settings>(request,tab==='Pair History'||providerOpen?'finealgo/settings':null,reload,providerOpen?10000:0)
  const deliveries=useFineAlgo<Delivery[]>(request,tab==='Notification History'?'finealgo/deliveries':null,reload,6000)
  const [selection,setSelection]=useState('')
  const [filters,setFilters]=useState({bot:'',symbol:'',timeframe:'',state:'',trend:'',minimum:''})
  const [start,setStart]=useState('')
  const [end,setEnd]=useState('')
  const [notice,setNotice]=useState('')
  const [busy,setBusy]=useState(false)
  const [rangeHours,setRangeHours]=useState('24')
  const customDate=rangeHours==='custom'
  const snapshot=overview?.value?.snapshot
  const bots=snapshot?Object.values(snapshot.bots):empty
  const visible=bots.flatMap(bot=>bot.pairs.map(pair=>({bot,pair}))).filter(({bot,pair})=>
    (!filters.bot||bot.id===filters.bot)&&(!filters.symbol||pair.symbol===filters.symbol)&&
    (!filters.timeframe||bot.timeframe===filters.timeframe)&&(!filters.state||pair.state===filters.state)&&
    (!filters.trend||(pair.trend??'Unknown')===filters.trend)&&(!filters.minimum||(score(pair)??-1)>=Number(filters.minimum)))
  const universe=config?.value?.universe??Object.fromEntries(bots.map(bot=>[bot.id,bot.pairs.map(pair=>pair.symbol)]))
  const options=Object.entries(universe).flatMap(([bot,symbols])=>symbols.map(symbol=>({bot,symbol,key:id(bot,symbol)})))
  const firstVisible=visible[0]
  const selected=options.find(item=>item.key===selection) ??
    (firstVisible?{bot:firstVisible.bot.id,symbol:firstVisible.pair.symbol,key:id(firstVisible.bot.id,firstVisible.pair.symbol)}:options[0])
  const from=start?istStamp(start)*1000:0
  const to=end?(istStamp(end)+59_999)*1000:1e17
  const datesValid=Number.isFinite(from)&&Number.isFinite(to)&&from<=to
  const range=new URLSearchParams(customDate?{start:String(from),end:String(to)}:{window_hours:rangeHours})
  const activity=useFineAlgo<Activity[]>(request,tab==='Activity Timeline'&&datesValid?`finealgo/activity?${range}`:null,snapshot?.stamp??0,15_000)
  const analytics=useFineAlgo<Analytics[]>(request,tab==='Historical Analytics'&&datesValid?`finealgo/analytics?${range}`:null,snapshot?.stamp??0,15_000)
  const filteredEvents=(activity?.value??[]).filter(event=>
    (!filters.bot||event.bot===filters.bot)&&(!filters.symbol||event.symbol===filters.symbol))

  async function action(action:'start'|'stop'|'refresh'|'test'){
    setBusy(true)
    setNotice('')
    try {
      if(action==='test'){
        await request('finealgo/test','POST',{})
        setTab('Notification History')
        setNotice('Telegram test queued. Delivery status is shown below.')
      }else{
        const health=await request<Overview['health']>(`finealgo/monitor/${action}`,'POST',{})
        setNotice(action==='refresh'&&health.due&&health.due>Date.now()/1000
          ?`Refresh scheduled for ${ist(health.due)}.`:action==='stop'?'Monitoring stopped.':'Worker notified.')
      }
      setReload(value=>value+1)
    }catch(error){setNotice(explainFineAlgoError(error))}
    finally{setBusy(false)}
  }
  function openPair(bot:string,symbol:string){
    setSelection(id(bot,symbol))
    setTab('Pair History')
  }
  const dateFields=<div className="ai-date">
    <label>Time range <select value={rangeHours} onChange={event=>{
      const value=event.target.value
      setRangeHours(value)
      if(value==='custom'&&!start&&!end){setStart(istInput(Date.now()-86_400_000));setEnd(istInput(Date.now()))}
    }}>
      <option value="1">Last 1 hour</option><option value="6">Last 6 hours</option><option value="24">Last 24 hours</option>
      <option value="168">Last 7 days</option><option value="720">Last 30 days</option><option value="custom">Custom range</option>
    </select></label>
    {customDate&&<><IstDateTime label="From" value={start} onChange={setStart}/><IstDateTime label="Through" value={end} onChange={setEnd}/></>}
    {!datesValid&&<p role="alert">Choose a valid IST date range.</p>}
  </div>
  const totals=bots.flatMap(bot=>bot.pairs)
  const explored=bots.find(bot=>bot.id===filters.bot)
  return <section className="analyst-intelligence">
    <header className="ai-header">
      <div><h1>Analyst Intelligence</h1><p>FineAlgo public market scanner</p></div>
      <div className="ai-controls" role="group" aria-label="Monitoring and notifications">
        <div className="ai-control-group">
          {overview?.value?.health.enabled
            ?<button disabled={busy} onClick={()=>void action('stop')}>Stop monitoring</button>
            :<button className="primary" disabled={busy||!overview?.value?.health.authorized} onClick={()=>void action('start')}>Start monitoring</button>}
          {overview?.value?.health.enabled&&overview.value.health.authorized&&!overview.value.health.blocked
            ?<button disabled={busy} onClick={()=>void action('refresh')}>Refresh now</button>
            :<button onClick={()=>setReload(value=>value+1)}>Check status</button>}
        </div>
        <div className="ai-control-group">
          <button onClick={openSettings}>Notification settings</button>
          <button disabled={busy||!overview?.value} onClick={()=>void action('test')}>Test Telegram</button>
        </div>
      </div>
    </header>
    {notice&&<p className="ai-diagnostic" role="status">{notice}</p>}
    {overview?.error&&<p className="ai-diagnostic red" role="alert">{overview.error}</p>}
    {overview?.value&&<ProviderStatus overview={overview.value} showDeliveries={()=>setTab('Notification History')}/>}
    {!overview?.value&&!overview?.error&&<p role="status">Connecting to the local backend…</p>}
    {overview?.value&&<details className="ai-section" open={providerOpen} onToggle={event=>setProviderOpen(event.currentTarget.open)}>
      <summary>Provider setup</summary>
      {providerOpen&&(config?.value?<ProviderAccess request={request} settings={config.value} onChange={()=>setReload(value=>value+1)}/>:
        <p role={config?.error?'alert':'status'}>{config?.error??'Loading provider settings…'}</p>)}
    </details>}
    {!!bots.length&&<BotCards bots={bots} active={filters.bot} select={bot=>{setFilters(current=>({...current,bot}));setTab('Bot Explorer')}}/>}
    <Tabs items={[...views]} selected={tab} onChange={value=>setTab(value as View)} label="Analyst Intelligence views"/>
    {tab==='Live Scanner'&&<section className="ai-section"><h2>Live Scanner</h2>
      {snapshot?<><p>{totals.length} setups · {totals.filter(p=>p.state==='LOOKING').length} looking · {totals.filter(p=>p.state==='PAUSED').length} paused · {totals.filter(p=>p.state==='RUNNING').length} running · {snapshot.source==='import'?'Imported':'Retrieved'} {ist(snapshot.retrieved)}</p>
      <div className="fields">
        <label>Bot<select value={filters.bot} onChange={event=>{setFilters({...filters,bot:event.target.value});setSelection('')}}>
          <option value="">All</option>{Object.keys(universe).map(bot=><option key={bot} value={bot}>{snapshot?.bots[bot]?.name??bot}</option>)}
        </select></label>
        <Filter label="Pair" value={filters.symbol} items={distinct(options.map(option=>option.symbol))} change={symbol=>{setFilters({...filters,symbol});setSelection('')}}/>
        <Filter label="Timeframe" value={filters.timeframe} items={distinct(bots.map(bot=>bot.timeframe).filter(Boolean))} change={timeframe=>setFilters({...filters,timeframe})}/>
        <Filter label="State" value={filters.state} items={distinct(totals.map(pair=>pair.state))} change={state=>setFilters({...filters,state})}/>
        <Filter label="Trend" value={filters.trend} items={['UP','DOWN','Unknown']} change={trend=>setFilters({...filters,trend})}/>
        <label>Min. conditions passed (%)<input type="number" min="0" max="100" value={filters.minimum} onChange={event=>setFilters({...filters,minimum:event.target.value})}/></label>
      </div>
      <div className="table-wrap"><table><thead><tr>{['Bot','Pair','TF','State','Trend','Conditions','Price','24h'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{visible.map(({bot,pair})=><tr key={id(bot.id,pair.symbol)} className={selected?.key===id(bot.id,pair.symbol)?'ai-selected':undefined}>
          <td>{bot.name}</td><td><button onClick={()=>openPair(bot.id,pair.symbol)}>{pair.symbol}</button></td><td>{bot.timeframe}</td>
          <td>{pair.state==='UNKNOWN'?pair.source_state:pair.state}{pair.restricted&&' 🔒'}</td><td className={tone(pair.trend)}>{pair.trend??'—'}</td>
          <td>{tally(pair)} {score(pair)!=null&&<progress aria-label={pair.symbol+' conditions passed'} max="100" value={score(pair)??0}/>}</td>
          <td>{display(pair.price)}</td><td className={pair.chg24==null?'':pair.chg24>=0?'green':'red'}>{pair.chg24==null?'—':`${display(pair.chg24)}%`}</td>
        </tr>)}</tbody></table></div>
      {!visible.length&&<p className="ai-empty">No scanner rows match these filters.</p>}</>:
        <div className="ai-empty">
          <strong>{overview?.error?'Scanner unavailable':overview?.value?.health.code==='provider_policy'?'Waiting for FineAlgo access':
            overview?.value?.health.code?connections[overview.value.health.code]:overview?.value?.health.enabled===false?'Monitoring is off':'Waiting for the first scan'}</strong>
          <p>{overview?.error?'Reconnect to the Binocular backend and check status.':overview?.value?.health.code==='provider_policy'?
            'Record genuine FineAlgo approval under Provider setup above to start polling.':
            overview?.value?.health.enabled===false?'Start monitoring to retrieve the latest available snapshot.':
            'The worker records scans automatically when data becomes available.'}</p>
        </div>}
    </section>}
    {tab==='Pair History'&&<section className="ai-section"><h2>Pair History</h2>
      {dateFields}
      <div className="fields">
        <label>Bot and pair<select value={selected?.key??''} onChange={event=>setSelection(event.target.value)}>
          {!selected&&<option value="">Select a pair</option>}
          {options.map(option=><option key={option.key} value={option.key}>{snapshot?.bots[option.bot]?.name??option.bot} · {option.symbol}</option>)}
        </select></label>
      </div>
      {config?.error&&<p role="alert">{config.error}</p>}
      {datesValid&&(selected?<PairHistory key={JSON.stringify([selected.key,range.toString()])}
        request={request} bot={selected.bot} symbol={selected.symbol} range={range.toString()} stamp={snapshot?.stamp??0}/>:
        <p>Select a recorded bot and pair.</p>)}
    </section>}
    {tab==='Activity Timeline'&&<section className="ai-section"><h2>Activity Timeline</h2>{dateFields}
      {activity?.error&&<p role="alert">{activity.error}</p>}
      {filteredEvents.length?<ul className="ai-timeline">{filteredEvents.map(event=><li key={event.id}>
        <time>{ist(event.stamp==null?event.observed:event.stamp/1e6)}</time>
        <strong>{labels[event.kind]??event.kind}</strong><span>{event.name} {event.symbol} {event.reason}
          {event.conditions?.length? ' · '+event.conditions.map(check=>check.label).join(', '):''}</span>
      </li>)}</ul>:!activity?.error&&datesValid&&<p>{activity?.value?'No changes in this range.':'Loading activity…'}</p>}
    </section>}
    {tab==='Bot Explorer'&&<section className="ai-section"><h2>Bot Explorer</h2>
      {!!bots.length&&<label className="ai-explorer-select">Bot<select value={filters.bot} onChange={event=>setFilters({...filters,bot:event.target.value})}>
        <option value="">All bots</option>{bots.map(bot=><option key={bot.id} value={bot.id}>{bot.name}</option>)}
      </select></label>}
      {explored&&<>
        {explored.how&&<p>{explored.how}</p>}
        <div className="ai-controls ai-pairs">{explored.pairs.map(pair=><button key={pair.symbol} onClick={()=>openPair(explored.id,pair.symbol)}>
          {pair.symbol} · {tally(pair)} · <span className={tone(pair.trend)}>{pair.trend??pair.state}</span>
        </button>)}</div>
      </>}
      {bots.length?<><p>Backtests and live figures are reported by FineAlgo. Binocular measures condition history from recorded scans.</p>
      <div className="table-wrap"><table><thead><tr>{['Bot','1y backtest','3y backtest','Max. drawdown','Provider closed trades','Provider win rate','Provider total R'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{bots.filter(bot=>!filters.bot||bot.id===filters.bot).map(bot=><tr key={bot.id}>
          <td title={bot.how}>{bot.name}</td><td>{bot.bt.y1??'—'}</td><td>{bot.bt.y3??'—'}</td><td>{bot.bt.dd??'—'}</td>
          <td>{bot.live.closed??'—'}</td><td>{bot.live.win_rate==null?'—':`${bot.live.win_rate}%`}</td><td>{bot.live.total_r??'—'}</td>
        </tr>)}</tbody></table></div></>:<p className="ai-empty">Bot data appears after the first recorded scan.</p>}
    </section>}
    {tab==='Historical Analytics'&&<section className="ai-section"><h2>Historical Analytics</h2>
      {dateFields}
      {analytics?.error&&<p role="alert">{analytics.error}</p>}
      {analytics?.value?.length?<div className="table-wrap"><table>
        <thead><tr>{['Bot','Observations','Distinct pairs','Avg. conditions passed','Looking','Running','Paused','Trend up','Trend down'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{analytics.value.map(row=><tr key={row.bot}><td>{snapshot?.bots[row.bot]?.name??row.bot}</td>
          <td>{row.observations}</td><td>{row.pairs}</td><td>{row.average_score==null?'—':row.average_score.toFixed(1)+'%'}</td>
          <td>{row.looking}</td><td>{row.running}</td><td>{row.paused}</td><td>{row.up}</td><td>{row.down}</td>
        </tr>)}</tbody></table></div>:!analytics?.error&&datesValid&&<p>{analytics?.value?'No matching observations.':'Loading analytics…'}</p>}
    </section>}
    {tab==='Notification History'&&<section className="ai-section"><h2>Notification History</h2>
      {deliveries?.error&&<p role="alert">{deliveries.error}</p>}
      {deliveries?.value?.length?<div className="table-wrap"><table><thead><tr>{['Updated (IST)','Type','Status','Attempts','Error'].map(label=><th key={label}>{label}</th>)}</tr></thead>
        <tbody>{deliveries.value.map(item=><tr key={item.id}><td>{ist(item.updated)}</td>
          <td>{item.scope.replace('finealgo_','')}</td><td>{item.status}</td><td>{item.attempts}</td><td>{item.error??'—'}</td></tr>)}</tbody>
      </table></div>:!deliveries?.error&&<p>{deliveries?.value?'No FineAlgo deliveries recorded.':'Loading delivery history…'}</p>}
    </section>}
  </section>
}
