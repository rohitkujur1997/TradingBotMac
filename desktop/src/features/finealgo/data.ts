import {useEffect, useState} from 'react'

export type Request = <T>(path:string, method?:string, body?:unknown, signal?:AbortSignal)=>Promise<T>
export type Check = {id:string;label:string;ok:boolean|null;text:string}
export type Pair = {
  symbol:string;name:string;state:string;source_state:string;side:string|null;trend:'UP'|'DOWN'|null
  restricted:boolean;tp_hit:number|null;price:number|null;chg24:number|null;passed:number|null;total:number|null;checks:Check[]
}
export type Bot = {
  id:string;name:string;timeframe:string;style:string;icon:string;how:string;paused:boolean
  bt:Record<string,string|number|null>;live:Record<string,string|number|null>;pairs:Pair[]
}
export type Snapshot = {
  stamp:number;retrieved:number;source?:'import'|'poll';online:boolean;regime_up:boolean|null;next_scan:number;interval:number
  feeds:number|null;candles:number|null;bots:Record<string,Bot>
}
export type Health = {
  enabled:boolean;authorized:boolean;muted_until:number;status?:string;due?:number;interval?:number
  diagnostics?:{
    request_url:string;request_method:string;last_requested:number|null;http_status:number|null;content_type:string|null
    permission_setting:string;permission_configured:boolean;monitoring_enabled:boolean;reports_enabled:boolean;response_url?:string|null
    report_frequency:number;worker_state:string;reason:string|null
  }
  reason?:string;code?:string;fetching?:boolean;worker_running?:boolean;last_success?:number;last_scan?:number;last_attempt?:number;next_scan?:number;failures?:number;blocked?:boolean
}
export type HistoryPair = Pair & {stamp:number;retrieved?:number}
export type History = {rows:HistoryPair[];previous:HistoryPair|null;preceding:HistoryPair|null;next_before:number|null}
export type Activity = {id:number;kind:string;stamp:number|null;observed:number;bot?:string;name?:string;symbol?:string;reason?:string;conditions?:Check[];before?:Pair|boolean;current?:Pair|boolean}
export type Overview = {snapshot:Snapshot|null;health:Health;snapshots:number;observations?:number;backend?:{version:string;finealgo_api:number;pid:number};telegram:{status:string;last_sent:number|null;error:string|null}}
export type Analytics = {bot:string;observations:number;pairs:number;average_score:number|null;running:number;looking:number;paused:number;up:number;down:number}
export type Delivery = {id:string;scope:string;status:string;attempts:number;updated:number;error:string|null}
export type Preferences = {
  enabled:boolean;reports:boolean;frequency:number;compact:boolean;changes_only:boolean;events:boolean
  bots:Record<string,boolean>;symbols:Record<string,Record<string,boolean>>;min_score:number;safety_delay:number;cooldown:number
  trend:boolean;improving:boolean;deteriorating:boolean;running:boolean;bot_state:boolean;regime:boolean;health:boolean
}
export type ProviderConfiguration = {endpoint:string;fallback_interval:number;approval_reference:string|null;recorded_at:number|null}
export type Settings = {preferences:Preferences;universe:Record<string,string[]>;live_authorized:boolean;muted_until:number;provider?:ProviderConfiguration;health?:Health}

const formatter = new Intl.DateTimeFormat('en-IN',{dateStyle:'medium',timeStyle:'medium',timeZone:'Asia/Kolkata'})
const numbers = new Intl.NumberFormat(undefined,{maximumFractionDigits:8})
export const ist = (seconds?:number|null) => seconds == null ? '—' : formatter.format(seconds*1000)+' IST'
export const display = (value?:number|null) => value==null?'—':numbers.format(value)
export const tally = (pair?:Pair|null) => pair ? `${pair.passed??'—'}/${pair.total??'—'}` : '—'
export const score = (pair:Pair) => pair.total && pair.passed!=null && pair.passed<=pair.total ? pair.passed/pair.total*100 : null
export const tone = (trend?:Pair['trend']) => trend==='UP'?'green':trend==='DOWN'?'red':''
export const labels:Record<string,string> = {
  score_up:'Conditions improving',score_down:'Conditions declining',condition_passed:'Condition passed',condition_failed:'Condition failed',condition_updated:'Condition text changed',
  trend_reversed:'Trend reversal',all_passing:'All conditions passing',running:'Provider reports active trade',looking:'Returned to LOOKING',
  bot_paused:'Bot paused',bot_resumed:'Bot resumed',regime:'Market regime changed',new_bot:'New bot',
  new_symbol:'New symbol',missing_symbol:'Missing symbol',api_unavailable:'API unavailable',api_recovered:'API recovered',
}
export function explainFineAlgoError(error:unknown) {
  const status=error&&typeof error==='object'&&'status' in error?error.status:undefined
  if(status===404)return 'The running Binocular backend has no FineAlgo route. Restart the backend from the updated installation so migration 0014 can run.'
  if(error instanceof TypeError||status===502||status===504)return 'Binocular backend unavailable. Check the local service on port 8765.'
  return error instanceof Error?error.message:String(error)
}

export function useFineAlgo<T>(request:Request,path:string|null,refresh=0,period=0) {
  const [state,setState]=useState<{path:string;value?:T;error?:string}>()
  useEffect(()=>{
    if(!path)return
    const controller=new AbortController()
    let timer:number
    let deadline:number
    const load=async()=>{
      const attempt=new AbortController()
      const cancel=()=>attempt.abort()
      controller.signal.addEventListener('abort',cancel,{once:true})
      deadline=window.setTimeout(cancel,8000)
      try {
        const value=await request<T>(path,'GET',undefined,attempt.signal)
        if(!controller.signal.aborted)setState({path,value})
      } catch(error) {
        if(!controller.signal.aborted)setState(current=>({path,value:current?.path===path?current.value:undefined,error:attempt.signal.aborted?'The local backend did not respond within 8 seconds.':explainFineAlgoError(error)}))
      }
      finally {
        window.clearTimeout(deadline)
        controller.signal.removeEventListener('abort',cancel)
      }
      if(period&&!controller.signal.aborted)timer=window.setTimeout(load,period)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer);window.clearTimeout(deadline)}
  },[request,path,refresh,period])
  return path&&state?.path===path?state:undefined
}
