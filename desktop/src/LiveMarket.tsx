import {useEffect,useState} from 'react'
import type {HistoricalCandle} from './GoldReplay'

type MarketSnapshot = {
  preview:HistoricalCandle|null
  price:number|null
  quote:{bid:number;ask:number;time:number}|null
  connected:boolean
  stale:boolean
  updated_at:number|null
}

const base=import.meta.env.DEV?'':'http://127.0.0.1:8765'

export async function loadMarketHistory(symbol:string,interval:string,signal:AbortSignal) {
  const response=await fetch(`${base}/api/market-history/${symbol}/${interval}`,{signal})
  if(!response.ok)throw new Error('Exchange chart history unavailable')
  return await response.json() as HistoricalCandle[]
}

export function useLiveMarket(symbol?:string,interval?:string) {
  const key=symbol&&interval?`${symbol}/${interval}`:null
  const [state,setState]=useState<{key:string; snapshot:MarketSnapshot|null}>()
  useEffect(()=>{
    if(!key)return
    const stream=new EventSource(base+'/api/market-stream/'+key)
    stream.onmessage=event=>setState({key,snapshot:JSON.parse(event.data) as MarketSnapshot})
    stream.onerror=()=>setState(previous=>({key,snapshot:previous?.key===key&&previous.snapshot
      ?{...previous.snapshot,connected:false,stale:true}:null}))
    return ()=>stream.close()
  },[key])
  return state?.key===key?state.snapshot:null
}

export function LiveMarketStatus({market}:{market:MarketSnapshot|null}) {
  const stamp=market?.updated_at
  const quote=market?.connected?market.quote:null
  const remaining=market?.preview&&stamp!=null?Math.max(0,Math.ceil((market.preview.start+market.preview.interval-Date.now())/1000)):null
  return <span role="status">{!market?.connected?'Market stream disconnected':market.stale?'Market data stale':'Live market data'}
    {stamp!=null&&' · '+new Date(stamp).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'})+' IST'}
    {quote&&` · Bid ${quote.bid} · Ask ${quote.ask} · Spread ${(quote.ask-quote.bid).toPrecision(4)}`}
    {remaining!=null&&market?.connected&&!market.stale&&` · Candle closes in ${remaining}s`}</span>
}
