import {GoldConsensus} from './GoldConsensus'
import {SaveGoldPreset,type GoldPreset} from './GoldPresets'
import {leaderboardPage,resultParameters,trainingRanks,validGoldSearchBudget} from './goldResearchResults'
import {TerminalDialog} from './TerminalDialog'
import {GoldPerformance,type GoldPerformanceGroup} from './GoldPerformance'
import {GoldSearchControls,defaultGoldSearch,type SearchSize} from './GoldSearchControls'
import {useEffect,useState,type ReactNode} from 'react'
import {GoldTradingChart,type HistoricalCandle,type VisualRun} from './GoldReplay'
import {exportCsv} from './exportCsv'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
const fields=['enforce_min_net_rr','enforce_session_risk_limit','require_positive_net_reward'] as const
const labels=['Minimum Net R:R','Session Risk Limit','Positive Net Reward']
type Filters = Record<typeof fields[number],boolean>
type Period = 'train'|'validation'|'test'
type Parameter = boolean|number|string
type Metrics = {
  breakdown?:GoldPerformanceGroup[]; liquidation?:number; drawdown_pct?:number; candidates:number;confirmed:number;rejected:number;expired:number;entries:number;longs:number;shorts:number;tp:number;sl:number;
  early:number;closed:number;gross:number;fees:number;spread:number;slippage:number;funding:number;net:number;return_pct:number;
  ending_equity:number;drawdown:number;win_rate:number|null;profit_factor:number|null;expectancy:number|null;losses:number;
  risk_adjusted:number|null;blocked:string|null;equity:{time:number;equity:number}[];
  direction:{side:number;trades:number;net:number}[];warnings:Record<string,number>;rejection_reasons:Record<string,number>;
  paired_vs_all_off:{matched:number;profitable:number;losing:number;net:number}
}
type Result = {id:number;training_rank?:number;filters:Filters;parameters?:Record<string,Parameter>;train:Metrics;validation:Metrics;test:Metrics}
type SavedRun = {id:string;created:number;status:string;start:number;end:number}
type Run = SavedRun & {split:number;completed?:number;config?:Record<string,unknown>;total?:number;selected?:number;search?:{minimum_trades:number;mode?:string};test_start?:number;walk_forward?:{configuration:number;folds:{start:number;end:number;net:number;drawdown:number;closed:number;blocked:string|null}[]};error?:string;coverage?:Record<Period,{available:number;expected:number}>;results:Result[]}
type Detail = {rows:HistoricalCandle[];run:VisualRun;market:string;start:number;initial:number}
type Options = {start:number;end:number;capital:number;session:string;family:string;confirmation_minutes?:number}
type Sizing = {sizing_mode:string;fixed_margin_usdt:number;equity_sizing_fraction:number;leverage:number;margin_mode:string;risk_fraction:number;max_margin_usdt:number|null}

const endpoint='gold/unified/optimizations'
const date=(value:number)=>new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})
const chartDate=(value:number)=>new Intl.DateTimeFormat('en-IN',{day:'numeric',month:'short',timeZone:'Asia/Kolkata'}).format(value)
const pnlClass=(value:number)=>value>0?'research-positive':value<0?'research-negative':undefined
const amount=(value:number)=>value.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})
const display=(value:number|null|undefined)=>value==null?'—':Number.isInteger(value)?String(value):value.toFixed(2)
const palette=['#66dac5','#79b2fd','#f2b768','#e38bab','#ae95f5','#90cd75','#f0a989','#b2b8c8']
const columns=[
  ['net','Net P&L'],['drawdown','Max drawdown'],['drawdown_pct','Drawdown %'],['risk_adjusted','Net / drawdown'],['return_pct','Return %'],
  ['candidates','Candidates'],['confirmed','Confirmed'],['rejected','Rejected'],['expired','Expired'],
  ['entries','Entries'],['longs','Long'],['shorts','Short'],['tp','TP'],['sl','SL'],['early','Early exits'],
  ['closed','Closed'],['win_rate','Win rate'],['gross','Gross P&L'],['fees','Fees'],['spread','Spread'],['slippage','Slippage'],
  ['funding','Funding'],['profit_factor','Profit factor'],['expectancy','Expectancy'],['losses','Consecutive losses'],
  ['ending_equity','Ending equity'],
] as const
type SortKey = typeof columns[number][0]

function Metric({label,value,detail,tone}:{label:string;value:string;detail?:string;tone?:string}) {
  return <div className="research-metric"><span>{label}</span><strong className={tone}>{value}</strong>{detail&&<span>{detail}</span>}</div>
}

