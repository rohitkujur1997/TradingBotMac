import {useEffect, useState, type FormEvent} from 'react'

type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
type Preferences = {
  enabled:boolean; chat_id:string; commands_enabled:boolean; daily_time:string;
  scoped_events:Record<string,Record<string,boolean>>;
  events:Record<string,boolean>
}
type Delivery = {id:string; kind:string;scope?:string; created:number; updated:number; attempts:number; status:string; error:string|null}
type TelegramState = {preferences:Preferences; token_configured:boolean; error:string|null;
  command_error:string|null; history:Delivery[]; pending:number}

export const eventLabels:Record<string,string> = {
  startup:'Application startup', connection_lost:'Connection lost', connection_restored:'Connection restored',
  signal_candidate:'Signal candidate', signal_confirmed:'Signal confirmed', entry_rejected:'Entry rejected',
  entry_pending:'Pending entry', entry_expired:'Entry expired', long_opened:'Long opened', short_opened:'Short opened',
  early_exit:'Early exit', breakeven:'Breakeven exit', trailing_exit:'Trailing stop exit',
  scanner:'Scanner lifecycle' , connection:'BingX connection', signal:'Trading signals', opened:'Paper entries',
  closed:'Paper exits', stop_loss:'Stop-loss exits', take_profit:'Take-profit exits', partial:'Partial exits', trailing:'Trailing stop updates', daily_summary:'Daily paper summary',
  risk:'Risk limits', margin_warning:'Margin or liquidation warnings', replay_completed:'Replay completed',
  backtest_completed:'Backtest completed', walk_forward_completed:'Walk-forward completed', optimization_failed:'Optimization failed', missing_data:'Missing data and skipped sessions', gold_started:'Gold session start',
  gold_sweep:'Gold liquidity sweeps', service_failure:'Backend crash recovery',
  gold_profile:'Gold VAH, VAL and POC', gold_completed:'Gold session completion', test:'Test', command:'Read-only command',
}
const groups:Record<string,string[]> = {
  Binocular:['signal','opened','closed','stop_loss','take_profit','partial','trailing','daily_summary','risk'],
  'Gold Asian Session':['gold_started','gold_profile','gold_sweep','signal','opened','closed','stop_loss','take_profit','partial','trailing','gold_completed','missing_data','daily_summary','risk'],
  System:['startup','connection_lost','connection_restored','scanner','connection','missing_data','service_failure','risk'],
  'Unified Gold':['startup','connection_lost','connection_restored','gold_started','signal_candidate','signal_confirmed','entry_rejected','entry_pending','entry_expired','long_opened','short_opened','early_exit','breakeven','trailing_exit','closed','stop_loss','take_profit','partial','trailing','gold_profile','gold_completed','missing_data','daily_summary','risk'],
  'Gold New York':['signal','opened','closed','stop_loss','take_profit','partial','trailing','gold_started','gold_profile','gold_completed','missing_data','daily_summary','risk'],
}
export const scopes:Record<string,string>={Binocular:'binocular','Gold Asian Session':'gold_asian_reversal','Gold New York':'gold_ny_breakout','Unified Gold':'gold_unified',System:'system'}
const researchEvents=new Set(['replay_completed','backtest_completed','walk_forward_completed','optimization_failed'])
const dateFormat = new Intl.DateTimeFormat(undefined,{timeZone:'Asia/Kolkata',dateStyle:'short',timeStyle:'medium'})

