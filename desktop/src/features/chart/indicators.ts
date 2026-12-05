type CandleClose = {start:number;close:number}

export function movingAverage(bars:readonly CandleClose[],period:number,exponential:boolean) {
  if(!Number.isInteger(period)||period<2)return []
  let sum=0
  let last=0
  const weight=2/(period+1)
  const result:{start:number;value:number}[]=[]
  for(const [index,bar] of bars.entries()){
    if(index<period)sum+=bar.close
    if(index<period-1)continue
    if(index===period-1)last=sum/period
    else if(exponential)last+=weight*(bar.close-last)
    else {
      sum+=bar.close-bars[index-period].close
      last=sum/period
    }
    result.push({start:bar.start,value:last})
  }
  return result
}
