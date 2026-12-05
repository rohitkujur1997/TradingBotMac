import {useRef} from 'react'

export function ResizeHandle({axis,label,value,min,max,direction,onChange,measure}:{
  axis:'x'|'y';label:string;value:number;min:number;max:number;direction:1|-1;
  onChange:(value:number)=>void;measure?:()=>number|undefined;
}) {
  const drag=useRef<{id:number;coordinate:number;size:number}|null>(null)
  const clamp=(size:number)=>Math.max(min,Math.min(max,Math.round(size)))
  const coordinate=(event:{clientX:number;clientY:number})=>axis==='x'?event.clientX:event.clientY
  return <div className={`workspace-resize workspace-resize-${axis} ${direction===1?'at-end':'at-start'}`}
    role="separator" aria-label={label} aria-orientation={axis==='x'?'vertical':'horizontal'}
    aria-valuemin={min} aria-valuemax={max} aria-valuenow={value} tabIndex={0}
    onPointerDown={event=>{
      if(event.button!==0)return
      event.preventDefault()
      event.currentTarget.focus()
      event.currentTarget.setPointerCapture(event.pointerId)
      drag.current={id:event.pointerId,coordinate:coordinate(event),size:measure?.()||value}
    }}
    onPointerMove={event=>{
      const start=drag.current
      if(start?.id===event.pointerId)onChange(clamp(start.size+direction*(coordinate(event)-start.coordinate)))
    }}
    onLostPointerCapture={()=>{drag.current=null}}
    onKeyDown={event=>{
      const positive=axis==='x'?'ArrowRight':'ArrowDown'
      const negative=axis==='x'?'ArrowLeft':'ArrowUp'
      if(event.key!==positive&&event.key!==negative)return
      event.preventDefault()
      onChange(clamp(value+direction*(event.key===positive?8:-8)))
    }}/>
}
