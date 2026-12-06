import {focusScenarioHorizon} from './features/structure/chartCoordinates'
import {useStructuralFit} from './features/structure/fitSettings'
import {ChartLiquidity,liquidityLabels,type StructuralGeometry,type LiquidityLayer} from './ChartLiquidity'
import {usePreference} from './app/AppShell'
import {TradingWorkspace} from './layouts/TradingWorkspace'
import {MarketHeader} from './layouts/MarketHeader'
import {DrawingTools} from './ChartDrawings'
import {addCandles,addVolume,volumePoint} from './CandleChart'
import type {ReactNode} from 'react'
import {LiveOrderFlow,loadMarketHistory,useLiveMarket} from './LiveMarket'
import {useEffect,useMemo,useRef,useState,useCallback} from 'react'
import {LineSeries,LineStyle,TickMarkType,createChart,createSeriesMarkers,type Time,type UTCTimestamp,type ISeriesApi} from 'lightweight-charts'
import {exportCsv} from './exportCsv'
import {EntryDiagnostics,type EntryAudit} from './EntryDiagnostics'
import {availableAt,eventBucket,profileBucketRange} from './goldChartTiming'
import {istStamp} from './backtestTime'

type Levels = {val:number;vah:number;poc:number}
export type HistoricalEvent = EntryAudit & {id:string;time:number;observed_at?:number;kind:string;session_id?:string;session_name?:string;signal_id?:string;entry_id?:string;
  configuration_revision?:string;preset_revision?:number;family?:string;side?:number;reason?:string;price?:number;fill?:number;quantity?:number;stop?:number;target?:number;
  pnl?:number;trade_pnl?:number;gross_pnl?:number;fee?:number;spread?:number;slippage?:number;initial_risk?:number;range_high?:number;range_low?:number;
  confirmation_time?:number;execution_type?:string;execution_source?:string;intended_entry?:number;delay_ms?:number;entry_deviation_bps?:number;entry_slippage_bps?:number;
  vah?:number;val?:number;poc?:number;levels?:Levels;context?:{direction:string};signal_interval?:string;window?:Window;reference_window?:Window}
export type HistoricalCandle = {start:number;interval:number;open:number;high:number;low:number;close:number;volume:number}
export type Window = {id:string;name:string;start:number;freeze:number;end:number;closed:boolean;enabled:boolean;local_date:string}
type Breakdown = {session:string;family:string;candidates:number;confirmed:number;rejected:number;entries:number;wins:number;losses:number;
  gross:number;net:number;fees:number;profit_factor:number|null;expectancy:number|null;win_rate:number|null;realized_r:number|null;max_drawdown:number|null}
export type VisualRun = {events:HistoricalEvent[];session_instances:Window[];equity_points:{time:number;equity:number;realized:number}[];
  configuration_id:string;breakdown:Breakdown[]}
const minute=60_000
export const color:Record<string,string>={Sydney:'#44c9bb',Tokyo:'#e4ab53',London:'#69b8ff','New York':'#c4a5ef'}
const date=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'short',timeStyle:'short'})
const tickDay=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',month:'short',day:'numeric'})
const tickHour=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
const price=(value?:number|null)=>value==null?'—':value.toFixed(2)
const pnlText=(value:number)=>`${value>0?'+':''}${value.toFixed(2)} USDT`
const pnlClass=(value:number)=>value>0?'green':value<0?'red':undefined
const profileColor={vah:'#69b8ff',poc:'#ffcb72',val:'#54dfad',range_high:'#8295b4',range_low:'#8295b4'}
const utc=(value:number)=>(value/1000) as UTCTimestamp
const side=(value?:number)=>value===1?'Long':value===-1?'Short':'—'
const signalKinds=new Set(['Candidate','Confirmed','Monitoring only','Expired','Entry skipped','Entry pending','Entry expired'])
const executionKinds=new Set(['Entry','Partial','Stop','Target','Early exit','Manual close','Liquidation'])
const finalKinds=new Set(['Stop','Target','Early exit','Manual close','Liquidation'])
const profileKinds=['Profile frozen','Previous profile','Developing profile']
type OverlayKey = 'opening'|'previous'|'developing'|'execution'

export function displayBuckets(rows:HistoricalCandle[],width:number) {
  const buckets:HistoricalCandle[]=[]
  let group:HistoricalCandle[]=[]
  for(const row of rows){
    if(row.start%width===0)group=[]
    if(row.start%width===group.length*row.interval)group.push(row)
    if(group.length*row.interval!==width)continue
    buckets.push({...group[0],interval:width,close:row.close,high:Math.max(...group.map(bar=>bar.high)),
      low:Math.min(...group.map(bar=>bar.low)),volume:group.reduce((total,bar)=>total+bar.volume,0)})
    group=[]
  }
  return buckets
}

function chartAppearance(host:HTMLElement) {
  const theme=getComputedStyle(host)
  const read=(token:string,fallback:string)=>theme.getPropertyValue(token).trim()||fallback
  const grid=read('--research-chart-grid','#202a39')
  return {
    layout:{background:{color:read('--surface-card','#111722')},textColor:read('--text','#cbd5e1')},
    grid:{vertLines:{color:grid},horzLines:{color:grid}},
  }
}

