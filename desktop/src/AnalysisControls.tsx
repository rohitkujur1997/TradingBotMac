import {useEffect,useState} from 'react'

type Form = {entry:number;stop:number;target:number;side:number;balance:number;margin:number;leverage:number;fee_bps:number;slippage_bps:number}
type Request = <T>(path:string, method?:string, value?:unknown, signal?:AbortSignal)=>Promise<T>
const format = (value:number) => value.toLocaleString(undefined,{maximumFractionDigits:6})

export function RiskCalculator({request}:{request:Request}) {
  const [form,setForm]=useState<Form>({entry:100,stop:99,target:102,side:1,balance:1000,margin:100,leverage:10,fee_bps:5,slippage_bps:2})
  const [quote,setQuote]=useState<Record<string,number>|null>(null)
  const [error,setError]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    const timer=window.setTimeout(()=>{
      void request<Record<string,number>>('risk/quote','POST',form,controller.signal).then(value=>{setQuote(value);setError('')})
        .catch(error=>{if(!controller.signal.aborted){setQuote(null);setError(error.message)}})
    },240)
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[form,request])
  const labels: [keyof Omit<Form,'side'>,string][] = [['entry','Entry'],['stop','Stop loss'],['target','Target'],
    ['balance','Account balance'],['margin','Margin allocated'],['leverage','Leverage'],['fee_bps','Fee per side (bps)'],['slippage_bps','Slippage per side (bps)']]
  const output:Record<string,string> = {margin:'Margin allocation',notional:'Notional exposure',quantity:'Position quantity',
    fees:'Estimated fees',slippage:'Estimated slippage',estimated_risk:'Estimated loss at stop',account_risk_pct:'Account risk (%)',net_reward_to_risk:'Net reward / risk'}
  return <section className="panel settings"><h2>Position risk calculator</h2>
    <div className="fields"><label>Direction<select value={form.side} onChange={e=>{
      const side=Number(e.target.value)
      setForm({...form,side,stop:form.entry-side*Math.abs(form.stop-form.entry),target:form.entry+side*Math.abs(form.target-form.entry)})
    }}><option value={1}>Long</option><option value={-1}>Short</option></select></label>
      {labels.map(([key,label])=><label key={key}>{label}<input type="number" min="0" step="any" value={form[key]} onChange={e=>setForm({...form,[key]:Number(e.target.value)})}/></label>)}</div>
    {error && <p role="alert">{error}</p>}
    {quote && <dl className="levels">{Object.entries(quote).map(([key,value])=><div key={key}><dt>{output[key]}</dt><dd>{format(value)}</dd></div>)}</dl>}
    <p>Hypothetical linear USDT sizing. Funding and liquidation depend on account and contract details.</p>
  </section>
}

export function EquityCurve({values}:{values:number[]}) {
  if(values.length<2) return <p>No completed trades in this evaluation.</p>
  const min = Math.min(...values), max = Math.max(...values)
  const path=values.map((value,index)=>`${index?'L':'M'}${index*680/(values.length-1)},${120-(value-min)/(max-min||1)*105}`).join(' ')
  return <figure className="equity-curve"><figcaption>Realized equity · {format(min)} to {format(max)} USDT</figcaption>
    <svg viewBox="0 0 680 130" role="img" aria-label="Realized equity curve" preserveAspectRatio="none">
      <path d={path} fill="none" stroke="#52ddb8" strokeWidth="2" vectorEffect="non-scaling-stroke"/>
    </svg></figure>
}
