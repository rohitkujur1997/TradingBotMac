export type Bar = {start:number; interval:number; open:number; high:number; low:number; close:number; volume:number}
export type Funding = [number, number, number]
export type Ticket = {side:1|-1; kind:'Market'|'Limit'|'Stop'; price:number; stop:number; target:number;
  sizing:'Risk %'|'USDT'|'Base units'; size:number; leverage:number; mode:'Isolated'|'Cross'; reserve:number;
  maintenance:number; fee:number; slippage:number; spread:number; trailing:number; breakEven:number}
export type Position = {quantity:number; entry:number; stop:number; target:number; margin:number;
  liquidation:number; fillTime:number; initialRisk:number; initialDistance:number; isolatedFunding:number}
export type Execution = {time:number; kind:string; price?:number; pnl?:number}
export type Ledger = {side?:1|-1;balance:number; position?:Position; pending?:Ticket; events:Execution[]; peak:number;
  equity:number; dailyLoss:number; day:number; fees:number; funding:number; drawdown:number; utilization:number}
export type Action = {at:number; type:'Submit'|'Cancel'|'Close'|'Half'|'Adjust'; ticket?:Ticket; stop?:number; target?:number}

function liquidationPrice(side:1|-1, entry:number, collateral:number, quantity:number, maintenance:number, fee:number) {
  return Math.max(0,(entry-side*(collateral/quantity))/(1-side*(maintenance+fee)))
}

export function quote(t:Ticket, equity:number, entry:number, dailyLoss=0) {
  const adverse=(t.slippage+t.spread/2)/10000
  const fee=t.fee/10000
  const maintenance=t.maintenance/100
  const distance=(entry-t.stop)*t.side
  const riskUnit=distance+t.stop*adverse+(entry+t.stop)*fee
  const quantity=t.sizing==='Base units'?t.size:t.sizing==='USDT'?t.size/entry:
    equity*t.size/100/Math.max(riskUnit,1e-12)
  const notional=quantity*entry
  const margin=notional/t.leverage
  const entryFee=notional*fee
  const collateral=t.mode==='Isolated'?margin:equity-entryFee
  const liquidation=liquidationPrice(t.side,entry,collateral,quantity,maintenance,fee)
  const planned=quantity*riskUnit
  const reason=!Object.values(t).every(v=>typeof v!=='number'||Number.isFinite(v)) ||
    !(equity>0 && quantity>0 && entry>0 && t.stop>0 && t.target>0 && distance>0 &&
      (t.target-entry)*t.side>0 && t.leverage>=1 && t.reserve>=0 && t.reserve<100 &&
      maintenance>=0 && maintenance+fee<1 && t.fee>=0 && t.slippage>=0 && t.spread>=0)
    ? 'Invalid ticket or account values'
    : planned>equity*.01+1e-8 || dailyLoss+planned>equity*.01+1e-8 ? 'Planned risk exceeds the 1% limit'
    : margin+entryFee>equity*(1-t.reserve/100) ? 'Margin reserve would be breached'
    : (t.stop-liquidation)*t.side<distance*.1 ? 'Liquidation too close to protective stop' : ''
  return {quantity,notional,margin,liquidation,planned,reason,entryFee,
    maintenanceMargin:notional*maintenance,free:equity-margin-entryFee}
}

