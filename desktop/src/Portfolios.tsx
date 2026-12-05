import {TerminalDialog} from './TerminalDialog'
import {useEffect,useState} from 'react'
import {exportCsv} from './exportCsv'
import {EquityCurve} from './AnalysisControls'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
type Order = {id:string;symbol?:string;kind?:string;state?:string;entry_id?:string;time:number;pnl?:number;side?:number;
  engine?:string;price?:number;exit_fill?:number;trade_pnl?:number;reason?:string;quantity?:number;fill?:number;fill_price?:number;stop?:number;target?:number;session_id?:string}
export type Session = {id:string;name:string;phase:string;start:number;end:number;freeze:number;levels?:{vah:number;val:number;poc:number};
  latest_by_family?:Record<string,{side:number}>; latest_signal?:{side:number;family:string}}
type Portfolio = {id:string;name:string;selected:boolean;running:boolean;calendar?:{next_signal:number|null;skipped:string|null;sessions?:Session[]};availability?:{status:string};
  account:{balance:number;daily:number;realized:number;unrealized:number;positions:Order[];orders:Order[];exposure?:number;active_risk?:number};
  metrics:{win_rate:number|null;profit_factor:number|null;realized_drawdown:number;closed_trades:number}}
type Worker = {id:string;status:string;lifecycle?:string;heartbeat:number|null;last_data:number|null;consecutive_failures:number;restarts:number}
type Dashboard = {portfolios:Portfolio[];scanner:string;service:string;websocket:boolean; subscriptions:number;strategy_streams:number;
  gold_heartbeat:number|null; ny_heartbeat:number|null;emergency_stop:boolean;rest_requests:number;rest_cache_hits:number;
  resources?:{cpu_percent:number;peak_rss_mib:number};websocket_reconnects?:number;
  market_metrics?:{streams:number;instruments:number;packets:number;malformed_dispatches:number;dispatch_ms:number;
    largest_recent_candle_lag_ms:number|null};
  workers?:Worker[];pending_deliveries?:Record<string,number>;
  combined:Record<'balance'|'realized'|'unrealized'|'daily'|'equity'|'positions'|'exposure'|'available_balance'|'margin_used',number>; equity_history?:number[]; recent_events?:Order[]; ledger?:Order[]}
const ledgerPanes:Record<string,string[]> = {
  'Pending orders':['Entry pending'],
  'Signals':['Active call','Candidate','Confirmed'],
  'Rejected signals':['Expired','Entry skipped','Entry expired'],
  'Trade history':['Target','Stop','Early exit','Manual close'],
}
const value=(number?:number|null)=>number==null?'—':number.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})
const stamp=(time:number)=>new Date(time).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})

