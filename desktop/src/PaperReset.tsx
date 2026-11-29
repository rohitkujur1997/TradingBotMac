import {useEffect,useState} from 'react'
import {canConfirmReset} from './uiModel'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
type Receipt={generation:string;stamp:number;backup:string}
type ResetStatus={prepared:{ticket:string;backup:string;counts:Record<string,number>}|null;last_reset:Receipt|null}

export function PaperReset({request}:{request:Request}) {
  const [status,setStatus]=useState<ResetStatus|null>(null)
  const [phrase,setPhrase]=useState('')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    request<ResetStatus>('paper-reset','GET',undefined,controller.signal)
      .then(setStatus).catch(e=>{if(!controller.signal.aborted)setError(String(e))})
    return ()=>controller.abort()
  },[request])
  async function run(action:'prepare'|'cancel'|'confirm') {
    setBusy(true);setError('')
    try {
      if(action==='confirm'){
        if(!status?.prepared)return
        const receipt=await request<Receipt>('paper-reset/confirm','POST',{ticket:status.prepared.ticket,phrase})
        setStatus({prepared:null,last_reset:receipt});setPhrase('')
      }else {
        setStatus(await request<ResetStatus>('paper-reset/'+action,'POST',{}))
        setPhrase('')
      }
    } catch(e){setError(String(e))}
    finally{setBusy(false)}
  }
  return <section className="panel settings">
    <h2>Paper account reset</h2>
    <p>Prepare a verified backup and pause all three paper workers. Positions, orders and performance history are removed from the active database only after confirmation. Each account restarts at 1,000 virtual USDT. Paper workers stay paused until you start them.</p>
    <p>Watchlists, Telegram settings, Keychain credentials and real exchange records are kept.</p>
    {error && <p role="alert">{error}</p>}
    {!status && !error && <p role="status">Loading reset status…</p>}
    {status && !status.prepared && <button disabled={busy} onClick={()=>void run('prepare')}>
      {busy?'Pausing workers and verifying backup…':'Prepare verified backup'}</button>}
    {status?.prepared && <>
      <p role="status">Workers paused. Verified backup location</p>
      <pre>{status.prepared.backup}</pre>
      <p>Type <strong>RESET PAPER</strong> to clear the active paper ledgers. The archive remains in the verified backup.</p>
      <label>Confirmation phrase <input autoComplete="off" value={phrase} onChange={e=>setPhrase(e.target.value)}/></label>
      <div className="actions">
        <button disabled={busy} onClick={()=>void run('cancel')}>Cancel reset</button>
        <button className="danger" disabled={!canConfirmReset(status.prepared.ticket,phrase,busy)} onClick={()=>void run('confirm')}>Reset all paper portfolios</button>
      </div>
    </>}
    {status?.last_reset && <>
      <h3>Last completed reset</h3>
      <p>{new Date(status.last_reset.stamp).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST</p>
      <pre>{status.last_reset.backup}</pre>
    </>}
  </section>
}
