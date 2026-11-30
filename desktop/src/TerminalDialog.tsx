import {useEffect,useId,useRef,useState,type ReactNode} from 'react'

export function TerminalDialog({title,subtitle,children,footer,onClose,dirty=false}:{
  title:string;subtitle?:string;children:ReactNode;footer?:ReactNode;onClose:()=>void;dirty?:boolean
}) {
  const dialog=useRef<HTMLDialogElement>(null)
  const heading=useId()
  const [discard,setDiscard]=useState(false)
  useEffect(()=>{
    const element=dialog.current
    element?.showModal()
    return ()=>{if(element?.open)element.close()}
  },[])
  function close(){if(dirty)setDiscard(true);else onClose()}
  return <dialog ref={dialog} className="terminal-dialog" aria-labelledby={heading} onCancel={event=>{
    event.preventDefault()
    if(discard)setDiscard(false);else close()
  }}>
    <header><div><h2 id={heading}>{title}</h2>{subtitle&&<p>{subtitle}</p>}</div>
      <button aria-label="Close dialog" onClick={close}>×</button></header>
    <div className="terminal-dialog-body">{discard?<p role="alert">Discard your unsaved changes?</p>:children}</div>
    <footer>{discard?<><button autoFocus onClick={()=>setDiscard(false)}>Keep editing</button><button className="danger" onClick={onClose}>Discard changes</button></>
      :<><button onClick={close}>Cancel</button>{footer}</>}</footer>
  </dialog>
}