export function Portfolios({request,view,navigate}:{request:Request;view:string;
  navigate:(page:string,portfolio?:string)=>void}) {
  const [closing,setClosing]=useState<{item:Pick<Portfolio,'id'|'name'>;row:Order}>()
  const [engine,setEngine]=useState('all')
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
        const result=await request<Dashboard>(view==='Overview'?'portfolios?include_activity=true':ledgerPanes[view]?'portfolios?include_ledger=true':'portfolios','GET',undefined,controller.signal)
        if(!controller.signal.aborted){setData(result);setLoadError('')}
      } catch {
        if(!controller.signal.aborted)setLoadError('Portfolio data is temporarily unavailable.')
      }
      if(!controller.signal.aborted)timer=window.setTimeout(load,10_000)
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
  async function close(item:Pick<Portfolio,'id'|'name'>,row:Order) {
    const entryId=row.entry_id??row.id
    if(!entryId)return
    setBusy(true);setError('')
    try {
      await request('portfolios/'+item.id+'/close','POST',{symbol:row.symbol,entry_id:entryId});setClosing(undefined)
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  if(!data)return <p role="status">{loadError || 'Loading paper portfolios…'}</p>
  if(ledgerPanes[view]){
    const rows=(data.ledger??[]).filter(order=>(engine==='all'||order.engine===engine)
      && (ledgerPanes[view].includes(order.kind??'')||(view==='Trade history'&&order.exit_fill!=null)))
    return <section className="panel settings portfolio-wide">
      <h2>{view==='Trade history'?'Closed paper trades':view}</h2>
      <div className="actions"><label>Strategy <select value={engine} onChange={event=>setEngine(event.target.value)}>
        <option value="all">All active strategies</option>{data.portfolios.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      {(engine==='all'||engine==='gold_unified')&&<button onClick={()=>navigate('Unified Gold')}>Gold chart and saved history</button>}
      <button disabled={!rows.length} onClick={()=>exportCsv('paper-'+view.toLowerCase().replaceAll(' ','-')+'.csv',rows)}>Export CSV</button></div>
      {rows.length?<div className="table-wrap history-scroll"><table><thead><tr>
        {['Time (IST)','Strategy','Contract','Side','Status','Price','Net P&L','Reason'].map(label=><th scope="col" key={label}>{label}</th>)}
      </tr></thead><tbody>{rows.map(order=><tr key={order.engine+':'+order.id}>
        <td>{stamp(order.time)}</td><td>{order.engine==='binocular'?'Binocular':'Unified Gold'}</td><td>{order.symbol??'—'}</td>
        <td>{order.side===1?'Long':order.side===-1?'Short':'—'}</td><td>{order.kind??order.state}</td>
        <td>{value(order.exit_fill??order.fill??order.price??order.fill_price)}</td><td>{value(order.trade_pnl??order.pnl)}</td><td>{order.reason??'—'}</td>
      </tr>)}</tbody></table></div>:<p>No {view.toLowerCase()} for this strategy.</p>}
      {view==='Rejected signals'&&engine!=='gold_unified'&&<p>Binocular rejection details are available in Diagnostics when recorded.</p>}
    </section>
  }
  return <>
    {closing&&<TerminalDialog title="Close paper position?" subtitle={closing.item.name} onClose={()=>setClosing(undefined)}
      footer={<button className="danger" disabled={busy} onClick={()=>void close(closing.item,closing.row)}>Close position</button>}>
      <p>The simulated position will close at the latest completed mark.</p>{error&&<p role="alert">{error}</p>}
    </TerminalDialog>}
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
        {data.market_metrics&&<>
          <div><dt>Market streams / instruments</dt><dd>{data.market_metrics.streams} / {data.market_metrics.instruments}</dd></div>
          <div><dt>Socket packets / malformed callbacks</dt><dd>{data.market_metrics.packets} / {data.market_metrics.malformed_dispatches}</dd></div>
          <div><dt>Socket dispatch average</dt><dd>{data.market_metrics.dispatch_ms} ms</dd></div>
          <div><dt>Highest recent candle lag</dt><dd>{data.market_metrics.largest_recent_candle_lag_ms??'—'} ms</dd></div>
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
          <td>{worker.lifecycle??worker.status}</td><td>{worker.heartbeat?stamp(worker.heartbeat):'—'}</td>
          <td>{worker.last_data?stamp(worker.last_data):'—'}</td><td>{worker.consecutive_failures}</td><td>{worker.restarts}</td>
        </tr>)}</tbody>
      </table></div>}
    </section>}
    {view==='Engines'&&<section className="panel settings">
      <div className="actions">
        <button onClick={()=>navigate('Signals')}>Signals</button>
        <button onClick={()=>navigate('Rejected signals')}>Rejections</button>
        <button onClick={()=>navigate('System health')}>Worker diagnostics</button>
      </div>
      <div className="table-wrap"><table><thead><tr>
        {['Engine','State','Heartbeat (IST)','Last data (IST)','Open','Closed','Win rate','Net realized','Drawdown','Controls'].map(label=><th scope="col" key={label}>{label}</th>)}
      </tr></thead><tbody>{data.portfolios.map(item=>{
        const worker=data.workers?.find(row=>row.id===item.id)
        return <tr key={item.id}>
        <th scope="row">{item.name}</th>
        <td>{worker?.lifecycle??worker?.status??'Unavailable'}</td>
        <td>{worker?.heartbeat?stamp(worker.heartbeat):'—'}</td>
        <td>{worker?.last_data?stamp(worker.last_data):'—'}</td>
        <td>{item.account.positions.length}</td><td>{item.metrics.closed_trades}</td>
        <td>{item.metrics.win_rate==null?'—':`${value(item.metrics.win_rate*100)}%`}</td>
        <td>{value(item.account.realized)}</td><td>{value(item.metrics.realized_drawdown)}</td>
        <td><button disabled={busy||data.emergency_stop||!item.selected}
          onClick={()=>void action(item)}>{item.running?'Pause':'Start paper'}</button>
          <button onClick={()=>navigate('Strategy',item.id)}>Configure</button></td>
      </tr>})}</tbody></table></div>
    </section>}
    {!['System health','Engines'].includes(view) && <>
      {view==='Overview' && <section className="panel settings portfolio-wide">
        <h2>Combined virtual portfolio</h2>
        <dl className="levels">
          <div><dt>Equity (USDT)</dt><dd>{value(data.combined.equity)}</dd></div>
          <div><dt>Available (USDT)</dt><dd>{value(data.combined.available_balance)}</dd></div>
          <div><dt>Margin used (USDT)</dt><dd>{value(data.combined.margin_used)}</dd></div>
          <div><dt>Total net P&L (USDT)</dt><dd>{value(data.combined.realized+data.combined.unrealized)}</dd></div>
          <div><dt>Exposure (USDT)</dt><dd>{value(data.combined.exposure)}</dd></div>
          <div><dt>Open positions</dt><dd>{data.combined.positions}</dd></div>
          <div><dt>Daily P&L (IST)</dt><dd>{value(data.combined.daily)}</dd></div>
          <div><dt>Realized P&L</dt><dd>{value(data.combined.realized)}</dd></div>
          <div><dt>Unrealized P&L</dt><dd>{value(data.combined.unrealized)}</dd></div>
        </dl>
      </section>}
      {view==='Overview'&&<><div className="portfolio-grid">{data.portfolios.map(item=><section className="panel settings" key={item.id}>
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
          <button onClick={()=>navigate('Strategy',item.id)}>Open workspace</button>

        </div>
      </section>)}</div>
      <div className="overview-session-status">{data.portfolios.find(item=>item.id==='gold_unified')?.calendar?.sessions?.map(session=>
        <span key={session.id}><strong>{session.name}</strong> {session.phase}</span>)}</div>
      {data.equity_history&&data.equity_history.length>1&&<section className="panel settings portfolio-wide">
        <h2>Realized equity · USDT</h2><EquityCurve values={data.equity_history}/></section>}
      {data.recent_events?.length ? <section className="panel settings portfolio-wide"><h2>Recent activity</h2>
        {data.recent_events.map(event=><div key={event.id}>{stamp(event.time)} · {event.symbol} · {event.kind??event.state}</div>)}
      </section>:null}
      </>}
      <section className="panel settings portfolio-wide"><h2>Active paper positions</h2>
        {view==='Positions'&&<label>Strategy <select value={engine} onChange={e=>setEngine(e.target.value)}>
          <option value="all">All active strategies</option>{data.portfolios.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>}
        {!data.portfolios.some(item=>(engine==='all'||engine===item.id)&&item.account.positions.length)?<p>No open paper positions.</p>:<div className="table-wrap"><table><thead><tr>
          {['Portfolio','Instrument','Direction','Quantity','Entry','Stop','Target',''].map(label=><th key={label}>{label}</th>)}
        </tr></thead><tbody>{data.portfolios.filter(item=>engine==='all'||engine===item.id).flatMap(item=>item.account.positions.map(row=>
          <tr key={row.entry_id??row.id}><td>{item.name}</td><td>{row.symbol}</td><td>{row.side===1?'Long':'Short'}</td>
            <td>{row.quantity?.toLocaleString(undefined,{maximumFractionDigits:4})}</td><td>{value(row.fill??row.fill_price)}</td>
            <td>{value(row.stop)}</td><td>{value(row.target)}</td><td><button disabled={busy} onClick={()=>setClosing({item:item,row:row})}>Close paper position</button></td></tr>))}
        </tbody></table></div>}
      </section>
    </>}
  </>
}
