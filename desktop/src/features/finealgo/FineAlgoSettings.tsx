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
    {settings?.value&&!settings.value.live_authorized&&<p>FineAlgo disallows automated access to its API. Live polling is inactive until the backend has provider permission.</p>}
    {(settings?.value?.muted_until??0)>Date.now()/1000&&<p>Notifications muted until {ist(settings?.value?.muted_until)}.</p>}
    {preferences&&<>
      <div className="checks">{switches.map(([key,label])=><label key={key}>
        <input type="checkbox" checked={preferences[key]} onChange={event=>set(key,event.target.checked)}/>{label}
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
