import {useEffect, useRef, useState, type ReactNode} from 'react'

export const modules = [
  {name:'Overview', icon:'◈', pages:['Overview']},
  {name:'Markets and Charts', icon:'▦', pages:['Workspace','Watchlist']},
  {name:'Binocular', icon:'⌁', pages:['Strategy']},
  {name:'Gold Asian', icon:'◑', pages:['Gold Asian']},
  {name:'Gold New York', icon:'◐', pages:['Gold New York']},
  {name:'Paper Portfolios', icon:'▤', pages:['Portfolio overview','Risk calculator']},
  {name:'Positions and History', icon:'≡', pages:['Positions','Open orders','Order history','Trade history','Legacy archive']},
  {name:'Backtesting', icon:'↗', pages:['Replay']},
  {name:'Liquidity Map', icon:'≋', pages:['Liquidity map']},
  {name:'Telegram and Settings', icon:'⚙', pages:['System health','Connection','Execution limits','Preferences','Notifications','Paper reset','System log']},
]

const pageTitles: Record<string,string> = { 'Portfolio overview':'Accounts', Strategy:'Configuration',
  Connection:'Exchange connection', Workspace:'Trading Desk', Replay:'Replay' }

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

export function Shell({page,goldWorkspace,navigate,status,children}:{page:string;goldWorkspace:boolean;navigate:(page:string)=>void;status:ReactNode;children:ReactNode}) {
  const [collapsed,setCollapsed] = usePreference('binocular.sidebar',false)
  const palette=useRef<HTMLDialogElement>(null)
  const [query,setQuery]=useState('')
  const inGold=goldWorkspace
  const available=modules.filter(item=>!inGold||item.name!=='Liquidity Map')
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
      if (item && (!inGold||item.name!=='Liquidity Map')) {event.preventDefault();navigate(item.pages[0])}
    }
    window.addEventListener('keydown',shortcut)
    return ()=>window.removeEventListener('keydown',shortcut)
  },[navigate,inGold])
  return <main className={collapsed?'terminal-shell collapsed':'terminal-shell'}>
    <aside className="terminal-sidebar">
      <button className="brand terminal-brand" onClick={()=>setCollapsed(!collapsed)} aria-label={collapsed?'Expand sidebar':'Collapse sidebar'} title={collapsed?'Expand sidebar':'Collapse sidebar'}><span>◈</span>{!collapsed && ' BINOCULAR'}</button>
      <nav aria-label="Main navigation">{available.map((item)=><button key={item.name} title={`${item.name} · Option+${modules.indexOf(item)+1}`}
        aria-label={item.name} aria-current={current===item?'page':undefined} className={current===item?'selected':''}
        onClick={()=>navigate(item.pages[0])}><span className="nav-icon" aria-hidden>{item.icon}</span>{!collapsed && item.name}</button>)}</nav>
    </aside>
    <section className="terminal-body">
      <div className="terminal-status">{status}<button onClick={openPalette}>Find page <kbd>⌘ K</kbd></button></div>
      <dialog ref={palette} className="page-palette" aria-labelledby="page-palette-title">
        <h2 id="page-palette-title">Find a page</h2>
        <label>Search pages <input autoFocus value={query} onChange={e=>setQuery(e.target.value)}
          onKeyDown={e=>{if(e.key==='Enter'&&pages.length){e.preventDefault();palette.current?.close();navigate(pages[0].page)}}}/></label>
        <div className="page-palette-results">{pages.map(item=><button key={item.page}
          onClick={()=>{palette.current?.close();navigate(item.page)}}>{item.label}</button>)}</div>
        {!pages.length&&<p role="status">No matching pages.</p>}
        <button onClick={()=>palette.current?.close()}>Close</button>
      </dialog>
      <div className="content terminal-content">
        <header className="terminal-heading"><h1>{current.name}</h1>{current.pages.length>1 && <Tabs items={current.pages} selected={page} onChange={navigate} label={current.name}/>}</header>
        {children}
      </div>
    </section>
  </main>
}
