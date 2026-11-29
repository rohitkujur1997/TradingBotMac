const istOffset = 330 * 60_000
export const istInput = (stamp:number) => new Date(stamp+istOffset).toISOString().slice(0,16)
export const istStamp = (value:string) => Date.parse(value+'+05:30')
export function candleRange(start:string,end:string,interval:string) {
  const width=Number(interval.slice(0,-1))*({m:60000,h:3600000,d:86400000}[interval.slice(-1)]||0)
  return {start:Math.ceil(istStamp(start)/width)*width,end:Math.floor(istStamp(end)/width)*width}
}
