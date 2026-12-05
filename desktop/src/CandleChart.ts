import {CandlestickSeries, HistogramSeries, type IChartApi, type UTCTimestamp} from 'lightweight-charts'

export function addCandles(chart: IChartApi, options: {pane?: number; precision?: number} = {}) {
  const {pane = 0, precision} = options
  return chart.addSeries(CandlestickSeries, {
    upColor:'#0ecb81', downColor:'#f6465d', borderVisible:false,
    wickUpColor:'#0ecb81', wickDownColor:'#f6465d',
    ...(precision===undefined ? {} : {priceFormat:{type:'price',precision,minMove:10**-precision}}),
  },pane)
}

export function addVolume(chart: IChartApi, pane?: number) {
  const volume=chart.addSeries(HistogramSeries,{priceFormat:{type:'volume'},priceLineVisible:false,
    lastValueVisible:false,...(pane===undefined?{priceScaleId:''}:{})},pane)
  if(pane===undefined)volume.priceScale().applyOptions({scaleMargins:{top:.8,bottom:0}})
  else chart.panes()[pane].setHeight(78)
  return volume
}

export function volumePoint(bar:{start:number;volume?:number;open:number;close:number}) {
  const time=Math.floor(bar.start/1000) as UTCTimestamp
  return bar.volume===undefined?{time}:{time,value:bar.volume,color:bar.close>=bar.open?'#318c7a':'#a74e65'}
}
