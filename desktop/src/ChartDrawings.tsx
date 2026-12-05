import {useEffect,useRef,useState,type RefObject} from 'react'
import type {IChartApi, IPrimitivePaneRenderer, ISeriesApi, ISeriesPrimitive, SeriesAttachedParameter,
  MouseEventParams, UTCTimestamp} from 'lightweight-charts'

const tools = ['Horizontal line','Vertical line','Trendline','Ray','Rectangle','Channel','Fibonacci','Fibonacci extension','Long position','Short position','Measure'] as const
type Tool = typeof tools[number]
type Anchor = {time:UTCTimestamp;price:number}
type Drawing = {tool:Tool;points:Anchor[]}
const requiredPoints = (tool:Tool) => {
  if(tool==='Horizontal line'||tool==='Vertical line')return 1
  if(['Channel','Fibonacci extension','Long position','Short position'].includes(tool))return 3
  return 2
}

class DrawingLayer implements ISeriesPrimitive {
  private attachment?:SeriesAttachedParameter
  drawings:Drawing[]=[]
  hidden=false
  selected=-1
  attached(params:SeriesAttachedParameter){this.attachment=params}
  detached(){this.attachment=undefined}
  refresh(){this.attachment?.requestUpdate()}

  private readonly renderer:IPrimitivePaneRenderer={draw:target=>target.useMediaCoordinateSpace(({context,mediaSize})=>{
    const attachment=this.attachment
    if(!attachment||this.hidden)return
    const scale=attachment.chart.timeScale()
    const series=attachment.series
    const line=(x1:number,y1:number,x2:number,y2:number)=>{
      context.beginPath();context.moveTo(x1,y1);context.lineTo(x2,y2);context.stroke()
    }
    context.save()
    context.strokeStyle='#90adff';context.fillStyle='#90adff';context.lineWidth=1
    context.font='11px system-ui'
    for(const [index,drawing] of this.drawings.entries()){
      context.strokeStyle=index===this.selected?'#d8ae65':'#90adff'
      context.fillStyle=context.strokeStyle
      const [a,b,c]=drawing.points
      const y=series.priceToCoordinate(a.price)
      if(y==null)continue
      if(drawing.tool==='Horizontal line'){line(0,y,mediaSize.width,y);continue}
      const x=scale.timeToCoordinate(a.time)
      if(x==null)continue
      if(drawing.tool==='Vertical line'){line(x,0,x,mediaSize.height);continue}
      const right=scale.timeToCoordinate(b.time)
      const bottom=series.priceToCoordinate(b.price)
      if(right==null||bottom==null)continue
      if(drawing.tool==='Rectangle'){
        context.globalAlpha=.15;context.fillRect(x,y,right-x,bottom-y);context.globalAlpha=1
        context.strokeRect(x,y,right-x,bottom-y)
      }else if(drawing.tool==='Fibonacci'||drawing.tool==='Fibonacci extension'){
        const extension=drawing.tool==='Fibonacci extension'
        const end=extension?scale.timeToCoordinate(c.time):right
        if(end==null)continue
        for(const ratio of extension?[0,.618,1,1.272,1.618,2]:[0,.236,.382,.5,.618,.786,1]){
          const price=extension?c.price+(b.price-a.price)*ratio:b.price+(a.price-b.price)*ratio
          const level=series.priceToCoordinate(price)
          if(level==null)continue
          line(x,level,end,level)
          context.fillText(`${ratio*100}% · ${Number(price.toPrecision(7))}`,Math.min(x,right)+4,level-3)
        }
      }else if(drawing.tool==='Long position'||drawing.tool==='Short position'){
        const stop=series.priceToCoordinate(c.price)
        if(stop==null)continue
        context.globalAlpha=.24
        context.fillStyle='#0ecb81'
        context.fillRect(x,y,right-x,bottom-y)
        context.fillStyle='#f6465d'
        context.fillRect(x,y,right-x,stop-y)
        context.globalAlpha=1
        line(x,y,right,y)
        line(x,bottom,right,bottom)
        line(x,stop,right,stop)
      }else{
        const rayEdge=right>x?mediaSize.width:0
        if(drawing.tool==='Ray'&&x!==right)line(x,y,rayEdge,y+(rayEdge-x)*(bottom-y)/(right-x))
        else line(x,y,right,bottom)
        if(drawing.tool==='Channel'&&x!==right){
          const anchorX=scale.timeToCoordinate(c.time), anchorY=series.priceToCoordinate(c.price)
          if(anchorX!=null&&anchorY!=null){
            const offset=anchorY-(y+(anchorX-x)*(bottom-y)/(right-x))
            line(x,y+offset,right,bottom+offset)
          }
        }
        if(drawing.tool==='Measure'){
          const change=b.price-a.price
          context.fillText(`${Number(change.toPrecision(6))} · ${(100*change/a.price).toFixed(2)}% · ${Math.abs(b.time-a.time)}s`,
            Math.min(x,right)+4,Math.min(y,bottom)-4)
        }
      }
    }
    context.restore()
  })}
  paneViews(){return [{renderer:()=>this.renderer}]}
}

