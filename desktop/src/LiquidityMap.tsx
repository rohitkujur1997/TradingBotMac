import {useEffect, useRef, useState} from 'react'

type Level = [number, number]
type Book = {time:number; bids:Level[]; asks:Level[]}
type Zone = {price:number; side:'high'|'low'; confirmed:number; swept:number|null; touches:number}
type Liquidation = {price:number; side:'long'|'short'; weight:number}
type Snapshot = {status:string; updated:number|null; mark:number|null; book:Book[];
  model_version?:string; observed_trades?:number; model?:{leverage_weights:Record<string,number>;maintenance_pct:number;half_life_seconds:number};
  walls:{bids?:Level; asks?:Level}; bid_share:number|null; liquidations:Liquidation[];
  liquidation_history?:{time:number;levels:Liquidation[]}[]}
type Bar = {start:number; interval:number; open:number; close:number; high:number; low:number}
type Context = {candles:Bar[]; zones:Zone[]; previous_day?:Level|null;metadata?:{open_interest:string|null;funding:string|null}}
type Layer = 'book'|'liquidations'|'structure'
const labels: Record<Layer,string> = {book:'Order book', liquidations:'Estimated liquidations', structure:'Market structure'}
const palette = {book:'#4bd4eb', liquidations:'#f3a958', structure:'#a888ff'}
const format = (value:number|null|undefined) => value == null ? '—' : value.toLocaleString(undefined,{maximumSignificantDigits:8})
const clock = (stamp:number) => new Date(stamp).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})
const candleIntervals = ['1m','5m','15m','30m','1h','4h']
const initialLayers = {book:true, liquidations:true, structure:true}

