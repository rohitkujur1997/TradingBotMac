type Values = {
  enforce_min_net_rr?:boolean; require_positive_net_reward?:boolean; bypassed_entry_filters?:string[];
  original_target?:number; adjusted_target?:number; target_adjustment_reason?:string;
  market_rejection_code?:string; market_rejection_reason?:string;
  estimated_from_signal_close?:boolean; reference_entry_estimate?:number; confirmation_close?:number; confirmation_minutes?:number;
  followed_through?:boolean; valid_profile_location?:boolean;
  signal_price?:number; intended_entry?:number; evaluated_entry?:number; bid?:number|null; ask?:number|null;
  stop?:number; target?:number; gross_risk?:number; gross_reward?:number; entry_fee?:number; estimated_exit_fee?:number;
  spread_cost?:number; slippage_cost?:number; funding_estimate?:number|null; total_execution_cost?:number;
  adverse_entry_deviation?:number; price_deviation_cap?:number; atr_deviation_cap?:number|null;
  protective_limit_price?:number; market_move?:number; net_risk?:number; net_reward?:number; gross_rr?:number|null; net_rr?:number|null; min_net_rr?:number;
}
export type EntryAudit = {
  diagnostics?:Values; reason_code?:string; reason?:string; detail?:string; session_name?:string;
  family?:string; side?:number; net_risk_per_unit?:number; net_reward_per_unit?:number
}
type NumericMetric = Exclude<keyof Values, 'require_positive_net_reward'|'bypassed_entry_filters'|'target_adjustment_reason'| 'enforce_min_net_rr'| 'estimated_from_signal_close'|'followed_through'|'valid_profile_location'|'market_rejection_code'|'market_rejection_reason'>
const metrics:[NumericMetric,string][]=[
  ['signal_price','Signal price'],['confirmation_close','Follow-through close'],['confirmation_minutes','Follow-through minutes'],['intended_entry','Intended entry'],['evaluated_entry','Evaluated entry'],['reference_entry_estimate','Estimated entry from signal close'],
  ['protective_limit_price','Protective limit'],['bid','Bid'],['ask','Ask'],['adverse_entry_deviation','Adverse entry deviation'],
  ['price_deviation_cap','Price deviation limit'],['atr_deviation_cap','ATR deviation limit'],['stop','Stop loss'],['target','Take profit'],['original_target','Original target'],['adjusted_target','Adjusted target'],
  ['gross_risk','Gross risk'],['gross_reward','Gross reward'],['entry_fee','Entry fee'],
  ['estimated_exit_fee','Estimated target exit fee'],['spread_cost','Round-trip spread'],
  ['slippage_cost','Round-trip slippage'],['market_move','Market move before execution'],
  ['funding_estimate','Funding estimate'],['total_execution_cost','Total estimated execution costs'],
  ['net_risk','Net risk'],['net_reward','Net reward'],['gross_rr','Gross reward-to-risk'],
  ['net_rr','Net reward-to-risk'],['min_net_rr','Minimum reward-to-risk'],
]
const value=(amount?:number|null)=>amount==null?'—':amount.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:5})

export function EntryDiagnostics({event}:{event:EntryAudit}) {
  const costs=event.diagnostics
  if(!costs&&event.net_risk_per_unit==null&&event.net_reward_per_unit==null&&!event.reason_code)return null
  return <div className="replay-inspection">
    <strong>Entry decision</strong>
    <p>{[event.session_name,event.family,event.side===1?'Long':event.side===-1?'Short':undefined].filter(Boolean).join(' · ')}</p>
    {(event.reason||event.reason_code)&&<p>{event.reason}{event.reason_code&&<> · <code>{event.reason_code}</code></>}{event.detail&&<> · {event.detail}</>}</p>}
    {costs?.market_rejection_reason&&<p>Market evaluation · {costs.market_rejection_reason} · <code>{costs.market_rejection_code}</code></p>}
    {costs?.estimated_from_signal_close&&<p>Cost estimate based on the signal close. No executable quote was evaluated.</p>}
    {costs?.followed_through!=null&&<p>Directional follow-through {costs.followed_through?'passed':'failed'} · Profile location {costs.valid_profile_location?'passed':'failed'}</p>}
    {costs?.target_adjustment_reason&&<p>{costs.target_adjustment_reason}</p>}
    {!!costs?.bypassed_entry_filters?.length&&<p>Paper filters bypassed: {costs.bypassed_entry_filters.join(', ')}.</p>}
    {costs?.enforce_min_net_rr===false&&<p>Minimum net R:R enforcement off.</p>}
    <p>Prices and costs in USDT per Gold unit. Reward-to-risk values are ratios.</p>
    <dl className="levels">{(costs?metrics.filter(([key])=>key in costs&&(key!=='min_net_rr'||costs.enforce_min_net_rr!==false)):metrics.filter(([key])=>key==='net_risk'||key==='net_reward')).map(([key,label])=>
      <div key={key}><dt>{label}</dt><dd>{value(costs?.[key]??(key==='net_risk'?event.net_risk_per_unit:key==='net_reward'?event.net_reward_per_unit:undefined))}</dd></div>)}</dl>
  </div>
}
