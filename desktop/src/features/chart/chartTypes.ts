export type Signal = {time:number; side:number; price:number; stop:number; targets:number[]}
export type Bar = {event?:{state:string; signal:Signal; price:number}|null;
  rsi?:number|null; adx?:number|null; plus_di?:number|null; minus_di?:number|null; atr?:number|null;
  interval?:number; previous_daily_close?:number|null; expected_move?:number|null; support?:number|null; resistance?:number|null; start:number; open:number; high:number; low:number; close:number; volume?:number; ema_fast:number|null; ema_slow:number|null; ema_major:number|null; vwap:number|null}
export type ChartData = {series:Bar[]; active:Signal|null; preview:Bar|null; rejection?:{reason:string;time:number}}
