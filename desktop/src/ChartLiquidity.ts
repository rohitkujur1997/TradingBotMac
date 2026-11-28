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
export type StructureZone={price:number;confirmed:number;swept:number|null;touches:number}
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

export class ChartLiquidity implements ISeriesPrimitive {
  private attachment?:SeriesAttachedParameter
  private book:DepthSnapshot|null=null
  private zones:StructureZone[]=[]
  private bars:readonly {start:number}[]=[]
  private interval=0
  private fit=false
  private enabled:readonly LiquidityLayer[]=[]
  private readonly render:IPrimitivePaneRenderer={draw:target=>target.useMediaCoordinateSpace(({context,mediaSize})=>{
    const source=this.attachment
    if(!source || !this.bars.length || this.interval<=0)return
    const {width,height}=mediaSize
    const y=(price:number)=>source.series.priceToCoordinate(price)
    const x=(stamp:number)=>{
      let left=0,right=this.bars.length
      while(left<right){
        const middle=(left+right)>>>1
        if(this.bars[middle].start<=stamp)left=middle+1
        else right=middle
      }
      if(left===0)return null
      const bar=this.bars[left-1].start
      const logical=left-1+(stamp-bar)/this.interval
      const index=Math.floor(logical)
      const scale=source.chart.timeScale()
      // Lightweight Charts maps whole indices only. Interpolate between two indices.
      const from=scale.logicalToCoordinate(index as Logical)
      const to=scale.logicalToCoordinate((index+1) as Logical)
      return from==null||to==null ? null : from+(to-from)*(logical-index)
    }
    if(this.enabled.includes('book')){
      for(const frame of this.book?.book??[]){
        const center=x(frame.time)
        if(center==null || center<0 || center>width)continue
        const next=x(frame.time+1000)
        const half=Math.max(.5,Math.min(6,(next??center)-center))
        for(const [levels,tone] of [[frame.bids,'50,209,228'],[frame.asks,'248,98,143']] as const){
          const bins=new Map<number,number>()
          for(const [price,quantity] of levels){
            const level=y(price)
            if(level==null||level<0||level>height)continue
            const bin=Math.round(level/3)*3
            bins.set(bin,(bins.get(bin)??0)+price*quantity)
          }
          for(const [bin,notional] of bins){
            const intensity=Math.min(1,Math.max(0,(Math.log10(Math.max(1,notional))-1)/6))
            context.fillStyle=`rgba(${tone},${.07+.58*intensity})`
            const edge=Math.max(0,center-half)
            context.fillRect(edge,bin-1.5,Math.min(width,center+half)-edge,3)
          }
        }
      }
    }
    if(this.enabled.includes('structure')){
      for(const zone of this.zones){
        const level=y(zone.price)
        const end=zone.swept==null?width:x(zone.swept)
        const start=x(zone.confirmed) ?? (zone.confirmed<this.bars[0].start?0:null)
        if(start==null||end==null||level==null||end<0||start>width||level<0||level>height)continue
        context.save()
        context.setLineDash([4,4])
        context.strokeStyle=zone.swept?'#805ea980':'#a888ffad'
        context.lineWidth=zone.touches>1?1.5:1
        context.beginPath();context.moveTo(Math.max(0,start),level);context.lineTo(Math.min(width,end),level);context.stroke()
        context.restore()
      }
    }
    if(this.enabled.includes('liquidations')){
      const frames=this.book?.liquidation_history??[]
      const cells=new Map<string,{x:number;y:number;weight:number}>()
      for(const frame of frames){
        const start=x(frame.time)
        if(start==null||start<0||start>width)continue
        const end=x(frame.time+5000)??start
        // Compress samples that land in the same screen bin at this zoom.
        const column=Math.floor(start/3)*3
        for(const item of frame.levels){
          const level=y(item.price)
          if(level==null||level<0||level>height)continue
          const row=Math.floor(level/5)*5
          for(let cellX=column;cellX<Math.max(column+1,Math.min(end,width));cellX+=3){
            const key=`${cellX}:${row}`
            const weight=Math.max(item.weight,cells.get(key)?.weight??0)
            cells.set(key,{x:cellX,y:row,weight})
          }
        }
      }
      let peak=1
      for(const cell of cells.values())peak=Math.max(peak,cell.weight)
      for(const cell of cells.values()){
        const intensity=Math.sqrt(cell.weight/peak)
        const tone=intensity>=.7?'255,198,91':intensity>=.35?'245,139,52':'184,82,46'
        context.fillStyle=`rgba(${tone},${.16+.74*intensity})`
        context.fillRect(cell.x,cell.y,3,5)
      }
    }
  })}
  private readonly views:IPrimitivePaneView[]=[{zOrder:()=> 'bottom',renderer:()=>this.render}]
  attached(attachment:SeriesAttachedParameter){this.attachment=attachment}
  detached(){this.attachment=undefined}
  paneViews(){return this.views}
  autoscaleInfo(start:Logical,end:Logical){
    const current=this.bars.length-1
    if(!this.fit || !this.enabled.includes('liquidations') || current<0 || start>current+1 || end<current)return null
    const prices=nearbyLiquidations(this.book).map(level=>level.price)
    return prices.length?{priceRange:{minValue:Math.min(...prices),maxValue:Math.max(...prices)}}:null
  }
  update(book:DepthSnapshot|null, zones:StructureZone[], bars:readonly {start:number}[], interval:number, enabled:readonly LiquidityLayer[], fit:boolean){
    this.fit=fit
    this.book=book
    this.zones=zones
    this.bars=bars
    this.interval=interval
    this.enabled=enabled
    this.attachment?.requestUpdate()
  }
}
