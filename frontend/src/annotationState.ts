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
