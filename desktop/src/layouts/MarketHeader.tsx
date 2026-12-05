import {useEffect,useState} from 'react'
import type {MarketSnapshot} from '../LiveMarket'

const number = new Intl.NumberFormat(undefined,{maximumFractionDigits:8})
const display = (value?:number|null) => value == null?'—':number.format(value)

export function MarketHeader({market,symbol}:{market:MarketSnapshot|null;symbol?:string}) {
  const ticker=market?.ticker
  const metrics=[
    ['Last',display(market?.stale?ticker?.price:market?.price??ticker?.price)],
    ['24h change',ticker?`${ticker.change.toFixed(2)}%`:'—'],
    ['Mark',display(market?.mark?.price)],
    ['24h high',display(ticker?.high)],
    ['24h low',display(ticker?.low)],
    [ticker?.volume===undefined?'24h volume (base)':'24h volume (USDT)',display(ticker?.volume??ticker?.base_volume)],
    ['Funding',market?.funding?`${(market.funding.rate*100).toFixed(4)}%`:'—'],
    ['Order book',market?.quote?'Fresh':'Unavailable'],
  ]
  return <div className="market-header" aria-label="Market summary">
    <strong>{symbol??'Instrument'}</strong>
    {metrics.map(([label,value])=><div key={label}><span>{label}</span><b>{value}</b></div>)}
    {market?.connected&&!market.stale&&market.preview&&<CandleCountdown end={market.preview.start+market.preview.interval}/>}
    <span>{market?.connected?(market.stale?'Candle data stale':'Candle feed live'):'Market disconnected'}</span>
  </div>
}

function CandleCountdown({end}:{end:number}) {
  const [now,setNow]=useState(Date.now)
  useEffect(()=>{
    const timer=window.setInterval(()=>setNow(Date.now()),1000)
    return ()=>window.clearInterval(timer)
  },[])
  const seconds=Math.max(0,Math.ceil((end-now)/1000))
  const days=Math.floor(seconds/86400)
  const clock=[Math.floor(seconds/3600)%24,Math.floor(seconds/60)%60,seconds%60]
    .map(value=>String(value).padStart(2,'0')).join(':')
  return <div><span>Candle closes</span><b>{days>0?`${days}d `:''}{clock}</b></div>
}

type Ticker = NonNullable<MarketSnapshot['ticker']>

function WatchRow({symbol,selected,onSelect,ticker}:{symbol:string;selected:boolean;onSelect:()=>void;ticker?:Ticker}) {
  return <tr><td><button aria-pressed={selected} onClick={onSelect}>{symbol}</button></td>
    <td>{display(ticker?.price)}</td><td className={ticker?ticker.change<0?'red':'green':undefined}>
      {ticker?`${ticker.change.toFixed(2)}%`:'—'}</td></tr>
}

export function WatchlistPanel({symbols,selected,onSelect,onEdit}:{
  symbols:string[];selected?:string;onSelect:(symbol:string)=>void;onEdit:()=>void;
}) {
  const [tickers,setTickers]=useState<Record<string,Ticker>>({})
  const watchKey=symbols.join(',')
  useEffect(()=>{
    setTickers({})
    if (!watchKey) return
    const base=import.meta.env.DEV?'':'http://127.0.0.1:8765'
    const stream=new EventSource(base+'/api/watchlist-stream')
    stream.onmessage=event=>{
      try {setTickers(JSON.parse(event.data) as Record<string,Ticker>)} catch {/* Ignore malformed messages. */}
    }
    stream.onerror=()=>setTickers({})
    return ()=>stream.close()
  },[watchKey])
  return <><table><thead><tr><th>Contract</th><th>Last</th><th>24h</th></tr></thead>
    <tbody>{symbols.map(symbol=><WatchRow key={symbol} symbol={symbol} ticker={tickers[symbol]} selected={symbol===selected} onSelect={()=>onSelect(symbol)}/>)}</tbody>
  </table><button onClick={onEdit}>Edit watchlist</button></>
}
