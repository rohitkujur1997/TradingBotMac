import {useStructuralFit} from './fitSettings'
import {useEffect,useRef,useState} from 'react'

export type StructuralPivot = {start:number;price:number;confirmed:number;prominence_atr:number}
export type StructuralChannel = {
  kind:'major'|'minor';direction:string;start:number;confirmed:number;current_low:number;current_high:number;
  midpoint:number;projected_at:number;projected_low:number;projected_high:number;lower:number;upper:number;
  as_of?:number;quality?:number;width_atr?:number;anchors?:Record<"low"|"high",StructuralPivot[]>;
  slope:number;interval:number;touches:number;containment:number;residual_atr:number;invalidated_at:number|null;nested?:boolean
}
export type StructuralZone = {lower:number;upper:number;side:string;touches:number;strength:number;created:number;valid:boolean}
export type Scenario = {waypoints?:{time:number;value:number}[];id?:string;role?:'primary'|'alternative';origin_price?:number;state?:string;
  decision_low?:number;decision_high?:number;zone_reached?:number;intermediate_reached?:number;mfe?:number;mae?:number;
  confirmed_at?:number;transitions?:{state:string;time:number;reason:string}[];horizon?:number;trigger_at?:number;midpoint_at?:number;evidence?:{kind:string;anchored_at:number;confirmed:number;touches:number};side:string;created:number;condition:string;trigger:number;intermediate:number|null;target:number;invalidation:number}
type Frame = {
  interval:string;as_of:number|null;classification?:string;stale?:boolean;error?:string;price:number|null;
  support:number|null;resistance:number|null;channels:StructuralChannel[];alternatives?:StructuralChannel[];zones:StructuralZone[];scenarios:Scenario[];
  debug?:{available:number;contiguous:number;candidates?:number;rejected?:Record<string,number>;
    settings:{major_lookback:number;minor_lookback:number};pivots?:Record<string,Record<string,StructuralPivot[]>>};
  scenario_conflict?:string|null;strategy_comparison?:string;
  relationships?:{code:string;explanation:string;time:number}[];
  intersections?:{time:number;price:number;distance_atr:number;significance:number;structures:string[]}[];
  events:{kind:string;side:number;time:number;boundary:number}[];
}
type ReplayResult = {bars:number;scenarios:number;confirmed:number;decision_zones_reached:number;outcomes:Record<string,number>}
type Snapshot = {symbol:string;frames:Frame[];context?:{higher:string;lower:string;explanation:string}}
type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
const format = new Intl.NumberFormat(undefined,{maximumFractionDigits:8})
const price = (value?:number|null) => value==null?'—':format.format(value)
const stamp = (value:number) => new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})

