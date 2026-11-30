import {useEffect,useState,type ReactNode} from 'react'
import {GoldTradingChart,type HistoricalCandle,type VisualRun} from './GoldReplay'
import {exportCsv} from './exportCsv'

type Request = <T>(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>
const fields=['enforce_min_net_rr','enforce_session_risk_limit','require_positive_net_reward'] as const
const labels=['Minimum Net R:R','Session Risk Limit','Positive Net Reward']
type Filters = Record<typeof fields[number],boolean>
type Period = 'train'|'validation'
type Metrics = {
  candidates:number;confirmed:number;rejected:number;expired:number;entries:number;longs:number;shorts:number;tp:number;sl:number;
  early:number;closed:number;gross:number;fees:number;spread:number;slippage:number;funding:number;net:number;return_pct:number;
  ending_equity:number;drawdown:number;win_rate:number|null;profit_factor:number|null;expectancy:number|null;losses:number;
  risk_adjusted:number|null;blocked:string|null;equity:{time:number;equity:number}[];
  direction:{side:number;trades:number;net:number}[];warnings:Record<string,number>;rejection_reasons:Record<string,number>;
  paired_vs_all_off:{matched:number;profitable:number;losing:number;net:number}
}
type Result = {id:number;filters:Filters;train:Metrics;validation:Metrics}
type SavedRun = {id:string;created:number;status:string;start:number;end:number}
type Run = SavedRun & {split:number;error?:string;coverage?:Record<Period,{available:number;expected:number}>;results:Result[]}
type Detail = {rows:HistoricalCandle[];run:VisualRun;market:string;start:number;initial:number}
type Options = {start:number;end:number;capital:number;session:string;family:string;confirmation_minutes?:number}
type Sizing = {leverage:number;margin_mode:string;risk_fraction:number;max_margin_usdt:number|null}

const endpoint='gold/unified/optimizations'
const date=(value:number)=>new Date(value).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})
const chartDate=(value:number)=>new Intl.DateTimeFormat('en-IN',{day:'numeric',month:'short',timeZone:'Asia/Kolkata'}).format(value)
const pnlClass=(value:number)=>value>0?'research-positive':value<0?'research-negative':undefined
const amount=(value:number)=>value.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})
const display=(value:number|null)=>value==null?'—':Number.isInteger(value)?String(value):value.toFixed(2)
const palette=['#66dac5','#79b2fd','#f2b768','#e38bab','#ae95f5','#90cd75','#f0a989','#b2b8c8']
const columns=[
  ['net','Net P&L'],['drawdown','Max drawdown'],['risk_adjusted','Net / drawdown'],['return_pct','Return %'],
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
        {rows.map(row=><polyline key={row.id} fill="none" stroke={palette[row.id-1]} strokeWidth="2"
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

export function GoldOptimization({request,options,config,onApplied,savedMode,historical,sessions,balance,setup,advancedFields,customDates}:{
  request:Request;options:Options;config:Record<string,unknown>;onApplied:(filters:Filters)=>void;savedMode:boolean;
  historical:ReactNode;sessions:ReactNode;balance:ReactNode;setup:ReactNode;advancedFields:ReactNode;customDates:boolean;
}) {
  const [run,setRun]=useState<Run>()
  const [saved,setSaved]=useState<SavedRun[]>([])
  const [error,setError]=useState('')
  const [showMetrics,setShowMetrics]=useState(false)
  const [busy,setBusy]=useState(false)
  const [period,setPeriod]=useState<Period>('train')
  const [sort,setSort]=useState<{key:SortKey;descending:boolean}>({key:'net',descending:true})
  const [selected,setSelected]=useState([1,2,3,4,5,6,7,8])
  const [detail,setDetail]=useState<{data:Detail;id:number;period:Period}>()
  const [sizing,setSizing]=useState<Sizing>(()=>({leverage:Number(config.leverage),margin_mode:String(config.margin_mode),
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
  async function start(){
    setBusy(true);setError('');setDetail(undefined)
    try {setRun(await request<Run>(endpoint,'POST',{...options,...sizing}))}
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
      const latest=await request<{config:Filters}>('gold/unified')
      const current=Object.fromEntries(fields.map(key=>[key,latest.config[key]]))
      const summary=fields.map((key,i)=>`${labels[i]}: ${current[key]?'On':'Off'} → ${row.filters[key]?'On':'Off'}`).join('\n')
      if(!window.confirm(`Apply combination #${row.id} to Gold paper trading?\n\n${summary}\n\nTraining net P&L ${display(row.train.net)} USDT · drawdown ${display(row.train.drawdown)} USDT\nValidation net P&L ${display(row.validation.net)} USDT · drawdown ${display(row.validation.drawdown)} USDT`))return
      onApplied(await request<Filters>(`${endpoint}/${run.id}/results/${row.id}/apply`,'POST',{confirmed:true,current}))
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  const rows=run?.results??[]
  const ordered=[...rows].sort((a,b)=>{
    const x=a[period][sort.key],y=b[period][sort.key]
    return x==null?(y==null?a.id-b.id:1):y==null?-1:(sort.descending?y-x:x-y)||a.id-b.id
  })
  const ranking=new Map([...rows].sort((a,b)=>b.train.net-a.train.net||a.id-b.id).map((row,index)=>[row.id,index+1]))
  const picks=(key:SortKey,which:Period,predicate:(m:Metrics)=>boolean,ascending=false)=>[...rows]
    .filter(row=>!row[which].blocked&&row[which].closed>=10&&row[which][key]!=null&&predicate(row[which]))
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
  return <section className="gold-optimization">
    {savedMode?<section className="research-card research-library">
      <h2>Saved runs</h2>
      <label>Optimization run<select value={run?.id??''} disabled={running||busy||!saved.length} onChange={e=>{
        const id=e.target.value
        if(id){setDetail(undefined);void request<Run>(endpoint+'/'+id).then(setRun).catch(error=>setError(String(error)))}
      }}><option value="">{saved.length?'Select a saved run':'No saved optimizations'}</option>
        {saved.map(item=><option key={item.id} value={item.id}>{date(item.created*1000)} IST · {item.status}</option>)}</select></label>
    </section>:<section className="research-card research-config">
      <h2>Optimization configuration</h2>
      <div className="research-fields">
        {historical}{sessions}{balance}
        <label>Maximum margin per trade (USDT)<input type="number" min=".01" placeholder="Use fractional cap" value={sizing.max_margin_usdt??''}
          onChange={e=>setSizing({...sizing,max_margin_usdt:e.target.value===''?null:Number(e.target.value)})}/></label>
        {setup}
        <label>Margin mode<select value={sizing.margin_mode} onChange={e=>setSizing({...sizing,margin_mode:e.target.value})}>
          <option value="cross">Cross</option><option value="isolated">Isolated</option></select></label>
      </div>
      <div className="research-leverage"><span>Leverage</span><div role="group" aria-label="Paper leverage">
        {[...new Set([1,2,3,sizing.leverage])].sort((a,b)=>a-b).map(value=>
          <button key={value} aria-pressed={sizing.leverage===value} onClick={()=>setSizing({...sizing,leverage:value})}>{value}×</button>)}
      </div></div>
      <details open={customDates||undefined} className="research-advanced"><summary>Dates and advanced settings</summary>
        <div className="research-fields">{advancedFields}
          <label>Risk per entry (%)<input type="number" min=".01" max="1" step=".01" value={sizing.risk_fraction*100}
            onChange={e=>setSizing({...sizing,risk_fraction:Number(e.target.value)/100})}/></label>
        </div>
      </details>
      <div className="research-config-summary">
        <Metric label="Combinations" value="8"/>
        <Metric label="Position notional cap" value={sizing.max_margin_usdt==null?'—':(sizing.max_margin_usdt*sizing.leverage).toLocaleString('en-IN')+' USDT'}/>
      </div>
      <button className="research-primary" disabled={busy||running||!validRange} onClick={()=>void start()}>{running?'Optimization in progress':'Run all 8 combinations'}</button>
    </section>}
    {running&&<div className="research-progress"><progress max={8} value={run?.status==='loading'?undefined:rows.length} aria-label="Optimization progress"/>
      <button onClick={()=>run&&void request<Run>(endpoint+'/'+run.id+'/cancel','POST',{}).then(setRun).catch(error=>setError(String(error)))}>Cancel</button></div>}
    {(error||run?.error)&&<p role="alert">{error||run?.error}</p>}
    {run&&<p role="status">{run.status==='loading'?'Loading one shared history. ':''}Completed {rows.length} of 8 combinations · {run.status}.
      {' '}Train through {date(run.split)} IST, then validation with a fresh paper wallet.</p>}
    {run?.coverage&&<p>Data coverage: {Object.entries(run.coverage).map(([name,c])=>`${name} ${c.available}/${c.expected}${c.available<c.expected?' (missing minutes)':''}`).join(' · ')}.</p>}
    {!!rows.length&&<>
      <div className="research-section-header"><h2>Optimization results</h2>
        <label>Period <select value={period} onChange={e=>{setPeriod(e.target.value as Period);setDetail(undefined)}}>
          <option value="train">Training (70%)</option><option value="validation">Validation (30%)</option></select></label>
      </div>
      <div className="research-metrics">
        <Metric label="Highest net P&L" value={highest?amount(highest[period].net)+' USDT':'—'}
          tone={highest?pnlClass(highest[period].net):undefined} detail={highest?'Combination #'+highest.id:undefined}/>
        <Metric label="Lowest profitable drawdown" value={lowest?amount(lowest[period].drawdown)+' USDT':'—'}
          detail={lowest?'Combination #'+lowest.id:'No profitable combination'}/>
        <Metric label="Completed tests" value={rows.length+' / 8'}/>
      </div>
      <ComparisonCharts rows={rows.filter(row=>selected.includes(row.id))} period={period} legend={
        <div className="research-legend">{rows.map(row=><label key={row.id} style={{color:palette[row.id-1]}}>
          <input type="checkbox" checked={selected.includes(row.id)}
            onChange={()=>setSelected(old=>old.includes(row.id)?old.filter(id=>id!==row.id):[...old,row.id])}/> #{row.id}</label>)}</div>
      }/>
      <section className="research-card">
      <div className="research-section-header"><h2>Optimization leaderboard</h2>
        <div className="research-table-actions">
        <label><input type="checkbox" checked={showMetrics} onChange={e=>setShowMetrics(e.target.checked)}/> All metrics</label>
        <button onClick={()=>exportCsv('gold-filter-comparison.csv',rows.flatMap(row=>(['train','validation'] as const).map(phase=>({
          combination:row.id,period:phase,...row.filters,...Object.fromEntries(columns.map(([key])=>[key,row[phase][key]])),
        }))))}>Export CSV</button></div>
      </div>
      <div className="table-wrap gold-optimization-table"><table>
        <thead><tr><th>Training rank</th><th>ID</th>{labels.map(label=><th key={label}>{label}</th>)}
          {visibleColumns.map(([key,label])=><th key={key} aria-sort={sort.key===key?(sort.descending?'descending':'ascending'):'none'}>
            <button onClick={()=>setSort({key,descending:sort.key!==key||!sort.descending})}>{label}</button></th>)}
          <th>Paper settings</th></tr></thead>
        <tbody>{ordered.map(row=><tr key={row.id}><td>{ranking.get(row.id)}</td>
          <td><button disabled={busy} onClick={()=>void inspect(row)}>#{row.id}</button></td>
          {fields.map(key=><td key={key}><FilterState enabled={row.filters[key]}/></td>)}
          {visibleColumns.map(([key])=><td key={key} className={key==='net'?pnlClass(row[period].net):undefined}>{key==='net'?amount(row[period].net):display(key==='win_rate'&&row[period][key]!=null?row[period][key]*100:row[period][key])}{key==='win_rate'&&row[period][key]!=null?'%':''}</td>)}
          <td><button disabled={run?.status!=='completed'||busy} onClick={()=>void apply(row)} title="Apply to Gold Paper Trading">Apply</button></td></tr>)}</tbody>
      </table></div>
      <details className="research-advanced"><summary>Selection criteria</summary>
        <p>Selections require at least 10 closed trades and an unblocked period. Ranking uses training net P&L. Validation results never change training rank.</p>
        <dl className="levels">{choices.map(([label,id])=><div key={label}><dt>{label}</dt><dd>{id==null?'Insufficient qualifying results':'#'+id}</dd></div>)}</dl>
      </details>
      </section>
    </>}
    {detail&&<section className="research-card"><h3>Combination #{detail.id} · {detail.period}</h3>
      {rows.filter(row=>row.id===detail.id).map(row=>{
        const m=row[detail.period], paired=m.paired_vs_all_off
        return <div key={row.id}>
          <p>{m.closed} closed trades{m.closed<10?' · Small sample':''}{m.blocked?' · Replay blocked: '+m.blocked:''}.</p>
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
