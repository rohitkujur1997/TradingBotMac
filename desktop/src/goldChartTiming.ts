/** Gold chart time boundaries in UTC milliseconds. */
export function availableAt(event: {time:number;observed_at?:number}, clock:number) {
  return (event.observed_at??event.time)<=clock
}

export function profileBucketRange(available:number, validUntil:number, width:number) {
  return {start:Math.ceil(available/width)*width, stop:Math.ceil(validUntil/width)*width-width}
}

export function eventBucket(event:{time:number;kind:string;execution_type?:string}, width:number) {
  const offset=event.kind==='Entry'&&event.execution_type==='MARKET'?0:1
  return Math.floor((event.time-offset)/width)*width
}
