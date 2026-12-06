import type {IChartApi} from 'lightweight-charts'
/** Candle chart positions follow observed bars. Missing time is compressed between them. */
export function timestampToLogical(bars:readonly {start:number}[],interval:number,stamp:number) {
  if(!bars.length||!Number.isFinite(stamp)||interval<=0)return null
  const last=bars.length-1
  if(stamp<=bars[0].start)return (stamp-bars[0].start)/interval
  if(stamp>=bars[last].start)return last+(stamp-bars[last].start)/interval
  let lower=0,upper=last
  while(upper-lower>1){
    const mid=(lower+upper)>>>1
    if(bars[mid].start<=stamp)lower=mid
    else upper=mid
  }
  return lower+(stamp-bars[lower].start)/(bars[upper].start-bars[lower].start)
}

export function channelPrice(channel:{start:number;interval:number;slope:number;lower:number;upper:number},stamp:number,fraction:number) {
  return channel.lower+(channel.upper-channel.lower)*fraction+channel.slope*(stamp-channel.start)/channel.interval
}

export function focusScenarioHorizon(chart:IChartApi|null,bars:readonly {start:number}[],interval:number,horizon:number) {
  if(!chart)return
  const projected=timestampToLogical(bars,interval,horizon)
  const scale=chart.timeScale()
  const visible=scale.getVisibleLogicalRange()
  if(projected==null||visible==null)return
  const to=projected+3
  const width=Math.max(visible.to-visible.from,48)
  scale.setVisibleLogicalRange({from:Math.max(0,to-width),to})
}
