import type { S } from './client'
export type Point = { x: number; y: number }
export function toImage(p: Point, origin: Point, scale: number) {
  return { x: (p.x - origin.x) / scale, y: (p.y - origin.y) / scale }
}
export function clamp([x, y, w, h]: number[], width: number, height: number) {
  w = Math.min(width, Math.max(1, Math.round(w)))
  h = Math.min(height, Math.max(1, Math.round(h)))
  return [
    Math.max(0, Math.min(width - w, Math.round(x))),
    Math.max(0, Math.min(height - h, Math.round(y))),
    w,
    h,
  ]
}
export function history<T>(current: T) {
  return { past: [] as T[], current, future: [] as T[] }
}
export type History<T> = ReturnType<typeof history<T>>
export function edit<T>(h: History<T>, current: T) {
  return { ...history(current), past: [...h.past.slice(-99), h.current] }
}
export function undo<T>(h: History<T>) {
  return h.past.length
    ? { past: h.past.slice(0, -1), current: h.past.at(-1)!, future: [h.current, ...h.future] }
    : h
}
export function redo<T>(h: History<T>) {
  return h.future.length
    ? { past: [...h.past, h.current], current: h.future[0], future: h.future.slice(1) }
    : h
}
export async function persist<T>(draft: T, write: (d: T) => Promise<unknown>) {
  try {
    await write(draft)
    return null
  } catch (e) {
    if ((e as { code: number }).code === 409) return { draft, message: (e as Error).message }
    throw e
  }
}

type Box = S['Annotation']

export function smallestAt(boxes: Pick<Box, 'bbox'>[], point: Point) {
  let best = -1
  let area = Infinity
  boxes.forEach(({ bbox: [x, y, w, h] }, i) => {
    if (point.x >= x && point.x <= x + w && point.y >= y && point.y <= y + h && w * h < area) {
      best = i
      area = w * h
    }
  })
  return best
}

export function gesture(start: Point, end: Point, hit: number, selected: number, handle: boolean) {
  if (Math.hypot(end.x - start.x, end.y - start.y) < 3) return 'click'
  if (handle && selected >= 0) return 'resize'
  return hit >= 0 && hit === selected ? 'move' : 'draw'
}

export function sameBoxes(a: Box[], b: Box[]) {
  return (
    a.length === b.length &&
    a.every(
      (box, i) =>
        box.id === b[i].id &&
        box.class_id === b[i].class_id &&
        box.bbox.every((v, j) => v === b[i].bbox[j]),
    )
  )
}
