import {useEffect,useState} from 'react'
import {VirtualRows} from './VirtualRows'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
type Order = {id:string;symbol?:string;kind?:string;state?:string;entry_id?:string;time:number;pnl?:number;side?:number;
  quantity?:number;fill?:number;fill_price?:number;stop?:number;target?:number;session_id?:string}
export type Session = {id:string;name:string;phase:string;start:number;end:number;freeze:number;levels?:{vah:number;val:number;poc:number};
  latest_by_family?:Record<string,{side:number}>; latest_signal?:{side:number;family:string}}
type ArchiveGold = {id:string;name:string;running:boolean;symbol:string;account:{balance:number;unrealized:number;position:Order|null};orders:Order[]}
type Portfolio = {id:string;name:string;selected:boolean;running:boolean;calendar?:{next_signal:number|null;skipped:string|null;sessions?:Session[]};availability?:{status:string};
  account:{balance:number;daily:number;realized:number;unrealized:number;positions:Order[];orders:Order[];exposure?:number;active_risk?:number};
  metrics:{win_rate:number|null;profit_factor:number|null;realized_drawdown:number;closed_trades:number}}
type Worker = {id:string;status:string;heartbeat:number|null;last_data:number|null;consecutive_failures:number;restarts:number}
type Dashboard = {portfolios:Portfolio[];scanner:string;service:string;websocket:boolean; subscriptions:number;strategy_streams:number;
  gold_heartbeat:number|null; ny_heartbeat:number|null;emergency_stop:boolean;rest_requests:number;rest_cache_hits:number;
  resources?:{cpu_percent:number;peak_rss_mib:number};websocket_reconnects?:number;
  workers?:Worker[];pending_deliveries?:Record<string,number>;
  combined:Record<'balance'|'realized'|'unrealized'|'daily'|'equity'|'positions'|'exposure',number>}
const value=(number?:number|null)=>number==null?'—':number.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})
const stamp=(time:number)=>new Date(time).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})

