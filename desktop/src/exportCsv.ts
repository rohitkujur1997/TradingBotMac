import {csvText} from './uiModel'

export function exportCsv(filename:string, rows:Record<string,unknown>[]) {
  if(!rows.length)return
  const url=URL.createObjectURL(new Blob([csvText(rows)],{type:'text/csv;charset=utf-8'}))
  const anchor=document.createElement('a')
  anchor.href=url
  anchor.download=filename
  anchor.click()
  window.setTimeout(()=>URL.revokeObjectURL(url),1000)
}
