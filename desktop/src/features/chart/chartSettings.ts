export const overlays = [
  {key:'ema_fast', label:'Fast EMA', color:'#54cce6'},
  {key:'ema_slow', label:'Slow EMA', color:'#e8b162'},
  {key:'ema_major', label:'Major EMA', color:'#718bfc'},
  {key:'vwap', label:'VWAP', color:'#c783fa'},
  {key:'previous_daily_close', label:'Previous daily close', color:'#a0adbd'},
  {key:'support', label:'Support', color:'#58deb7'},
  {key:'resistance', label:'Resistance', color:'#fa7187'},
] as const
const intervalUnits: Record<string, number> = {m: 60_000, h: 3_600_000, d: 86_400_000, w: 604_800_000}
export const intervalMs = (interval: string) => Number(interval.slice(0, -1)) * intervalUnits[interval.slice(-1)]

export const terminalTimeframes = ['1m','3m','5m','15m','30m','1h','2h','4h','6h','12h','1d','1w']
