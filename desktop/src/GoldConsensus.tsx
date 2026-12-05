import {goldFamilies} from './goldFamilies'
import {useState} from 'react'
import {GoldPerformance,type GoldPerformanceGroup} from './GoldPerformance'
import {SaveGoldPreset,type GoldPreset,type GoldRequest} from './GoldPresets'

type Settings=Record<string,string|number|boolean>
type Value={value:string|number|boolean;count:number;percent:number;net_min:number;net_max:number;net_mean:number}
type Group={settings:Settings;count:number;net_mean?:number}
type Metrics={net:number;drawdown:number;closed:number;win_rate:number|null;profit_factor:number|null;expectancy:number|null;
  candles?:number;expected_candles?:number;fees:number;spread:number;slippage:number;funding:number;breakdown?:GoldPerformanceGroup[];liquidation?:number}
type Analysis={eligible:number;original_result:number|null;parameters:{key:string;eligible:number;values:Value[]}[];
  interactions:{left:string;left_value:string|number|boolean;right:string;right_value:string|number|boolean;count:number;net_mean:number}[];
  neighbors:{key:string;left:number;right:number;net_change:number;positive_at_both:boolean}[];
  filters:Group[];joint:Group[];profitable_recurring:Group[];proposals:Record<string,{settings:Settings;tested_result?:number}>}
