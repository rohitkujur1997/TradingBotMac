import {createChart, LineSeries, type UTCTimestamp} from 'lightweight-charts'
import {useEffect,useRef} from 'react'
import {display,score,ist,type HistoryPair} from './data'

export function ProgressChart({rows,metric='conditions'}:{rows:HistoryPair[];metric?:'conditions'|'price'}) {
  const isPrice=metric==='price'
  const host=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    if(!host.current||rows.length<2)return
    const chart=createChart(host.current,{
      autoSize:true,height:185,
      layout:{background:{color:'#0b0e11'},textColor:'#929aa5',fontSize:11},
      grid:{horzLines:{color:'#252b33'},vertLines:{color:'#252b33'}},
      timeScale:{timeVisible:true,secondsVisible:false,borderColor:'#252b33',tickMarkFormatter:(time:number)=>new Date(time*1000)
        .toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit'})},
      localization:{timeFormatter:(time:number)=>ist(time)},
    })
    const line=chart.addSeries(LineSeries,{
      color:isPrice?'#d8ae65':'#54cce6',lineWidth:2,priceFormat:{type:'custom',formatter:isPrice?display:(value:number)=>`${value.toFixed(0)}%`},
      ...(isPrice?{}:{autoscaleInfoProvider:()=>({priceRange:{minValue:0,maxValue:100}})}),
    })
    const data=new Map<number,{time:UTCTimestamp;value?:number}>()
    for(const pair of [...rows].reverse()){
      const time=Math.floor(pair.stamp/1e6) as UTCTimestamp
      const value=isPrice?pair.price:score(pair)
      data.set(time,value==null?{time}:{time,value})
    }
    line.setData([...data.values()])
    chart.timeScale().fitContent()
    return ()=>chart.remove()
  },[rows,isPrice])
  return rows.length<2?<p>Two or more observations are needed for this chart.</p>:
    <div aria-label={isPrice?'Historical observed price':'Historical percentage of conditions passed'} ref={host}/>
}
