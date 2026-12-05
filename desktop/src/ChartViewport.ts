import type {IChartApi, Time} from 'lightweight-charts'

export function chartViewport(chart: IChartApi, key: string) {
  const scale = chart.timeScale()
  let timer: number | undefined
  let active = false

  function save() {
    const range = scale.getVisibleRange()
    if (!range || typeof range.from !== 'number' || typeof range.to !== 'number') return
    try { localStorage.setItem(key, JSON.stringify(range)) } catch { /* Storage unavailable. */ }
  }

  function changed() {
    if (!active) return
    window.clearTimeout(timer)
    timer = window.setTimeout(save, 250)
  }

  scale.subscribeVisibleLogicalRangeChange(changed)
  return {
    restore() {
      active = true
      try {
        const range = JSON.parse(localStorage.getItem(key) ?? 'null') as {from: Time; to: Time} | null
        const available = scale.getVisibleRange()
        if (!range || typeof range.from !== 'number' || typeof range.to !== 'number' ||
          range.from >= range.to || !available || Number(available.to) < range.from) return false
        scale.setVisibleRange(range)
        return true
      } catch { return false }
    },
    close() {
      window.clearTimeout(timer)
      if (active) save()
      scale.unsubscribeVisibleLogicalRangeChange(changed)
    },
  }
}
