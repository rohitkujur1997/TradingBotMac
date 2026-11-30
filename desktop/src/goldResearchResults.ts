export function trainingRanks(rows:ReadonlyArray<{id:number;train:{net:number}}>) {
  const ranked=[...rows].sort((a,b)=>b.train.net-a.train.net)
  const ranks=new Map<number,number>()
  let rank=0
  ranked.forEach((row,index)=>{
    if(index===0||row.train.net!==ranked[index-1].train.net)rank=index+1
    ranks.set(row.id,rank)
  })
  return ranks
}

export function leaderboardPage<T>(rows:readonly T[], requestedPage:number, pageSize:number) {
  const count=Math.max(1,Math.ceil(rows.length/pageSize))
  const page=Math.max(1,Math.min(requestedPage,count))
  const offset=(page-1)*pageSize
  return {count,page,first:rows.length?offset+1:0,last:Math.min(offset+pageSize,rows.length),
    rows:rows.slice(offset,offset+pageSize)}
}

type ParameterValue = string|number|boolean|null

export function resultParameters(config:Record<string,unknown>|undefined,
  filters:Record<string,boolean>, parameters?:Record<string,ParameterValue>) {
  const overrides={...parameters,...filters}
  const baseline=Object.entries(config??{}).filter(([key,value])=>!(key in overrides)
    && (value===null||typeof value==='string'||typeof value==='number'||typeof value==='boolean'))
  return {overrides:Object.entries(overrides),baseline}
}

export const GOLD_SEARCH_LIMIT=512

export function validGoldSearchBudget(value:number) {
  return Number.isInteger(value)&&value>=1&&value<=GOLD_SEARCH_LIMIT
}
