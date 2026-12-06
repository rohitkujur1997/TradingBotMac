import {useState} from 'react'
import {explainFineAlgoError,ist,useFineAlgo,type Preferences,type Request,type Settings} from './data'

const switches = [
  ['enabled','External monitoring'],['reports','Telegram scan reports'],['compact','Compact report'],['changes_only','Changes only'],
  ['events','Immediate event alerts'],['trend','Trend reversals'],['improving','Condition improvements'],
  ['deteriorating','Condition deterioration'],['running','Publicly reported running trade changes'],
  ['bot_state','Bot pauses and resumes'],['regime','Market regime changes'],['health','API failure and recovery'],
] as const
const limits = [
  ['min_score','Minimum conditions passed (%)',0,100],
  ['safety_delay','Publication safety delay (seconds)',2,45],
  ['cooldown','Event cooldown (minutes)',0,1440],
] as const

function ProviderSetup({settings,save,revoke,busy}:{settings:Settings;save:(payload:unknown)=>void;revoke:()=>void;busy:boolean}) {
  const provider=settings.provider
  const health=settings.health
  const [endpoint,setEndpoint]=useState(provider?.endpoint??'https://finealgo.com/api/engine')
  const [reference,setReference]=useState(provider?.approval_reference??'')
  const [interval,setInterval]=useState(provider?.fallback_interval??300)
  const [confirmed,setConfirmed]=useState(false)
  const [monitor,setMonitor]=useState(provider?.recorded_at==null||settings.preferences.enabled)
  if(!provider)return <p>Restart the updated Binocular backend to load persistent provider settings.</p>
  const validInterval=Number.isInteger(interval)&&interval>=300&&interval<=3600
  return <fieldset>
    <legend>Provider access</legend>
    <p>The public endpoint serves JSON without a login or API key. FineAlgo’s crawler directives cover /api/. Record approval only after FineAlgo permits automated polling of this endpoint. Use a nonsecret reference, such as the approval email date or ticket number.</p>
    <dl className="levels">
      <div><dt>Approval</dt><dd>{provider.recorded_at==null?'Not recorded':`Recorded ${ist(provider.recorded_at)}`}</dd></div>
      <div><dt>Connection</dt><dd>{health?.reason??(health?.status==='online'?'Connected':health?.fetching?'Receiving data':'Waiting for first scan')}</dd></div>
      <div><dt>Last successful request</dt><dd>{ist(health?.last_success)}</dd></div>
      <div><dt>Last HTTP status</dt><dd>{health?.diagnostics?.http_status??'No response recorded'}</dd></div>
      <div><dt>Provider scan interval</dt><dd>{health?.interval==null?'—':`${health.interval} seconds`}</dd></div>
    </dl>
    <div className="fields">
      <label>Approved endpoint<input type="url" maxLength={240} value={endpoint} onChange={event=>{setEndpoint(event.target.value);setConfirmed(false)}}/></label>
      <label>Approval reference<input maxLength={240} value={reference} onChange={event=>{setReference(event.target.value);setConfirmed(false)}}/></label>
      <label>Fallback interval (seconds)<input type="number" min="300" max="3600" step="1" value={interval}
        onChange={event=>setInterval(Number(event.target.value))}/></label>
    </div>
    <div className="checks">
      <label><input type="checkbox" checked={confirmed} onChange={event=>setConfirmed(event.target.checked)}/> FineAlgo approved automated access to this endpoint</label>
      <label><input type="checkbox" checked={monitor} onChange={event=>setMonitor(event.target.checked)}/> Start monitoring on save</label>
    </div>
    <div className="actions">
      <button disabled={busy||!confirmed||reference.trim().length<5||!validInterval} onClick={()=>save({
        endpoint,approval_reference:reference,fallback_interval:interval,confirmed:true,enable_monitoring:monitor,
      })}>Save provider approval</button>
      {provider.recorded_at!=null&&<button disabled={busy} onClick={revoke}>Remove approval and stop</button>}
    </div>
  </fieldset>
}