export function Portfolios({request,view,navigate}:{request:Request;view:string;
  navigate:(page:string,portfolio?:string)=>void}) {
  const [archivePage,setArchivePage]=useState(0)
  const [goldArchive,setGoldArchive]=useState<ArchiveGold[]>([])
  const [archive,setArchive]=useState<{label:string;orders:Order[];positions:Order[]}|null>(null)
  const [data,setData]=useState<Dashboard|null>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [loadError,setLoadError]=useState('')
  useEffect(()=>{
    if(busy)return
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      let refresh=view!=='Legacy archive'
      try {
        if(view==='Legacy archive'){
          const [result,legacy]=await Promise.all([
            request<NonNullable<typeof archive>>('portfolios/archive','GET',undefined,controller.signal),
            request<ArchiveGold[]>(`portfolios/archive/gold?offset=${archivePage*200}`,'GET',undefined,controller.signal),
          ])
          refresh=legacy.some(item=>item.running)
          if(!controller.signal.aborted){setArchive(result);setGoldArchive(legacy);setLoadError('')}
        }else{
          const result=await request<Dashboard>('portfolios','GET',undefined,controller.signal)
          if(!controller.signal.aborted){setData(result);setLoadError('')}
        }
      } catch {
        if(!controller.signal.aborted)setLoadError('Portfolio data is temporarily unavailable.')
      }
      if(!controller.signal.aborted && refresh)timer=window.setTimeout(load,10_000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,busy,view,archivePage])
  async function action(item:Portfolio) {
    setBusy(true);setError('')
    try {
      await request('portfolios/'+item.id+'/'+(item.running?'pause':'start'),'POST',{})
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  async function close(item:Pick<Portfolio,'id'|'name'>,row:Order) {
    const entryId=row.entry_id??row.id
    if(!entryId || !window.confirm(`Close this simulated ${item.name} position at the latest completed mark?`))return
    setBusy(true);setError('')
    try {
      await request('portfolios/'+item.id+'/close','POST',{symbol:row.symbol,entry_id:entryId})
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  async function resumeRecovery(id:string) {
    setBusy(true);setError('')
    try {await request('portfolios/'+id+'/start','POST',{})}
    catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  if(view==='Legacy archive')return <section className="panel settings">
    <h2>Legacy archive</h2>
    {error && <p role="alert">{error}</p>}
    {loadError && <p role="alert">{loadError}</p>}
    {goldArchive.map(item=><details key={item.id}><summary>{item.name} · {value(item.account.balance+item.account.unrealized)} USDT archived equity</summary>
      {item.account.position&&<p>{item.running?'Recovery running':'Paper position retained'} · {item.symbol}
        {!item.running&&<button disabled={busy} onClick={()=>void resumeRecovery(item.id)}>Resume paper recovery</button>}
        <button disabled={busy} onClick={()=>void close(item,{...item.account.position!,symbol:item.symbol})}>Close legacy paper position</button></p>}
      <VirtualRows label={item.name+' archived history'} rows={item.orders} headers={['Time (IST)','Market','Event','P&L (USDT)']}
        render={row=><tr key={row.id}><td>{stamp(row.time)}</td><td>{row.symbol??item.symbol}</td><td>{row.kind}</td><td>{value(row.pnl)}</td></tr>}/>
    </details>)}
    <div className="actions"><button disabled={!archivePage} onClick={()=>setArchivePage(archivePage-1)}>Previous legacy Gold page</button>
      <button disabled={!goldArchive.some(item=>item.orders.length===200)} onClick={()=>setArchivePage(archivePage+1)}>Next legacy Gold page</button></div>
    {archive && <details><summary>{archive.label}</summary><p>{archive.orders.length} historical orders · {archive.positions.length} archived positions</p>
      <VirtualRows label="Archived paper records" rows={[...archive.orders,...archive.positions]}
        headers={['Market','Event','Time (IST)','P&L']} render={(row,index)=>
          <tr key={row.id+':'+index} aria-rowindex={index+2}>
            <td>{row.symbol}</td><td>{index>=archive.orders.length?'Archived open position':row.state}</td>
            <td>{stamp(row.time)}</td><td>{value(row.pnl)}</td>
          </tr>}/></details>}
  </section>
  if(!data)return <p role="status">{loadError || 'Loading paper portfolios…'}</p>
  return <>
    {error && <p role="alert">{error}</p>}
    {loadError && <p role="alert">{loadError}</p>}
    {view==='System health' && <section className="panel settings">
      <h2>Backend health</h2>
      <dl className="levels">
        <div><dt>Service</dt><dd>{data.service==='launchd'?'LaunchAgent':'Foreground backend'}</dd></div>
        <div><dt>Scanner</dt><dd>{data.scanner}</dd></div>
        <div><dt>WebSocket</dt><dd>{data.websocket?'Connected':'Disconnected'}</dd></div>
        {data.resources && <>
          <div><dt>Backend CPU</dt><dd>{data.resources.cpu_percent}%</dd></div>
          <div><dt>Peak backend RAM</dt><dd>{data.resources.peak_rss_mib} MiB</dd></div>
          <div><dt>WebSocket reconnects</dt><dd>{data.websocket_reconnects}</dd></div>
        </>}
        {data.pending_deliveries && <>
          <div><dt>Telegram pending</dt><dd>{data.pending_deliveries.notification_outbox}</dd></div>
          <div><dt>macOS pending</dt><dd>{data.pending_deliveries.mac_notification}</dd></div>
        </>}
        <div><dt>Scanner subscriptions</dt><dd>{data.subscriptions}</dd></div>
        <div><dt>Strategy streams</dt><dd>{data.strategy_streams}</dd></div>
        <div><dt>BingX REST calls</dt><dd>{data.rest_requests}</dd></div>
        <div><dt>REST cache hits</dt><dd>{data.rest_cache_hits}</dd></div>
      </dl>
      {data.workers && <div className="table-wrap"><table>
        <thead><tr>{['Paper worker','Status','Heartbeat (IST)','Last data (IST)','Failed checks','Restarts'].map(label=><th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{data.workers.map(worker=><tr key={worker.id}>
          <th scope="row">{data.portfolios.find(item=>item.id===worker.id)?.name??worker.id}</th>
          <td>{worker.status}</td><td>{worker.heartbeat?stamp(worker.heartbeat):'—'}</td>
          <td>{worker.last_data?stamp(worker.last_data):'—'}</td><td>{worker.consecutive_failures}</td><td>{worker.restarts}</td>
        </tr>)}</tbody>
      </table></div>}
    </section>}
    {view!=='System health' && <>
      {view==='Overview' && <section className="panel settings portfolio-wide">
        <h2>Combined virtual portfolio</h2>
        <dl className="levels">
          <div><dt>Equity (USDT)</dt><dd>{value(data.combined.equity)}</dd></div>
          <div><dt>Exposure (USDT)</dt><dd>{value(data.combined.exposure)}</dd></div>
          <div><dt>Open positions</dt><dd>{data.combined.positions}</dd></div>
          <div><dt>Daily P&L (IST)</dt><dd>{value(data.combined.daily)}</dd></div>
          <div><dt>Realized P&L</dt><dd>{value(data.combined.realized)}</dd></div>
          <div><dt>Unrealized P&L</dt><dd>{value(data.combined.unrealized)}</dd></div>
        </dl>
      </section>}
      <div className="portfolio-grid">{data.portfolios.map(item=><section className="panel settings" key={item.id}>
        <div className="panel-title"><h2>{item.name}</h2><span>{item.running?'Running':'Paused'}</span></div>
        <dl className="levels">
          <div><dt>Virtual equity (USDT)</dt><dd>{value(item.account.balance+item.account.unrealized)}</dd></div>
          <div><dt>Daily P&L (IST)</dt><dd>{value(item.account.daily)}</dd></div>
          <div><dt>Realized P&L</dt><dd>{value(item.account.realized)}</dd></div>
          <div><dt>Unrealized P&L</dt><dd>{value(item.account.unrealized)}</dd></div>
          <div><dt>Win rate</dt><dd>{item.metrics.win_rate==null?'—':value(item.metrics.win_rate*100)+'%'}</dd></div>
          <div><dt>Profit factor</dt><dd>{value(item.metrics.profit_factor)}</dd></div>
          <div><dt>Open positions</dt><dd>{item.account.positions.length}</dd></div>
          <div><dt>Closed trades</dt><dd>{item.metrics.closed_trades}</dd></div>
          {item.account.exposure!=null && <div><dt>Exposure</dt><dd>{value(item.account.exposure)}</dd></div>}
          {item.account.active_risk!=null && <div><dt>Active risk</dt><dd>{value(item.account.active_risk)}</dd></div>}
        </dl>
        {item.availability && <p>{item.availability.status} · Next signal window {item.calendar?.next_signal?stamp(item.calendar.next_signal)+' IST':'—'}</p>}
        {item.calendar?.skipped && <p role="status">{item.calendar.skipped}</p>}
        {view==='Overview' && item.account.orders[0] && <p>Latest event · {item.account.orders[0].state??item.account.orders[0].kind}</p>}
        <div className="actions">
          <button disabled={busy || data.emergency_stop || !item.selected} onClick={()=>void action(item)}>{item.running?'Pause':'Start paper'}</button>
          <button onClick={()=>navigate('Strategy',item.id)}>Strategy settings</button>
          {item.id==='binocular' && <button onClick={()=>navigate('Execution limits',item.id)}>Execution limits</button>}

        </div>
      </section>)}</div>
      <SessionMonitor sessions={data.portfolios.find(item=>item.id==='gold_unified')?.calendar?.sessions??[]}
        position={data.portfolios.find(item=>item.id==='gold_unified')?.account.positions[0]}/>
      <section className="panel settings portfolio-wide"><h2>Active paper positions</h2>
        {data.combined.positions===0?<p>No open paper positions.</p>:<div className="table-wrap"><table><thead><tr>
          {['Portfolio','Instrument','Direction','Quantity','Entry','Stop','Target',''].map(label=><th key={label}>{label}</th>)}
        </tr></thead><tbody>{data.portfolios.flatMap(item=>item.account.positions.map(row=>
          <tr key={row.entry_id??row.id}><td>{item.name}</td><td>{row.symbol}</td><td>{row.side===1?'Long':'Short'}</td>
            <td>{row.quantity?.toLocaleString(undefined,{maximumFractionDigits:4})}</td><td>{value(row.fill??row.fill_price)}</td>
            <td>{value(row.stop)}</td><td>{value(row.target)}</td><td><button disabled={busy} onClick={()=>void close(item,row)}>Close paper position</button></td></tr>))}
        </tbody></table></div>}
      </section>
    </>}
  </>
}


export function SessionMonitor({sessions,position,embedded}:{sessions:Session[];position?:Pick<Order,'session_id'|'side'>;embedded?:boolean}) {
  const [now,setNow]=useState(Date.now)
  useEffect(()=>{const interval=window.setInterval(()=>setNow(Date.now()),1000);return ()=>window.clearInterval(interval)},[])
  const remaining=(target:number)=>{
    const gap=Math.max(0,Math.ceil((target-now)/1000))
    return `${Math.floor(gap/3600)}h ${Math.floor(gap%3600/60)}m ${gap%60}s`
  }
  if(!sessions.length)return null
  return <section className={embedded?undefined:"panel settings portfolio-wide"}><h2>Gold sessions</h2><div className="table-wrap"><table>
    <thead><tr>{['Session','Status','Open (IST)','Close (IST)','Countdown','Profile',...(embedded?['VAH','POC','VAL','Latest breakout','Latest reversal']:['Latest signal']),'Position'].map(label=><th key={label}>{label}</th>)}</tr></thead>
    <tbody>{sessions.map(session=><tr key={session.id}><th scope="row">{session.name}</th><td>{session.phase}</td>
      <td>{stamp(session.start)}</td><td>{stamp(session.end)}</td><td>{session.end>now?remaining(session.start>now?session.start:session.end):'—'}</td>
      <td>{session.levels?'Frozen':session.phase==='Profile building'?'Building':'—'}</td>
      {embedded?<><td>{value(session.levels?.vah)}</td><td>{value(session.levels?.poc)}</td><td>{value(session.levels?.val)}</td>
        {['breakout','reversal'].map(family=><td key={family}>{session.latest_by_family?.[family]?
          (session.latest_by_family[family].side===1?'Long':'Short'):'—'}</td>)}</>:<td>{session.latest_signal?`${session.latest_signal.family} ${session.latest_signal.side===1?'long':'short'}`:'—'}</td>}
      <td>{position?.session_id===session.id?(position.side===1?'Long':'Short'):'—'}</td></tr>)}</tbody>
  </table></div></section>
}