export function GoldTradingChart({rows,run,market,cutoff,summary,initialEquity,loadOlder,highlighted,overview,performance,sessionPanel,loadStructure}:{rows:HistoricalCandle[];run:VisualRun;market:string;cutoff:number;summary:Record<string,string>;initialEquity:number;loadOlder?:(before:number)=>Promise<void>;highlighted?:string;overview?:ReactNode;performance?:ReactNode;sessionPanel?:ReactNode;loadStructure?:(symbol:string,interval:string,query:string,signal:AbortSignal)=>Promise<{analysis:StructuralGeometry}>}) {
  const host=useRef<HTMLDivElement>(null)
  const shades=useRef<HTMLDivElement>(null)
  const equityHost=useRef<HTMLDivElement>(null)
  const chart=useRef<ReturnType<typeof createChart>|null>(null)
  const drawingSeries=useRef<ISeriesApi<'Candlestick'>|null>(null)
  const series=useRef<{render:(bars:HistoricalCandle[],events:HistoricalEvent[])=>void; preview:(bar:HistoricalCandle|null)=>void}|null>(null)
  const live=!!loadOlder
  const [loadingBefore,setLoadingBefore]=useState(false)
  const [historyError,setHistoryError]=useState('')
  const requested=useRef<number | undefined>(undefined)
  const [analysis,setAnalysis]=useState(true)
  const [width,setWidth]=useState(rows.length>2000?15*minute:minute)
  const liveInterval=({1:'1m',3:'3m',5:'5m',10:'10m',15:'15m',30:'30m',45:'45m',60:'1h',120:'2h',240:'4h',360:'6h',720:'12h',1440:'1d',10080:'1w'} as Record<number,string>)[width/minute]
  const liveMarket=useLiveMarket(live?market:undefined,liveInterval)
  const geometryOverlay=useRef<ChartLiquidity|null>(null)
  const [geometryLayers,setGeometryLayers]=usePreference<LiquidityLayer[]>('binocular.gold.structural_layers',[])
  const [geometry,setGeometry]=useState<{key:string;data:StructuralGeometry}>()
  const [geometryError,setGeometryError]=useState(false)
  const {query:geometryQuery}=useStructuralFit()
  const geometryKey=`${market}/${liveInterval}?${geometryQuery}`
  useEffect(()=>{
    if(!live||!loadStructure||!liveInterval||liveInterval==='1w'||!geometryLayers.length)return
    const controller=new AbortController()
    let timer:number
    setGeometryError(false)
    async function refresh(){
      try{
        const result=await loadStructure!(market,liveInterval,geometryQuery,controller.signal)
        if(!controller.signal.aborted){setGeometry({key:geometryKey,data:result.analysis});setGeometryError(false)}
      }catch{
        if(!controller.signal.aborted){setGeometry(undefined);setGeometryError(true)}
      }
      if(!controller.signal.aborted)timer=window.setTimeout(refresh,30_000)
    }
    void refresh()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[live,loadStructure,liveInterval,geometryKey,geometryQuery,market,geometryLayers.length])
  const [exchangeHistory,setExchangeHistory]=useState<{key:string; rows:HistoricalCandle[]}>()
  const historyKey=`${market}/${liveInterval}`
  const liveBucket=liveMarket?.preview?.start
  const liveConnected=liveMarket?.connected
  useEffect(()=>{
    if(!live||!liveInterval||width===minute)return
    const controller=new AbortController()
    void loadMarketHistory(market,liveInterval,controller.signal).then(rows=>{
      if(!controller.signal.aborted)setExchangeHistory({key:historyKey,rows})
    }).catch(()=>{})
    return ()=>controller.abort()
  },[live,market,liveInterval,width,historyKey,liveBucket,liveConnected])
  const [cursor,setCursor]=useState(rows.length)
  const [playing,setPlaying]=useState(false)
  const [speed,setSpeed]=useState(8)
  const [selected,setSelected]=useState<string>()
  const [hoveredTime,setHoveredTime]=useState<number>()
  const [jump,setJump]=useState('')
  const [only,setOnly]=useState('all')
  const [view,setView]=useState<'signals'|'trades'>('signals')
  const [chartOnly,setChartOnly]=useState(false)
  const [recentTrades,setRecentTrades]=useState(false)
  const [panel,setPanel]=useState('Overview')
  const [newest,setNewest]=useState(true)
  const [page,setPage]=useState(0)
  const [overlay,setOverlay]=useState<Record<OverlayKey,boolean>>({opening:true,previous:false,developing:false,execution:true})
  const [sessions,setSessions]=useState(Object.keys(color))
  const [showSignals,setShowSignals]=useState(!live)
  const [showRejected,setShowRejected]=useState(!live)
  const [focus,setFocus]=useState<number>()
  const head=rows[live?rows.length-1:cursor-1]
  const limit=head?head.start+head.interval:-Infinity
  const older=useCallback(async ()=>{
    const before=rows[0]?.start
    if(!loadOlder||before==null||requested.current===before)return
    requested.current=before
    setLoadingBefore(true)
    setHistoryError('')
    try {await loadOlder(before)}
    catch(error){requested.current=undefined;setHistoryError(String(error))}
    finally {setLoadingBefore(false)}
  },[loadOlder,rows])
  const complete=cursor===rows.length
  const allBars=useMemo(()=>live&&liveInterval==='1w'?[]:displayBuckets(rows,width),[rows,width,live,liveInterval])
  const bars=useMemo(()=>{
    const completed=allBars.filter(bar=>bar.start+width<=limit)
    if(!live||exchangeHistory?.key!==historyKey)return completed
    return [...new Map([...completed,...exchangeHistory.rows].map(bar=>[bar.start,bar])).values()]
      .sort((a,b)=>a.start-b.start)
  },[allBars,width,limit,live,exchangeHistory,historyKey])
  const hover=liveMarket?.preview?.start===hoveredTime&&liveMarket?.preview?liveMarket.preview:bars.find(bar=>bar.start===hoveredTime)
  const visible=useMemo(()=>run.events.filter(event=>availableAt(event,limit)),[run,limit])
  const windows=useMemo(()=>new Map(run.session_instances.map(window=>[window.id,window])),[run])
  const sessionDate=(id?:string)=>id?windows.get(id)?.local_date??'—':'—'
  const markTime=hover ? hover.start+hover.interval : limit
  let lower=0,upper=run.equity_points.length
  while(lower<upper){
    const middle=Math.floor((lower+upper)/2)
    if(run.equity_points[middle].time<=markTime)lower=middle+1
    else upper=middle
  }
  const balance=run.equity_points[lower-1]
  const realized=(balance?.realized??initialEquity)-initialEquity
  const net=(balance?.equity??initialEquity)-initialEquity
  const highlightedProfiles=new Map<string,HistoricalEvent>()
  for(const event of visible){
    if(event.time>markTime||!event.session_id)continue
    const window=windows.get(event.session_id)
    if(!window||!sessions.includes(window.name))continue
    if(event.kind==='Profile frozen'&&(!hover||markTime<=window.end))highlightedProfiles.set(window.name,event)
    if(event.kind==='Profile invalidated'&&highlightedProfiles.get(window.name)?.session_id===window.id)
      highlightedProfiles.delete(window.name)
  }
  const selectedEvent=visible.find(event=>event.id===selected)
  const history=useMemo(()=>{
    const items=visible.filter(event=>(view==='signals'?signalKinds.has(event.kind):event.kind==='Entry') &&
      (only==='all'||event.session_name===only))
    return newest?[...items].reverse():items
  },[visible,view,only,newest])
  const lifecycles=useMemo(()=>{
    const result=new Map<string,HistoricalEvent[]>()
    for(const event of visible){
      if(!event.entry_id)continue
      const lifecycle=result.get(event.entry_id)??[]
      lifecycle.push(event);result.set(event.entry_id,lifecycle)
    }
    return result
  },[visible])
  const eventsBySession=useMemo(()=>{
    const result=new Map<string,HistoricalEvent[]>()
    for(const event of visible){
      if(!event.session_id)continue
      const items=result.get(event.session_id)??[]
      items.push(event);result.set(event.session_id,items)
    }
    return result
  },[visible])
  const exits=useMemo(()=>new Map(visible.filter(event=>event.entry_id&&finalKinds.has(event.kind)).map(event=>[event.entry_id!,event])),[visible])
  const [mode,setMode]=useState<'completed'|'chronological'>('completed')
  const selectedEntry=selectedEvent?.kind==='Entry'?selectedEvent:visible.find(event=>event.id===selectedEvent?.entry_id)
  const selectedExit=selectedEntry?exits.get(selectedEntry.id):undefined
  const lifecycle=selectedEntry?lifecycles.get(selectedEntry.id)??[]:[]
  const finalStop=[...lifecycle].reverse().find(event=>event.kind==='Trail')?.stop??selectedEntry?.stop
  const selectedFees=(selectedEntry?.fee??0)+lifecycle.reduce((total,event)=>total+(event.fee??0),0)
  const selectedSpread=(selectedEntry?.spread??0)+lifecycle.reduce((total,event)=>total+(event.spread??0),0)
  const selectedSlippage=(selectedEntry?.slippage??0)+lifecycle.reduce((total,event)=>total+(event.slippage??0),0)
  const selectedFunding=lifecycle.filter(event=>event.kind==='Funding').reduce((total,event)=>total+(event.pnl??0),0)
  const detail=selectedEvent?.signal_id?visible.filter(event=>event.signal_id===selectedEvent.signal_id):[]
  function seek(time:number) {
    const index=rows.findIndex(bar=>bar.start+bar.interval>=time)
    const next=index<0?rows.length:index+1
    setCursor(next)
  }
  function pick(event:HistoricalEvent) {setSelected(event.id);setFocus(eventBucket(event,width)+1)}
  useEffect(()=>{
    if(!highlighted)return
    const event=visible.find(item=>item.id===highlighted)
    if(event){setSelected(event.id);setFocus(eventBucket(event,width)+1)}
  },[highlighted,visible,width])
  function replay() {setWidth(minute);setMode('chronological');setPlaying(false);setCursor(1);setPage(0);setSelected(undefined);setFocus(undefined)}
  useEffect(()=>{
    if(!playing||complete)return
    const timer=window.setTimeout(()=>setCursor(current=>Math.min(rows.length,current+1)),1000/speed)
    return ()=>window.clearTimeout(timer)
  },[playing,cursor,complete,rows.length,speed])
  useEffect(()=>{
    if(!host.current)return
    const appearance=chartAppearance(host.current)
    const instance=createChart(host.current,{autoSize:true,...appearance,
      localization:{timeFormatter:(time:Time)=>date.format(Number(time)*1000)},
      timeScale:{timeVisible:true,minBarSpacing:.05,tickMarkFormatter:(time:Time,kind:TickMarkType)=>(kind===TickMarkType.Time?tickHour:tickDay).format(Number(time)*1000)}})
    chart.current=instance
    const candleSeries=addCandles(instance,{precision:2})
    drawingSeries.current=candleSeries
    const geometryPrimitive=new ChartLiquidity()
    geometryOverlay.current=geometryPrimitive
    candleSeries.attachPrimitive(geometryPrimitive)
    const volume=addVolume(instance)
    const markers=createSeriesMarkers(candleSeries,[])
    let current:HistoricalEvent[]=[]
    instance.subscribeCrosshairMove(event=>setHoveredTime(event.time?Number(event.time)*1000:undefined))
    instance.subscribeClick(event=>{
      const id=event.hoveredObjectId
      if(typeof id==='string') {
        const found=current.find(item=>item.id===id)
        if(found){setSelected(found.id);if(live)setPanel('History')}
      }
    })
    let previewStart:number|undefined
    series.current={preview:bar=>{
      if(previewStart!==undefined&&previewStart!==bar?.start){candleSeries.pop(1);volume.pop(1)}
      previewStart=bar?.start
      if(!bar)return
      candleSeries.update({...bar,time:utc(bar.start)})
      volume.update(volumePoint(bar))
    },render:(data,events)=>{
      previewStart=undefined
      current=events
      candleSeries.setData(data.map(bar=>({...bar,time:utc(bar.start)})))
      volume.setData(data.map(volumePoint))
      const starts=new Set(data.map(bar=>bar.start))
      const interval=data[0]?.interval??minute
      markers.setMarkers(events.filter(event=>starts.has(eventBucket(event,interval))).map(event=>({
        id:event.id,time:utc(eventBucket(event,interval)),
        position:event.side===1?'belowBar':'aboveBar',shape:event.kind==='Entry'?(event.side===1?'arrowUp':'arrowDown'):
          finalKinds.has(event.kind)?'square':'circle',
        color:event.kind==='Entry'?(event.side===1?'#50d9ba':'#ed7090'):finalKinds.has(event.kind)?(event.trade_pnl??0)>0?'#50d9ba':'#ed7090':event.kind==='Entry skipped'?'#edb466':
          event.family==='reversal'?'#bca1eb':'#88a8ff',
        size:executionKinds.has(event.kind)?1:.55,
        text:finalKinds.has(event.kind)&&event.trade_pnl!=null?pnlText(event.trade_pnl):
          executionKinds.has(event.kind)?event.kind:data.length<=100?
          event.kind==='Candidate'?`${event.family} ${side(event.side)}`:event.kind:undefined,
      })))
    }}
    return ()=>{series.current=null;chart.current=null;drawingSeries.current=null;instance.remove()}
  },[])
  useEffect(()=>{
    series.current?.render(bars,visible.filter(event=>((event.kind==='Entry skipped'||event.kind==='Expired'||event.kind==='Entry expired')
      ?showRejected:showSignals&&signalKinds.has(event.kind))||(overlay.execution&&executionKinds.has(event.kind))))
  },[bars,visible,showSignals,showRejected,overlay.execution])
  useEffect(()=>{
    const preview=liveConnected&&!liveMarket?.stale?liveMarket?.preview:null
    series.current?.preview(preview?.interval===width&&preview.start>(bars.at(-1)?.start??-1)?preview:null)
  },[liveConnected,liveMarket?.stale,liveMarket?.preview,bars,visible,showSignals,showRejected,overlay.execution,width])
  useEffect(()=>{
    geometryOverlay.current?.update(null,[],bars,width,geometryLayers,false,
      geometry?.key===geometryKey?geometry.data:undefined)
  },[bars,width,geometry,geometryKey,geometryLayers])
  useEffect(()=>{chart.current?.timeScale().fitContent()},[width,mode,!!rows.length])
  useEffect(()=>{
    const scale=chart.current?.timeScale()
    if(!live||!scale)return
    const onScroll=(range:{from:number}|null)=>{if(range&&range.from < -4)void older()}
    scale.subscribeVisibleLogicalRangeChange(onScroll)
    return ()=>scale.unsubscribeVisibleLogicalRangeChange(onScroll)
  },[live,older])
  useEffect(()=>{
    if(focus==null||!bars.length)return
    const index=bars.findIndex(bar=>bar.start+width>=focus)
    if(index>=0)chart.current?.timeScale().setVisibleLogicalRange({from:index-22,to:index+22})
  },[focus,bars,width])
  useEffect(()=>{
    const instance=chart.current
    const layer=shades.current
    if(!instance||!layer||!bars.length||!analysis)return
    const scale=instance.timeScale()
    const first=bars[0].start,last=bars[bars.length-1].start
    const scaleTime=(stamp:number)=>scale.timeToCoordinate(utc(Math.floor(Math.max(first,Math.min(last,stamp))/width)*width))
    const draw=()=>{
      layer.replaceChildren()
      for(const window of windows.values()){
        if(!sessions.includes(window.name)||window.closed||!window.enabled||window.end<=first||window.start>last)continue
        for(const [from,to,opacity] of [[window.start,window.freeze,.22],[window.freeze,window.end,.09]]){
          if(to<=first||from>last)continue
          const left=scaleTime(from),right=scaleTime(to)
          if(left==null||right==null)continue
          const band=document.createElement('div')
          Object.assign(band.style,{position:'absolute',left:`${left}px`,width:`${Math.max(1,right-left)}px`,
            top:'0',bottom:'26px',background:color[window.name],opacity:String(opacity)})
          layer.append(band)
        }
        for(const [time,label] of [[window.start,'Analysis starts'],[window.freeze,'Profile active']] as const){
          if(time<first||time>last|| (label==='Profile active'&&!eventsBySession.get(window.id)?.some(event=>event.kind==='Profile frozen')))continue
          const x=scaleTime(time)
          if(x==null)continue
          const marker=document.createElement('div')
          marker.className='gold-profile-boundary'
          marker.style.left=x+'px'
          marker.style.color=color[window.name]
          marker.style.top=(Object.keys(color).indexOf(window.name)*17)+'px'
          marker.textContent=window.name+' · '+label
          layer.append(marker)
        }
      }
    }
    draw()
    scale.subscribeVisibleLogicalRangeChange(draw)
    return ()=>{scale.unsubscribeVisibleLogicalRangeChange(draw);layer.replaceChildren()}
  },[bars,sessions,windows,width,analysis,eventsBySession])
  useEffect(()=>{
    const instance=chart.current
    if(!instance||!bars.length)return
    const existing=new Set(bars.map(bar=>bar.start))
    const lines:ISeriesApi<'Line'>[]=[]
    const line=(points:{time:UTCTimestamp;value:number}[],tone:string,style:LineStyle,title?:string,showAxisLabel=false)=>{
      if(!points.length)return
      const item=instance.addSeries(LineSeries,{title,color:tone,lineStyle:style,lineWidth:2,pointMarkersVisible:points.length===1,priceLineVisible:false,lastValueVisible:showAxisLabel})
      item.setData(points);lines.push(item)
    }
    const fromTime=(stamp:number)=>Math.ceil(stamp/width)*width
    const through=bars[bars.length-1].start
    for(const window of windows.values()){
      if(!sessions.includes(window.name))continue
      const records=eventsBySession.get(window.id)??[]
      const invalid=records.find(event=>event.kind==='Profile invalidated')
      const close=Math.min(window.end,invalid?.time??window.end)
      for(const [index,kind] of profileKinds.entries()){
        if(!overlay[(['opening','previous','developing'] as const)[index]])continue
        const profiles=records.filter(event=>event.kind===kind)
        for(const key of ['vah','val','poc','range_high','range_low'] as const){
          const points:{time:UTCTimestamp;value:number}[]=[]
          for(const [i,event] of profiles.entries()){
            const value=event[key]
            if(value==null)continue
            const {start,stop}=profileBucketRange(event.time,Math.min(close,profiles[i+1]?.time??close),width)
            for(let time=start;time<=Math.min(through,stop);time+=width)if(existing.has(time))points.push({time:utc(time),value})
          }
          line(points,key==='poc'?profileColor.poc:color[window.name]??profileColor[key],index===0?(key.startsWith('range')?LineStyle.Dotted:LineStyle.Solid):index===1?LineStyle.Dashed:LineStyle.Dotted,
            key.startsWith('range')?undefined:(profiles[0]?.reference_window?.name??window.name)+' '+key.toUpperCase()+' '+(profiles[0]?.reference_window?.local_date??window.local_date)+(index===0?'':index===1?' · previous':' · developing'),
            index===0&&!key.startsWith('range')&&close>limit)
        }
      }
    }
    if(overlay.execution){
      for(const entry of visible.filter(event=>event.kind==='Entry')){
        const exit=exits.get(entry.id)
        const changes=lifecycles.get(entry.id)?.filter(event=>event.kind==='Trail')??[]
        const stopTime=Math.min(through,Math.floor(((exit?.time??limit)-1)/width)*width)
        for(const key of ['fill','stop','target'] as const){
          const points:{time:UTCTimestamp;value:number}[]=[]
          for(let time=fromTime(entry.time),index=0,value=entry[key];time<=stopTime;time+=width){
            while(key==='stop'&&index<changes.length&&changes[index].time<=time)value=changes[index++].stop
            if(value!=null&&existing.has(time))points.push({time:utc(time),value})
          }
          line(points,key==='stop'?'#f37991':key==='target'?'#5cddad':'#a2b4d2',LineStyle.Dashed)
        }
      }
    }
    return ()=>{for(const item of lines)if(chart.current===instance)instance.removeSeries(item)}
  },[bars,visible,width,windows,overlay,sessions,exits,limit,lifecycles,eventsBySession])
  useEffect(()=>{
    if(!equityHost.current)return
    const points=run.equity_points.filter(point=>point.time<=limit)
    const instance=createChart(equityHost.current,{autoSize:true,...chartAppearance(equityHost.current),
      localization:{timeFormatter:(time:Time)=>date.format(Number(time)*1000)},timeScale:{timeVisible:true}})
    for(const [key,tone] of [['equity','#61d5bc'],['realized','#8fa7ef']] as const){
      const line=instance.addSeries(LineSeries,{color:tone,lineWidth:2})
      line.setData(points.map(point=>({time:utc(point.time),value:point[key]})))
    }
    instance.timeScale().fitContent()
    return ()=>instance.remove()
  },[run,limit])
  const pageRows=history.slice(page*25,(page+1)*25)
  const chartPanel=<div className="gold-chart-column">
    <h3>{market} {live?'paper chart':'historical chart'}</h3>
    {!live&&mode==='completed'&&<p>Backtest fills <strong>{visible.filter(event=>event.kind==='Entry').length}</strong> ·
      {' '}Skipped entries <strong>{visible.filter(event=>event.kind==='Entry skipped').length}</strong>.
      {' '}Market entries use the next minute’s opening price with modeled costs and entry limits.</p>}
    {!live&&<dl className="levels replay-pnl">
      <div><dt>Net P&L (mark-to-market)</dt><dd className={pnlClass(net)}>{pnlText(net)}</dd></div>
      <div><dt>Realized P&L</dt><dd className={pnlClass(realized)}>{pnlText(realized)}</dd></div>
      <div><dt>Unrealized P&L</dt><dd className={pnlClass(net-realized)}>{pnlText(net-realized)}</dd></div>
      <div><dt>As of (IST)</dt><dd>{balance?date.format(balance.time):'Before evaluation'}</dd></div>
    </dl>}
    <div className="actions replay-toolbar">
      {!live&&<>
      <button onClick={()=>{setPlaying(false);setCursor(rows.length);setMode('completed')}}>Completed results</button>
      <button onClick={replay}>Reset chronological replay</button>
      <button disabled={mode==='completed'||complete} onClick={()=>setPlaying(!playing)}>{playing?'Pause':'Play'}</button>
      <button disabled={mode==='completed'||cursor<=1} onClick={()=>{setPlaying(false);setCursor(cursor-1)}}>Previous candle</button>
      <button disabled={mode==='completed'||complete} onClick={()=>setCursor(cursor+1)}>Next candle</button>
      <label>Speed <select value={speed} onChange={event=>setSpeed(+event.target.value)}>{[1,4,8,24,60].map(value=><option key={value}>{value}</option>)}</select></label>
      </>}
      <label>Chart candles <select value={width} onChange={event=>setWidth(+event.target.value)}>
        {(live?[1,3,5,10,15,30,45,60,120,240,360,720,1440,10080]:[1,5,10,15,30,45,60,240,1440]).map(value=><option key={value} value={value*minute}>{value===10080?'1 week':value===1440?'1 day':value>=60?value/60+' hour':value+' min'}</option>)}</select></label>
      <button onClick={()=>chart.current?.timeScale().fitContent()}>Fit data</button>
      {live&&<><button aria-pressed={chartOnly} onClick={()=>setChartOnly(!chartOnly)}>{chartOnly?'Exit chart-only':'Chart-only'}</button><button onClick={()=>chart.current?.timeScale().scrollToRealTime()}>Return to live</button>
        </>}
      {live&&<button disabled={loadingBefore||!rows.length} onClick={()=>void older()}>{loadingBefore?'Loading history…':'Load older history'}</button>}
    </div>
    {!live&&<div className="actions replay-toolbar">
      {['Candidate','Entry'].map(kind=><button key={kind} disabled={mode==='completed'} onClick={()=>{
        const event=run.events.find(item=>item.kind===kind&&item.time>limit)
        if(event){setPlaying(false);seek(event.time);pick(event)}
      }}>Next {kind==='Entry'?'trade':'signal'}</button>)}
      <input aria-label="Jump to IST date and time" type="datetime-local" value={jump} onChange={event=>setJump(event.target.value)}/>
      <button disabled={!jump} onClick={()=>{const time=istStamp(jump);setPlaying(false);if(mode==='chronological')seek(time);setFocus(time)}}>Jump (IST)</button>
      <span>{mode==='completed'?'Completed results':`Chronological replay · ${cursor} / ${rows.length} candles`} · Execution 1m</span>
    </div>}
    {live&&<DrawingTools key={historyKey} chart={chart} series={drawingSeries} storageKey={historyKey} ready={!!bars.length}/>}
    {historyError&&<p role="alert">{historyError}</p>}
    <div className="actions replay-toolbar">
      {live&&loadStructure&&liveInterval!=='1w'&&(['channels','zones','alternatives','anchors','scenarios','scenarioAlternatives','scenarioLevels'] as const).map(layer=><label key={layer}>
        <input type="checkbox" checked={geometryLayers.includes(layer)} onChange={()=>setGeometryLayers(previous=>
          previous.includes(layer)?previous.filter(item=>item!==layer):[...previous,layer])}/>
        {liquidityLabels[layer]}
      </label>)}
      {geometry?.key===geometryKey&&geometry.data.scenarios?.some(plan=>plan.horizon)&&
        <button onClick={()=>focusScenarioHorizon(chart.current,bars,width,
          Math.max(...(geometry.data.scenarios??[]).map(plan=>plan.horizon??0)))}>Focus scenarios</button>}
      {live&&geometryError&&geometryLayers.length>0&&liveInterval!=='1w'&&<span role="status">Structural overlays unavailable</span>}
      <label><input type="checkbox" checked={analysis} onChange={event=>setAnalysis(event.target.checked)}/>Analysis periods</label>
      {Object.keys(color).map(name=><label key={name}><input type="checkbox" checked={sessions.includes(name)}
        onChange={()=>setSessions(current=>current.includes(name)?current.filter(value=>value!==name):[...current,name])}/><span style={{color:color[name]}}>{name}</span></label>)}
      <label><input type="checkbox" checked={showSignals} onChange={event=>setShowSignals(event.target.checked)}/>Signal markers</label>
      <label><input type="checkbox" checked={showRejected} onChange={event=>setShowRejected(event.target.checked)}/>Rejected signals</label>
      {(Object.keys(overlay) as OverlayKey[]).map(key=><label key={key}><input type="checkbox" checked={overlay[key]}
        onChange={()=>setOverlay({...overlay,[key]:!overlay[key]})}/>{key}</label>)}
    </div>
    <small>{hover?`${date.format(hover.start)} IST · O ${price(hover.open)} · H ${price(hover.high)} · L ${price(hover.low)} · C ${price(hover.close)} · Vol ${price(hover.volume)}`:
      'Hover for OHLC and volume. Darker session bands indicate the profile-building period.'}</small>
    <div className="historical-chart"><div className="historical-chart-host" ref={host}/><div className="session-shading" ref={shades}/></div>
    </div>
  const inspector=<div className={live?'gold-live-inspector':undefined}>
    {live&&<div className="terminal-tabs gold-live-tabs" role="group" aria-label="Chart details">
      {['Overview','Profiles','History','Performance'].map(tab=><button key={tab} aria-pressed={panel===tab}
        onClick={()=>setPanel(tab)}>{tab}</button>)}
    </div>}
    <div className={live?'gold-live-panel':undefined} key={live?panel:undefined} tabIndex={live?0:undefined}>
    {live&&panel==='Overview'&&overview}
    {live&&panel==='Performance'&&performance}
    {((live&&panel==='Profiles')||(!live&&overlay.opening))&&<div className="replay-profile-readout">
      <strong>{hover?'Frozen opening profiles at crosshair':'Latest frozen opening profile per session'}</strong>
      {highlightedProfiles.size?<div className="table-wrap"><table><thead><tr><th>Session</th><th>Frozen (IST)</th><th>Valid until (IST)</th>
        <th style={{color:profileColor.vah}}>VAH</th><th style={{color:profileColor.poc}}>POC</th><th style={{color:profileColor.val}}>VAL</th>
      </tr></thead><tbody>{[...highlightedProfiles].map(([name,event])=><tr key={event.id}>
        <td>{name} · {sessionDate(event.session_id)}</td><td><button onClick={()=>{setFocus(event.time);setHoveredTime(undefined)}}>{date.format(event.time)}</button></td>
        <td>{date.format(windows.get(event.session_id!)?.end??event.time)}</td>
        <td style={{color:profileColor.vah}}>{price(event.vah)}</td><td style={{color:profileColor.poc}}>{price(event.poc)}</td>
        <td style={{color:profileColor.val}}>{price(event.val)}</td>
      </tr>)}</tbody></table></div>:<p>No valid frozen opening profile at this point in the replay.</p>}
    </div>}

    {(!live||panel==='History')&&<>
    {mode==='chronological'&&Number.isFinite(limit)&&<small>Revealed through {date.format(limit)} IST</small>}
    {!bars.length&&<p>No complete candle at this display timeframe yet.</p>}
    {selectedEvent&&<div className="replay-inspection"><strong>{selectedEvent.kind} · {market} · {selectedEvent.session_name??'—'} · {selectedEvent.family??'—'} · {side(selectedEvent.side)}</strong>
      <p>{date.format(selectedEvent.time)} IST · {(selectedEvent.configuration_revision??run.configuration_id)&&'Configuration '+(selectedEvent.configuration_revision??run.configuration_id)+' · '}{selectedEvent.preset_revision&&'Preset revision '+selectedEvent.preset_revision+' · '} {selectedEvent.reason??'Recorded by the strategy'}</p>
      <p>{detail.map(item=>`${item.kind} ${date.format(item.time)}`).join(' · ')}</p>
      {selectedEntry?.execution_type&&<p>{selectedEntry.execution_type} · {selectedEntry.execution_source} · Intended {price(selectedEntry.intended_entry)}
        {' · '}Confirmed {selectedEntry.confirmation_time!=null?date.format(selectedEntry.confirmation_time):'—'} IST
        {' · '}Delay {price((selectedEntry.delay_ms??0)/1000)} s · Deviation {price(selectedEntry.entry_deviation_bps)} bps · Slippage {price(selectedEntry.entry_slippage_bps)} bps</p>}
      {selectedEntry&&<><p>Entry {price(selectedEntry.fill)} · Quantity {selectedEntry.quantity?.toFixed(4)} · Initial stop {price(selectedEntry.stop)}
        {' · '}Latest stop {price(finalStop)} · Target {price(selectedEntry.target)}
        {selectedExit&&` · Exit ${price(selectedExit.fill)} · ${selectedExit.kind} · ${(selectedExit.time-selectedEntry.time)/minute} min`}</p>
        <p>Fees {price(selectedFees)} USDT · Spread {price(selectedSpread)} · Slippage {price(selectedSlippage)} · Funding {price(selectedFunding)} USDT
          {selectedExit?.gross_pnl!=null&&` · Gross ${price(lifecycle.reduce((total,event)=>total+(event.gross_pnl??0),0))} USDT`}
          {selectedExit?.trade_pnl!=null&&` · Net ${price(selectedExit.trade_pnl)} USDT · Net R ${price(selectedEntry.initial_risk?selectedExit.trade_pnl/selectedEntry.initial_risk:null)}`}</p>
        {lifecycle.filter(event=>event.kind==='Trail').map(event=><p key={event.id}>
          {date.format(event.time)} IST · Stop adjusted to {price(event.stop)} {event.reason}</p>)}
      </>}
      {selectedEvent.levels&&<p>VAH {price(selectedEvent.levels.vah)} · VAL {price(selectedEvent.levels.val)} · POC {price(selectedEvent.levels.poc)} · {selectedEvent.context?.direction??'Context unavailable'} · {selectedEvent.signal_interval}</p>}
      <EntryDiagnostics event={selectedEvent.kind==='Confirmed'
        ?[...detail].reverse().find(event=>['Entry','Entry skipped','Entry pending','Entry expired'].includes(event.kind))??selectedEvent
        :selectedEvent}/>
    </div>}
    <div className="actions replay-toolbar">
      <button aria-pressed={view==='signals'} onClick={()=>{setView('signals');setPage(0)}}>Signals</button>
      <button aria-pressed={view==='trades'} onClick={()=>{setView('trades');setPage(0)}}>Executed trades</button>
      <select aria-label="Filter by session" value={only} onChange={event=>{setOnly(event.target.value);setPage(0)}}>
        {['all',...Object.keys(color)].map(name=><option key={name}>{name}</option>)}</select>
      <button onClick={()=>{setNewest(!newest);setPage(0)}}>{newest?'Newest first':'Oldest first'}</button>
      <button disabled={!history.length} onClick={()=>exportCsv(`gold-${view}.csv`,history.map(event=>({
        id:event.id,signal_id:event.signal_id,session:event.session_name,session_date:sessionDate(event.session_id),
        family:event.family,direction:side(event.side),time_utc:new Date(event.time).toISOString(),
        event:event.kind,reason:event.reason,price:event.fill??event.price,quantity:event.quantity,
        stop:event.stop,target:event.target,exit_utc:exits.get(event.id)?.time,
        exit_price:exits.get(event.id)?.fill,net_pnl:exits.get(event.id)?.trade_pnl,
      })))}>Export CSV</button>
    </div>
    {history.length>25&&<div className="actions replay-toolbar"><button disabled={page===0} onClick={()=>setPage(page-1)}>Previous page</button>
      <span>Page {page+1} of {Math.ceil(history.length/25)}</span>
      <button disabled={(page+1)*25>=history.length} onClick={()=>setPage(page+1)}>Next page</button></div>}
    <div className="table-wrap"><table><thead><tr>{['Time (IST)','Session / local date','Setup','Event','Price','Stop','Target','Exit','Net P&L','Reason'].map(name=><th key={name}>{name}</th>)}</tr></thead>
      <tbody>{pageRows.map(event=>{
        const exit=exits.get(event.id)
        return <tr key={event.id}><td><button onClick={()=>pick(event)}>{date.format(event.time)}</button></td>
          <td>{event.session_name} {sessionDate(event.session_id)}</td><td>{event.family} {side(event.side)}</td><td>{event.execution_type?event.execution_type+' fill':event.kind}</td>
          <td>{price(event.fill??event.price)}</td><td>{price(event.stop??event.diagnostics?.stop)}</td><td>{price(event.target??event.diagnostics?.target)}</td>
          <td>{exit?`${exit.kind} · ${price(exit.fill)}`:'—'}</td><td className={exit?.trade_pnl==null?undefined:pnlClass(exit.trade_pnl)}>{exit?.trade_pnl==null?'—':pnlText(exit.trade_pnl)}</td><td>{event.reason??'—'}</td></tr>
      })}</tbody></table></div>
    {!history.length&&<p>No matching events in the displayed period.</p>}
    {mode==='completed'&&<details><summary>Session dates and coverage</summary><div className="table-wrap"><table>
      <thead><tr>{['Session','Local date','Open (IST)','Freeze (IST)','Close (IST)','Outcome'].map(label=><th key={label}>{label}</th>)}</tr></thead>
      <tbody>{run.session_instances.map(item=>{
        const events=eventsBySession.get(item.id)??[]
        const entries=events.filter(event=>event.kind==='Entry').length
        const unavailable=events.find(event=>event.kind==='Profile unavailable'||event.kind==='Profile invalidated')
        const rejected=events.find(event=>event.kind==='Entry skipped'||event.kind==='Expired')
        const status=entries?`${entries} simulated entries`:item.closed?'Closed in strategy calendar':!item.enabled?'Disabled':
          unavailable?.reason??rejected?.reason??(events.some(event=>event.kind==='Profile frozen')?'No valid setup':'Opening profile unavailable in range')
        return <tr key={item.id}><td>{item.name}</td><td>{item.local_date}</td><td>{date.format(item.start)}</td>
          <td>{date.format(item.freeze)}</td><td>{date.format(item.end)}</td><td>{status}</td></tr>
      })}</tbody></table></div></details>}
    </>}
    {!live&&mode==='completed'&&<dl className="levels">{Object.entries(summary).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
    {!live&&<details open={mode==='completed'}><summary>Portfolio equity</summary>
      <p>Mark-to-market equity (green) and realized wallet balance (blue) in USDT. Evaluation begins {date.format(cutoff)} IST.</p>
      <div className="replay-equity" ref={equityHost}/>
    </details>}
    </div>
    </div>
  if (!live)return <section className="gold-replay">{chartPanel}{inspector}</section>
  return <div className="gold-live-layout">
    <TradingWorkspace terminal workspace="gold" chartOnly={chartOnly} header={<MarketHeader market={liveMarket} symbol={market}/>} watch={sessionPanel} chart={chartPanel}
      flow={<><div className="terminal-tabs" role="group" aria-label="Gold order flow">
        <button aria-pressed={!recentTrades} onClick={()=>setRecentTrades(false)}>Order book</button>
        <button aria-pressed={recentTrades} onClick={()=>setRecentTrades(true)}>Recent trades</button>
      </div><LiveOrderFlow market={liveMarket} trades={recentTrades}/></>}
      controls={inspector}/>
  </div>
}
