import {useEffect,useState} from 'react'
import {loadMarketHistory} from './LiveMarket'
import type {HistoricalCandle} from './GoldReplay'

export function useMarketHistory(symbol?:string, interval?:string, bucket?:number, connected?:boolean) {
  const key=symbol&&interval?`${symbol}/${interval}`:undefined
  const [history,setHistory]=useState<{key:string;rows:HistoricalCandle[]}>()
  const [page,setPage]=useState<{key:string;before:number;request:number}>()
  const [status,setStatus]=useState<{key:string;message:string}>()
  const [pageStatus,setPageStatus]=useState<{key:string;message:string;exhausted?:boolean}>()
  const rows=history?.key===key?history?.rows:undefined

  useEffect(()=>{
    if(!symbol||!interval||!key)return
    const controller=new AbortController()
    void loadMarketHistory(symbol,interval,controller.signal).then(incoming=>{
      if(controller.signal.aborted)return
      setHistory(previous=>{
        const merged=new Map((previous?.key===key?previous.rows:[]).map(row=>[row.start,row]))
        incoming.forEach(row=>merged.set(row.start,row))
        return {key,rows:[...merged.values()].sort((a,b)=>a.start-b.start).slice(-4800)}
      })
      setStatus(undefined)
    }).catch(error=>{
      if(!controller.signal.aborted)setStatus({key,message:String(error.message)})
    })
    return ()=>controller.abort()
  },[key,symbol,interval,bucket,connected])

  useEffect(()=>{
    if(!symbol||!interval||!key||page?.key!==key)return
    const controller=new AbortController()
    void loadMarketHistory(symbol,interval,controller.signal,page.before).then(incoming=>{
      if(controller.signal.aborted)return
      setHistory(previous=>{
        if(previous?.key!==key)return previous
        const merged=new Map(incoming.map(row=>[row.start,row]))
        previous.rows.forEach(row=>merged.set(row.start,row))
        return {key,rows:[...merged.values()].sort((a,b)=>a.start-b.start).slice(-4800)}
      })
      setPageStatus({key,message:incoming.length?'':'No earlier candles returned',exhausted:!incoming.length})
    }).catch(error=>{
      if(!controller.signal.aborted)setPageStatus({key,message:String(error.message)})
    })
    return ()=>controller.abort()
  },[key,symbol,interval,page])

  const paging=pageStatus?.key===key?pageStatus:undefined
  return {
    rows,
    message:(status?.key===key?status?.message:undefined)||paging?.message,
    loadOlder: key&&rows?.length&&rows.length<4800&&!paging?.exhausted&&paging?.message!=='Loading history…'
      ?()=>{setPageStatus({key,message:'Loading history…'});setPage(previous=>({key,before:rows[0].start,request:(previous?.request??0)+1}))}
      :undefined,
  }
}
