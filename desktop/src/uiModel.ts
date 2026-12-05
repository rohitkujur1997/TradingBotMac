export const RESET_PHRASE='RESET PAPER'
export const canConfirmReset=(ticket:string|undefined,phrase:string,busy:boolean)=>
  Boolean(ticket) && phrase===RESET_PHRASE && !busy

export function tableWindow(length:number,scrollTop:number,height:number,rowHeight:number) {
  const start=Math.max(0,Math.min(length,Math.floor(scrollTop/rowHeight)-3))
  const end=Math.min(length,Math.max(start,Math.ceil((scrollTop+height)/rowHeight)+3))
  return {start,end,top:start*rowHeight,bottom:(length-end)*rowHeight}
}

export function csvText(rows:Record<string,unknown>[]) {
  if(!rows.length)return ''
  const columns=[...new Set(rows.flatMap(row=>Object.keys(row)))]
  const cell=(input:unknown)=>{
    const raw=input==null?'':typeof input==='object'?JSON.stringify(input):String(input)
    const value=typeof input==='string' && /^[=+\-@\t\r]/.test(raw) ? "'"+raw : raw
    return '"'+value.replaceAll('"','""')+'"'
  }
  return [columns.map(cell).join(','),...rows.map(row=>columns.map(key=>cell(row[key])).join(','))].join('\r\n')
}

export function paperQuoteEstimate(
  position:{symbol:string;side?:number;quantity:number;fill_price:number;fee_rate?:number},
  market:{symbol:string;quote:{time:number;bid:number;ask:number}|null;maxAge:number},
  now:number,
) {
  const {quote}=market
  if(!quote||position.symbol!==market.symbol||now-quote.time < -1000||now-quote.time > market.maxAge)return
  const {side,quantity,fill_price,fee_rate}=position
  if(side!==1&&side!==-1)return
  const price=side===1?quote.bid:quote.ask
  const pnl=fee_rate===undefined?undefined:quantity*(side*(price-fill_price)-fee_rate*(price+fill_price))
  return {price,pnl}
}
