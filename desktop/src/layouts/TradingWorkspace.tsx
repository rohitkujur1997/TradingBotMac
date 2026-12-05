import {useRef,useState,type PointerEvent,type ReactNode} from 'react'
import {usePreference} from '../app/AppShell'
import {ResizeHandle} from './ResizeHandle'
import {defaultPanelOrder,movePanel,normalizePanelOrder,type Panel} from './panelOrder'

type Side = Exclude<Panel,'chart'>
const panels = {
  watch:{label:'Watchlist',min:132,max:240},
  flow:{label:'Order flow',min:148,max:280},
  controls:{label:'Engine controls',min:200,max:420},
}
const initialWidths = {watch:154,flow:174,controls:228}

export function TradingWorkspace({terminal,chartOnly,activityOpen,activityHeight=175,onActivityResize,workspace="terminal",header,watch,chart,flow,controls,activity}:{
  terminal:boolean;chartOnly:boolean;activityOpen?:boolean;activityHeight?:number;onActivityResize?:(height:number)=>void;workspace?:"terminal"|"gold";
  header?:ReactNode;watch:ReactNode;chart:ReactNode;flow:ReactNode;controls:ReactNode;activity?:ReactNode;
}) {
  const gold=workspace==='gold'
  const prefix=gold?'binocular.gold.workspace':'binocular.workspace'
  const labels={watch:gold?'Sessions':panels.watch.label,flow:panels.flow.label,controls:gold?'Gold analysis':panels.controls.label}
  const [hidden,setHidden] = usePreference<Side[]>(prefix+'.hidden',[])
  const [widths,setWidths] = usePreference(prefix+'.widths',gold?{...initialWidths,watch:220,controls:320}:initialWidths)
  const [savedOrder,setOrder] = usePreference<Panel[]>(prefix+'.order',[...defaultPanelOrder])
  const drag = useRef<{id:Panel;pointer:number;x:number;y:number}|null>(null)
  const [dropTarget,setDropTarget] = useState<{id:Panel;after:boolean}|null>(null)
  const activityPanel = useRef<HTMLDivElement>(null)
  const order=normalizePanelOrder(savedOrder)
  const slots={watch,chart,flow,controls}

  function clearDrag() {
    drag.current=null
    setDropTarget(null)
  }

  function startDrag(event:PointerEvent,id:Panel) {
    if(event.button!==0)return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current={id,pointer:event.pointerId,x:event.clientX,y:event.clientY}
  }

  function getDropTarget(event:PointerEvent) {
    const start=drag.current
    if(start?.pointer!==event.pointerId||Math.hypot(event.clientX-start.x,event.clientY-start.y)<5)return null
    const column=document.elementFromPoint(event.clientX,event.clientY)?.closest<HTMLElement>('[data-workspace-panel]')
    const id=column?.dataset.workspacePanel as Panel|undefined
    if(!column||!id||id===start.id)return null
    const bounds=column.getBoundingClientRect()
    return {id,after:event.clientX>=bounds.left+bounds.width/2}
  }

  function renderPanel(id:Panel) {
    const isChart=id==='chart'
    const collapsed=!isChart&&(chartOnly||hidden.includes(id))
    const label=isChart?'Chart':labels[id]
    const direction=order.indexOf(id)<order.indexOf('chart')?1:-1
    const dropClass=dropTarget?.id===id?(dropTarget.after?' drop-after':' drop-before'):''
    return <section key={id} className={`workspace-column ${isChart?'workspace-chart':`workspace-side workspace-${id}`}${dropClass}`}
      hidden={collapsed} aria-label={label} data-workspace-panel={id}>
      {!chartOnly&&<div className="workspace-side-header" title={`Drag to move ${label}`}
        onPointerDown={event=>startDrag(event,id)} onPointerMove={event=>{
          const target=getDropTarget(event)
          setDropTarget(previous=>previous?.id===target?.id&&previous?.after===target?.after?previous:target)
        }} onPointerUp={event=>{
          const target=getDropTarget(event)
          if(drag.current&&target)setOrder(movePanel(order,drag.current.id,target.id,target.after))
          clearDrag()
        }} onLostPointerCapture={clearDrag}>
        <strong>{label}</strong><span aria-hidden>⠿</span>
      </div>}
      {isChart?chart:<div className="workspace-side-body">{slots[id]}</div>}
      {!isChart&&!collapsed&&<ResizeHandle axis="x" label={`Resize ${label}`}
        value={widths[id]??initialWidths[id]} min={panels[id].min} max={panels[id].max} direction={direction}
        onChange={value=>setWidths(previous=>({...previous,[id]:value}))}
        measure={()=>document.querySelector(`.workspace-${id}`)?.getBoundingClientRect().width}/>}
    </section>
  }

  const columns=order.map(id=>id==='chart'?'minmax(0,1fr)':
    chartOnly||hidden.includes(id)?null:`min(${widths[id]??initialWidths[id]}px,${id==='controls'?24:19}vw)`).filter(Boolean)
  return <div className={terminal?'trading-workspace':'strategy-workspace'}>
    {header}
    {terminal&&!chartOnly&&<div className="workspace-panels" role="group" aria-label="Workspace panels">
      {(Object.keys(panels) as Side[]).map(id=><button key={id} aria-pressed={!hidden.includes(id)}
        onClick={()=>setHidden(previous=>previous.includes(id)?previous.filter(item=>item!==id):[...previous,id])}>{labels[id]}</button>)}
    </div>}
    <div className="workspace-desk" style={terminal?{gridTemplateColumns:columns.join(' ')}:undefined}>
      {terminal?order.map(renderPanel):<>{chart}{controls}</>}
    </div>
    {activity&&<div ref={activityPanel} hidden={chartOnly} className={activityOpen?'workspace-activity open':'workspace-activity'}>
      {terminal&&!chartOnly&&activityOpen&&onActivityResize&&<ResizeHandle axis="y" label="Resize activity panel" value={activityHeight}
        min={100} max={370} direction={-1} onChange={onActivityResize}
        measure={()=>activityPanel.current?.querySelector('.blotter-body')?.getBoundingClientRect().height}/>}
      {activity}
    </div>}
  </div>
}
