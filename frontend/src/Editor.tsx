import { Link } from 'react-router-dom'
import { useState, useEffect, useRef } from 'react'
import { Stage, Layer, Rect, Text, Image as Picture } from 'react-konva'
import Markdown from 'react-markdown'
import {
  api,
  cache,
  read,
  useData,
  useAction,
  path,
  image,
  pct,
  status,
  type Props,
  type S,
} from './client'
import { useSuggestions } from './Prepare'
import {
  smallestAt,
  gesture,
  sameBoxes,
  history,
  edit,
  redo,
  undo,
  persist,
  clamp,
  toImage,
  type Point,
  type History,
} from './annotationState'
type Box = S['Annotation']
type Draft = { baseline: Box[]; revision: number; h: History<Box[]> }
const drafts = new Map<string, Draft>()
const source = { auto: 'Otomatis', manual: 'Manual', corrected: 'Dikoreksi' }
export default function Editor({ id, classes, review = false }: Props & { review?: boolean }) {
  const [offset, move] = useState(0)
  const [filter, set] = useState<S['FrameStatus']>('auto')
  const params = path(id)
  const guide = useSuggestions(id)?.labeling_guide
  const { run, busy } = useAction()
  const [score, change] = useState('0.9')
  const threshold = Number(score)
  const [locked, lock] = useState(false)
  const page = useData([id, 'queue', review, filter, offset], () =>
    read(
      api.GET('/api/projects/{project_id}/frames', {
        params: {
          ...params,
          query: {
            offset,
            limit: 1,
            ...(review ? { status: filter, sort: 'score' as const } : { is_seed: true }),
          },
        },
      }),
    ),
  )
  const frame = page.items[0]
  return (
    <>
      <div className="row">
        {review ? (
          <>
            <select
              disabled={locked}
              aria-label="Antrean"
              value={filter}
              onChange={(e) => {
                set(e.target.value as typeof filter)
                move(0)
              }}
            >
              {(['auto', 'reviewed', 'rejected'] as const).map((k) => (
                <option value={k} key={k}>
                  {status[k]}
                </option>
              ))}
            </select>
            Skor terendah dahulu
            <label>
              Skor minimum{' '}
              <input
                type="number"
                step=".01"
                min="0"
                max="1"
                value={score}
                onChange={(e) => change(e.target.value)}
              />
            </label>
            <button
              disabled={locked || busy || !score || !(threshold >= 0 && threshold <= 1)}
              onClick={() => {
                if (confirm('Terima semua frame otomatis dengan skor minimum ≥ ' + threshold + '?'))
                  run(async () => {
                    const r = await read(
                      api.POST('/api/projects/{project_id}/review/bulk-accept', {
                        params,
                        body: { min_score: threshold },
                      }),
                    )
                    move(0)
                    alert(r.accepted + ' diterima, ' + r.remaining + ' tersisa')
                  })
              }}
            >
              Terima massal
            </button>
            <Link to={'/' + id + '/auto-label?engine=active_loop'}>
              Hasil belum baik? Latih dari koreksi, lalu label ulang
            </Link>
          </>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              const count = Number(new FormData(e.currentTarget).get('count'))
              run(async () => {
                await read(api.POST('/api/projects/{project_id}/seeds', { params, body: { count } }))
                move(0)
              })
            }}
          >
            <input
              name="count"
              aria-label="Jumlah seed"
              type="number"
              required
              min="1"
              max="100"
              defaultValue="15"
            />
            <button disabled={locked || busy}>Pilih seed otomatis</button>
          </form>
        )}
        {page.total} frame{' '}
        {frame && (
          <>
            · #{frame.index} · {status[frame.status]} {review && pct(frame.min_score)}
          </>
        )}
      </div>
      {!classes.length ? (
        <p>Buat class di Interview dahulu.</p>
      ) : !frame ? (
        <p>Antrean kosong. {offset > 0 && <button onClick={() => move(0)}>Kembali ke awal</button>}</p>
      ) : (
        <Workspace
          key={frame.id}
          {...{ classes, frame, review, offset, move, total: page.total, guide, lock }}
        />
      )}
    </>
  )
}
function Workspace({
  classes,
  frame,
  review,
  offset,
  move,
  total,
  guide,
  lock,
}: {
  classes: Props['classes']
  frame: S['Frame']
  review: boolean
  offset: number
  move: (n: number) => void
  total: number
  guide?: string
  lock: (b: boolean) => void
}) {
  const { width, height, id } = frame
  const params = { path: { frame_id: id } }
  const load = () => read(api.GET('/api/frames/{frame_id}/annotations', { params }))
  const saved = useData(['boxes', id, frame.revision], load)
  const [draft, set] = useState<Draft>(
    () => drafts.get(id) || { baseline: saved.items, revision: saved.revision, h: history(saved.items) },
  )
  const { h } = draft
  const boxes = h.current
  const [selected, select] = useState(-1)
  const [active, choose] = useState(0)
  const [busy, wait] = useState(false)
  const [conflict, show] = useState<S['AnnotationSet']>()
  const [message, tell] = useState('')
  const dirty = drafts.has(id)
  useEffect(() => {
    lock(dirty || busy)
    return () => lock(false)
  }, [dirty, busy, lock])
  useEffect(() => {
    if (!dirty) return
    function warn(e: BeforeUnloadEvent) {
      e.preventDefault()
      e.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  function record(h: History<Box[]>) {
    const next = { ...draft, h }
    if (sameBoxes(h.current, draft.baseline)) drafts.delete(id)
    else drafts.set(id, next)
    set(next)
    tell('')
  }
  function reset(data: S['AnnotationSet']) {
    drafts.delete(id)
    set({ baseline: data.items, revision: data.revision, h: history(data.items) })
    select(-1)
    show(undefined)
  }
  function update(i: number, patch: Partial<Box>) {
    record(
      edit(
        h,
        boxes.map((b, j) =>
          i === j
            ? { ...b, ...patch, source: b.source === 'manual' ? 'manual' : 'corrected', score: null }
            : b,
        ),
      ),
    )
  }
  function add(bbox: number[]) {
    record(
      edit(h, [...boxes, { id: '', bbox, class_id: classes[active].id, source: 'manual', score: null }]),
    )
    select(boxes.length)
  }
  function remove() {
    if (boxes[selected]) {
      record(
        edit(
          h,
          boxes.filter((_, i) => i !== selected),
        ),
      )
      select(-1)
    }
  }
  function pick(i: number) {
    if (classes[i]) {
      choose(i)
      if (boxes[selected] && boxes[selected].class_id !== classes[i].id)
        update(selected, { class_id: classes[i].id })
    }
  }
  async function save(next?: number, force = false) {
    if (busy) return
    if (!dirty && next != null) {
      move(next)
      return
    }
    if (!boxes.length && !confirm('Simpan frame kosong sebagai contoh latar belakang?')) return
    wait(true)
    try {
      const body = {
        revision: force && conflict ? conflict.revision : draft.revision,
        items: boxes.map((b) => ({ id: b.id || undefined, bbox: b.bbox, class_id: b.class_id })),
      }
      let result: S['AnnotationSet'] | undefined
      const failed = await persist(body, async (body) => {
        result = await read(api.PUT('/api/frames/{frame_id}/annotations', { params, body }))
      })
      if (failed) {
        tell(failed.message)
        show(await load())
        return
      }
      reset(result!)
      tell('Tersimpan')
      if (next != null) move(review && frame.status !== 'reviewed' && next > offset ? offset : next)
      await cache.invalidateQueries()
    } catch (e) {
      tell((e as Error).message)
    } finally {
      wait(false)
    }
  }
  async function decide(action: S['ReviewRequest']['action']) {
    if (busy || dirty) return
    wait(true)
    try {
      await read(api.POST('/api/frames/{frame_id}/review', { params, body: { action } }))
      if (offset === total - 1) move(Math.max(0, offset - 1))
      await cache.invalidateQueries()
    } catch (e) {
      tell((e as Error).message)
    } finally {
      wait(false)
    }
  }
  const [zoom, scaleTo] = useState(1)
  const [origin, pan] = useState({ x: 0, y: 0 })
  const ref = useRef<HTMLDivElement>(null)
  const [size, resize] = useState({ width: 800, height: 450 })
  useEffect(() => {
    const observer = new ResizeObserver(([e]) =>
      resize({ width: e.contentRect.width, height: e.contentRect.height }),
    )
    observer.observe(ref.current!)
    return () => observer.disconnect()
  }, [])
  const fit = Math.min(size.width / width, size.height / height)
  const scale = fit * zoom
  const center = { x: size.width / 2, y: size.height / 2 }
  const base = {
    x: center.x - (width * scale) / 2 + origin.x,
    y: center.y - (height * scale) / 2 + origin.y,
  }
  function zoomAt(p: Point, z: number) {
    z = Math.max(1, Math.min(z, 16))
    const x = p.x - center.x,
      y = p.y - center.y
    pan(
      z === 1
        ? { x: 0, y: 0 }
        : { x: x - ((x - origin.x) * z) / zoom, y: y - ((y - origin.y) * z) / zoom },
    )
    scaleTo(z)
  }
  const [photo, display] = useState<HTMLImageElement>()
  useEffect(() => {
    const img = new Image()
    img.onload = () => display(img)
    img.onerror = () => tell('Gambar gagal dimuat')
    img.src = image(id)
  }, [id])
  type Drag = { pan: true; start: Point } | { pan: false; start: Point; hit: number; handle: boolean }
  const [drag, start] = useState<Drag>()
  const [hover, pointAt] = useState(-1)
  const [preview, paint] = useState<{ index: number; bbox: number[] }>()
  function pointerResult(p: Point) {
    if (!drag || drag.pan) return
    const mode = gesture(drag.start, p, drag.hit, selected, drag.handle)
    if (mode === 'click') return
    const a = toImage(drag.start, base, scale)
    const b = toImage(p, base, scale)
    b.x = Math.max(0, Math.min(width, b.x))
    b.y = Math.max(0, Math.min(height, b.y))
    const [x, y, w, h] = boxes[selected]?.bbox || []
    const bbox = clamp(
      mode === 'draw'
        ? [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(a.x - b.x), Math.abs(a.y - b.y)]
        : mode === 'move'
          ? [x + b.x - a.x, y + b.y - a.y, w, h]
          : [x, y, b.x - x, b.y - y],
      width,
      height,
    )
    return { index: mode === 'draw' ? -1 : selected, bbox }
  }
  function summary(items: Box[]) {
    const counts = new Map<string, number>()
    for (const b of items) counts.set(b.class_id, (counts.get(b.class_id) || 0) + 1)
    return (
      [...counts]
        .map(([id, n]) => n + ' ' + (classes.find((c) => c.id === id)?.name || 'class terhapus'))
        .join(', ') || 'Tidak ada kotak'
    )
  }
  const tags: { x: number; y: number; width: number; text: string }[] = []
  const focus = hover >= 0 ? hover : selected
  // Reserve the detailed label first, then move short names away from occupied rows.
  for (const i of [focus, ...boxes.map((_, i) => i).filter((i) => i !== focus)]) {
    const box = boxes[i]
    if (!box) continue
    const [left, top] = preview?.index === i ? preview.bbox : box.bbox
    const name = classes.find((c) => c.id === box.class_id)?.name || '?'
    const text =
      i === focus
        ? i + 1 + ' ' + name + ' · ' + source[box.source]
        : name.length > 10
          ? name.slice(0, 9) + '…'
          : name
    const width = (text.length * 9 + 6) / scale
    const x = Math.max(0, Math.min(left, (size.width - base.x) / scale - width))
    for (const dy of [0, -18, 18, -36, 36]) {
      const y = top + dy / scale
      if (
        y * scale + base.y < 0 ||
        tags.some((t) => Math.abs(t.y - y) * scale < 17 && x < t.x + t.width && t.x < x + width)
      )
        continue
      tags.push({ text, x, y, width })
      break
    }
  }
  const current = boxes[selected]
  const selectedClass = current?.class_id ?? classes[active]?.id
  const back = () => {
    if (!h.past.length) return
    record(undo(h))
    select(-1)
  }
  const forward = () => {
    if (!h.future.length) return
    record(redo(h))
    select(-1)
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (
        busy ||
        drag ||
        e.altKey ||
        e.metaKey ||
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLSelectElement
      )
        return
      const k = e.key.toLowerCase()
      if (e.ctrlKey) {
        if (k === 'z') back()
        else if (k === 'y') forward()
        else if (k === 's') void save()
        else return
      } else if (k === 'arrowright' && offset + 1 < total) void save(offset + 1)
      else if (k === 'arrowleft' && offset) void save(offset - 1)
      else if (k === 'delete') remove()
      else if (k === 'escape') select(-1)
      else if (k === 'n')
        add(clamp([width * 0.4, height * 0.4, width * 0.2, height * 0.2], width, height))
      else if (k === 'e' && boxes.length) select((selected + 1) % boxes.length)
      else if (k === '+' || k === '-') zoomAt(center, zoom * (k === '+' ? 1.25 : 0.8))
      else if ('ijkl'.includes(k) && k.length === 1)
        pan({ x: origin.x + ({ j: 40, l: -40 }[k] || 0), y: origin.y + ({ i: 40, k: -40 }[k] || 0) })
      else if (/^[1-9]$/.test(k)) pick(+k - 1)
      else if (review && k === 'a') void decide('accept')
      else if (review && k === 'r') void decide('reject')
      else if (review && frame.status !== 'auto' && k === 'o') void decide('reopen')
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  return (
    <div className="work">
      <section>
        <div className="row">
          <button
            aria-label="Frame sebelumnya"
            disabled={!offset || busy}
            onClick={() => save(offset - 1)}
          >
            ←
          </button>
          {offset + 1} / {total}
          <button
            aria-label="Frame berikutnya"
            disabled={offset + 1 >= total || busy}
            onClick={() => save(offset + 1)}
          >
            →
          </button>
          <button disabled={busy || !h.past.length} onClick={back}>
            Urungkan
          </button>
          <button disabled={busy || !h.future.length} onClick={forward}>
            Ulangi
          </button>
          <button onClick={() => zoomAt(center, 1)}>{Math.round(zoom * 100)}% · Pas</button>
          <button className="primary" disabled={busy} onClick={() => save()}>
            {boxes.length ? 'Simpan' : 'Simpan kosong'}
            {dirty ? ' *' : ''}
          </button>
          {review && (
            <>
              <button disabled={dirty || busy} onClick={() => decide('accept')}>
                Terima
              </button>
              <button disabled={dirty || busy} onClick={() => decide('reject')}>
                Tolak
              </button>
              <button
                disabled={dirty || busy || frame.status === 'auto'}
                onClick={() => decide('reopen')}
              >
                Buka lagi
              </button>
            </>
          )}
        </div>
        <div role="status">{message}</div>
        {conflict && (
          <div role="alert">
            Draf Anda tetap ada. Versi server (revisi {conflict.revision})
            <p>{summary(conflict.items)}</p>
            <p>Draf Anda · {summary(boxes)}</p>
            <button
              onClick={() => {
                if (confirm('Buang draf lokal?')) reset(conflict)
              }}
            >
              Pakai versi server
            </button>
            <button
              disabled={busy}
              onClick={() => {
                if (confirm('Ganti seluruh kotak server dengan draf Anda?')) void save(undefined, true)
              }}
            >
              Ganti dengan draf
            </button>
          </div>
        )}
        <div ref={ref} className="canvas" tabIndex={0} aria-label="Editor kotak">
          <Stage
            {...size}
            onWheel={(e) => {
              e.evt.preventDefault()
              if (drag) return
              zoomAt(
                e.target.getStage()!.getPointerPosition()!,
                zoom * (e.evt.deltaY < 0 ? 1.15 : 1 / 1.15),
              )
            }}
            onMouseDown={(e) => {
              if (busy || !photo) return
              const p = e.target.getStage()!.getPointerPosition()!
              if (e.evt.button === 1 || e.evt.shiftKey) {
                start({ pan: true, start: { x: p.x - origin.x, y: p.y - origin.y } })
                return
              }
              if (e.evt.button !== 0) return
              const point = toImage(p, base, scale)
              if (point.x < 0 || point.y < 0 || point.x > width || point.y > height) return
              start({
                pan: false,
                start: p,
                hit: smallestAt(boxes, point),
                handle: e.target.name() === 'handle',
              })
            }}
            onMouseMove={(e) => {
              const p = e.target.getStage()!.getPointerPosition()!
              if (!drag) pointAt(smallestAt(boxes, toImage(p, base, scale)))
              else if (drag.pan) pan({ x: p.x - drag.start.x, y: p.y - drag.start.y })
              else paint(pointerResult(p))
            }}
            onMouseLeave={() => {
              pointAt(-1)
              start(undefined)
              paint(undefined)
            }}
            onMouseUp={(e) => {
              if (!drag || drag.pan) {
                start(undefined)
                return
              }
              const result = pointerResult(e.target.getStage()!.getPointerPosition()!)
              if (!result) select(drag.hit)
              else if (result.index === -1) add(result.bbox)
              else if (result.bbox.some((v, i) => v !== boxes[result.index].bbox[i]))
                update(result.index, { bbox: result.bbox })
              start(undefined)
              paint(undefined)
              pointAt(-1)
            }}
          >
            <Layer {...base} scaleX={scale} scaleY={scale}>
              <Picture image={photo} width={width} height={height} listening={false} />
              {boxes.map((b, i) => {
                const [x, y, w, h] = preview?.index === i ? preview.bbox : b.bbox
                const c = classes.find((c) => c.id === b.class_id)
                return (
                  <Rect
                    key={'b' + i}
                    id={String(i)}
                    x={x}
                    y={y}
                    width={w}
                    height={h}
                    stroke={c?.color || 'white'}
                    strokeWidth={(selected === i ? 4 : 2) / scale}
                    fill="rgba(0,0,0,.04)"
                    dash={(b.source === 'auto' ? [8, 5] : b.source === 'corrected' ? [2, 3] : []).map(
                      (x) => x / scale,
                    )}
                  />
                )
              })}
              {tags.map(({ text, x, y }, i) => {
                return (
                  <Text
                    key={i}
                    listening={false}
                    text={text}
                    x={x}
                    y={y}
                    fill="white"
                    shadowColor="black"
                    shadowBlur={4 / scale}
                    fontSize={14 / scale}
                  />
                )
              })}
              {current && (
                <Rect
                  id={String(selected)}
                  name="handle"
                  x={current.bbox[0] + current.bbox[2] - 10 / scale}
                  y={current.bbox[1] + current.bbox[3] - 10 / scale}
                  width={12 / scale}
                  height={12 / scale}
                  fill="white"
                  stroke="black"
                  strokeWidth={1 / scale}
                />
              )}
              {preview?.index === -1 && (
                <Rect
                  listening={false}
                  x={preview.bbox[0]}
                  y={preview.bbox[1]}
                  width={preview.bbox[2]}
                  height={preview.bbox[3]}
                  stroke="white"
                  strokeWidth={2 / scale}
                />
              )}
            </Layer>
          </Stage>
        </div>
      </section>
      <aside>
        <h2>Class</h2>
        <fieldset disabled={busy}>
          {classes.map((c, i) => (
            <button
              key={c.id}
              aria-pressed={selectedClass === c.id}
              style={{ borderLeft: '6px solid ' + c.color }}
              onClick={() => pick(i)}
            >
              {i + 1} {c.name}
            </button>
          ))}
          <h2>Kotak · {boxes.length}</h2>
          {boxes.map((b, i) => (
            <button className="line" key={i} aria-pressed={selected === i} onClick={() => select(i)}>
              {i + 1} · {classes.find((c) => c.id === b.class_id)?.name} · {source[b.source]}{' '}
              {pct(b.score)}
            </button>
          ))}
          {current && (
            <>
              {current.bbox.map((value, i) => (
                <label key={i}>
                  {['X', 'Y', 'Lebar', 'Tinggi'][i]}{' '}
                  <input
                    type="number"
                    value={value}
                    step="any"
                    onChange={(e) =>
                      update(selected, {
                        bbox: clamp(
                          current.bbox.map((v, j) => (i === j ? Number(e.target.value) : v)),
                          width,
                          height,
                        ),
                      })
                    }
                  />
                </label>
              ))}
              <button onClick={remove}>Hapus kotak</button>
            </>
          )}
        </fieldset>
        <details open>
          <summary>Pintasan</summary>
          <p>
            Tarik untuk menggambar. Klik kotak untuk memilih, lalu tarik untuk menggeser. Tekan Esc
            sebelum menggambar di dalam kotak terpilih. Tarik sudut kanan bawah untuk mengubah ukuran.
            Shift + tarik untuk menggeser gambar.
          </p>
          <p>
            N kotak baru · E pilih/edit · 1–9 class · Esc lepas · Del hapus · +/− zoom · I J K L geser ·
            Ctrl+Z/Y urungkan/ulangi · Ctrl+S simpan · ←/→ pindah dan simpan.
          </p>
          {review && <p>A terima · R tolak · O buka lagi. Simpan perubahan sebelum menilai.</p>}
        </details>
        <h2>Panduan</h2>
        <Markdown skipHtml disallowedElements={['img', 'a']} unwrapDisallowed>
          {guide || 'Belum ada panduan dari Interview.'}
        </Markdown>
      </aside>
    </div>
  )
}
