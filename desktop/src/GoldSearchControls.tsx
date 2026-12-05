import {goldFamilies} from './goldFamilies'
import {GOLD_SEARCH_LIMIT,validGoldSearchBudget} from './goldResearchResults'

export type GoldSearch = {mode:'quick'|'advanced'|'grid';axes:Record<string,(number|string)[]>;
  include_filters:boolean;budget:number;seed:number;robust:boolean;walk_forward:boolean;minimum_trades:number;confirmed_large_job?:boolean}
export type SearchSize = {raw:number;effective:number;total:number}

export const defaultGoldSearch:GoldSearch={mode:'quick',axes:{},include_filters:true,budget:200,seed:0,robust:false,walk_forward:false,minimum_trades:10}

const parameters:[string,string,(number|string)[]][]=[
  ['min_reward_risk','Minimum net R:R',[.5,.75,1,1.25,1.5]],['target_r','Target R',[1,1.5,2,2.5,3]],
  ['confirmation_minutes','Confirmation minutes',[1,5,15]],['atr_buffer','ATR stop buffer',[.15,.25,.5]],
  ['value_area','Value area',[.6,.7,.8]],['trailing_atr','Trailing stop (ATR)',[0,.5,1,1.5,2]],
  ['break_even_r','Break-even R',[.5,1,1.5]],['atr_period','ATR period',[7,14,21]],['bins','Profile bins',[20,40,60]],
  ['max_trades','Maximum session trades',[1,2,3,5]],['loss_cooldown_minutes','Loss cooldown (minutes)',[15,30,60]],
  ['partial_fraction','Partial exit fraction',[0,.25,.5]],['signal_family','Signal family',Object.keys(goldFamilies)],['pivot_strength','Swing confirmation bars',[2,3,5]],
  ['session_filter','Trading session',['Sydney','Tokyo','London','New York','all']],
]

export function GoldSearchControls({search,onChange,size,error}:{search:GoldSearch;onChange:(search:GoldSearch)=>void;size?:SearchSize;error:string}) {
  const invalidBudget=search.mode==='advanced'&&!validGoldSearchBudget(search.budget)
  const setAxis=(key:string,values?: (number|string)[])=>{
    const axes={...search.axes}
    if(values)axes[key]=values
    else delete axes[key]
    onChange({...search,axes})
  }
  return <section className="gold-search">
    <h3>Strategy optimizer</h3>
    <div className="terminal-tabs" role="group" aria-label="Search mode">{(['quick','advanced','grid'] as const).map((mode,index)=>
      <button key={mode} aria-pressed={mode===search.mode} onClick={()=>onChange({...search,mode})}>{['Quick','Advanced','Full grid'][index]}</button>)}</div>
    {search.mode!=='quick'&&<>
      <label><input type="checkbox" checked={search.include_filters} onChange={e=>onChange({...search,include_filters:e.target.checked})}/> Include all eight Boolean combinations</label>
      <div className="gold-search-axes">{parameters.map(([key,label,values])=><div key={key}>
        <label><input type="checkbox" checked={key in search.axes} onChange={e=>setAxis(key,e.target.checked?values:undefined)}/> {label}</label>
        {key in search.axes?<input aria-label={label+' candidate values'} defaultValue={search.axes[key].join(', ')}
          onBlur={e=>setAxis(key,e.target.value.split(',').map(value=>value.trim()).filter(Boolean)
            .map(value=>typeof values[0]==='number'&&Number.isFinite(Number(value))?Number(value):value))}/>:<span>{values.join(', ')}</span>}
      </div>)}</div>
      <div className="research-fields">{search.mode==='advanced'&&<><label>Search budget (configurations to test)<input type="number" min="1" max={GOLD_SEARCH_LIMIT} step="1"
        aria-invalid={invalidBudget} aria-describedby="gold-search-budget-help"
        value={search.budget||''} onChange={e=>onChange({...search,budget:+e.target.value})}/>
        <span id="gold-search-budget-help" role={invalidBudget?'alert':undefined}>
          {invalidBudget?`Enter a whole number from 1 to ${GOLD_SEARCH_LIMIT}.`:
            `Advanced samples up to this many configurations. The effective search space is the pool it samples from.`}
        </span></label>
        <label>Deterministic seed<input type="number" min="0" max="4294967295" value={search.seed} onChange={e=>onChange({...search,seed:+e.target.value})}/></label></>}</div>
      {size&&<p>Raw search space {size.raw.toLocaleString()} · Effective {size.effective.toLocaleString()} · Planned {size.total.toLocaleString()}</p>}
    </>}
    <details><summary>Historical validation</summary>
    <label><input type="checkbox" checked={search.robust} onChange={e=>onChange({...search,robust:e.target.checked})}/> Hold out an untouched 20% test period</label>
    <label>Minimum closed trades per selection period<input type="number" min="1" max="1000"
      value={search.minimum_trades} onChange={e=>onChange({...search,minimum_trades:+e.target.value})}/></label>
    <label><input type="checkbox" checked={search.walk_forward} onChange={e=>onChange({...search,walk_forward:e.target.checked})}/> Audit fixed training selection in two forward windows</label>
    </details>
    {search.mode==='grid'&&<p>Full Grid evaluates every effective configuration. Large jobs can be paused by cancelling and resumed later.</p>}
    {search.axes.session_filter&&<p>Single-session choices run independently. The all-session choice shares one wallet across sessions.</p>}
    {error&&!invalidBudget&&<p role="alert">{error}</p>}
  </section>
}