export function simulate(bars:Bar[], count:number, actions:Action[], initial:number, funding:Funding[]):Ledger {
  const state:Ledger={balance:initial,events:[],peak:initial,equity:initial,dailyLoss:0,day:-1,fees:0,funding:0,drawdown:0,utilization:0}
  let ticket:Ticket|undefined
  let nextAction=0
  let nextFunding=0
  function exit(bar:Bar, kind:string, raw:number, fraction=1) {
    const p=state.position!
    const t=ticket!
    const quantity=p.quantity*fraction
    const price=raw*(1-t.side*(t.slippage+t.spread/2)/10000)
    const fee=price*quantity*t.fee/10000
    const pnl=t.side*(price-p.entry)*quantity-fee
    state.balance+=pnl
    state.fees+=fee
    state.dailyLoss+=Math.max(0,-pnl)
    state.events.push({time:bar.start+bar.interval,kind,price,pnl})
    if (fraction===1) {state.position=undefined;state.side=undefined}
    else {p.quantity-=quantity;p.margin*=1-fraction;p.isolatedFunding*=1-fraction}
  }
  for (let index=0; index<Math.min(count,bars.length); index++) {
    const bar=bars[index]
    const day=Math.floor(bar.start/86400000)
    if (day!==state.day) {state.day=day;state.dailyLoss=0}
    let p=state.position
    while (nextFunding<funding.length && funding[nextFunding][0]<bar.start+bar.interval) {
      const [stamp,mark,rate]=funding[nextFunding++]
      if (p && ticket && p.fillTime<=stamp) {
        const pnl=-ticket.side*p.quantity*mark*rate
        state.balance+=pnl;state.funding+=pnl
        p.isolatedFunding+=pnl
        state.dailyLoss+=Math.max(0,-pnl)
        state.events.push({time:stamp,kind:'Funding',pnl})
      }
    }
    if (!p && state.pending && (index===0 || bars[index-1].start+bars[index-1].interval===bar.start)) {
      const t=state.pending
      const trigger=t.kind==='Market'?bar.open:t.price
      const fill=t.kind==='Market'||(t.kind==='Limit'?
        (t.side===1?bar.low<=trigger:bar.high>=trigger):(t.side===1?bar.high>=trigger:bar.low<=trigger))
      if (fill) {
        const raw=t.kind==='Stop'?(t.side===1?Math.max(trigger,bar.open):Math.min(trigger,bar.open)):trigger
        const entry=t.kind==='Limit'?raw:raw*(1+t.side*(t.slippage+t.spread/2)/10000)
        const q=quote(t,state.balance,entry,state.dailyLoss)
        state.pending=undefined
        if (q.reason || state.balance<state.peak*.95) state.events.push({time:bar.start+bar.interval,kind:q.reason||'Drawdown guard reached'})
        else {
          ticket=t
          state.side=t.side
          state.balance-=q.entryFee;state.fees+=q.entryFee;state.dailyLoss+=q.entryFee
          p=state.position={quantity:q.quantity,entry,stop:t.stop,target:t.target,margin:q.margin,
            liquidation:q.liquidation,fillTime:bar.start+bar.interval,initialRisk:q.planned,
            initialDistance:Math.abs(entry-t.stop),isolatedFunding:0}
          state.events.push({time:p.fillTime,kind:'Entry',price:entry,pnl:-q.entryFee})
        }
      }
    }
    if (p && ticket) {
      const t=ticket
      const collateral=t.mode==='Cross'?state.balance:p.margin+p.isolatedFunding
      p.liquidation=liquidationPrice(t.side,p.entry,collateral,p.quantity,t.maintenance/100,t.fee/10000)
      const crossed=(price:number)=>t.side===1?bar.low<=price:bar.high>=price
      const gapPrice=(price:number)=>t.side===1?Math.min(bar.open,price):Math.max(bar.open,price)
      const liqAtOpen=p.liquidation>0&&(bar.open-p.liquidation)*t.side<=0
      if (liqAtOpen) exit(bar,'Modeled liquidation',bar.open)
      else if (crossed(p.stop)) exit(bar,'Stop',gapPrice(p.stop))
      else if (p.liquidation>0&&crossed(p.liquidation)) exit(bar,'Modeled liquidation',gapPrice(p.liquidation))
      else if (p.fillTime<bar.start+bar.interval && (t.side===1?bar.high>=p.target:bar.low<=p.target))
        exit(bar,'Target',p.target)
      else {
        const favorable=(bar.close-p.entry)*t.side
        if (t.breakEven>0&&favorable>=p.initialDistance*t.breakEven)
          p.stop=t.side===1?Math.max(p.stop,p.entry):Math.min(p.stop,p.entry)
        if (t.trailing>0&&favorable>0)
          p.stop=t.side===1?Math.max(p.stop,bar.close-t.trailing):Math.min(p.stop,bar.close+t.trailing)
      }
    }
    while(nextAction<actions.length&&actions[nextAction].at===index+1) {
      const action=actions[nextAction++]
      if(action.type==='Submit'&&!state.position&&!state.pending) state.pending=action.ticket
      if(action.type==='Cancel') state.pending=undefined
      if(state.position&&ticket&&action.type==='Adjust') {
        const current=state.position
        const side=ticket.side
        const stop=action.stop??current.stop
        const target=action.target??current.target
        if(Number.isFinite(stop)&&Number.isFinite(target)&&stop>0&&target>0&&
          (bar.close-stop)*side>0&&(target-bar.close)*side>0&&(stop-current.stop)*side>=0) {
          current.stop=stop;current.target=target
          state.events.push({time:bar.start+bar.interval,kind:'Protection updated',price:stop})
        }
      }
      if(state.position&&(action.type==='Close'||action.type==='Half'))
        exit(bar,action.type==='Half'?'Partial exit':'Manual exit',bar.close,action.type==='Half'?.5:1)
    }
    state.equity=state.balance+(state.position&&ticket?
      ticket.side*(bar.close-state.position.entry)*state.position.quantity:0)
    state.peak=Math.max(state.peak,state.equity)
    state.drawdown=Math.max(state.drawdown,state.peak-state.equity)
    state.utilization=Math.max(state.utilization,state.equity>0?(state.position?.margin||0)/state.equity:0)
  }
  return state
}

