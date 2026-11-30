import {useEffect,useState} from 'react'

type Group = {session:string;family:string;net:number;closed?:number;wins:number;losses:number;
  entries:number;candidates:number;confirmed:number;rejected:number;expired?:number;gross:number;fees:number;
  long_net?:number;short_net?:number;funding?:number;spread?:number;slippage?:number;longs?:number;shorts?:number;breakeven?:number;
  tp?:number;sl?:number;early?:number;profit_factor:number|null;expectancy:number|null;realized_r:number|null;
  max_drawdown:number|null;realized_curve?:{time:number;net:number}[]}

const sessions=['Sydney','Tokyo','London','New York']
const tone=(net:number)=>net>0?'green':net<0?'red':undefined
const amount=(value:number)=>value.toFixed(2)
const sum=(rows:Group[],key:'net'|'wins'|'closed'|'entries')=>rows.reduce((total,row)=>total+(row[key]??(key==='closed'?row.wins+row.losses:0)),0)

export function GoldPerformance({groups,net}:{groups:Group[];net?:number}) {
  const [session,setSession]=useState('all')
  const [family,setFamily]=useState('all')
  const visible=groups.filter(row=>(session==='all'||row.session===session)&&(family==='all'||row.family===family))
  const bars=sessions.map(name=>({name,rows:visible.filter(row=>row.session===name)})).filter(item=>item.rows.length)
  const max=Math.max(1,...bars.map(item=>Math.abs(sum(item.rows,'net'))))
  const series=visible.filter(row=>row.realized_curve?.length)
  const points=series.flatMap(row=>row.realized_curve??[])
  const times=points.map(point=>point.time)
  const first=Math.min(...times), last=Math.max(...times)
  const min=Math.min(0,...points.map(point=>point.net)), high=Math.max(0,...points.map(point=>point.net))
  const colors=['#2dd4bf','#fbbf24','#60a5fa','#a78bfa']
  const cells=['candidates','confirmed','rejected','expired','entries','closed','longs','shorts','wins','losses','breakeven','tp','sl','early','gross','fees','funding','spread','slippage','profit_factor','expectancy','realized_r','max_drawdown','long_net','short_net'] as const
  return <section className="research-card gold-performance">
    <div className="research-section-header"><h2>Session performance</h2>
      <div className="research-table-actions">
        <label>Session <select value={session} onChange={e=>setSession(e.target.value)}><option value="all">All sessions</option>
          {sessions.map(name=><option key={name}>{name}</option>)}</select></label>
        <label>Setup <select value={family} onChange={e=>setFamily(e.target.value)}><option value="all">Both</option>
          <option value="breakout">Breakout</option><option value="reversal">Reversal</option></select></label>
      </div>
    </div>
    <div className="gold-performance-cards">{bars.map(({name,rows})=>{
      const pnl=sum(rows,'net'), closed=sum(rows,'closed')
      return <div key={name}><h3>{name}</h3><strong className={tone(pnl)}>{amount(pnl)} USDT</strong>
        <p>{closed?((sum(rows,'wins')/closed)*100).toFixed(1)+'% win rate':'— win rate'} · {sum(rows,'entries')} entries</p></div>
    })}</div>
    <h3>Net profit by session</h3>
    {bars.map(({name,rows})=>{
      const pnl=sum(rows,'net')
      return <div className="research-bar session-performance-bar" key={name}><span>{name}</span><div><i className={pnl<0?'negative':''}
        style={{width:50*Math.abs(pnl)/max+'%'}}/></div><strong className={tone(pnl)}>{amount(pnl)}</strong></div>
    })}
    <div className="table-wrap"><table><thead><tr><th>Session</th><th>Breakout</th><th>Reversal</th><th>Net P&amp;L</th></tr></thead>
      <tbody>{[...bars].sort((a,b)=>sum(b.rows,'net')-sum(a.rows,'net')).map(({name,rows})=><tr key={name}><td>{name}</td>
        {['breakout','reversal'].map(key=>{
          const row=rows.find(item=>item.family===key)
          return <td key={key} className={row?tone(row.net):undefined}>{row?amount(row.net):'—'}</td>
        })}<td className={tone(sum(rows,'net'))}>{amount(sum(rows,'net'))}</td></tr>)}</tbody></table></div>
    {!!points.length&&<details><summary>Session realized P&amp;L curves</summary>
      <svg viewBox="0 0 760 165" className="research-equity" role="img" aria-label="Realized P&L by session and setup">
        {series.map(row=>{
          const color=colors[sessions.indexOf(row.session)]
          return <polyline key={row.session+row.family} fill="none" stroke={color} strokeWidth="2"
            strokeDasharray={row.family==='reversal'?'6 4':undefined}
            points={row.realized_curve?.map(point=>`${35+700*(point.time-first)/Math.max(1,last-first)},${150-130*(point.net-min)/Math.max(.01,high-min)}`).join(' ')}/>
        })}
        <text x="0" y="18">{amount(high)}</text><text x="0" y="155">{amount(min)}</text>
      </svg><p>Dashed lines are reversals. Solid lines are breakouts. Each series shows attributed realized P&amp;L.</p>
      <div className="research-legend">{sessions.map((name,index)=><span key={name} style={{color:colors[index]}}>{name}</span>)}</div>
    </details>}
    {net!=null&&<p>Attributed realized P&amp;L {amount(sum(groups,'net'))} USDT · Unattributed {amount(net-sum(groups,'net'))} USDT. Open-position unrealized P&amp;L is excluded.</p>}
    <details><summary>Trade and cost metrics</summary><p>Session drawdown uses attributed realized P&amp;L. Spread and slippage are already reflected in fills.</p>
      <div className="table-wrap"><table><thead><tr><th>Session</th><th>Setup</th>{cells.map(key=>
        <th key={key}>{key==='max_drawdown'?'Realized drawdown':key.replaceAll('_',' ')}</th>)}</tr></thead>
        <tbody>{visible.map(row=><tr key={row.session+row.family}><td>{row.session}</td><td>{row.family}</td>
          {cells.map(key=><td key={key}>{row[key]==null?'—':Number.isInteger(row[key])?row[key]:amount(row[key])}</td>)}</tr>)}</tbody></table></div>
    </details>
  </section>
}

export function GoldPaperPerformance({request}:{request:<T>(path:string)=>Promise<T>}) {
  const [data,setData]=useState<{groups:Group[];net:number}>()
  const [error,setError]=useState('')
  useEffect(()=>{let active=true
    void request<{groups:Group[];net:number}>('gold/unified/performance').then(value=>{if(active)setData(value)})
      .catch(error=>{if(active)setError(String(error))})
    return ()=>{active=false}
  },[request])
  return error?<p role="alert">{error}</p>:data?<GoldPerformance {...data}/>:<p role="status">Loading session performance…</p>
}

export type GoldPerformanceGroup = Group
