import type {IPrimitivePaneRenderer,IPrimitivePaneView,ISeriesPrimitive,Logical,SeriesAttachedParameter} from 'lightweight-charts'

type Level=[number,number]
export type LiquidityLayer='book'|'liquidations'|'structure'
export type DepthSnapshot={
  status:string; mark?:number|null; updated?:number|null; bid_share:number|null
  walls:{bids?:Level;asks?:Level}
  book:{time:number;bids:Level[];asks:Level[]}[]
  liquidations?:LiquidationLevel[]
  liquidation_history?:{time:number;levels:LiquidationLevel[]}[]
}
type LiquidationLevel={price:number;weight:number;side:'long'|'short'}
export type StructureZone={price:number;side:'high'|'low';confirmed:number;swept:number|null;touches:number}
export const layerColors={
  book:'#4bd4eb',
  liquidations:'#f3a958',
  structure:'#a888ff',
}
export const liquidityLabels={
  book:'Order-book heatmap',
  liquidations:'Estimated liquidations',
  structure:'Market structure',
}

export function nearbyLiquidations(book:DepthSnapshot|null) {
  if(book?.status!=='Live')return []
  const mark=book.mark
  if(mark==null)return []
  const estimate=book.liquidations??[]
  return (['long','short'] as const).flatMap(side=>{
    const nearest=estimate.filter(item=>item.side===side)
      .sort((a,b)=>Math.abs(a.price-mark)-Math.abs(b.price-mark))[0]
    return nearest?[nearest]:[]
  })
}

type HeatLevel = {price:number; strength:number; side:'bid'|'ask'|'long'|'short'}
type CandleHeat = {levels:Map<string,HeatLevel>; samples:number}

function candleIndex(bars:readonly {start:number}[], stamp:number, interval:number) {
  let low=0,high=bars.length
  while(low<high){
    const middle=(low+high)>>>1
    if(bars[middle].start<=stamp)low=middle+1
    else high=middle
  }
  const index=low-1
  return index>=0 && stamp<bars[index].start+interval ? index : -1
}

function groupSamples<T extends {time:number}>(frames:readonly T[], bars:readonly {start:number}[],
  interval:number, levels:(frame:T)=>HeatLevel[]) {
  const columns=new Map<number,CandleHeat>()
  for(const frame of frames){
    const index=candleIndex(bars,frame.time,interval)
    if(index<0)continue
    const column=columns.get(index)??{levels:new Map<string,HeatLevel>(),samples:0}
    column.samples++
    for(const level of levels(frame)){
      const key=level.side+':'+level.price
      if(level.strength>(column.levels.get(key)?.strength??0))column.levels.set(key,level)
    }
    columns.set(index,column)
  }
  return columns
}

const tones = {bid:'65,205,215',ask:'236,112,152',long:'247,180,68',short:'252,207,102'}