/** A chart may display only closed, complete UTC buckets, including across gaps. */
export function completedBuckets(bars:Bar[], count:number, multiplier:number):Bar[] {
  if(multiplier===1)return bars.slice(0,count)
  const result:Bar[]=[]
  let group:Bar|null=null
  let collected=0
  for(let i=0;i<Math.min(count,bars.length);i++) {
    const bar=bars[i]
    const width=bar.interval*multiplier
    if(bar.start%width===0) {
      group={...bar,interval:width}
      collected=1
    } else if(group && bar.start===group.start+collected*bar.interval) {
      group.high=Math.max(group.high,bar.high)
      group.low=Math.min(group.low,bar.low)
      group.close=bar.close
      group.volume+=bar.volume
      collected++
    } else group=null
    if(group && collected===multiplier){result.push(group);group=null}
  }
  return result
}

export function scenarioStudy(bars:Bar[],count:number,actions:Action[],initial:number,funding:Funding[],cap:number) {
  return (['Isolated','Cross'] as const).flatMap(mode=>[50,60,70,80,90].flatMap(reserve=>
    [1,2,3,5,10,15,20,25].filter(leverage=>leverage<=cap).map(leverage=>{
      const plan=actions.map(action=>action.ticket?{...action,ticket:{...action.ticket,mode,reserve,leverage}}:action)
      const run=simulate(bars,count,plan,initial,funding)
      return {mode,reserve,leverage,net:run.equity-initial,drawdown:run.drawdown,utilization:run.utilization,
        liquidations:run.events.filter(event=>event.kind==='Modeled liquidation').length,
        shortfalls:run.events.filter(event=>event.kind==='Margin reserve would be breached').length,
        entries:run.events.filter(event=>event.kind==='Entry').length,
        worst:Math.min(0,...run.events.filter(event=>['Stop','Target','Partial exit','Manual exit','Modeled liquidation'].includes(event.kind)).map(event=>event.pnl||0)),
        fees:run.fees,funding:run.funding}
    })))
}