export function GoldConsensus({request,run,onSaved}:{request:GoldRequest;run:string;onSaved:(preset:GoldPreset)=>void}) {
  const [form,setForm]=useState({period:'validation',metric:'net',top:20,minimum_closed:0,session:'',family:'',
    maximum_drawdown:'',positive_validation:false})
  const [analysis,setAnalysis]=useState<Analysis>()
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [saveSource,setSaveSource]=useState<Record<string,unknown>>()
  const [evaluatedHoldout,setEvaluatedHoldout]=useState<{start:number;end:number}>()
  const [proposal,setProposal]=useState('')
  const [holdoutStart,setHoldoutStart]=useState('')
  const [holdoutEnd,setHoldoutEnd]=useState('')
  const [evaluation,setEvaluation]=useState<Record<string,Record<string,Metrics>>>()
  async function calculate(){
    setBusy(true);setError('');setProposal('');setEvaluation(undefined);setEvaluatedHoldout(undefined)
    try{setAnalysis(await request<Analysis>(`gold/unified/optimizations/${run}/consensus`,'POST',
      {...form,session:form.session||null,family:form.family||null,maximum_drawdown:form.maximum_drawdown===''?null:+form.maximum_drawdown}))}
    catch(error){setError(String(error))}finally{setBusy(false)}
  }
  async function evaluate(final:boolean){
    if(!analysis?.original_result||!proposal)return
    setBusy(true);setError('')
    try{
      const holdout=final?{start:Date.parse(holdoutStart+'+05:30'),end:Date.parse(holdoutEnd+'+05:30')}:undefined
      const result=await request<Record<string,Record<string,Metrics>>>(`gold/unified/optimizations/${run}/consensus/replay`,'POST',{
        parameters:analysis.proposals[proposal].settings,original_result:analysis.original_result,...holdout,
      })
      setEvaluation(result);setEvaluatedHoldout(holdout)
    }catch(error){setError(String(error))}finally{setBusy(false)}
  }
  return <section className="research-card gold-performance"><h2>Consensus Analysis</h2>
    {saveSource&&<SaveGoldPreset request={request} source={saveSource} initialName="Gold consensus research"
      onClose={()=>setSaveSource(undefined)} onSaved={onSaved}/>}
    <div className="research-fields">
      <label>Ranking period<select value={form.period} onChange={e=>setForm({...form,period:e.target.value})}>
        <option value="train">Training</option><option value="validation">Validation</option></select></label>
      <label>Rank by<select value={form.metric} onChange={e=>setForm({...form,metric:e.target.value})}>
        {Object.entries({net:'Net P&L',profit_factor:'Profit factor',drawdown:'Lowest drawdown',expectancy:'Expectancy',risk_adjusted:'Risk-adjusted performance'}).map(([key,label])=>
          <option key={key} value={key}>{label}</option>)}</select></label>
      <label>Top configurations<input type="number" min="1" max="1000" list="gold-top-counts" value={form.top} onChange={e=>setForm({...form,top:+e.target.value})}/>
        <datalist id="gold-top-counts">{[5,10,20,50,100].map(count=><option key={count} value={count}/>)}</datalist></label>
      <label>Minimum closed trades<input type="number" min="0" value={form.minimum_closed} onChange={e=>setForm({...form,minimum_closed:+e.target.value})}/></label>
      <label>Session<select value={form.session} onChange={e=>setForm({...form,session:e.target.value})}>
        <option value="">Any session selection</option>{['all','Sydney','Tokyo','London','New York'].map(value=><option key={value}>{value}</option>)}</select></label>
      <label>Signal family<select value={form.family} onChange={e=>setForm({...form,family:e.target.value})}>
        <option value="">Any family selection</option>{Object.entries(goldFamilies).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
      <label>Maximum drawdown (USDT)<input type="number" min="0" value={form.maximum_drawdown} onChange={e=>setForm({...form,maximum_drawdown:e.target.value})}/></label>
      <label><input type="checkbox" checked={form.positive_validation} onChange={e=>setForm({...form,positive_validation:e.target.checked})}/> Positive validation only</label>
    </div>
    <button className="primary" disabled={busy||form.top<1||form.top>1000} onClick={()=>void calculate()}>Analyze configurations</button>
    {error&&<p role="alert">{error}</p>}
    {analysis&&<>
      <p>{analysis.eligible} unique eligible configurations{analysis.original_result!=null&&
        <> · Highest ranked original #{analysis.original_result} <button onClick={()=>setSaveSource({run_id:run,result_id:analysis.original_result})}>Save original as strategy</button></>}</p>
      {analysis.parameters.map(item=><details key={item.key}><summary>{item.key.replaceAll('_',' ')} · {item.eligible} active
        {item.values[0]&&` · most common ${String(item.values[0].value)} (${item.values[0].percent.toFixed(1)}%)`}</summary>
        {item.values.map(value=><div className="research-table-actions" key={String(value.value)}>
          <strong>{String(value.value)}</strong><progress max={100} value={value.percent} aria-label={String(value.value)+' frequency'}/>
          <span>{value.count} / {item.eligible} · {value.percent.toFixed(1)}% · Net P&amp;L {value.net_min.toFixed(2)} to {value.net_max.toFixed(2)} USDT (mean {value.net_mean.toFixed(2)})</span>
        </div>)}</details>)}
      {([['Complete filter combinations',analysis.filters],['Recurring numerical groups',analysis.joint],
        ['Recurring groups by mean net P&L',analysis.profitable_recurring]] as const).map(([label,groups])=><details key={label}><summary>{label}</summary>
        {groups.map((group,index)=><p key={index}>{Object.entries(group.settings).map(([key,value])=>key.replaceAll('_',' ')+' = '+value).join(' · ')}
          {' · '}{group.count} configurations{group.net_mean!=null&&` · mean ${group.net_mean.toFixed(2)} USDT`}</p>)}</details>)}
      <details><summary>Parameter interactions</summary>
        {analysis.interactions.map((item,index)=><p key={index}>{item.left.replaceAll('_',' ')} {String(item.left_value)} ·
          {' '}{item.right.replaceAll('_',' ')} {String(item.right_value)} · {item.count} configs · mean {item.net_mean.toFixed(2)} USDT</p>)}
      </details>
      <details><summary>Neighbor sensitivity and observed stable ranges</summary>
        <p>Only pairs with the same other active parameter values are compared.</p>
        {analysis.neighbors.map((item,index)=><p key={index}>{item.key.replaceAll('_',' ')} {item.left} → {item.right} ·
          {' '}Δ {item.net_change.toFixed(2)} USDT{item.positive_at_both&&' · Both profitable in this period'}</p>)}
      </details>
      <label>Configuration proposal<select value={proposal} onChange={e=>{setProposal(e.target.value);setEvaluation(undefined);setEvaluatedHoldout(undefined)}}>
        <option value="">Choose a proposal</option>{Object.keys(analysis.proposals).map(key=><option key={key}>{key}</option>)}</select></label>
      {proposal&&<>
        <p>{analysis.proposals[proposal].tested_result? `Previously tested configuration #${analysis.proposals[proposal].tested_result}`:'Proposed configuration · historical evaluation required'}</p>
        <p>{Object.entries(analysis.proposals[proposal].settings).map(([key,value])=>key.replaceAll('_',' ')+' = '+value).join(' · ')}</p>
        {analysis.proposals[proposal].tested_result&&<button onClick={()=>setSaveSource({
          run_id:run,result_id:analysis.proposals[proposal].tested_result})}>Save tested configuration</button>}
        {!analysis.proposals[proposal].tested_result&&<>
          <button disabled={busy} onClick={()=>void evaluate(false)}>Evaluate training and validation</button>
          {evaluation&&<><div className="research-fields">
            <label>New holdout start (IST)<input type="datetime-local" value={holdoutStart} onChange={e=>setHoldoutStart(e.target.value)}/></label>
            <label>New holdout end (IST)<input type="datetime-local" value={holdoutEnd} onChange={e=>setHoldoutEnd(e.target.value)}/></label>
          </div>
          <button disabled={busy||!holdoutStart||!holdoutEnd||!!evaluatedHoldout}
            onClick={()=>void evaluate(true)}>Finalize proposal and run untouched test</button></>}
        </>}
        {evaluation&&evaluatedHoldout&&<button onClick={()=>setSaveSource({run_id:run,
          holdout_start:evaluatedHoldout.start,holdout_end:evaluatedHoldout.end})}>Save evaluated proposal</button>}
        {evaluation&&Object.entries(evaluation).map(([label,periods])=><div key={label}><h3>{label}</h3>
          {Object.entries(periods).map(([phase,metric])=><details key={phase}><summary>{phase} · {metric.net.toFixed(2)} USDT net · {metric.drawdown.toFixed(2)} drawdown · {metric.closed} closed trades</summary>
            <p>Win rate {metric.win_rate==null?'—':(100*metric.win_rate).toFixed(1)+'%'} · Profit factor {metric.profit_factor?.toFixed(2)??'—'} · Expectancy {metric.expectancy?.toFixed(2)??'—'} USDT</p>
            <p>Fees {metric.fees.toFixed(2)} · Spread {metric.spread.toFixed(2)} · Slippage {metric.slippage.toFixed(2)} · Funding {metric.funding.toFixed(2)} USDT</p>
            {metric.expected_candles!=null&&<p>Holdout coverage {metric.candles} / {metric.expected_candles} minute candles.</p>}
            <p>Liquidation {metric.liquidation??'not modeled'}</p>
            {!!metric.breakdown?.length&&<GoldPerformance groups={metric.breakdown} net={metric.net}/>}
          </details>)}</div>)}
      </>}
    </>}

    </section>
}
