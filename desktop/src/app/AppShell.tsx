import {useEffect, useRef, useState, type ReactNode} from 'react'

export const modules = [
  {name:'Terminal', pages:['Workspace','Watchlist','Liquidity map','Futures Margin']},
  {name:'Gold Intelligence', pages:['Unified Gold']},
  {name:'Bot Engines', pages:['Engines','Strategy']},
  {name:'Portfolio', pages:['Overview','Positions','Pending orders','Trade history','Signals','Rejected signals','Order history']},
  {name:'Research Studio', pages:['Replay']},
  {name:'Settings', pages:['Preferences','Connection','Execution limits','Notifications','Paper reset','System health','Risk calculator','System log']},
  {name:'Analyst Intelligence', pages:['Analyst Intelligence']},
]

const pageTitles: Record<string,string> = { 'Portfolio overview':'Accounts', Strategy:'Configuration', Positions:'Open positions', 'Trade history':'Closed trades',
  Preferences:'General', Connection:'Exchange', 'Execution limits':'Trading and risk',
  'Paper reset':'Data and storage','System health':'Diagnostics', 'Futures Margin':'Futures Margin & Liquidation', Workspace:'Trading Desk', Replay:'Replay' }

export function usePreference<T,>(key:string, fallback:T) {
  const [value,setValue] = useState<T>(()=>{
    try {const raw=localStorage.getItem(key); return raw===null?fallback:JSON.parse(raw) as T}
    catch {return fallback}
  })
  useEffect(()=>{try {localStorage.setItem(key,JSON.stringify(value))} catch {/* Storage may be disabled. */}},[key,value])
  return [value,setValue] as const
}

export function Tabs({items,selected,onChange,label}:{items:string[];selected:string;onChange:(value:string)=>void;label:string}) {
  return <div className="terminal-tabs" role="group" aria-label={label}>
    {items.map(item=><button key={item} aria-pressed={item===selected} onClick={()=>onChange(item)}>{pageTitles[item] ?? item}</button>)}
  </div>
}

export function Shell({page,navigate,status,children,instrument,trading=false,research=false}:{research?:boolean;trading?:boolean;instrument:ReactNode;page:string;navigate:(page:string)=>void;status:ReactNode;children:ReactNode}) {
  const [clock,setClock] = useState(Date.now)
  useEffect(()=>{
    const timer=window.setInterval(()=>setClock(Date.now()),1000)
    return ()=>window.clearInterval(timer)
  },[])
  const palette=useRef<HTMLDialogElement>(null)
  const [query,setQuery]=useState('')
  const available=modules
  const pages=available.flatMap(item=>item.pages.map(page=>({page,label:pageTitles[page]??page})))
    .filter(item=>item.label.toLowerCase().includes(query.toLowerCase()))
  function openPalette(){
    setQuery('')
    if(!palette.current?.open)palette.current?.showModal()
  }
  const current = modules.find(item=>item.pages.includes(page)) ?? modules[0]
  useEffect(()=>{
    function shortcut(event:KeyboardEvent) {
      if((event.metaKey||event.ctrlKey)&&!event.altKey&&event.key.toLowerCase()==='k'){
        event.preventDefault()
        openPalette()
        return
      }
      if(palette.current?.open)return
      if (!event.altKey || event.metaKey || event.ctrlKey || (event.target instanceof HTMLElement &&
        (['INPUT','SELECT','TEXTAREA'].includes(event.target.tagName) || event.target.isContentEditable))) return
      const item = modules[Number(event.code.replace('Digit',''))-1]
      if (item) {event.preventDefault();navigate(item.pages[0])}
    }
    window.addEventListener('keydown',shortcut)
    return ()=>window.removeEventListener('keydown',shortcut)
  },[navigate])
  return <main className={['terminal-shell','app-shell',research&&'research-theme'].filter(Boolean).join(' ')}>
    <div className="app-navigation">
      <div className="app-brand"><span aria-hidden>◈</span> BINOCULAR</div>
      <nav aria-label="Main navigation">{available.map((item,index)=><button key={item.name} title={`${item.name} · Option+${index+1}`}
        aria-current={current===item?'page':undefined} onClick={()=>navigate(item.pages[0])}>{item.name}</button>)}</nav>
      <div className="app-tools">{instrument}<button onClick={openPalette} title="Search pages (⌘K)">Search <kbd>⌘K</kbd></button>
        <button onClick={()=>navigate('Notifications')}>Notifications</button></div>
    </div>
    <section className="terminal-body app-body">
      <dialog ref={palette} className="page-palette" aria-labelledby="page-palette-title">
        <h2 id="page-palette-title">Find a page</h2>
        <label>Search pages <input autoFocus value={query} onChange={e=>setQuery(e.target.value)}
          onKeyDown={e=>{if(e.key==='Enter'&&pages.length){e.preventDefault();palette.current?.close();navigate(pages[0].page)}}}/></label>
        <div className="page-palette-results">{pages.map(item=><button key={item.page}
          onClick={()=>{palette.current?.close();navigate(item.page)}}>{item.label}</button>)}</div>
        {!pages.length&&<p role="status">No matching pages.</p>}
        <button onClick={()=>palette.current?.close()}>Close</button>
      </dialog>
      <div className={`content terminal-content ${trading?'terminal-active':''}`}>
        {!trading && current.pages.length>1 && <Tabs items={current.pages} selected={page} onChange={navigate} label={current.name}/>}
        {children}
      </div>
    </section>
    <footer className="terminal-status">{status}<time>{new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',timeStyle:'medium',hour12:false}).format(clock)} IST</time></footer>
  </main>
}