function FilterState({enabled}:{enabled:boolean}) {
  return <span className={enabled?'research-filter research-positive':'research-filter'}>
    <span className="research-filter-icon" aria-hidden>{enabled?'✓':'×'}</span>{enabled?'ON':'OFF'}
  </span>
}

function ParameterTable({entries}:{entries:[string,unknown][]}) {
  return <div className="table-wrap"><table><thead><tr><th scope="col">Parameter</th><th scope="col">Value</th></tr></thead>
    <tbody>{entries.map(([key,value])=><tr key={key}><th scope="row">{labels[fields.findIndex(field=>field===key)]
      ?? key.replaceAll('_',' ')}</th><td>{typeof value==='boolean'?<FilterState enabled={value}/>:value==null?'—':String(value)}</td></tr>)}</tbody>
  </table></div>
}

function ComparisonCharts({rows,period,legend}:{rows:Result[];period:Period;legend:ReactNode}) {
  const [measure,setMeasure]=useState('net')
  const values=rows.map(row=>{
    const m=row[period]
    return measure==='costs'?m.fees+m.spread+m.slippage:m[measure as 'net'|'drawdown'|'entries'|'rejected']
  })
  const chartMax=Math.max(1,...values.map(Math.abs))
  const points=rows.flatMap(row=>row[period].equity)
  const lower=Math.min(...points.map(p=>p.equity)), upper=Math.max(...points.map(p=>p.equity))
  const first=Math.min(...points.map(p=>p.time)), last=Math.max(...points.map(p=>p.time))
  const axis=Array.from({length:5},(_,i)=>upper-(upper-lower)*i/4)
  return <>
    <section className="research-card">
      <h3>Equity comparison <span className="research-muted">USDT</span></h3>
      {legend}
      {points.length>0?<svg className="research-equity" viewBox="0 0 840 232" role="img" aria-label="Selected combinations equity curves">
        {axis.map((value,i)=><g key={i}><text x="0" y={17+i*45}>{display(value)}</text>
          <path d={`M65 ${13+i*45}H834`} className="research-gridline"/></g>)}
        {rows.map(row=><polyline key={row.id} fill="none" stroke={palette[(row.id-1)%palette.length]} strokeWidth="2"
          vectorEffect="non-scaling-stroke"
          points={row[period].equity.map(p=>`${65+(p.time-first)/Math.max(1,last-first)*769},${193-(upper===lower ? .5 : (p.equity-lower)/(upper-lower))*180}`).join(' ')}/>)}
        <text x="65" y="225">{chartDate(first)}</text>
        <text x="834" y="225" textAnchor="end">{chartDate(last)}</text>
      </svg>:<p>No equity series selected.</p>}
    </section>
    <details className="research-card research-comparison"><summary>Performance comparison</summary>
      <div className="research-section-header"><label>Metric <select value={measure} onChange={e=>setMeasure(e.target.value)}>
        {Object.entries({net:'Net P&L',drawdown:'Maximum equity drawdown',entries:'Trade count',costs:'Fees, spread and slippage',rejected:'Rejected entries'}).map(([key,label])=>
          <option key={key} value={key}>{label}</option>)}
      </select></label></div>
      {rows.map((row,i)=><div className="research-bar" key={row.id}>
        <span>#{row.id}</span><div><i className={values[i]<0?'negative':''}
          style={{width:50*Math.abs(values[i])/chartMax+'%'}}/></div>
        <strong className={measure==='net'?pnlClass(values[i]):undefined}>{display(values[i])}</strong>
      </div>)}
    </details>
  </>
}