export function ProviderAccess({request,settings,onChange}:{request:Request;settings:Settings;onChange:()=>void}) {
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  async function save(payload?:unknown) {
    setBusy(true)
    setNotice('')
    try {
      if(payload===undefined)await request('finealgo/provider/revoke','POST',{})
      else await request('finealgo/provider','PUT',payload)
      setNotice(payload===undefined?'Provider approval removed. Monitoring stopped.':'Provider approval saved. Monitor status updates automatically.')
      onChange()
    }catch(error){setNotice(explainFineAlgoError(error))}
    finally{setBusy(false)}
  }
  return <>
    <ProviderSetup key={JSON.stringify(settings.provider)} settings={settings} busy={busy}
      save={value=>void save(value)} revoke={()=>void save()}/>
    {notice&&<p role="status">{notice}</p>}
  </>
}

export function FineAlgoSettings({request}:{request:Request}) {
  const [draft,setDraft]=useState<Preferences>()
  const [refresh,setRefresh]=useState(0)
  const [notice,setNotice]=useState('')
  const [busy,setBusy]=useState(false)
  const settings=useFineAlgo<Settings>(request,'finealgo/settings',refresh,15_000)
  const preferences=draft??settings?.value?.preferences
  function set<K extends keyof Preferences>(key:K,value:Preferences[K]) {
    if(preferences)setDraft({...preferences,[key]:value})
  }
  async function submit(test=false) {
    setBusy(true)
    setNotice('')
    try {
      if(test)await request('finealgo/test','POST',{})
      else {
        await request('finealgo/settings','PUT',preferences)
        setDraft(undefined)
      }
      setRefresh(value=>value+1)
      setNotice(test?'FineAlgo test queued. Check delivery history.':'FineAlgo settings saved.')
    }catch(error){setNotice(explainFineAlgoError(error))}
    finally{setBusy(false)}
  }
  return <section className="panel settings">
    <h2>FineAlgo</h2>
    <p>Reports and commands use the saved private Telegram chat. Bot and symbol selections filter notifications.</p>
    {settings?.value&&<ProviderAccess request={request} settings={settings.value} onChange={()=>{setDraft(undefined);setRefresh(value=>value+1)}}/>}
    {(settings?.value?.muted_until??0)>Date.now()/1000&&<p>Notifications muted until {ist(settings?.value?.muted_until)}.</p>}
    {preferences&&<>
      <div className="checks">{switches.map(([key,label])=><label key={key}>
        <input type="checkbox" disabled={key==='enabled'&&!settings?.value?.live_authorized&&!preferences.enabled} checked={preferences[key]} onChange={event=>set(key,event.target.checked)}/>{label}
      </label>)}</div>
      <div className="fields">
        <label>Report frequency<select value={preferences.frequency} onChange={event=>set('frequency',Number(event.target.value))}>
          {[5,15,30,60].map(minutes=><option key={minutes} value={minutes}>{minutes} minutes</option>)}
        </select></label>
        {limits.map(([key,label,min,max])=><label key={key}>{label}
          <input type="number" min={min} max={max} step="1" value={preferences[key]} onChange={event=>set(key,Number(event.target.value))}/>
        </label>)}
      </div>
      <details><summary>Bots and symbols</summary>
        {Object.entries(settings?.value?.universe??{}).map(([bot,symbols])=><fieldset key={bot}><legend>{bot.replaceAll('_',' ')}</legend>
          <label><input type="checkbox" checked={preferences.bots[bot]!==false}
            onChange={event=>set('bots',{...preferences.bots,[bot]:event.target.checked})}/> Include bot</label>
          <div className="checks">{symbols.map(symbol=><label key={symbol}><input type="checkbox"
            disabled={preferences.bots[bot]===false} checked={preferences.symbols[bot]?.[symbol]!==false}
            onChange={event=>set('symbols',{...preferences.symbols,[bot]:{...preferences.symbols[bot],[symbol]:event.target.checked}})}/>{symbol}</label>)}</div>
        </fieldset>)}
        {!Object.keys(settings?.value?.universe??{}).length&&<p>Bot and symbol controls appear after the first accepted snapshot.</p>}
      </details>
    </>}
    <div className="actions">
      <button className="primary" disabled={busy||!draft} onClick={()=>void submit()}>Save FineAlgo settings</button>
      <button disabled={busy} onClick={()=>void submit(true)}>Send FineAlgo Telegram test</button>
    </div>
    {settings?.error&&<p role="alert">{settings.error}</p>}
    {notice&&<p role="status">{notice}</p>}
  </section>
}
