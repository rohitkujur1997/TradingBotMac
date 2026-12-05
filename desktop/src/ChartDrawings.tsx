import {useEffect,useRef,useState,type RefObject} from 'react'
import type {IChartApi, IPrimitivePaneRenderer, ISeriesApi, ISeriesPrimitive, SeriesAttachedParameter,
  MouseEventParams, UTCTimestamp} from 'lightweight-charts'

const tools = ['Horizontal line','Trendline','Rectangle','Channel','Fibonacci','Measure'] as const
type Tool = typeof tools[number]
type Anchor = {time:UTCTimestamp;price:number}
type Drawing = {tool:Tool;points:Anchor[]}

class DrawingLayer implements ISeriesPrimitive {
  private attachment?:SeriesAttachedParameter
  drawings:Drawing[]=[]
  attached(params:SeriesAttachedParameter){this.attachment=params}
  detached(){this.attachment=undefined}
  refresh(){this.attachment?.requestUpdate()}

  private readonly renderer:IPrimitivePaneRenderer={draw:target=>target.useMediaCoordinateSpace(({context,mediaSize})=>{
    const attachment=this.attachment
    if(!attachment)return
    const scale=attachment.chart.timeScale()
    const series=attachment.series
    const line=(x1:number,y1:number,x2:number,y2:number)=>{
      context.beginPath();context.moveTo(x1,y1);context.lineTo(x2,y2);context.stroke()
    }
    context.save()
    context.strokeStyle='#90adff';context.fillStyle='#90adff';context.lineWidth=1
    context.font='11px system-ui'
    for(const drawing of this.drawings){
      const [a,b,c]=drawing.points
      const y=series.priceToCoordinate(a.price)
      if(y==null)continue
      if(drawing.tool==='Horizontal line'){line(0,y,mediaSize.width,y);continue}
      const x=scale.timeToCoordinate(a.time), right=scale.timeToCoordinate(b.time)
      const bottom=series.priceToCoordinate(b.price)
      if(x==null||right==null||bottom==null)continue
      if(drawing.tool==='Rectangle'){
        context.globalAlpha=.15;context.fillRect(x,y,right-x,bottom-y);context.globalAlpha=1
        context.strokeRect(x,y,right-x,bottom-y)
      }else if(drawing.tool==='Fibonacci'){
        for(const ratio of [0,.236,.382,.5,.618,.786,1]){
          const price=b.price+(a.price-b.price)*ratio
          const level=series.priceToCoordinate(price)
          if(level==null)continue
          line(x,level,right,level)
          context.fillText(`${ratio*100}% · ${Number(price.toPrecision(7))}`,Math.min(x,right)+4,level-3)
        }
      }else{
        line(x,y,right,bottom)
        if(drawing.tool==='Channel'&&x!==right){
          const anchorX=scale.timeToCoordinate(c.time), anchorY=series.priceToCoordinate(c.price)
          if(anchorX!=null&&anchorY!=null){
            const offset=anchorY-(y+(anchorX-x)*(bottom-y)/(right-x))
            line(x,y+offset,right,bottom+offset)
          }
        }
        if(drawing.tool==='Measure'){
          const change=b.price-a.price
          context.fillText(`${Number(change.toPrecision(6))} · ${(100*change/a.price).toFixed(2)}%`,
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
  const layer=useRef<DrawingLayer|null>(null)
  const active=useRef<{tool?:Tool;points:Anchor[]}>({points:[]})
  const key='binocular.drawings.'+storageKey
  function select(next?:Tool){active.current={tool:next,points:[]};setTool(next);setCount(0)}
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
        primitive.drawings=stored.filter(item=>tools.includes(item.tool)&&item.points.length===
          (item.tool==='Horizontal line'?1:item.tool==='Channel'?3:2)).slice(-100)
      } catch { /* Storage unavailable. */ }
      candles.attachPrimitive(primitive)
      function click(event:MouseEventParams){
        const {tool,points}=active.current
        if(!tool||typeof event.time!=='number'||!event.point||!candles)return
        const price=candles.coordinateToPrice(event.point.y)
        if(price==null||price<=0)return
        points.push({time:event.time as UTCTimestamp,price})
        const required=tool==='Horizontal line'?1:tool==='Channel'?3:2
        if(points.length<required){setCount(points.length);return}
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
    {tool&&<span role="status">Select {count===0?'first':count===1?'second':'third'} chart point</span>}
    <button disabled={!ready} onClick={()=>{const current=layer.current;if(current){current.drawings.pop();current.refresh();persist(current)}}}>Undo drawing</button>
  </div>
}