export function GoldOptimization({request,options,config,onApplied,savedMode,historical,sessions,balance,setup,advancedFields,customDates,preset,onSaved,onLoadResult}:{
  preset?:GoldPreset;onSaved:(item:GoldPreset)=>void;onLoadResult:(run:string,id:number)=>void;
  request:Request;options:Options;config:Record<string,unknown>;onApplied:(filters:Record<string,Parameter>)=>void;savedMode:boolean;
  historical:ReactNode;sessions:ReactNode;balance:ReactNode;setup:ReactNode;advancedFields:ReactNode;customDates:boolean;
}) {
  const [search,setSearch]=useState(defaultGoldSearch)
  const [size,setSize]=useState<SearchSize>()
  const [searchError,setSearchError]=useState('')
  const [confirmLarge,setConfirmLarge]=useState(false)
  const [approval,setApproval]=useState<{row:Result;current:Record<string,Parameter>;selected:string[]}>()
  const [saveResult,setSaveResult]=useState<Result>()
  const [consensus,setConsensus]=useState(false)
  const [gridPage,setGridPage]=useState<{total:number;results:Result[]}>()
  const [run,setRun]=useState<Run>()
  const [saved,setSaved]=useState<SavedRun[]>([])
  const [error,setError]=useState('')
  const [showMetrics,setShowMetrics]=useState(false)
  const [busy,setBusy]=useState(false)
  const [period,setPeriod]=useState<Period>('train')
  const [sort,setSort]=useState<{key:SortKey;descending:boolean}>({key:'net',descending:true})
  const [sensitivity,setSensitivity]=useState('')
  const [parameterRow,setParameterRow]=useState<Result>()
  const [page,setPage]=useState(1)
  const [pageSize,setPageSize]=useState(10)
  const [positiveOnly,setPositiveOnly]=useState(false)
  const [analytics,setAnalytics]=useState('')
  const [selected,setSelected]=useState([1,2,3,4,5,6,7,8])
  const [detail,setDetail]=useState<{data:Detail;id:number;period:Period}>()
  const [sizing,setSizing]=useState<Sizing>(()=>({sizing_mode:String(config.sizing_mode??'risk'),fixed_margin_usdt:Number(config.fixed_margin_usdt??100),equity_sizing_fraction:Number(config.equity_sizing_fraction??.1),leverage:Number(config.leverage),margin_mode:String(config.margin_mode),
    risk_fraction:Number(config.risk_fraction),max_margin_usdt:config.max_margin_usdt==null?null:Number(config.max_margin_usdt)}))
  const running=run?.status==='loading'||run?.status==='running'
  useEffect(()=>{
    const controller=new AbortController()
    void request<SavedRun[]>(endpoint,'GET',undefined,controller.signal).then(items=>{
      if(controller.signal.aborted)return
      setSaved(items)
      const active=items.find(item=>['loading','running'].includes(item.status))
      if(active)void request<Run>(endpoint+'/'+active.id,'GET',undefined,controller.signal)
        .then(job=>{if(!controller.signal.aborted)setRun(job)}).catch(()=>{})
    }).catch(()=>{})
    return ()=>controller.abort()
  },[request])
  useEffect(()=>{
    if(!running||!run)return
    const controller=new AbortController()
    const timer=window.setTimeout(()=>void request<Run>(endpoint+'/'+run.id,'GET',undefined,controller.signal)
      .then(value=>{if(!controller.signal.aborted){setRun(value);if(!['loading','running'].includes(value.status))
        setSaved(items=>[value,...items.filter(item=>item.id!==value.id)])}})
      .catch(error=>{if(!controller.signal.aborted){setError(String(error));setRun({...run})}}),1000)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,run,running])
  const remote=run?.search?.mode==='grid'
  const presetInput=preset?{preset_id:preset.id,preset_revision:preset.revision}:{}
  useEffect(()=>{
    if(!remote||!run||consensus)return
    const controller=new AbortController()
    setGridPage(undefined)
    void request<{total:number;results:Result[]}>(`${endpoint}/${run.id}/leaderboard?page=${page}&size=${pageSize}&positive_only=${positiveOnly}`,'POST',
      {period,metric:sort.key,descending:sort.descending},controller.signal)
      .then(value=>{if(!controller.signal.aborted)setGridPage(value)})
      .catch(error=>{if(!controller.signal.aborted)setError(String(error))})
    return ()=>controller.abort()
  },[request,remote,run,period,page,pageSize,positiveOnly,sort,consensus])
  const invalidBudget=search.mode==='advanced'&&!validGoldSearchBudget(search.budget)
  const requestBudget=search.mode==='advanced'?search.budget:defaultGoldSearch.budget
  useEffect(()=>{
    if(search.mode==='quick'||savedMode||invalidBudget)return
    const controller=new AbortController()
    const timer=window.setTimeout(()=>void request<SearchSize>(endpoint+'/preview','POST',{...options,...sizing,...presetInput,search:{...search,budget:requestBudget}},controller.signal)
      .then(value=>{if(!controller.signal.aborted){setSize(value);setSearchError('')}})
      .catch(error=>{if(!controller.signal.aborted){setSize(undefined);setSearchError(String(error))}}),250)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[request,search,savedMode,invalidBudget,requestBudget,preset,options.start,options.end,options.capital,options.session,options.family,options.confirmation_minutes,sizing])
  async function start(confirmed=false){
    if(invalidBudget)return
    if(search.mode!=='quick'&&(size?.total??0)>=200&&!confirmed){setConfirmLarge(true);return}
    setConfirmLarge(false);setPeriod('train');setPage(1)
    setBusy(true);setError('');setDetail(undefined)
    try {setRun(await request<Run>(endpoint,'POST',{...options,...sizing,...presetInput,search:{...search,budget:requestBudget,confirmed_large_job:confirmed}}))}
    catch(error){setError(String(error))}finally{setBusy(false)}
  }
  async function inspect(row:Result){
    if(!run)return
    setBusy(true);setError('')
    try {setDetail({data:await request<Detail>(`${endpoint}/${run.id}/results/${row.id}?period=${period}`),id:row.id,period})}
    catch(error){setError(String(error))}finally{setBusy(false)}
  }
  async function apply(row:Result){
    if(!run)return
    setBusy(true);setError('')
    try {
      const latest=await request<{config:Record<string,Parameter>}>('gold/unified')
      const parameters:Record<string,Parameter>=row.parameters??row.filters
      const keys=Object.keys(parameters)
      setApproval({row,current:Object.fromEntries(keys.map(key=>[key,latest.config[key]])),
        selected:keys.filter(key=>parameters[key]!==latest.config[key])})
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  async function confirmApply(){
    if(!run||!approval)return
    setBusy(true);setError('')
    try {
      const current=Object.fromEntries(approval.selected.map(key=>[key,approval.current[key]]))
      onApplied(await request<Record<string,Parameter>>(`${endpoint}/${run.id}/results/${approval.row.id}/apply`,'POST',
        {confirmed:true,current,fields:approval.selected}))
      setApproval(undefined)
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  const allRows=run?.results??[]
  const rows=allRows.filter(row=>row[period])
  const total=run?.total??8
  const minimumTrades=run?.search?.minimum_trades??10
  const elapsed=run?Math.max(0,Math.floor(Date.now()/1000)-run.created):0
  const eta=allRows.length?Math.round(elapsed*(total-allRows.length)/allRows.length):null
  const ordered=rows.filter(row=>!positiveOnly||row[period].net>0).sort((a,b)=>{
    const x=a[period][sort.key],y=b[period][sort.key]
    return x==null?(y==null?a.id-b.id:1):y==null?-1:(sort.descending?y-x:x-y)||a.id-b.id
  })
  const pageTotal=remote?gridPage?.total??0:ordered.length
  const pagination=remote?{rows:gridPage?.results??[],page,count:Math.max(1,Math.ceil(pageTotal/pageSize)),
    first:pageTotal?(page-1)*pageSize+1:0,last:Math.min(page*pageSize,pageTotal)}:leaderboardPage(ordered,page,pageSize)
  const completed=run?.completed??allRows.length
  const parameterDetails=parameterRow&&resultParameters(run?.config,parameterRow.filters,parameterRow.parameters)
  const ranking=trainingRanks(allRows)
  const picks=(key:SortKey,which:Period,predicate:(m:Metrics)=>boolean,ascending=false)=>[...rows]
    .filter(row=>!row[which].blocked&&row[which].closed>=minimumTrades&&row[which][key]!=null&&predicate(row[which]))
    .sort((a,b)=>(ascending?1:-1)*(a[which][key]!-b[which][key]!))[0]?.id
  const choices=[
    ['Highest training net profit',picks('net','train',m=>m.net>0)],
    ['Lowest drawdown among profitable training runs',picks('drawdown','train',m=>m.net>0,true)],
    ['Highest training profit factor',picks('profit_factor','train',()=>true)],
    ['Highest training net P&L ÷ max drawdown',picks('risk_adjusted','train',m=>m.net>0)],
    ['Highest validation net profit (observed)',picks('net','validation',m=>m.net>0)],
  ] as const
  const highest=rows.reduce<Result|undefined>((best,row)=>!best||row[period].net>best[period].net?row:best,undefined)
  const lowest=rows.filter(row=>row[period].net>0).reduce<Result|undefined>((best,row)=>
    !best||row[period].drawdown<best[period].drawdown?row:best,undefined)
  const visibleColumns=columns.filter(([key])=>showMetrics||['net','win_rate','drawdown','closed'].includes(key))
  const validRange=Number.isFinite(options.start)&&Number.isFinite(options.end)&&options.start<options.end
  const planned=search.mode==='quick'?8:size?.total
  const sensitivityKeys=[...new Set(allRows.flatMap(row=>Object.keys(row.parameters??{})))].filter(key=>!fields.some(field=>field===key))
  const axis=sensitivityKeys.includes(sensitivity)?sensitivity:sensitivityKeys[0]
  const comparisons=new Map<string,{count:number;net:number}>()
  if(axis)for(const row of rows){
    if(row.parameters?.[axis]==null)continue
    const key=String(row.parameters[axis])
    const item=comparisons.get(key)??{count:0,net:0}
    comparisons.set(key,{count:item.count+1,net:item.net+row[period].net})
  }
  const analyzedRows=remote?pagination.rows:rows
  const selectedResult=analyzedRows.find(row=>String(row.id)===analytics)??analyzedRows[0]
  return <section className="gold-optimization">
    {saveResult&&run&&<SaveGoldPreset request={request} source={{run_id:run.id,result_id:saveResult.id}}
      initialName={`Gold #${saveResult.id}`} subtitle={`#${saveResult.id} · Training ${amount(saveResult.train.net)} USDT · Validation ${amount(saveResult.validation.net)} USDT`}
      onClose={()=>setSaveResult(undefined)} onSaved={onSaved}/>}
    {parameterRow&&parameterDetails&&<TerminalDialog title={`Parameters for configuration #${parameterRow.id}`}
      subtitle="Historical optimization result" onClose={()=>setParameterRow(undefined)}>
      <dl className="levels">{(['train','validation','test'] as const).map((phase,index)=>{
        const metrics=parameterRow[phase]
        return metrics&&<div key={phase}><dt>{['Training','Validation','Untouched test'][index]} net P&amp;L</dt>
          <dd className={pnlClass(metrics.net)}>{amount(metrics.net)} USDT</dd><dt>{metrics.closed} closed trades</dt></div>
      })}</dl>
      <h3>Combination settings</h3>
      <ParameterTable entries={parameterDetails.overrides}/>
      {!!parameterDetails.baseline.length&&<details className="research-advanced"><summary>Other saved run settings</summary>
        <ParameterTable entries={parameterDetails.baseline}/>
      </details>}
    </TerminalDialog>}
    {confirmLarge&&<TerminalDialog title="Run a large optimization?" onClose={()=>setConfirmLarge(false)}
      footer={<button className="primary" onClick={()=>void start(true)}>Run optimization</button>}>
      <p>This job will evaluate {planned} configurations using the selected historical period.</p>
    </TerminalDialog>}
    {approval&&<TerminalDialog title={`Apply configuration #${approval.row.id}`} subtitle="Gold paper trading"
      onClose={()=>setApproval(undefined)} footer={<button className="primary" disabled={busy||!approval.selected.length} onClick={()=>void confirmApply()}>Apply selected settings</button>}>
      {error&&<p role="alert">{error}</p>}
      <p>Training {amount(approval.row.train.net)} USDT · Validation {amount(approval.row.validation.net)} USDT
        {approval.row.test&&' · Test '+amount(approval.row.test.net)+' USDT'}</p>
      <p>Training drawdown {amount(approval.row.train.drawdown)} USDT · {approval.row.train.closed} closed trades. Capital and sizing are excluded.</p>
      <div className="table-wrap"><table><thead><tr><th>Setting</th><th>Current</th><th>Optimized</th></tr></thead>
        <tbody>{Object.entries(approval.row.parameters??approval.row.filters).map(([key,value])=><tr key={key}>
          <td><label><input type="checkbox" checked={approval.selected.includes(key)} onChange={e=>setApproval({...approval,
            selected:e.target.checked?[...approval.selected,key]:approval.selected.filter(name=>name!==key)})}/> {key.replaceAll('_',' ')}</label></td>
          <td>{String(approval.current[key])}</td><td>{String(value)}</td></tr>)}</tbody></table></div>
    </TerminalDialog>}
    {savedMode?<section className="research-card research-library">
      <h2>Saved runs</h2>
      <label>Optimization run<select value={run?.id??''} disabled={running||busy||!saved.length} onChange={e=>{
        const id=e.target.value
        if(id){setDetail(undefined);setPeriod('train');setPage(1);void request<Run>(endpoint+'/'+id).then(setRun).catch(error=>setError(String(error)))}
      }}><option value="">{saved.length?'Select a saved run':'No saved optimizations'}</option>
        {saved.map(item=><option key={item.id} value={item.id}>{date(item.created*1000)} IST · {item.status}</option>)}</select></label>
    </section>:<section className="research-card research-config">
      <h2>Optimization configuration</h2>
      <GoldSearchControls search={search} onChange={value=>{setSize(undefined);setSearchError('');setSearch(value)}} size={size} error={searchError}/>
      <div className="research-fields">
        {historical}{preset?<p>Using {preset.name} · revision {preset.revision}. The optimizer varies only the selected search parameters.</p>:<>{sessions}{balance}
        <label>Maximum margin per trade (USDT)<input type="number" min=".01" placeholder="Use fractional cap" value={sizing.max_margin_usdt??''}
          onChange={e=>setSizing({...sizing,max_margin_usdt:e.target.value===''?null:Number(e.target.value)})}/></label>
        <label>Position sizing<select value={sizing.sizing_mode} onChange={e=>setSizing({...sizing,sizing_mode:e.target.value})}>
          <option value="risk">Risk-based</option><option value="fixed_margin">Fixed margin target</option>
          <option value="equity_fraction">Percentage of equity</option></select></label>
        {sizing.sizing_mode==='fixed_margin'&&<label>Fixed margin target (USDT)<input type="number" min=".01" step="any"
          value={sizing.fixed_margin_usdt} onChange={e=>setSizing({...sizing,fixed_margin_usdt:+e.target.value})}/></label>}
        {sizing.sizing_mode==='equity_fraction'&&<label>Margin allocation (% of equity)<input type="number" min=".01" max="25" step="any"
          value={sizing.equity_sizing_fraction*100} onChange={e=>setSizing({...sizing,equity_sizing_fraction:+e.target.value/100})}/></label>}
        {setup}
        <label>Margin mode<select value={sizing.margin_mode} onChange={e=>setSizing({...sizing,margin_mode:e.target.value})}>
          <option value="cross">Cross</option><option value="isolated">Isolated</option></select></label></>}
      </div>
      {!preset&&<label className="research-leverage">Paper leverage (×)
        <input type="number" min="1" max="75" step="any" value={sizing.leverage}
          onChange={e=>setSizing({...sizing,leverage:Number(e.target.value)})}/></label>}
      <details open={customDates||undefined} className="research-advanced"><summary>Dates and advanced settings</summary>
        <div className="research-fields">{advancedFields}
          {!preset&&<label>Risk per entry (%)<input type="number" min=".01" max="1" step=".01" value={sizing.risk_fraction*100}
            onChange={e=>setSizing({...sizing,risk_fraction:Number(e.target.value)/100})}/></label>}
        </div>
      </details>
      <div className="research-config-summary">
        <Metric label="Combinations" value={planned?.toLocaleString()??'—'}/>
        {!preset&&<Metric label="Position notional cap" value={(Math.min(options.capital*Number(config.margin_fraction??.25),sizing.max_margin_usdt??Infinity,
          sizing.sizing_mode==='fixed_margin'?sizing.fixed_margin_usdt:
          sizing.sizing_mode==='equity_fraction'?options.capital*sizing.equity_sizing_fraction:Infinity)*sizing.leverage).toLocaleString('en-IN')+' USDT'}/>}
      </div>
      <button className="research-primary" disabled={busy||running||!validRange||planned==null||invalidBudget} onClick={()=>void start()}>{running?'Optimization in progress':search.mode==='quick'?'Run all 8 combinations':'Run optimization'}</button>
    </section>}
    {remote&&run&&['cancelled','interrupted','failed'].includes(run.status)&&
      <button onClick={()=>void request<Run>(endpoint+'/'+run.id+'/resume','POST').then(setRun).catch(error=>setError(String(error)))}>Resume exhaustive run</button>}
    {run&&<div className="terminal-tabs" role="group" aria-label="Research results">
      <button aria-pressed={!consensus} onClick={()=>setConsensus(false)}>Leaderboard</button>
      <button aria-pressed={consensus} onClick={()=>setConsensus(true)}>Consensus Analysis</button>
    </div>}
    {consensus&&run&&<GoldConsensus key={run.id} request={request} run={run.id} onSaved={onSaved}/>}
    {running&&<div className="research-progress"><progress max={total} value={run?.status==='loading'?undefined:completed} aria-label="Optimization progress"/>
      <button onClick={()=>run&&void request<Run>(endpoint+'/'+run.id+'/cancel','POST',{}).then(setRun).catch(error=>setError(String(error)))}>Cancel</button></div>}
    {(error||run?.error)&&<p role="alert">{error||run?.error}</p>}
    {run&&<p role="status">{run.status==='loading'?'Loading one shared history. ':''}Completed {completed} of {total} configurations · {run.status}.
      {' '}Train through {date(run.split)} IST, then validation with a fresh paper wallet. {running&&`Elapsed ${elapsed}s${eta==null?'':` · Estimated remaining ${eta}s`}`}</p>}
    {run?.coverage&&<p>Data coverage: {Object.entries(run.coverage).map(([name,c])=>`${name} ${c.available}/${c.expected}${c.available<c.expected?' (missing minutes)':''}`).join(' · ')}.</p>}
    {!consensus&&(!!rows.length||!!completed)&&<>
      <div className="research-section-header"><h2>Optimization results</h2>
        <label>Period <select value={period} onChange={e=>{setPeriod(e.target.value as Period);setDetail(undefined);setPage(1)}}>
          <option value="train">Training</option><option value="validation">Validation</option>{run?.selected&&<option value="test">Untouched test</option>}</select></label>
      </div>
      <div className="research-metrics">
        {!remote&&<Metric label="Highest net P&L" value={highest?amount(highest[period].net)+' USDT':'—'}
          tone={highest?pnlClass(highest[period].net):undefined} detail={highest?'Combination #'+highest.id:undefined}/>}
        {!remote&&<Metric label="Lowest profitable drawdown" value={lowest?amount(lowest[period].drawdown)+' USDT':'—'}
          detail={lowest?'Combination #'+lowest.id:'No profitable combination'}/>}
        <Metric label="Completed tests" value={completed+' / '+total}/>
      </div>
      {!remote&&<ComparisonCharts rows={rows.filter(row=>selected.includes(row.id))} period={period} legend={<>
        <label>Compare configuration <select value="" onChange={e=>setSelected(old=>[...new Set([...old,Number(e.target.value)])].slice(-16))}>
          <option value="" disabled>Add equity series</option>{rows.filter(row=>!selected.includes(row.id)).map(row=><option key={row.id} value={row.id}>#{row.id}</option>)}
        </select></label>
        <div className="research-legend">{rows.filter(row=>selected.includes(row.id)).map(row=><label key={row.id} style={{color:palette[(row.id-1)%palette.length]}}>
          <input type="checkbox" checked={true}
            onChange={()=>setSelected(old=>old.includes(row.id)?old.filter(id=>id!==row.id):[...old,row.id])}/> #{row.id}</label>)}</div></>
      }/>}
      <section className="research-card">
      <div className="research-section-header"><h2>Optimization leaderboard</h2>
        <div className="research-table-actions">
        <label><input type="checkbox" checked={positiveOnly} onChange={e=>{setPositiveOnly(e.target.checked);setPage(1)}}/> Profitable only</label>
        <label><input type="checkbox" checked={showMetrics} onChange={e=>setShowMetrics(e.target.checked)}/> All metrics</label>
        {!remote&&<button onClick={()=>exportCsv('gold-filter-comparison.csv',allRows.flatMap(row=>(['train','validation','test'] as const).filter(phase=>row[phase]).map(phase=>({
          combination:row.id,period:phase,...(row.parameters??row.filters),...Object.fromEntries(columns.map(([key])=>[key,row[phase][key]])),
        }))))}>Export CSV</button>}</div>
      </div>
      <div className="table-wrap gold-optimization-table"><table>
        <thead><tr><th>Training rank</th><th>ID</th>{labels.map(label=><th key={label}>{label}</th>)}
          {visibleColumns.map(([key,label])=><th key={key} aria-sort={sort.key===key?(sort.descending?'descending':'ascending'):'none'}>
            <button onClick={()=>{setSort({key,descending:sort.key!==key||!sort.descending});setPage(1)}}>{label}</button></th>)}
          <th>Validation net</th>{run?.test_start&&<th>Test net</th>}<th>Paper settings</th></tr></thead>
        <tbody>{pagination.rows.map(row=><tr key={row.id}><td>{remote?row.training_rank:ranking.get(row.id)}</td>
          <td><button disabled={busy} onClick={()=>void inspect(row)}>Replay #{row.id}</button>
            <button aria-label={`View parameters for configuration #${row.id}`} onClick={()=>setParameterRow(row)}>View parameters</button></td>
          {fields.map(key=><td key={key}><FilterState enabled={row.filters[key]}/></td>)}
          {visibleColumns.map(([key])=><td key={key} className={key==='net'?pnlClass(row[period].net):undefined}>{key==='net'?amount(row[period].net):display(key==='win_rate'&&row[period][key]!=null?row[period][key]*100:row[period][key])}{key==='win_rate'&&row[period][key]!=null?'%':''}</td>)}
          <td className={pnlClass(row.validation.net)}>{amount(row.validation.net)}</td>{run?.test_start&&<td>{row.test?amount(row.test.net):'—'}</td>}
          <td><button disabled={run?.status!=='completed'||busy} onClick={()=>void apply(row)} title="Apply to Gold Paper Trading">Apply</button>
            <button onClick={()=>setSaveResult(row)}>Save as strategy</button>
            <button onClick={()=>run&&onLoadResult(run.id,row.id)}>Load in backtest</button></td></tr>)}</tbody>
      </table></div>
      {pageTotal===0&&<p>No configurations match the selected filters.</p>}
      <div className="research-table-actions research-pagination" role="group" aria-label="Leaderboard pagination">
        <label>Rows per page <select value={pageSize} onChange={event=>{setPageSize(Number(event.target.value));setPage(1)}}>
          {[10,25,50].map(size=><option key={size}>{size}</option>)}
        </select></label>
        <button disabled={pagination.page===1} onClick={()=>setPage(pagination.page-1)}>Previous</button>
        <span role="status">{pagination.first}–{pagination.last} of {pageTotal} · Page {pagination.page} of {pagination.count}</span>
        <button disabled={pagination.page===pagination.count} onClick={()=>setPage(pagination.page+1)}>Next</button>
      </div>
      {!remote&&<details className="research-advanced"><summary>Selection criteria</summary>
        <p>Selections require at least {minimumTrades} closed trades and an unblocked period. Ranking uses training net P&L. Validation results never change training rank.</p>
        <dl className="levels">{choices.map(([label,id])=><div key={label}><dt>{label}</dt><dd>{id==null?'Insufficient qualifying results':'#'+id}</dd></div>)}</dl>
      </details>}
      </section>
      {run?.selected&&<p role="status">Configuration #{run.selected} was selected on validation from the five training leaders. Only this configuration was evaluated on the untouched test.</p>}
      {run?.walk_forward&&<details className="research-card"><summary>Forward-window audit · #{run.walk_forward.configuration}</summary>
        {run.walk_forward.folds.map(fold=><p key={fold.start}>{date(fold.start)} to {date(fold.end)} IST · {fold.closed} closed · {amount(fold.net)} USDT net · {amount(fold.drawdown)} USDT drawdown {fold.blocked??''}</p>)}
      </details>}
      {!remote&&axis&&<details className="research-card"><summary>Parameter sensitivity</summary>
        <label>Parameter <select value={axis} onChange={e=>setSensitivity(e.target.value)}>{sensitivityKeys.map(key=>
          <option key={key} value={key}>{key.replaceAll('_',' ')}</option>)}</select></label>
        <p>Mean net P&amp;L across evaluated configurations. Other parameters vary within each group.</p>
        <div className="table-wrap"><table><thead><tr><th>Value</th><th>Configurations</th><th>Mean net (USDT)</th></tr></thead>
          <tbody>{[...comparisons].map(([key,item])=><tr key={key}><td>{key}</td><td>{item.count}</td><td>{amount(item.net/item.count)}</td></tr>)}</tbody></table></div>
      </details>}
      {selectedResult?.[period].breakdown?.length?<section className="gold-optimization">
        <label>Session analytics configuration <select value={selectedResult.id} onChange={e=>setAnalytics(e.target.value)}>
          {analyzedRows.map(row=><option key={row.id} value={row.id}>#{row.id}</option>)}</select></label>
        <GoldPerformance groups={selectedResult[period].breakdown!} net={selectedResult[period].net}/>
      </section>:null}
    </>}
    {detail&&<section className="research-card"><h3>Configuration #{detail.id} · {detail.period}</h3>
      {rows.filter(row=>row.id===detail.id).map(row=>{
        const m=row[detail.period], paired=m.paired_vs_all_off
        return <div key={row.id}>
          <p>{Object.entries(row.parameters??{}).map(([key,value])=>key.replaceAll('_',' ')+' = '+value).join(' · ')}</p>
          <p>{m.closed} closed trades{m.closed<minimumTrades?' · Small sample':''}{m.blocked?' · Replay blocked: '+m.blocked:''}.</p>
          <p>{m.direction.map(item=>`${item.side===1?'Long':'Short'}: ${item.trades} closed, ${display(item.net)} USDT`).join(' · ')}</p>
          <p>Filter warnings: {Object.entries(m.warnings).map(([label,count])=>label+' '+count).join(' · ')||'None'}.</p>
          <p>Matched optional rejections vs all-off: {paired.matched} closed trades, {paired.profitable} profitable, {paired.losing} losing.
            Matches use recorded signal IDs. Portfolio state can differ between runs.</p>
        </div>
      })}
      <GoldTradingChart key={`${run?.id}:${detail.id}:${detail.period}`} rows={detail.data.rows} run={detail.data.run}
        cutoff={detail.data.start} market={detail.data.market} initialEquity={detail.data.initial} summary={{}}/>
    </section>}
  </section>
}
