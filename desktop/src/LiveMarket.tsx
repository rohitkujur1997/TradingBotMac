import {useCallback,useSyncExternalStore} from 'react'
import type {HistoricalCandle} from './GoldReplay'

export type MarketSnapshot = {
  book:{bids:[number,number][];asks:[number,number][];time:number}|null
  mark:{price:number;time:number}|null
  ticker:{price:number;change:number;volume?:number;base_volume?:number;high?:number;low?:number;time:number}|null
  funding:{rate:number;next_time:number;time:number}|null
  trades:{time:number;price:number;quantity:number}[]
  preview:HistoricalCandle|null
  price:number|null
  quote:{bid:number;ask:number;time:number}|null
  connected:boolean
  stale:boolean
  updated_at:number|null
}

const base=import.meta.env.DEV?'':'http://127.0.0.1:8765'

export async function loadMarketHistory(symbol:string,interval:string,signal:AbortSignal,before?:number) {
  const response=await fetch(`${base}/api/market-history/${symbol}/${interval}${before?`?before=${before}`:''}`,{signal})
  if(!response.ok)throw new Error('Exchange chart history unavailable')
  return await response.json() as HistoricalCandle[]
}

type Subscription = {stream:EventSource; snapshot:MarketSnapshot|null; listeners:Set<()=>void>}
const streams = new Map<string,Subscription>()

function subscribe(key:string, listener:()=>void) {
  let subscription=streams.get(key)
  if(!subscription){
    const stream=new EventSource(base+'/api/market-stream/'+key)
    const entry:Subscription={stream,snapshot:null,listeners:new Set()}
    const notify=()=>entry.listeners.forEach(callback=>callback())
    stream.onmessage=event=>{
      try { entry.snapshot=JSON.parse(event.data) as MarketSnapshot }
      catch { return }
      notify()
    }
    stream.onerror=()=>{
      if(entry.snapshot)entry.snapshot={...entry.snapshot,connected:false,stale:true,
        book:null,quote:null,mark:null,ticker:null,funding:null,trades:[]}
      notify()
    }
    streams.set(key,entry)
    subscription=entry
  }
  const entry=subscription
  entry.listeners.add(listener)
  return ()=>{
    entry.listeners.delete(listener)
    if(!entry.listeners.size){entry.stream.close();streams.delete(key)}
  }
}

export function useLiveMarket(symbol?:string,interval?:string) {
  const key=symbol&&interval?`${symbol}/${interval}`:null
  return useSyncExternalStore(
    useCallback(listener=>key?subscribe(key,listener):()=>{},[key]),
    useCallback(()=>key?streams.get(key)?.snapshot??null:null,[key]),
  )
}

export function LiveOrderFlow({market,trades=false}:{market:MarketSnapshot|null;trades?:boolean}) {
  const book=market?.book
  if(trades)return <table className="live-order-flow"><thead><tr><th>Time</th><th>Price</th><th>Quantity</th></tr></thead>
    <tbody>{(market?.trades??[]).map((trade,index)=><tr key={`${trade.time}:${index}`}>
      <td>{new Date(trade.time).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})}</td>
      <td>{trade.price}</td><td>{trade.quantity}</td></tr>)}</tbody></table>
  if(!book)return <p className="scanner-empty" role="status">Waiting for a fresh BingX order book.</p>
  return <table className="live-order-flow"><thead><tr><th>Price</th><th>Quantity</th></tr></thead><tbody>
    {book.asks.slice(0,7).reverse().map(([price,size])=><tr className="book-ask" key={'ask'+price}><td>{price}</td><td>{size}</td></tr>)}
    <tr><td colSpan={2}>Spread {Number((book.asks[0][0]-book.bids[0][0]).toPrecision(5))}
      {market?.mark&&` · Mark ${market.mark.price}`}</td></tr>
    {book.bids.slice(0,7).map(([price,size])=><tr className="book-bid" key={'bid'+price}><td>{price}</td><td>{size}</td></tr>)}
  </tbody></table>
}

export function LiveMarketStatus({market}:{market:MarketSnapshot|null}) {
  const stamp=market?.updated_at
  const quote=market?.connected?market.quote:null
  const remaining=market?.preview&&stamp!=null?Math.max(0,Math.ceil((market.preview.start+market.preview.interval-Date.now())/1000)):null
  return <span role="status">{!market?.connected?'Market stream disconnected':market.stale?'Market data stale':'Live market data'}
    {stamp!=null&&' · '+new Date(stamp).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'})+' IST'}
    {quote&&` · Bid ${quote.bid} · Ask ${quote.ask} · Spread ${(quote.ask-quote.bid).toPrecision(4)}`}
    {remaining!=null&&market?.connected&&!market.stale&&` · Candle closes in ${remaining}s`}
    {market?.ticker&&` · 24h ${market.ticker.change.toFixed(2)}%`}
    {market?.funding&&` · Last funding ${(market.funding.rate*100).toFixed(4)}%`}</span>
}
