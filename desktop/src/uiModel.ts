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