function Heatmap({feed, history, enabled, range, minutes, offset, onPan}:{
  feed:Snapshot|null; history:Context|null; enabled:Record<Layer,boolean>; range:number; minutes:number; offset:number; onPan:(minutes:number)=>void
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const drag = useRef<{x:number;offset:number}|null>(null)
  const [pointer,setPointer] = useState<{x:number;y:number}|null>(null)
  const candles = history?.candles ?? []
  const book = feed?.book ?? []
  const zones = history?.zones ?? []
  const model = feed?.liquidation_history ?? []
  const mark = feed?.mark ?? candles.at(-1)?.close ?? null
  const anchor = feed?.updated ?? (candles.length ? candles[candles.length-1].start+candles[candles.length-1].interval : null)
  const end = anchor == null ? null : anchor - offset*60_000
  const start = end == null ? null : end - minutes*60_000
  const low = mark == null ? 0 : mark * (1 - range/100)
  const high = mark == null ? 0 : mark * (1 + range/100)
  const geometry = (width:number,height:number) => ({left:12, right:Math.max(13,width-96), top:15, bottom:height-31})
  const hover = pointer && start != null && end != null && canvas.current ? (() => {
    const bounds = canvas.current
    const {left,right,top,bottom} = geometry(bounds.clientWidth,bounds.clientHeight)
    if (pointer.x < left || pointer.x > right || pointer.y < top || pointer.y > bottom) return null
    const price = high - (pointer.y-top)/(bottom-top)*(high-low)
    const stamp = start + (pointer.x-left)/(right-left)*(end-start)
    const index = book.findIndex(snapshot=>snapshot.time>stamp)
    const frame = book.at(index < 0 ? -1 : index-1)
    const volume = (side:Level[]) => side.reduce((total,[level,amount])=>
      total + (Math.abs(level-price) <= (high-low)/130 ? level * amount : 0), 0)
    return {price,stamp, bid:frame && Math.abs(frame.time-stamp)<4000 ? volume(frame.bids) : null,
      ask:frame && Math.abs(frame.time-stamp)<4000 ? volume(frame.asks) : null}
  })() : null

  useEffect(()=>{
    const element = canvas.current
    if (!element || start == null || end == null || mark == null) return
    function draw() {
      if (!element || start == null || end == null || mark == null) return
      const {width,height} = element.getBoundingClientRect()
      const ctx = element.getContext('2d')
      if (!ctx || !width || !height) return
      const scale = window.devicePixelRatio || 1
      element.width = width*scale
      element.height = height*scale
      ctx.scale(scale,scale)
      const {left,right,top,bottom} = geometry(width,height)
      const x = (stamp:number) => left+(stamp-start)/(end-start)*(right-left)
      const y = (price:number) => bottom-(price-low)/(high-low)*(bottom-top)
      ctx.fillStyle='#0c1423'
      ctx.fillRect(0,0,width,height)
      ctx.save()
      ctx.beginPath()
      ctx.rect(left,top,right-left,bottom-top)
      ctx.clip()
      if (enabled.liquidations) {
        const visible=model.filter(frame=>frame.time>=start-5000 && frame.time<=end)
        const peak=Math.max(1,...visible.flatMap(frame=>frame.levels.map(zone=>zone.weight)))
        for(const frame of visible){
          for(const zone of frame.levels){
            const intensity=Math.sqrt(zone.weight/peak)
            ctx.fillStyle=`rgba(245,159,66,${.12+.68*intensity})`
            ctx.fillRect(x(frame.time),y(zone.price)-2,Math.max(2,x(frame.time+5000)-x(frame.time)),4)
          }
        }
      }
      if (enabled.book) {
        const visible=book.filter(frame=>frame.time>=start-2500 && frame.time<=end+2500)
        const step=(high-low)/135
        for (const frame of visible) {
          for (const [side,tone] of [[frame.bids,'41,203,224'],[frame.asks,'255,94,141']] as const) {
            const bins=new Map<number,number>()
            for (const [price,amount] of side) {
              if(price<low||price>high)continue
              const bin=Math.round((price-low)/step)
              bins.set(bin,(bins.get(bin)??0)+price*amount)
            }
            for (const [bin,notional] of bins) {
              const intensity=Math.min(1,Math.max(0,(Math.log10(Math.max(1,notional))-1)/6))
              ctx.fillStyle=`rgba(${tone},${.10+.84*intensity})`
              ctx.fillRect(x(frame.time-1000),y(low+bin*step)-1.5,Math.max(1,x(frame.time+1000)-x(frame.time-1000)),3)
            }
          }
        }
      }
      if (enabled.structure) {
        ctx.setLineDash([5,4])
        for (const zone of zones) {
          if (zone.swept != null && zone.swept < start) continue
          ctx.strokeStyle = zone.swept ? '#805ea9' : palette.structure
          ctx.lineWidth=zone.touches > 1 ? 2 : 1
          ctx.beginPath(); ctx.moveTo(x(zone.confirmed),y(zone.price))
          ctx.lineTo(x(zone.swept ?? end),y(zone.price)); ctx.stroke()
          if (zone.swept) {
            ctx.fillStyle=palette.structure; ctx.beginPath()
            ctx.arc(x(zone.swept),y(zone.price),3,0,Math.PI*2); ctx.fill()
          }
        }
        ctx.setLineDash([])
      }
      for (const bar of candles) {
        if (bar.start+bar.interval < start) continue
        const middle=x(bar.start+bar.interval/2)
        const body=Math.max(2,Math.min(15,(x(bar.start+bar.interval)-x(bar.start))*.55))
        const color=bar.close>=bar.open ? '#5ae2aa' : '#ff8093'
        ctx.strokeStyle=color; ctx.fillStyle=color; ctx.lineWidth=1
        ctx.beginPath(); ctx.moveTo(middle,y(bar.high)); ctx.lineTo(middle,y(bar.low)); ctx.stroke()
        ctx.fillRect(middle-body/2,Math.min(y(bar.open),y(bar.close)),body,Math.max(2,Math.abs(y(bar.close)-y(bar.open))))
      }
      ctx.strokeStyle='#d4def0'; ctx.setLineDash([3,5])
      ctx.beginPath();ctx.moveTo(left,y(mark));ctx.lineTo(right,y(mark));ctx.stroke()
      ctx.restore()
      ctx.font='11px system-ui'
      ctx.fillStyle='#aab8cc'
      for(let i=0;i<=5;i++) {
        const price=low+(high-low)*i/5
        ctx.fillText(format(price),right+8,y(price)+4)
      }
      for(let i=0;i<5;i++) {
        const stamp=start+(end-start)*i/4
        ctx.fillText(clock(stamp),Math.max(left,x(stamp)-24),height-10)
      }
      ctx.fillStyle='#c9f4e7';ctx.fillText(format(mark),right+8,y(mark)+4)
    }
    const observer = new ResizeObserver(draw)
    observer.observe(element)
    draw()
    return ()=>observer.disconnect()
  },[feed,history,enabled,low,high,mark,start,end,offset])

  return <div className="liquidity-canvas">
    <canvas aria-label="Liquidity heatmap across price and time. Drag to pan." ref={canvas}
      onPointerDown={event=>{drag.current={x:event.clientX,offset};event.currentTarget.setPointerCapture(event.pointerId)}}
      onPointerUp={()=>{drag.current=null}}
      onPointerCancel={()=>{drag.current=null}}
      onPointerMove={event=>{
        const bounds=event.currentTarget.getBoundingClientRect()
        if(drag.current) onPan(Math.min(10080-minutes,Math.max(0,drag.current.offset+(event.clientX-drag.current.x)*minutes/Math.max(1,bounds.width-108))))
        setPointer({x:event.clientX-bounds.left,y:event.clientY-bounds.top})
      }}
      onPointerLeave={()=>setPointer(null)}/>
    {hover && pointer && <><i className="liquidity-crosshair vertical" style={{left:pointer.x}}/><i className="liquidity-crosshair horizontal" style={{top:pointer.y}}/></>}
    {mark===null && <div className="liquidity-loading">Waiting for BingX market data</div>}
    {hover && <div className="liquidity-inspect">
      {clock(hover.stamp)} · {format(hover.price)} USDT
      {enabled.book && hover.bid != null && <> · Nearby bids {format(hover.bid)} · asks {format(hover.ask)} USDT</>}
    </div>}
  </div>
}

export function LiquidityMap({symbols,initialSymbol,initialInterval,request}:{
  symbols:string[]; initialSymbol?:string; initialInterval?:string;
  request:<T>(path:string)=>Promise<T>
}) {
  const [selected,setSelected] = useState(initialSymbol ?? '')
  const [interval,setInterval] = useState(initialInterval && candleIntervals.includes(initialInterval) ? initialInterval : '1m')
  const [range,setRange] = useState(.75)
  const [offset,setOffset] = useState(0)
  const [minutes,setMinutes] = useState(12)
  const [enabled,setEnabled] = useState(initialLayers)
  const [feed,setFeed] = useState<Snapshot|null>(null)
  const [history,setHistory] = useState<Context|null>(null)
  const [feedError,setFeedError] = useState('')
  const [historyError,setHistoryError] = useState('')
  const symbol = symbols.includes(selected) ? selected : symbols[0]
  const [sort,setSort] = useState<'strength'|'distance'>('strength')

  useEffect(()=>{
    if (!symbol) return
    setFeed(null)
    let alive=true
    let timer:number
    async function update() {
      try {const result=await request<Snapshot>(`liquidity/${symbol}?minutes=${Math.min(10080,minutes+Math.ceil(offset/60)*60)}`); if(alive){setFeed(result);setFeedError('')}}
      catch(error){if(alive)setFeedError(error instanceof Error ? error.message : 'Depth feed unavailable')}
      if(alive) timer=window.setTimeout(update,2000)
    }
    void update()
    return ()=>{alive=false;window.clearTimeout(timer)}
  },[symbol,request,minutes,Math.ceil(offset/60)])

  useEffect(()=>{
    if (!symbol) return
    setHistory(null)
    let alive=true
    let timer:number
    async function update() {
      try {const result=await request<Context>(`liquidity/${symbol}/${interval}/structure`);if(alive){setHistory(result);setHistoryError('')}}
      catch(error){if(alive)setHistoryError(error instanceof Error ? error.message : 'Candle history unavailable')}
      if(alive) timer=window.setTimeout(update,30_000)
    }
    void update()
    return ()=>{alive=false;window.clearTimeout(timer)}
  },[symbol,interval,request])

  const bookShare=feed?.bid_share
  const closest = (side:'high'|'low') => history?.zones.filter(zone=>zone.side===side && !zone.swept)
    .filter(zone=>feed?.mark==null || (side==='high' ? zone.price>=feed.mark : zone.price<=feed.mark))
    .sort((a,b)=>side==='high'?a.price-b.price:b.price-a.price)[0]?.price
  const clusters = feed?.liquidations.slice() ?? []
  if (sort==='distance' && feed?.mark != null) {
    const mark=feed.mark
    clusters.sort((a,b)=>Math.abs(a.price-mark)-Math.abs(b.price-mark))
  }
  return <div className="liquidity-page">
    <section className="panel">
      <div className="panel-title"><div><h2>{symbol ?? 'Liquidity map'}</h2><p>BingX USDT perpetuals · Public market streams</p></div>
        <span>{feedError ? 'Unavailable' : feed?.status ?? 'Connecting'}{feed?.updated ? ` · ${clock(feed.updated)}` : ''}</span></div>
      <div className="liquidity-controls">
        <label>Contract<select value={symbol ?? ''} onChange={e=>setSelected(e.target.value)}>{symbols.map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Candles<select value={interval} onChange={e=>setInterval(e.target.value)}>{candleIntervals.map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Time window<select value={minutes} onChange={e=>setMinutes(Number(e.target.value))}>{[4,12,60,240,1440,10080].map(value=><option value={value} key={value}>{value<60?`${value} min`:`${value/60} hr`}</option>)}</select></label>
        <label>Price range<select value={range} onChange={e=>setRange(Number(e.target.value))}>{[.15,.35,.75,1.5,3,6,12].map(value=><option value={value} key={value}>±{value}%</option>)}</select></label>
      </div>
      <div className="chart-tools" role="group" aria-label="Liquidity layers">
        {(Object.keys(labels) as Layer[]).map(key=><button key={key} aria-pressed={enabled[key]}
          onClick={()=>setEnabled({...enabled,[key]:!enabled[key]})}><i style={{background:palette[key]}}/>{labels[key]}</button>)}
      </div>
      {(feedError || historyError) && <p className="metric-scope" role="alert">{[feedError,historyError].filter(Boolean).join(' · ')}</p>}
      <div className="watch-actions liquidity-navigation">
        <button onClick={()=>setOffset(Math.min(10080-minutes,offset+minutes))}>Back {minutes} min</button>
        <button disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-minutes))}>Forward</button>
        <button disabled={offset===0} onClick={()=>setOffset(0)}>Return to live</button>
        {offset>0 && <span>{Math.round(offset)} min behind live</span>}
      </div>
      <Heatmap feed={feed} history={history} enabled={enabled} range={range} minutes={minutes} offset={offset} onPan={setOffset}/>
      <p className="metric-scope">Cyan bids · pink asks · amber estimated liquidations · violet confirmed pivots. Depth intensity uses a fixed logarithmic USDT scale. Enable background recording in Settings → Preferences to retain depth while you work elsewhere.</p>
    </section>
    <div className="tiles">
      <article>Visible bid / ask share<strong>{bookShare == null?'—':`${Math.round(bookShare*100)}% / ${100-Math.round(bookShare*100)}%`}</strong></article>
      <article>Strongest bid / ask wall<strong>{format(feed?.walls.bids?.[0])} / {format(feed?.walls.asks?.[0])}</strong></article>
      <article>Nearest unswept upper level<strong>{format(closest('high'))}</strong></article>
      <article>Nearest unswept lower level<strong>{format(closest('low'))}</strong></article>
    </div>
    <div className="liquidity-details">
      <section className="panel settings"><h2>Estimated liquidation clusters</h2>
        <p>Trade direction is a proxy for position direction. {feed?.model ? `Assumed maintenance margin ${feed.model.maintenance_pct}% · activity half-life ${feed.model.half_life_seconds}s · ${feed.observed_trades ?? 0} buffered trades.` : 'Waiting for model settings.'}</p>
        <label>Sort <select value={sort} onChange={e=>setSort(e.target.value==='distance'?'distance':'strength')}><option value="strength">Model weight</option><option value="distance">Nearest to mark</option></select></label>
        {clusters.length ? <table><thead><tr><th>Projected price</th><th>Scenario</th><th>Activity weight</th></tr></thead><tbody>{clusters.slice(0,8).map(zone=><tr key={zone.side+zone.price}><td>{format(zone.price)}</td><td>{zone.side}</td><td>{format(zone.weight)}</td></tr>)}</tbody></table> : <p>Waiting for fresh trade data.</p>}
      </section>
      <section className="panel settings"><h2>Market structure</h2>
        <dl className="levels"><div><dt>Previous day high</dt><dd>{format(history?.previous_day?.[0])}</dd></div>
          <div><dt>Previous day low</dt><dd>{format(history?.previous_day?.[1])}</dd></div>
          <div><dt>Open interest (base)</dt><dd>{history?.metadata?.open_interest??'—'}</dd></div>
          <div><dt>Funding rate</dt><dd>{history?.metadata?.funding==null?'—':`${format(Number(history.metadata.funding)*100)}%`}</dd></div></dl>
        {history?.zones.length ? <table><thead><tr><th>Level</th><th>Type</th><th>Touches</th><th>Sweep</th></tr></thead>
          <tbody>{history.zones.slice().reverse().slice(0,8).map(zone=><tr key={zone.side+zone.confirmed}><td>{format(zone.price)}</td><td>Swing {zone.side}</td>
            <td>{zone.touches}</td><td>{zone.swept ? clock(zone.swept) : '—'}</td></tr>)}</tbody></table> : <p>Waiting for confirmed pivots.</p>}
      </section>
    </div>
  </div>
}