export class ChartLiquidity implements ISeriesPrimitive {
  private attachment?:SeriesAttachedParameter
  private book:DepthSnapshot|null=null
  private zones:StructureZone[]=[]
  private bars:readonly {start:number}[]=[]
  private interval=0
  private fit=false
  private bookColumns=new Map<number,CandleHeat>()
  private estimateColumns=new Map<number,CandleHeat>()
  private estimatePeak=1
  private readonly render:IPrimitivePaneRenderer={draw:target=>target.useMediaCoordinateSpace(({context,mediaSize})=>{
    const source=this.attachment
    if(!source || !this.bars.length || this.interval<=0)return
    const {width,height}=mediaSize
    const scale=source.chart.timeScale()
    const x=(index:number)=>scale.logicalToCoordinate(index as Logical)
    const y=(price:number)=>source.series.priceToCoordinate(price)
    const first=x(0), second=x(1)
    if(first==null || second==null)return
    const half=(second-first)/2

    for(const [columns,mode] of [[this.bookColumns,'book'],[this.estimateColumns,'estimate']] as const){
      const heightPx=mode==='book'?3:4
      for(const [index,column] of columns){
        const center=x(index)
        if(center==null || center+half<=0 || center-half>=width)continue
        const left=Math.max(0,center-half)
        const span=Math.min(width,center+half)-left
        const cells=new Map<string,{y:number;level:HeatLevel}>()
        for(const level of column.levels.values()){
          const priceY=y(level.price)
          if(priceY==null || priceY<0 || priceY>height)continue
          const row=Math.round(priceY/heightPx)
          const key=level.side+':'+row
          if(level.strength>(cells.get(key)?.level.strength??0))cells.set(key,{y:row*heightPx,level})
        }
        for(const cell of cells.values()){
          const strength=cell.level.strength
          const opacity=mode==='book' ? .05+.33*Math.min(1,Math.log10(1+strength)/7)
            : .10+.52*Math.sqrt(strength/this.estimatePeak)
          context.fillStyle=`rgba(${tones[cell.level.side]},${opacity})`
          // Leave a thin divider where individual candle columns are legible.
          context.fillRect(left,cell.y-heightPx/2,Math.max(.5,span-(span>5?.75:0)),heightPx)
        }
      }
    }

    const candleClose=(stamp:number)=>{
      if(stamp<=this.bars[0].start)return first-half
      const index=candleIndex(this.bars,stamp-1,this.interval)
      const center=index<0?null:x(index)
      return center==null ? null : center+half
    }
    const last=x(this.bars.length-1)
    for(const zone of this.zones){
      const priceY=y(zone.price)
      const start=candleClose(zone.confirmed)
      const end=zone.swept==null ? (last==null?null:last+half) : candleClose(zone.swept)
      if(priceY==null || start==null || end==null || end<=start || end<0 || start>width || priceY<0 || priceY>height)continue
      context.save()
      context.setLineDash(zone.swept!=null?[3,4]:[])
      const color=zone.side==='high'?'#bca3ff':'#71cec7'
      context.strokeStyle=color
      context.fillStyle=color
      context.globalAlpha=zone.swept==null?.8:.5
      context.lineWidth=zone.touches>1?1.5:1
      context.beginPath()
      context.moveTo(Math.max(0,start),priceY)
      context.lineTo(Math.min(width,end),priceY)
      context.stroke()
      if(zone.swept!=null && end>=0 && end<=width){
        context.beginPath()
        context.arc(end,priceY,2.5,0,Math.PI*2)
        context.fill()
      }
      context.restore()
    }
  })}
  private readonly views:IPrimitivePaneView[]=[{zOrder:()=> 'bottom',renderer:()=>this.render}]
  attached(attachment:SeriesAttachedParameter){this.attachment=attachment}
  detached(){this.attachment=undefined}
  paneViews(){return this.views}
  autoscaleInfo(start:Logical,end:Logical){
    const current=this.bars.length-1
    if(!this.fit || !this.estimateColumns.has(current) || start>current+1 || end<current)return null
    const prices=nearbyLiquidations(this.book).map(level=>level.price)
    return prices.length?{priceRange:{minValue:Math.min(...prices),maxValue:Math.max(...prices)}}:null
  }
  update(book:DepthSnapshot|null, zones:StructureZone[], bars:readonly {start:number}[], interval:number, enabled:readonly LiquidityLayer[], fit:boolean){
    this.fit=fit
    this.book=book
    this.zones=enabled.includes('structure')?zones:[]
    this.bars=bars
    this.interval=interval
    this.bookColumns=enabled.includes('book')?groupSamples(book?.book??[],bars,interval,
      frame=>frame.bids.map(([price,size]):HeatLevel=>({price,strength:price*size,side:'bid'}))
        .concat(frame.asks.map(([price,size]):HeatLevel=>({price,strength:price*size,side:'ask'})))):new Map()
    this.estimateColumns=enabled.includes('liquidations')?groupSamples(book?.liquidation_history??[],bars,interval,
      frame=>frame.levels.map(level=>({price:level.price,strength:level.weight,side:level.side}))):new Map()
    this.estimatePeak=1
    for(const column of this.estimateColumns.values()){
      for(const level of column.levels.values())this.estimatePeak=Math.max(this.estimatePeak,level.strength)
    }
    this.attachment?.requestUpdate()
  }
  coverage(start?:number){
    const index=start==null?-1:candleIndex(this.bars,start,this.interval)
    return {
      book:start==null?this.bookColumns.size:this.bookColumns.get(index)?.samples??0,
      estimates:start==null?this.estimateColumns.size:this.estimateColumns.get(index)?.samples??0,
    }
  }
}
