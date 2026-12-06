import {FineAlgoSettings} from './features/finealgo/FineAlgoSettings'
import {useEffect, useState} from 'react'
import {TelegramSettings, eventLabels, scopes} from './TelegramSettings'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
type Preferences = {enabled:boolean;sound:boolean;daily_time:string;events:Record<string,boolean>;scoped_events:Record<string,Record<string,boolean>>}
type Snapshot = {preferences:Preferences;permission:{status:string;identity?:string;alerts?:string;sound?:string;error?:string};
  error:string|null;history:{id:string;kind:string;scope:string;status:string;attempts:number;updated:number;error?:string}[]}
const events=Object.entries(eventLabels).filter(([key])=>key!=='test'&&key!=='command')
const date=new Intl.DateTimeFormat(undefined,{dateStyle:'short',timeStyle:'medium',timeZone:'Asia/Kolkata'})

type Channel = 'mac'|'telegram'|'finealgo'

export function NotificationSettings({request,tab,onTab}:{request:Request;tab:Channel;onTab:(tab:Channel)=>void}) {
  const [data,setData]=useState<Snapshot|null>(null)
  const [draft,setDraft]=useState<Preferences|null>(null)
  const [message,setMessage]=useState('')
  const [loadError,setLoadError]=useState('')
  const [busy,setBusy]=useState(false)
  useEffect(()=>{
    if(tab!=='mac')return
    const controller=new AbortController()
    void request('notifications/mac/permission','POST',{},controller.signal).catch(()=>{})
    return ()=>controller.abort()
  },[request,tab])
  useEffect(()=>{
    if(tab!=='mac' || busy)return
    const controller=new AbortController()
    let timeout:number
    async function refresh(){
      try {
        const snapshot=await request<Snapshot>('notifications/mac','GET',undefined,controller.signal)
        if(!controller.signal.aborted){setData(snapshot);setLoadError('')}
      }
      catch(error){if(!controller.signal.aborted)setLoadError(String(error))}
      if(!controller.signal.aborted)timeout=window.setTimeout(refresh,3000)
    }
    void refresh()
    return ()=>{controller.abort();window.clearTimeout(timeout)}
  },[request,tab,busy])
  async function act(path:string,method:string,payload:unknown,success:string) {
    setBusy(true);setMessage('')
    try {
      const result=await request<Snapshot>(path,method,payload)
      setData(result)
      if(method==='PUT')setDraft(null)
      setMessage(success)
    }catch(error){setMessage(String(error))}
    finally{setBusy(false)}
  }
  const prefs=draft??data?.preferences
  return <>
    <nav className="actions" aria-label="Notification channel">
      <button aria-pressed={tab==='mac'} onClick={()=>onTab('mac')}>macOS</button>
      <button aria-pressed={tab==='telegram'} onClick={()=>onTab('telegram')}>Telegram</button>
      <button aria-pressed={tab==='finealgo'} onClick={()=>onTab('finealgo')}>FineAlgo</button>
    </nav>
    {tab==='finealgo'?<FineAlgoSettings request={request}/>:tab==='telegram'?<TelegramSettings request={request}/>:<section className="panel settings">
      <h2>macOS notifications</h2>
      {data && prefs ? <>
        <p>Permission: {data.permission.status==='notDetermined'?'Awaiting permission':data.permission.status}.
          {data.permission.identity && ' '+data.permission.identity}
          {data.permission.error && ' '+data.permission.error}</p>
        {data.permission.alerts && <p>System alerts {data.permission.alerts} · system sound {data.permission.sound}</p>}
        <p>Give Binocular permission here, then choose the alert style in System Settings → Notifications. macOS Focus can silence banners. Telegram handles remote delivery.</p>
        <div className="actions">
          <button disabled={busy} onClick={()=>void act('notifications/mac/permission?prompt=true','POST',{},'Permission status refreshed.')}>Request macOS permission</button>
          <button disabled={busy} onClick={()=>void act('notifications/mac/permission','POST',{},'Permission status refreshed.')}>Refresh permission</button>
          <button disabled={busy} onClick={()=>void act('notifications/mac/test','POST',{},'Mac test queued. Check delivery history.')}>Send test Mac notification</button>
        </div>
        <div className="fields">
          <label>Mac notifications <input type="checkbox" checked={prefs.enabled} onChange={e=>setDraft({...prefs,enabled:e.target.checked})}/></label>
          <label>Sound <input type="checkbox" checked={prefs.sound} onChange={e=>setDraft({...prefs,sound:e.target.checked})}/></label>
          {([['daily_time','Daily summary']] as const).map(([key,label])=>
            <label key={key}>{label} (Asia/Kolkata)<input type="time" value={prefs[key]} onChange={e=>setDraft({...prefs,[key]:e.target.value})}/></label>)}
        </div>
        <details><summary>All events</summary><div className="checks">
          {events.map(([key,label])=><label key={key}><input type="checkbox" checked={prefs.events[key]??(key!=='signal_candidate'&&key!=='entry_rejected')}
            onChange={e=>setDraft({...prefs,events:{...prefs.events,[key]:e.target.checked}})}/>{label}</label>)}
        </div></details>
        {Object.entries(scopes).filter(([,scope])=>!["gold_asian_reversal","gold_ny_breakout"].includes(scope)).map(([name,scope])=><details key={scope}><summary>{name} alerts</summary>
          <div className="checks">{events.map(([key,label])=><label key={key}><input type="checkbox"
            disabled={prefs.events[key]===false} checked={prefs.scoped_events[scope]?.[key]??true}
            onChange={e=>setDraft({...prefs,scoped_events:{...prefs.scoped_events,[scope]:{
              ...prefs.scoped_events[scope],[key]:e.target.checked}}})}/>{label}</label>)}</div>
        </details>)}
        <div className="actions"><button className="primary" disabled={busy||!draft} onClick={()=>void act(
          'notifications/mac','PUT',prefs,'Mac settings saved.')}>Save Mac settings</button></div>
        <details><summary>Delivery diagnostics</summary>
        <p>Accepted means macOS accepted the request. Your alert style and Focus settings control presentation.</p>
        {data.error && <p role="alert">{data.error}</p>}
        {data.history.length?<div className="table-wrap"><table><thead><tr>
          {['Event','Strategy','Updated (Asia/Kolkata)','Status','Attempts','Error'].map(label=><th key={label}>{label}</th>)}
        </tr></thead><tbody>{data.history.map(item=><tr key={item.id}>
          <td>{eventLabels[item.kind]??item.kind}</td><td>{Object.keys(scopes).find(name=>scopes[name]===item.scope)??item.scope}</td>
          <td>{date.format(item.updated*1000)}</td><td>{item.status.replaceAll('_',' ')}</td><td>{item.attempts}</td><td>{item.error??'—'}</td>
        </tr>)}</tbody></table></div>:<p>No Mac deliveries yet.</p>}
        </details>
      </>:!loadError && <p>Loading Mac notification settings…</p>}
      {loadError && <p role="alert">{loadError}</p>}
      {message && <p role="status">{message}</p>}
    </section>}
  </>
}
