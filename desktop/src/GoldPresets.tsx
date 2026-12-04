import {useEffect,useState} from 'react'
import {TerminalDialog} from './TerminalDialog'

export type GoldRequest = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
export type GoldPreset = {id:string;name:string;description:string;revision:number;archived:boolean;configuration_hash:string;
  payload:{schema_version:number;config:Record<string,unknown>;status:string;metrics?:Record<string,{net:number;closed:number;drawdown:number}>}}
const endpoint='gold/unified/presets'
export const goldPresetSelectionKey='binocular.gold.backtest.preset'

export function GoldPresetSelector({presets,value,onChange}:{presets:GoldPreset[];value:string;onChange:(value:string)=>void}) {
  return <label>Backtest strategy preset <select value={value} onChange={e=>onChange(e.target.value)}>
    <option value="">Current strategy settings</option>
    {presets.map(item=><option key={item.id} value={item.id}>{item.name} · revision {item.revision}</option>)}
  </select></label>
}

export function SaveGoldPreset({request,source,initialName,description='',subtitle,onClose,onSaved}:{
  request:GoldRequest;source:Record<string,unknown>;initialName:string;description?:string;subtitle?:string;onClose:()=>void;onSaved:(preset:GoldPreset)=>void
}) {
  const [name,setName]=useState(initialName)
  const [notes,setNotes]=useState(description)
  const [library,setLibrary]=useState<GoldPreset[]>([])
  const [revision,setRevision]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  useEffect(()=>{void request<GoldPreset[]>(endpoint).then(setLibrary).catch(error=>setError(String(error)))},[request])
  async function save(){
    setBusy(true);setError('')
    try{
      const existing=library.find(item=>item.id===revision)
      const item=await request<GoldPreset>(endpoint+(existing?'/'+existing.id:''),existing?'PUT':'POST',
        {...source,name,description:notes,expected_revision:existing?.revision})
      onSaved(item);onClose()
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  return <TerminalDialog title="Save strategy" subtitle={subtitle} onClose={onClose}>
    <div className="research-fields">
      <label>Save as<select value={revision} onChange={e=>{
        setRevision(e.target.value)
        const item=library.find(item=>item.id===e.target.value)
        if(item)setName(item.name)
      }}><option value="">New preset</option>{library.map(item=><option key={item.id} value={item.id}>New revision of {item.name}</option>)}</select></label>
      <label>Name<input maxLength={100} value={name} onChange={e=>setName(e.target.value)}/></label>
      <label>Description<textarea maxLength={2000} value={notes} onChange={e=>setNotes(e.target.value)}/></label>
    </div>
    {error&&<p role="alert">{error}</p>}
    <button className="primary" disabled={busy||!name.trim()} onClick={()=>void save()}>Save strategy</button>
  </TerminalDialog>
}

export function GoldStrategyLibrary({request,current,onLoaded,onApplied}:{
  request:GoldRequest;current:Record<string,unknown>;onLoaded:(preset:GoldPreset)=>void;onApplied:()=>void
}) {
  const [items,setItems]=useState<GoldPreset[]>([])
  const [query,setQuery]=useState('')
  const [archived,setArchived]=useState(false)
  const [sort,setSort]=useState('recent')
  const [error,setError]=useState('')
  const [view,setView]=useState<GoldPreset>()
  const [rename,setRename]=useState<GoldPreset>()
  const [name,setName]=useState('')
  const [applying,setApplying]=useState(false)
  const refresh=()=>request<GoldPreset[]>(endpoint+'?archived='+archived).then(setItems).catch(error=>setError(String(error)))
  useEffect(()=>{void request<GoldPreset[]>(endpoint+'?archived='+archived).then(setItems).catch(error=>setError(String(error)))},[request,archived])
  const metric=(item:GoldPreset)=>item.payload.metrics?.validation
  const rows=items.filter(item=>[item.name,item.description,item.payload.config.session_filter,item.payload.config.signal_family]
    .join(' ').toLowerCase().includes(query.trim().toLowerCase())).sort((a,b)=>sort==='name'?a.name.localeCompare(b.name):
      sort==='net'?(metric(b)?.net??-Infinity)-(metric(a)?.net??-Infinity):0)
  async function action(operation:()=>Promise<unknown>){
    setError('')
    try {await operation();await refresh()}catch(error){setError(String(error))}
  }
  return <section className="research-card">
    <h2>Strategy Library</h2>
    <div className="research-table-actions">
      <input aria-label="Search presets" placeholder="Search name, session or setup" value={query} onChange={e=>setQuery(e.target.value)}/>
      <label>Sort <select value={sort} onChange={e=>setSort(e.target.value)}><option value="recent">Recently modified</option>
        <option value="name">Name</option><option value="net">Validation net P&amp;L</option></select></label>
      <label><input type="checkbox" checked={archived} onChange={e=>setArchived(e.target.checked)}/> Archived</label>
      <label>Import JSON <input type="file" accept=".json,application/json" onChange={e=>{
        const file=e.target.files?.[0]
        e.target.value=''
        if(file)void action(async()=>{
          const data=JSON.parse(await file.text())
          await request(endpoint,'POST',{name:data.name,description:data.description,payload:data.payload})
        })
      }}/></label>
    </div>
    {!archived&&<GoldSessionPlanEditor request={request} current={current} presets={items} onApplied={onApplied}
      onSaved={()=>void refresh()}/>}
    {error&&<p role="alert">{error}</p>}
    <div className="table-wrap"><table><thead><tr><th>Preset</th><th>Session</th><th>Setup</th><th>Validation net</th><th>Drawdown</th><th>Trades</th><th>Status</th><th>Actions</th></tr></thead>
      <tbody>{rows.map(item=><tr key={item.id}><td>{item.name} · r{item.revision}</td>
        <td>{String(item.payload.config.session_filter)}</td><td>{String(item.payload.config.signal_family)}</td>
        <td>{metric(item)?.net?.toFixed(2)??'—'}</td><td>{metric(item)?.drawdown?.toFixed(2)??'—'}</td>
        <td>{metric(item)?.closed??'—'}</td><td>{item.payload.status.replaceAll('_',' ')}</td>
        <td><button onClick={()=>{setApplying(false);setView(item)}}>Compare settings</button>
          {!item.archived&&<><button onClick={()=>onLoaded(item)}>Load in backtest</button>
            <button onClick={()=>{setName(item.name);setRename(item)}}>Rename or duplicate</button></>}
          <button onClick={()=>{
            const url=URL.createObjectURL(new Blob([JSON.stringify(item,null,2)],{type:'application/json'}))
            const link=document.createElement('a');link.href=url;link.download=item.name+'.json';link.click()
            window.setTimeout(()=>URL.revokeObjectURL(url),0)
          }}>Export</button></td></tr>)}</tbody></table></div>
    {!rows.length&&<p>No matching presets.</p>}
    {rename&&<TerminalDialog title={`Manage ${rename.name}`} onClose={()=>setRename(undefined)}>
      <label>Preset name <input value={name} onChange={e=>setName(e.target.value)}/></label>
      <div className="research-table-actions">{(['Rename','Duplicate','Archive'] as const).map(op=><button key={op}
        disabled={op!=='Archive'&&!name.trim()} onClick={()=>void action(async()=>{
          if(op==='Archive')await request(`${endpoint}/${rename.id}/archive?revision=${rename.revision}`,'POST')
          else await request(endpoint+'/'+rename.id+(op==='Duplicate'?'/duplicate':''),op==='Duplicate'?'POST':'PUT',
            {name,description:rename.description,expected_revision:rename.revision})
          setRename(undefined)
        })}>{op}</button>)}</div>{error&&<p role="alert">{error}</p>}
    </TerminalDialog>}
    {view&&<TerminalDialog title={view.name} subtitle={`Preset revision ${view.revision}`} onClose={()=>setView(undefined)}
      footer={!view.archived&&<button className="primary" onClick={()=>{
        if(!applying){setApplying(true);return}
        void action(async()=>{
          await request(endpoint+'/'+view.id+'/apply','POST',{confirmed:true,revision:view.revision,current})
          setView(undefined);onApplied()
        })
      }}>{applying?'Confirm paper strategy change':'Apply to Gold paper trading'}</button>}>
      <p>Updates activate on the next completed minute when no paper position is open. The paper starting balance is preserved.</p>
      {error&&<p role="alert">{error}</p>}
      <div className="table-wrap"><table><thead><tr><th>Setting</th><th>Current</th><th>Preset</th></tr></thead><tbody>
        {Object.entries(view.payload.config).map(([key,value])=><tr key={key}><td>{key.replaceAll('_',' ')}</td>
          <td>{JSON.stringify(current[key])??'—'}</td><td>{JSON.stringify(value)}</td></tr>)}
      </tbody></table></div>
    </TerminalDialog>}
  </section>
}

export function GoldSessionPlanEditor({request,current,presets,onApplied,onSaved}:{
  request:GoldRequest;current:Record<string,unknown>;presets:GoldPreset[];onApplied:()=>void;onSaved:(preset:GoldPreset)=>void
}) {
  const sessions=['Sydney','Tokyo','London','New York']
  const previous=(current.session_strategies??{}) as Record<string,{preset_id:string;revision:number}>
  const [bindings,setBindings]=useState<Record<string,{id:string;revision:number}>>(()=>
    Object.fromEntries(Object.entries(previous).map(([key,value])=>[key,{id:value.preset_id,revision:value.revision}])))
  const [review,setReview]=useState<{config:Record<string,unknown>;effective_revision:string;pending_revision:string}>()
  const [saving,setSaving]=useState(false)
  const [message,setMessage]=useState('')
  const [error,setError]=useState('')
  const [saveStudy,setSaveStudy]=useState(false)
  async function submit(confirmed:boolean){
    setSaving(true);setError('')
    try{
      const result=await request<typeof review>('gold/unified/session-plan','POST',{bindings,current,confirmed})
      if(confirmed){
        setReview(undefined);onApplied()
        setMessage('Session plan saved. It takes effect on the next completed minute when no paper position is open.')
      }else setReview(result)
    }catch(error){setError(String(error))}finally{setSaving(false)}
  }
  return <details className="research-advanced"><summary>Session-specific strategy plan</summary>
    <p>Unassigned sessions use the global strategy. Sessions share one wallet, position limit and account risk settings.</p>
    <div className="research-fields">{sessions.map(session=><label key={session}>{session}<select
      value={bindings[session]?bindings[session].id+':'+bindings[session].revision:''} onChange={e=>{
        const next={...bindings}
        const selected=presets.find(item=>item.id+':'+item.revision===e.target.value)
        if(selected)next[session]={id:selected.id,revision:selected.revision}
        else delete next[session]
        setBindings(next)
      }}><option value="">Global strategy</option>
      {bindings[session]&&!presets.some(item=>item.id===bindings[session].id&&item.revision===bindings[session].revision)&&
        <option value={bindings[session].id+':'+bindings[session].revision}>Saved revision {bindings[session].revision}</option>}
      {presets.filter(item=>['all',session].includes(String(item.payload.config.session_filter))).map(item=>
        <option key={item.id} value={item.id+':'+item.revision}>{item.name} · r{item.revision}</option>)}
      </select></label>)}</div>
    <button disabled={saving} onClick={()=>void submit(false)}>Review session plan</button>
    {message&&<p role="status">{message}</p>}
    {error&&<p role="alert">{error}</p>}
    {review&&!saveStudy&&<TerminalDialog title="Review session strategy plan" onClose={()=>setReview(undefined)}
      footer={<><button onClick={()=>setSaveStudy(true)}>Save for backtesting</button>
        <button className="primary" disabled={saving} onClick={()=>void submit(true)}>Apply session plan to Gold paper</button></>}>
      <p>Effective revision {review.effective_revision} · Proposed revision {review.pending_revision}</p>
      <p>The combined plan can be evaluated in Backtesting using the existing shared-wallet simulation.</p>
      {error&&<p role="alert">{error}</p>}
      <pre>{JSON.stringify(review.config.session_strategies,null,2)}</pre>
    </TerminalDialog>}
    {review&&saveStudy&&<SaveGoldPreset request={request} source={{payload:{schema_version:1,config:review.config}}}
      initialName="Gold session plan" onClose={()=>setSaveStudy(false)}
      onSaved={item=>{onSaved(item);setReview(undefined);setMessage('Saved the combined plan for backtesting.')}}/>}
  </details>
}