export function StructuralAnalysis({symbol,request}:{symbol?:string;request:Request}) {
  const [snapshot,setSnapshot]=useState<Snapshot>()
  const [interval,setInterval]=useState('15m')
  const {settings,query,updateFit}=useStructuralFit()
  const [error,setError]=useState('')
  const [invalidated,setInvalidated]=useState(false)
  const [debug,setDebug]=useState(false)
  const [historyOpen,setHistoryOpen]=useState(false)
  const [history,setHistory]=useState<{key:string;items:Scenario[]}>()
  const replayAbort=useRef<AbortController|null>(null)
  const [replay,setReplay]=useState<{key:string;result?:ReplayResult;error?:string}>()
  const [replayBusy,setReplayBusy]=useState(false)
  const [historyError,setHistoryError]=useState('')
  useEffect(()=>{
    if(!symbol)return
    const controller=new AbortController()
    let timer:number
    async function load() {
      try {
        const result=await request<Snapshot>(`structural-analysis/${symbol}?${query}`,'GET',undefined,controller.signal)
        if(!controller.signal.aborted){setSnapshot(result);setError('')}
      } catch(error) {
        if(!controller.signal.aborted)setError(error instanceof Error?error.message:String(error))
      }
      if(!controller.signal.aborted)timer=window.setTimeout(load,15_000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,symbol,query])
  const historyKey=`${symbol}/${interval}`
  useEffect(()=>{
    if(!historyOpen||!symbol)return
    const controller=new AbortController()
    setHistoryError('')
    void request<Scenario[]>(`structural-scenarios/${historyKey}`,'GET',undefined,controller.signal)
      .then(items=>{if(!controller.signal.aborted)setHistory({key:historyKey,items})})
      .catch(error=>{if(!controller.signal.aborted)setHistoryError(String(error.message??error))})
    return ()=>controller.abort()
  },[historyOpen,historyKey,request,snapshot,symbol])
  useEffect(()=>()=>{replayAbort.current?.abort()},[])
  async function runReplay(){
    if(!symbol)return
    const controller=new AbortController()
    replayAbort.current?.abort()
    replayAbort.current=controller
    setReplayBusy(true)
    setReplay(undefined)
    try {
      const result=await request<ReplayResult>(`structural-scenarios/${historyKey}/replay?${query}`,'GET',undefined,controller.signal)
      if(!controller.signal.aborted)setReplay({key:historyKey,result})
    } catch(error) {
      if(!controller.signal.aborted)setReplay({key:historyKey,error:error instanceof Error?error.message:String(error)})
    } finally {
      if(replayAbort.current===controller)setReplayBusy(false)
    }
  }
  const frames=snapshot?.symbol===symbol?snapshot?.frames:undefined
  const active=frames?.find(frame=>frame.interval===interval)
  return <section className="panel settings" aria-label="Structural analysis">
    <h2>Structural analysis</h2>
    <div className="actions">
      <label>Pivot confirmation <select value={settings.strength} onChange={event=>{setSnapshot(undefined);updateFit({strength:+event.target.value})}}>
        {[2,3,4,5,8,12].map(value=><option key={value} value={value}>{value} candles</option>)}
      </select></label>
      <label><input type="checkbox" checked={invalidated} onChange={event=>setInvalidated(event.target.checked)}/> Invalidated structures</label>
    </div>
    <details onToggle={event=>setDebug(event.currentTarget.open)}><summary>Structural diagnostics and fitting settings</summary>
      <div className="actions">
        <label>Major lookback <select value={settings.major} onChange={event=>updateFit({major:+event.target.value})}>{[240,360,480,600,720].map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Minor lookback <select value={settings.minor} onChange={event=>updateFit({minor:+event.target.value})}>{[60,90,120,180,240].map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Major prominence (ATR) <select value={settings.major_prominence} onChange={event=>updateFit({major_prominence:+event.target.value})}>{[.8,1.2,1.6,2].map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Minor prominence (ATR) <select value={settings.minor_prominence} onChange={event=>updateFit({minor_prominence:+event.target.value})}>{[.4,.65,1,1.4].map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Projection bars <select value={settings.projection} onChange={event=>updateFit({projection:+event.target.value})}>{[8,12,24,36,60].map(value=><option key={value}>{value}</option>)}</select></label>
      </div>
      {debug&&active?.debug&&<>
        <p>{active.debug.available} candles available · {active.debug.contiguous} contiguous · {active.debug.candidates??0} fitted candidates</p>
        <p>Lookback · Major {active.debug.settings.major_lookback} · Minor {active.debug.settings.minor_lookback}</p>
        {Object.entries(active.debug.rejected??{}).map(([reason,count])=><div key={reason}>{reason} · {count}</div>)}
        {Object.entries(active.debug.pivots??{}).map(([kind,walls])=><details key={kind}>
          <summary>{kind} pivots</summary>
          {Object.entries(walls).flatMap(([wall,pivots])=>pivots.map(pivot=><div key={wall+pivot.start}>
            {wall} {price(pivot.price)} · {stamp(pivot.start)} · confirmed {stamp(pivot.confirmed)} · {pivot.prominence_atr} ATR
          </div>))}
        </details>)}
      </>}
    </details>
    <p>Analysis only · Confirmed candles</p>
    {error&&<p role="alert">{error}</p>}
    {!frames&&!error&&<p role="status">{symbol?'Loading market structure…':'Select an instrument.'}</p>}
    {frames&&snapshot?.context&&<p>Higher timeframe {snapshot.context.higher} · Lower timeframe {snapshot.context.lower}.
      {' '}{snapshot.context.explanation}</p>}
    {frames&&<div className="table-wrap"><table><thead><tr>
      {['Frame','Regime','Close','Support','Resistance','Last analysis (IST)'].map(label=><th key={label}>{label}</th>)}
    </tr></thead><tbody>{frames.map(frame=><tr key={frame.interval}>
      <th scope="row"><button aria-pressed={interval===frame.interval} onClick={()=>setInterval(frame.interval)}>{frame.interval}</button></th>
      <td>{frame.error??(frame.stale?'Stale · ':'')+(frame.classification??'Insufficient data')}</td>
      <td>{price(frame.price)}</td><td>{price(frame.support)}</td><td>{price(frame.resistance)}</td><td>{frame.as_of?stamp(frame.as_of):'—'}</td>
    </tr>)}</tbody></table></div>}
    {active&&!active.error&&<>
      <h3>{interval} channels and zones</h3>
      <div className="table-wrap"><table><thead><tr><th>Structure</th><th>Lower</th><th>Midpoint</th><th>Upper</th><th>Touches</th><th>Quality</th></tr></thead>
      <tbody>
        {[...active.channels,...(invalidated?active.alternatives??[]:[])].filter(channel=>invalidated||!channel.invalidated_at).map((channel,index)=><tr key={index}>
          <td>{channel.kind} {channel.direction}{channel.nested?' · nested':''}{channel.invalidated_at?' · broken':''}</td>
          <td>{price(channel.current_low)}</td><td>{price(channel.midpoint)}</td><td>{price(channel.current_high)}</td>
          <td>{channel.touches}</td><td>{(channel.containment*100).toFixed(0)}% contained · {channel.residual_atr.toFixed(2)} ATR deviation
            {debug&&<details><summary>{channel.quality??'—'} quality · {channel.width_atr?.toFixed(2)??'—'} ATR wide</summary>
              <p>Anchor {stamp(channel.start)} · Confirmed {stamp(channel.confirmed)} · Slope {price(channel.slope)} per bar</p>
              {Object.entries(channel.anchors??{}).flatMap(([wall,points])=>points.map(point=><div key={wall+point.start}>
                {wall} {price(point.price)} · {stamp(point.start)}
              </div>))}
            </details>}</td>
        </tr>)}
        {active.zones.filter(zone=>invalidated||zone.valid).map((zone,index)=><tr key={`zone-${index}`}>
          <td>{zone.side}{zone.valid?'':' · broken'}</td><td>{price(zone.lower)}</td><td>—</td><td>{price(zone.upper)}</td><td>{zone.touches}</td><td>{zone.strength} / 100</td>
        </tr>)}
      </tbody></table></div>
      {!active.channels.length&&<p>No channel meets the current fitting criteria.</p>}
      {!!active.relationships?.length&&<><h3>Structural relationships</h3>
        <ul>{active.relationships.map((finding,index)=><li key={index}>{finding.explanation}</li>)}</ul></>}
      {!!active.intersections?.length&&<details><summary>Projected intersections</summary>
        <div className="table-wrap"><table><thead><tr><th>Structures</th><th>Projected time (IST)</th><th>Price</th><th>Distance</th><th>Significance</th></tr></thead>
          <tbody>{active.intersections.map((item,index)=><tr key={index}><td>{item.structures.join(' / ')}</td>
            <td>{stamp(item.time)}</td><td>{price(item.price)}</td><td>{item.distance_atr.toFixed(2)} ATR</td><td>{item.significance}</td></tr>)}</tbody>
        </table></div>
      </details>}
      {active.strategy_comparison&&<p>{active.strategy_comparison}</p>}
      {active.scenario_conflict&&<p role="status">{active.scenario_conflict}</p>}
      {active.scenarios.length>0&&<><h3>Active scenarios</h3>
        {active.scenarios.map(scenario=><div key={scenario.id??scenario.side}>
          <p><strong>{scenario.role??'Scenario'} · {scenario.side} · {scenario.state??'Developing'}</strong>.
            {' '}{scenario.condition}. Decision zone {price(scenario.decision_low??scenario.trigger)}–{price(scenario.decision_high??scenario.trigger)}.
            {' '}Target {price(scenario.target)} · Invalidation {price(scenario.invalidation)}</p>
          {scenario.transitions?.at(-1)&&<p>{scenario.transitions.at(-1)?.reason}</p>}
        </div>)}</>}
      <div className="actions"><button disabled={replayBusy} onClick={()=>void runReplay()}>
        {replayBusy?'Replaying scenarios…':'Replay last 96 candles'}</button></div>
      {replay?.key===historyKey&&replay.error&&<p role="alert">{replay.error}</p>}
      {replay?.key===historyKey&&replay.result&&<p>
        {replay.result.bars} candles · {replay.result.scenarios} scenarios · {replay.result.decision_zones_reached} reached a decision zone
        {' · '}{replay.result.confirmed} confirmed · {replay.result.outcomes['Target reached']??0} reached target
        {' · '}{replay.result.outcomes.Invalidated??0} invalidated · {replay.result.outcomes.Expired??0} expired.
        {' '}Analysis only.
      </p>}
      <details onToggle={event=>setHistoryOpen(event.currentTarget.open)}><summary>Scenario outcome history</summary>
        {historyError&&<p role="alert">{historyError}</p>}
        {history?.key===historyKey&&!history.items.length&&<p>No scenarios recorded for {interval}.</p>}
        {history?.key===historyKey&&history.items.length>0&&<p>
          Latest {history.items.length} scenarios · {history.items.filter(item=>item.zone_reached).length} reached a decision zone
          {' · '}{history.items.filter(item=>item.confirmed_at).length} confirmed
          {' · '}{history.items.filter(item=>item.state==='Target reached').length} reached target
          {' · '}{history.items.filter(item=>item.state==='Invalidated').length} invalidated
          {' · '}{history.items.filter(item=>item.state==='Expired').length} expired
        </p>}

        {history?.key===historyKey&&history.items.map(scenario=><details key={scenario.id}>
          <summary>{stamp(scenario.created)} · {scenario.role} · {scenario.side} · {scenario.state}</summary>
          <p>Zone reached {scenario.zone_reached?stamp(scenario.zone_reached):'—'} · Confirmation {scenario.confirmed_at?stamp(scenario.confirmed_at):'—'}</p>
          <p>{scenario.zone_reached!=null&&`Time to zone ${Math.round((scenario.zone_reached-scenario.created)/60000)} min · `}Midpoint reached {scenario.intermediate_reached?stamp(scenario.intermediate_reached):'—'} · MFE {price(scenario.mfe)} · MAE {price(scenario.mae)}</p>
          <ol>{scenario.transitions?.map(event=><li key={event.time}>{stamp(event.time)} · {event.state} · {event.reason}</li>)}</ol>
        </details>)}
      </details>
    </>}
  </section>
}