export function TelegramSettings({request}:{request:Request}) {
  const [data,setData]=useState<TelegramState|null>(null)
  const [draft,setDraft]=useState<Preferences|null>(null)
  const [token,setToken]=useState('')
  const [saving,setSaving]=useState(false)
  const [status,setStatus]=useState('')
  const [error,setError]=useState('')
  const [loadError,setLoadError]=useState('')
  useEffect(()=>{
    if(saving)return
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      try {
        const result=await request<TelegramState>('telegram','GET',undefined,controller.signal)
        if(!controller.signal.aborted){setData(result);setLoadError('')}
      } catch (failure) {
        if(!controller.signal.aborted)setLoadError(String(failure))
      }
      if(!controller.signal.aborted)timer=window.setTimeout(load,3000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,saving])

  async function save(event:FormEvent) {
    event.preventDefault()
    if(!prefs)return
    setSaving(true);setError('');setStatus('')
    try {
      const body=token.trim()?{preferences:prefs,token:token.trim()}:{preferences:prefs}
      setData(await request<TelegramState>('telegram','PUT',body))
      setToken('');setDraft(null);setStatus('Telegram settings saved.')
    } catch(failure) {setError(String(failure))}
    finally{setSaving(false)}
  }

  async function testDelivery() {
    setSaving(true);setError('');setStatus('')
    try {
      setData(await request<TelegramState>('telegram/test','POST',{}))
      setStatus('Test queued. Check delivery history for the result.')
    } catch(failure){setError(String(failure))}
    finally{setSaving(false)}
  }

  const prefs=draft ?? data?.preferences
  if(!data || !prefs)return <p role="status">{loadError || 'Loading Telegram settings…'}</p>
  return <section className="panel settings">
    <h2>Telegram notifications</h2>
    {loadError && <p role="alert">{loadError}</p>}
    <form onSubmit={save} autoComplete="off">
      <div className="fields">
        <label>Enable notifications <input type="checkbox" checked={prefs.enabled}
          onChange={e=>setDraft({...prefs,enabled:e.target.checked})}/></label>
        <label>Bot token <input type="password" value={token} autoComplete="new-password"
          placeholder={data.token_configured?'Saved in macOS Keychain':'Paste a BotFather token'} maxLength={128}
          onChange={e=>setToken(e.target.value)}/></label>
        <label>Authorized chat ID <input value={prefs.chat_id} maxLength={17}
          pattern="-?[1-9][0-9]{0,15}" required={prefs.enabled}
          onChange={e=>setDraft({...prefs,chat_id:e.target.value})}/></label>
        <label>Enable read-only commands <input type="checkbox" checked={prefs.commands_enabled}
          onChange={e=>setDraft({...prefs,commands_enabled:e.target.checked})}/></label>
        {([['daily_time','Daily summary']] as const)
          .map(([key,label])=><label key={key}>{label} (Asia/Kolkata)
            <input type="time" required value={prefs[key]} onChange={e=>setDraft({...prefs,[key]:e.target.value})}/>
          </label>)}
      </div>
      <fieldset className="checks">
        <legend>Events</legend>
        {Object.entries(eventLabels).filter(([key])=>key!=='test' && key!=='command').map(([key,label])=>
          <label key={key}><input type="checkbox" checked={prefs.events[key] ?? (key!=='signal_candidate' && !researchEvents.has(key))}
            onChange={e=>setDraft({...prefs,events:{...prefs.events,[key]:e.target.checked}})}/>{label}</label>)}
      </fieldset>
      {Object.entries(groups).map(([name,kinds])=>{
        const scope=scopes[name], settings=prefs.scoped_events??{}, group=settings[scope]??{}
        return <details key={scope}><summary>{name} alert preferences</summary><div className="checks">
          {(scope==='system'?kinds:[...kinds,'margin_warning',...researchEvents]).map(kind=><label key={kind}><input type="checkbox" checked={group[kind]??!(scope.startsWith('gold_') && kind==='daily_summary')}
            disabled={prefs.events[kind]===false}
            onChange={e=>setDraft({...prefs,scoped_events:{...settings,[scope]:{...group,[kind]:e.target.checked}}})}/>
            {eventLabels[kind]}</label>)}
        </div></details>
      })}
      <div className="actions">
        <button className="primary" type="submit" disabled={saving}>Save Telegram settings</button>
        <button type="button" disabled={saving || !data.preferences.chat_id || !!draft || !!token}
          onClick={()=>void testDelivery()}>Send test Telegram notification</button>
      </div>
    </form>
    {status && <p role="status">{status}</p>}
    {error && <p role="alert">{error}</p>}
    <h3>Delivery history</h3>
    <p>{data.pending} pending{data.error ? ' · '+data.error : ''}</p>
    {data.command_error && <p role="status">Read-only commands · {data.command_error}</p>}
    {data.history.length>0?<div className="table-wrap"><table><thead><tr>
      {['Event','Account','Updated (Asia/Kolkata)','Status','Attempts','Error'].map(label=><th key={label}>{label}</th>)}
    </tr></thead><tbody>{data.history.map(item=><tr key={item.id}>
      <td>{eventLabels[item.kind] ?? item.kind}</td><td>{Object.keys(scopes).find(name=>scopes[name]===item.scope) ?? 'System'}</td><td>{dateFormat.format(item.updated*1000)}</td>
      <td>{item.status.replaceAll('_',' ')}</td><td>{item.attempts}</td><td>{item.error ?? '—'}</td>
    </tr>)}</tbody></table></div>:<p>No delivery history yet.</p>}
  </section>
}
