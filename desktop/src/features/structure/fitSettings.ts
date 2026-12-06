import {useSyncExternalStore} from 'react'

const storageKey='binocular.structural.fit'
const defaults={strength:3,major:480,minor:120,major_prominence:1.2,minor_prominence:.65,projection:24}
type FitSettings = typeof defaults
const listeners=new Set<()=>void>()
let settings:FitSettings=defaults
try {settings={...defaults,...JSON.parse(localStorage.getItem(storageKey)??'{}')}} catch {/* Storage unavailable. */}

function subscribe(listener:()=>void) {
  listeners.add(listener)
  return ()=>{listeners.delete(listener)}
}
function updateFit(changes:Partial<FitSettings>) {
  settings={...settings,...changes}
  try {localStorage.setItem(storageKey,JSON.stringify(settings))} catch {/* Storage unavailable. */}
  listeners.forEach(listener=>listener())
}

export function useStructuralFit(){
  const current=useSyncExternalStore(subscribe,()=>settings)
  const query=new URLSearchParams(Object.entries(current).map(([key,value])=>[key,String(value)])).toString()
  return {settings:current,query,updateFit}
}
