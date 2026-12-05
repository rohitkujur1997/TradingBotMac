export const defaultPanelOrder = ['watch','chart','flow','controls'] as const
export type Panel = typeof defaultPanelOrder[number]

export function normalizePanelOrder(saved:unknown):Panel[] {
  if(!Array.isArray(saved))return [...defaultPanelOrder]
  return [...new Set([...saved.filter((id):id is Panel=>defaultPanelOrder.includes(id)),...defaultPanelOrder])]
}

export function movePanel(order:Panel[],source:Panel,target:Panel,after:boolean) {
  if(source===target)return order
  const next=order.filter(id=>id!==source)
  const index=next.indexOf(target)+(after?1:0)
  next.splice(index,0,source)
  return next
}
