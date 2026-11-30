import {useEffect,useState} from 'react'
import {VirtualRows} from './VirtualRows'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
type Order = {id:string;symbol?:string;kind?:string;state?:string;entry_id?:string;time:number;pnl?:number;side?:number;
  quantity?:number;fill?:number;fill_price?:number;stop?:number;target?:number}
type Portfolio = {id:string;name:string;selected:boolean;running:boolean;calendar?:{next_signal:number|null;skipped:string|null};availability?:{status:string};
  account:{balance:number;daily:number;realized:number;unrealized:number;positions:Order[];orders:Order[];exposure?:number;active_risk?:number};
  metrics:{win_rate:number|null;profit_factor:number|null;realized_drawdown:number;closed_trades:number}}
type Worker = {id:string;status:string;heartbeat:number|null;last_data:number|null;consecutive_failures:number;restarts:number}
type Dashboard = {portfolios:Portfolio[];scanner:string;service:string;websocket:boolean;
  gold_heartbeat:number|null; ny_heartbeat:number|null;emergency_stop:boolean;rest_requests:number;rest_cache_hits:number;
  resources?:{cpu_percent:number;peak_rss_mib:number};websocket_reconnects?:number;
  workers?:Worker[];pending_deliveries?:Record<string,number>;
  combined:Record<'balance'|'realized'|'unrealized'|'daily',number>}
const value=(number?:number|null)=>number==null?'—':number.toLocaleString(undefined,{maximumFractionDigits:2})
const stamp=(time:number)=>new Date(time).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})

export function Portfolios({request,view,navigate}:{request:Request;view:string;
  navigate:(page:string,portfolio?:string)=>void}) {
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
      try {
        if(view==='Legacy archive'){
          const result=await request<NonNullable<typeof archive>>('portfolios/archive','GET',undefined,controller.signal)
          if(!controller.signal.aborted){setArchive(result);setLoadError('')}
        }else{
          const result=await request<Dashboard>('portfolios','GET',undefined,controller.signal)
          if(!controller.signal.aborted){setData(result);setLoadError('')}
        }
      } catch {
        if(!controller.signal.aborted)setLoadError('Portfolio data is temporarily unavailable.')
      }
      if(!controller.signal.aborted && view!=='Legacy archive')timer=window.setTimeout(load,10_000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,busy,view])
  async function action(item:Portfolio) {
    setBusy(true);setError('')
    try {
      await request('portfolios/'+item.id+'/'+(item.running?'pause':'start'),'POST',{})
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  async function close(item:Portfolio,row:Order) {
    const entryId=row.entry_id??row.id
    if(!entryId || !window.confirm(`Close this simulated ${item.name} position at the latest completed mark?`))return
    setBusy(true);setError('')
    try {
      await request('portfolios/'+item.id+'/close','POST',{symbol:row.symbol,entry_id:entryId})
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  if(view==='Legacy archive')return <section className="panel settings">
    <h2>{archive?.label??'Legacy archive'}</h2>
    {error && <p role="alert">{error}</p>}
    {loadError && <p role="alert">{loadError}</p>}
    {archive && <><p>{archive.orders.length} historical orders · {archive.positions.length} archived positions</p>
      <VirtualRows label="Archived paper records" rows={[...archive.orders,...archive.positions]}
        headers={['Market','Event','Time (IST)','P&L']} render={(row,index)=>
          <tr key={row.id+':'+index} aria-rowindex={index+2}>
            <td>{row.symbol}</td><td>{index>=archive.orders.length?'Archived open position':row.state}</td>
            <td>{stamp(row.time)}</td><td>{value(row.pnl)}</td>
          </tr>}/></>}
  </section>
  if(!data)return <p role="status">{loadError || 'Loading paper portfolios…'}</p>
  return <>
    {error && <p role="alert">{error}</p>}
    {loadError && <p role="alert">{loadError}</p>}
    {view==='Overview' && data.portfolios.every(item=>!item.running) && <details className="panel settings">
      <summary>Get started with paper trading</summary>
      <ol>
        <li>Choose a strategy and review its virtual balance and execution limits.</li>
        <li>Start its worker to process completed market candles.</li>
        <li>Open Replay for historical practice with a separate virtual balance.</li>
      </ol>
      <div className="actions"><button onClick={()=>navigate('Portfolio overview')}>Open paper accounts</button>
        <button onClick={()=>navigate('Replay')}>Open Replay</button></div>
    </details>}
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
      {view==='Overview' && <section className="panel settings">
        <h2>Combined paper analytics</h2>
        <dl className="levels">
          <div><dt>Virtual balance</dt><dd>{value(data.combined.balance)}</dd></div>
          <div><dt>Equity</dt><dd>{value(data.combined.balance+data.combined.unrealized)}</dd></div>
          <div><dt>Daily P&L (IST)</dt><dd>{value(data.combined.daily)}</dd></div>
          <div><dt>Realized P&L</dt><dd>{value(data.combined.realized)}</dd></div>
          <div><dt>Unrealized P&L</dt><dd>{value(data.combined.unrealized)}</dd></div>
        </dl>
      </section>}
      <div className="portfolio-grid">{data.portfolios.map(item=><section className="panel settings" key={item.id}>
        <div className="panel-title"><h2>{item.name}</h2><span>{item.running?'Running':'Paused'}</span></div>
        <dl className="levels">
          <div><dt>Balance</dt><dd>{value(item.account.balance)}</dd></div>
          <div><dt>Equity</dt><dd>{value(item.account.balance+item.account.unrealized)}</dd></div>
          <div><dt>Daily P&L (IST)</dt><dd>{value(item.account.daily)}</dd></div>
          <div><dt>Realized P&L</dt><dd>{value(item.account.realized)}</dd></div>
          <div><dt>Unrealized P&L</dt><dd>{value(item.account.unrealized)}</dd></div>
          <div><dt>Win rate</dt><dd>{item.metrics.win_rate==null?'—':value(item.metrics.win_rate*100)+'%'}</dd></div>
          <div><dt>Profit factor</dt><dd>{value(item.metrics.profit_factor)}</dd></div>
          <div><dt>Realized drawdown</dt><dd>{value(item.metrics.realized_drawdown)}</dd></div>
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
          <button onClick={()=>navigate('Telegram')}>Telegram alerts</button>
        </div>
        <h3>Positions</h3>
        {item.account.positions.length?<ul>{item.account.positions.map((row,index)=><li key={row.id??index}>
          {row.symbol??'Gold'} · {row.side===1?'Long':'Short'} · {value(row.quantity)} · stop {value(row.stop)}
          <button disabled={busy} onClick={()=>void close(item,row)}>Close paper position</button>
        </li>)}</ul>:<p>No open positions.</p>}
        <details><summary>Recent execution history</summary>
          {item.account.orders.length?<VirtualRows label={item.name+' execution history'} rows={item.account.orders}
            headers={['Time (IST)','Market','Event','P&L']} render={(row,index)=>
              <tr key={row.id} aria-rowindex={index+2}><td>{stamp(row.time)}</td>
                <td>{row.symbol??'Gold'}</td><td>{row.state??row.kind}</td><td>{value(row.pnl)}</td>
              </tr>}/>:<p>No recorded events.</p>}
        </details>
      </section>)}</div>
    </>}
  </>
}
