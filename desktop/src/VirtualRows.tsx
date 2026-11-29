import {useState,type ReactNode} from 'react'
import {tableWindow} from './uiModel'

export function VirtualRows<T>({rows,headers,render,label}:{rows:T[];headers:string[];
  render:(row:T,index:number)=>ReactNode;label:string}) {
  const [top,setTop]=useState(0)
  const visible=tableWindow(rows.length,top,300,36)
  return <div className="table-wrap virtual-rows" tabIndex={0} aria-label={label}
    onScroll={event=>setTop(event.currentTarget.scrollTop)}>
    <table aria-rowcount={rows.length+1}>
      <thead><tr>{headers.map(title=><th key={title} scope="col">{title}</th>)}</tr></thead>
      <tbody>
        {visible.top>0 && <tr aria-hidden><td colSpan={headers.length} style={{height:visible.top,padding:0,border:0}}/></tr>}
        {rows.slice(visible.start,visible.end).map((row,index)=>render(row,index+visible.start))}
        {visible.bottom>0 && <tr aria-hidden><td colSpan={headers.length} style={{height:visible.bottom,padding:0,border:0}}/></tr>}
      </tbody>
    </table>
  </div>
}