export function DrawingTools({chart,series,storageKey,ready}:{
  chart:RefObject<IChartApi|null>;series:RefObject<ISeriesApi<'Candlestick'>|null>;storageKey:string;ready:boolean
}) {
  const [tool,setTool]=useState<Tool>()
  const [count,setCount]=useState(0)
  const [selected,setSelected]=useState(-1)
  const [moving,setMoving]=useState(false)
  const [locked,setLocked]=useState(false)
  const [hidden,setHidden]=useState(false)
  const [snap,setSnap]=useState(false)
  const settings=useRef({locked,hidden,snap,moving})
  settings.current={locked,hidden,snap,moving}
  const layer=useRef<DrawingLayer|null>(null)
  const active=useRef<{tool?:Tool;points:Anchor[]}>({points:[]})
  const key='binocular.drawings.'+storageKey
  function select(next?:Tool){active.current={tool:next,points:[]};setTool(next);setCount(0)}
  function choose(index:number){
    if(layer.current){layer.current.selected=index;layer.current.refresh()}
    setSelected(index)
  }
  useEffect(()=>{
    if(layer.current){layer.current.hidden=hidden;layer.current.refresh()}
  },[hidden])
  function persist(value:DrawingLayer){
    try {localStorage.setItem(key,JSON.stringify(value.drawings))} catch { /* Storage unavailable. */ }
  }
  useEffect(()=>{
    let detach:(()=>void)|undefined
    const frame=window.requestAnimationFrame(()=>{
      const view=chart.current, candles=series.current
      if(!ready||!view||!candles)return
      const primitive=new DrawingLayer()
      layer.current=primitive
      try {
        const stored=JSON.parse(localStorage.getItem(key)??'[]') as Drawing[]
        primitive.drawings=stored.filter(item=>tools.includes(item.tool)&&item.points.length===requiredPoints(item.tool)
          && item.points.every(point=>Number.isFinite(point.time)&&Number.isFinite(point.price)&&point.price>0)).slice(-100)
      } catch { /* Storage unavailable. */ }
      primitive.hidden=settings.current.hidden
      candles.attachPrimitive(primitive)
      const scale=view.timeScale()
      function click(event:MouseEventParams){
        const {tool,points}=active.current
        if(typeof event.time!=='number'||!event.point||!candles||settings.current.hidden)return
        const point=event.point
        const time=event.time as UTCTimestamp
        const rawPrice=candles.coordinateToPrice(point.y)
        if(rawPrice==null||rawPrice<=0)return
        let price:number=rawPrice
        const bar=event.seriesData.get(candles)
        if(settings.current.snap&&bar&&'high' in bar){
          const target=price
          price=[bar.open,bar.high,bar.low,bar.close].reduce((closest,value)=>
            Math.abs(value-target)<Math.abs(closest-target)?value:closest)
        }
        if(settings.current.moving&&!settings.current.locked&&primitive.selected>=0){
          const drawing=primitive.drawings[primitive.selected]
          const [first]=drawing.points
          const firstIndex=scale.timeToIndex(first.time)
          const nextIndex=scale.timeToIndex(time)
          if(firstIndex===null||nextIndex===null)return
          const shift=nextIndex-firstIndex
          const translated=drawing.points.map(anchor=>{
            const index=scale.timeToIndex(anchor.time)
            const next=index===null?null:scale.logicalToCoordinate((index+shift) as import('lightweight-charts').Logical)
            const translatedTime=next===null?null:scale.coordinateToTime(next)
            return {time:translatedTime,price:anchor.price+price-first.price}
          })
          if(translated.some(anchor=>typeof anchor.time!=='number'||anchor.price<=0))return
          drawing.points=translated as Anchor[]
          setMoving(false);primitive.refresh();persist(primitive)
          return
        }
        if(!tool){
          const reverseIndex=[...primitive.drawings].reverse().findIndex(drawing=>drawing.points.some(anchor=>{
            const x=scale.timeToCoordinate(anchor.time)
            const y=candles.priceToCoordinate(anchor.price)
            if(drawing.tool==='Horizontal line')return y!=null&&Math.abs(y-point.y)<8
            if(drawing.tool==='Vertical line')return x!=null&&Math.abs(x-point.x)<8
            return x!=null&&y!=null&&Math.hypot(x-point.x,y-point.y)<10
          }))
          choose(reverseIndex<0?-1:primitive.drawings.length-1-reverseIndex)
          return
        }
        if(settings.current.locked)return
        points.push({time,price})
        if(points.length<requiredPoints(tool)){setCount(points.length);return}
        if((tool==='Long position'&&(points[1].price<=points[0].price||points[2].price>=points[0].price))||
           (tool==='Short position'&&(points[1].price>=points[0].price||points[2].price<=points[0].price))){
          select(tool)
          return
        }
        primitive.drawings=[...primitive.drawings,{tool,points}].slice(-100)
        primitive.refresh();persist(primitive);select()
      }
      view.subscribeClick(click)
      detach=()=>{
        layer.current=null
        if(chart.current===view){view.unsubscribeClick(click);candles.detachPrimitive(primitive)}
      }
    })
    return ()=>{window.cancelAnimationFrame(frame);detach?.()}
  },[chart,series,key,ready])
  return <div className="chart-drawing-controls">
    <label>Draw <select disabled={!ready} value={tool??''} onChange={event=>select(event.target.value as Tool||undefined)}>
      <option value="">Select tool</option>{tools.map(item=><option key={item}>{item}</option>)}
    </select></label>
    {moving&&<span role="status">Select the new first anchor</span>}
    {tool&&<span role="status">{['Long position','Short position'].includes(tool)?['Select entry','Select target','Select stop'][count]:`Select point ${count+1}`}</span>}
    <details><summary>Drawing options</summary>
      <button aria-pressed={snap} onClick={()=>setSnap(!snap)}>Magnet</button>
      <button aria-pressed={locked} onClick={()=>{setLocked(!locked);setMoving(false);select()}}>Lock</button>
      <button aria-pressed={hidden} onClick={()=>{setHidden(!hidden);setMoving(false);select();choose(-1)}}>Hide</button>
      <button aria-pressed={moving} disabled={locked||hidden||selected<0} onClick={()=>{select();setMoving(!moving)}}>Move selected</button>
      <button disabled={!ready||locked} onClick={()=>{
        const current=layer.current
        if(current?.drawings.length){current.drawings.pop();choose(-1);setMoving(false);persist(current)}
      }}>Undo drawing</button>
      <button disabled={!ready||locked||selected<0} onClick={()=>{
        const current=layer.current
        if(current){current.drawings.splice(selected,1);choose(-1);setMoving(false);persist(current)}
      }}>Delete selected</button>
      <button disabled={!ready||locked} onClick={()=>{
        const current=layer.current
        if(current?.drawings.length&&window.confirm('Clear all drawings on this chart?')){
          current.drawings=[];choose(-1);setMoving(false);persist(current)
        }
      }}>Clear drawings</button>
    </details>
  </div>
}
