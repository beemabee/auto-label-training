import { useSearchParams } from 'react-router-dom'
import { useState } from 'react'
import {
  api,
  useData,
  useAction,
  read,
  path,
  optional,
  image,
  pct,
  status,
  upload,
  cache,
  type Props,
  type S,
} from './client'
export function Data({ id }: Props) {
  const params = path(id)
  const assets = useData([id, 'assets'], () =>
    read(api.GET('/api/projects/{project_id}/assets', { params })),
  )
  const [filter, setFilter] = useState<S['FrameStatus']>()
  const [offset, move] = useState(0)
  const limit = 24
  const frames = useData([id, 'gallery', filter, offset], () =>
    read(
      api.GET('/api/projects/{project_id}/frames', {
        params: { ...params, query: { status: filter, offset, limit } },
      }),
    ),
  )
  const [files, set] = useState<{ name: string; value: number; error?: string }[]>([])
  const [sending, send] = useState(false)
  const { run, busy } = useAction()
  async function removeAsset(asset: S['Asset']) {
    let offset = 0,
      count = 0,
      labels = 0
    // Asset has no annotation count. Read metadata only when deletion is requested.
    while (true) {
      const page = await read(
        api.GET('/api/projects/{project_id}/frames', {
          params: { ...params, query: { offset, limit: 500 } },
        }),
      )
      for (const frame of page.items) {
        if (frame.asset_id !== asset.id) continue
        count++
        labels += frame.box_count
      }
      offset += page.items.length
      if (!page.items.length || offset >= page.total) break
    }
    if (
      !confirm(
        'Hapus ' +
          asset.filename +
          '? ' +
          count +
          ' frame dan ' +
          labels +
          ' label (kotak) ikut terhapus.',
      )
    )
      return
    await read(api.DELETE('/api/assets/{asset_id}', { params: { path: { asset_id: asset.id } } }))
    move(0)
  }
  async function add(list: FileList) {
    if (sending) return
    send(true)
    const batch = Array.from(list)
    const rows = batch.map((f) => ({ name: f.name, value: 0, error: '' }))
    set([...rows])
    for (const [i, file] of batch.entries()) {
      try {
        await upload('/api/projects/' + id + '/assets', file, (value) => {
          rows[i].value = value
          set([...rows])
        })
        rows[i].value = 1
      } catch (e) {
        rows[i].error = (e as Error).message
      }
      set([...rows])
    }
    send(false)
    await cache.invalidateQueries()
  }
  return (
    <>
      <h1>Data sumber</h1>
      <label
        className="drop"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault()
          void add(e.dataTransfer.files)
        }}
      >
        Tarik gambar atau video ke sini　
        <input
          type="file"
          multiple
          accept="image/*,video/*"
          disabled={sending}
          onChange={(e) => {
            if (e.target.files) void add(e.target.files)
            e.target.value = ''
          }}
        />
      </label>
      {files.map((f, i) => (
        <div key={i}>
          {f.name} <progress value={f.value} /> {f.error || pct(f.value)}
        </div>
      ))}
      <details>
        <summary>{assets.length} file sumber</summary>
        {assets.map((a) => (
          <p key={a.id}>
            {a.filename} · {a.frame_count} frame{' '}
            <button disabled={busy || sending} onClick={() => run(() => removeAsset(a))}>
              Hapus file
            </button>
          </p>
        ))}
      </details>
      <div className="row">
        <strong>Ekspor dataset</strong>
        {(['coco', 'yolo'] as const).map((format) => (
          <a
            key={format}
            href={'/api/projects/' + encodeURIComponent(id) + '/export?format=' + format}
            download
          >
            Unduh {format.toUpperCase()}
          </a>
        ))}
      </div>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault()
          const f = new FormData(e.currentTarget)
          run(() =>
            read(
              api.POST('/api/projects/{project_id}/extract', {
                params,
                body: {
                  fps: Number(f.get('fps')),
                  dedupe: f.has('dedupe'),
                  dedupe_threshold: Number(f.get('threshold')),
                  max_frames_per_asset: Number(f.get('max')),
                },
              }),
            ),
          )
        }}
      >
        <label>
          FPS <input required type="number" name="fps" min=".01" step="any" max="30" defaultValue="1" />
        </label>
        <label>
          Maks. frame per file <input required type="number" name="max" min="1" defaultValue="2000" />
        </label>
        <label>
          <input type="checkbox" name="dedupe" defaultChecked /> Buang duplikat
        </label>
        <label>
          Ambang kemiripan{' '}
          <input required type="number" name="threshold" min="0" max="32" defaultValue="6" />
        </label>
        <button disabled={busy || sending || !assets.length} className="primary">
          Ekstrak frame
        </button>
      </form>
      <div className="row">
        <h2>{frames.total} frame</h2>
        <select
          aria-label="Status frame"
          value={filter || ''}
          onChange={(e) => {
            setFilter((e.target.value as S['FrameStatus']) || undefined)
            move(0)
          }}
        >
          <option value="">Semua status</option>
          {Object.entries(status).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <button disabled={!offset} onClick={() => move(offset - limit)}>
          ← Sebelumnya
        </button>
        {offset / limit + 1} / {Math.ceil(frames.total / limit) || 1}
        <button disabled={offset + limit >= frames.total} onClick={() => move(offset + limit)}>
          Berikutnya →
        </button>
      </div>
      {!frames.total && <p>Belum ada frame yang cocok. Pilih filter lain atau ekstrak file baru.</p>}
      <div className="gallery">
        {frames.items.map((f) => (
          <a href={image(f.id)} key={f.id} target="_blank">
            <img loading="lazy" src={image(f.id, true)} alt={'Frame ' + f.index} />#{f.index} ·{' '}
            {status[f.status]} {f.is_seed && '· Seed'}
          </a>
        ))}
      </div>
    </>
  )
}
export function useSuggestions(id: string) {
  return useData([id, 'suggest'], () =>
    optional(read(api.GET('/api/projects/{project_id}/suggestions', { params: path(id) }))),
  )
}
export function Interview({ id, classes }: Props) {
  const params = path(id)
  const questions = useData(['questions'], () => read(api.GET('/api/interview/questions')))
  const saved = useData([id, 'spec'], () => read(api.GET('/api/projects/{project_id}/spec', { params })))
  const health = useData(['health'], () => read(api.GET('/api/health')))
  const suggestions = useSuggestions(id)
  const [spec, set] = useState(saved)
  const { run, busy } = useAction()
  const save = () => read(api.PUT('/api/projects/{project_id}/spec', { params, body: spec }))
  const [notice, notify] = useState('')
  const objects = spec.objects || []
  return (
    <div className="columns">
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const suggest = (e.nativeEvent as SubmitEvent).submitter?.id === 'suggest'
          run(async () => {
            await save()
            notify('Jawaban tersimpan')
            if (suggest) await read(api.POST('/api/projects/{project_id}/suggestions', { params }))
          })
        }}
      >
        <h1>Interview</h1>
        {questions.map((q) => {
          const v = spec[q.id as keyof typeof spec]
          const update = (value: unknown) => {
            notify('')
            set({ ...spec, [q.id]: value })
          }
          const chosen = Array.isArray(v) ? v.map(String) : []
          return (
            <fieldset key={q.id}>
              <legend>{q.title}</legend>
              <small>{q.help}</small>
              {q.type === 'objects' ? (
                <>
                  {objects.map((o, i) => (
                    <div key={i} className="row">
                      {(['name', 'description'] as const).map((k) => (
                        <input
                          key={k}
                          aria-label={k === 'name' ? 'Nama objek' : 'Deskripsi objek'}
                          placeholder={k === 'name' ? 'Nama' : 'Deskripsi'}
                          required={k === 'name'}
                          value={o[k] || ''}
                          onChange={(e) =>
                            update(objects.map((x, j) => (i === j ? { ...o, [k]: e.target.value } : x)))
                          }
                        />
                      ))}
                      <button type="button" onClick={() => update(objects.filter((_, j) => j !== i))}>
                        Hapus
                      </button>
                    </div>
                  ))}
                  <button type="button" onClick={() => update([...objects, { name: '' }])}>
                    Tambah objek
                  </button>
                </>
              ) : q.type === 'single' ? (
                <select aria-label={q.title} value={String(v)} onChange={(e) => update(e.target.value)}>
                  {q.options?.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              ) : q.type === 'multi' ? (
                q.options?.map((o) => (
                  <label key={o.value}>
                    <input
                      type="checkbox"
                      checked={chosen.includes(o.value)}
                      onChange={(e) =>
                        update(
                          e.target.checked ? [...chosen, o.value] : chosen.filter((x) => x !== o.value),
                        )
                      }
                    />
                    {o.label}{' '}
                  </label>
                ))
              ) : q.type === 'bool' ? (
                <label>
                  <input type="checkbox" checked={!!v} onChange={(e) => update(e.target.checked)} />
                  Ya
                </label>
              ) : (
                <input
                  aria-label={q.title}
                  required={q.required || q.id === 'min_object_px'}
                  type={q.type}
                  min="1"
                  value={String(v ?? '')}
                  onChange={(e) =>
                    update(
                      q.type === 'number'
                        ? e.target.value === ''
                          ? null
                          : Number(e.target.value)
                        : e.target.value,
                    )
                  }
                />
              )}
            </fieldset>
          )
        })}
        {suggestions?.follow_up_questions?.map((q) => (
          <label className="field" key={q.id}>
            {q.question}
            <small>{q.why}</small>
            <input
              list={q.id}
              value={spec.follow_up_answers?.[q.id] || ''}
              onChange={(e) => {
                notify('')
                set({
                  ...spec,
                  follow_up_answers: { ...spec.follow_up_answers, [q.id]: e.target.value },
                })
              }}
            />
            <datalist id={q.id}>
              {q.options?.map((x) => (
                <option key={x}>{x}</option>
              ))}
            </datalist>
          </label>
        ))}
        {health.advisor === 'claude' && (
          <p role="alert">
            Saat meminta saran, sekitar 20 frame dan jawaban Anda akan dikirim ke Claude API.
          </p>
        )}
        <button disabled={busy}>Simpan jawaban</button>
        <button id="suggest" disabled={busy} className="primary">
          Simpan & minta saran objek
        </button>
        <p role="status">{notice}</p>
      </form>
      <section>
        <h2>Class project</h2>
        {classes.length
          ? classes.map((c) => <ClassEditor key={c.id} label={c} />)
          : 'Belum ada class. Tambahkan sendiri atau minta saran.'}
        <Candidates
          key={suggestions?.created_at}
          choices={suggestions?.classes || []}
          classes={classes}
          create={(items) =>
            run(async () => {
              await save()
              try {
                for (const body of items)
                  await read(api.POST('/api/projects/{project_id}/classes', { params, body }))
              } finally {
                await cache.invalidateQueries()
              }
            })
          }
          busy={busy}
        />
      </section>
    </div>
  )
}
function ClassEditor({ label }: { label: S['LabelClass'] }) {
  const { run, busy } = useAction()
  const params = { path: { class_id: label.id } }
  return (
    <details>
      <summary>
        {label.name} · {label.box_count ?? 0} kotak
      </summary>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          const name = String(data.get('name')).trim()
          const prompts = String(data.get('prompts'))
            .split('\n')
            .map((s) => s.trim())
            .filter(Boolean)
          run(() =>
            read(
              api.PATCH('/api/classes/{class_id}', {
                params,
                body: { name, color: String(data.get('color')), prompts },
              }),
            ),
          )
        }}
      >
        <div className="row">
          <label>
            Nama class <input name="name" maxLength={60} required defaultValue={label.name} />
          </label>
          <label>
            Warna <input name="color" type="color" style={{ padding: 1 }} defaultValue={label.color} />
          </label>
        </div>
        <label className="field">
          Prompt (satu per baris)
          <br />
          <textarea name="prompts" rows={3} cols={40} defaultValue={label.prompts.join('\n')} />
        </label>
        <button disabled={busy}>Simpan perubahan class</button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (
              confirm(
                'Hapus class ' + label.name + '? ' + (label.box_count ?? 0) + ' kotak ikut terhapus.',
              )
            )
              run(() => read(api.DELETE('/api/classes/{class_id}', { params })))
          }}
        >
          Hapus class
        </button>
      </form>
    </details>
  )
}
function Candidates({
  choices,
  classes,
  create,
  busy,
}: {
  choices: S['ClassSuggestion'][]
  classes: Props['classes']
  create: (items: S['ClassCreate'][]) => void
  busy: boolean
}) {
  const [rows, set] = useState(choices.map((x) => ({ name: x.name, checked: x.recommended })))
  const exists = (name: string) =>
    classes.some((c) => c.name.toLowerCase() === name.trim().toLowerCase())
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        create(
          rows.flatMap(({ checked, name }, i) =>
            checked && !exists(name)
              ? [
                  {
                    name: name.trim(),
                    description: choices[i]?.description,
                    prompts: choices[i]?.prompts,
                  },
                ]
              : [],
          ),
        )
      }}
    >
      {rows.map((r, i) => {
        const item = choices[i]
        const change = (patch: Partial<typeof r>) =>
          set(rows.map((x, j) => (i === j ? { ...x, ...patch } : x)))
        return (
          <fieldset key={i}>
            <input
              aria-label={'Pilih ' + r.name}
              type="checkbox"
              checked={r.checked && !exists(r.name)}
              disabled={exists(r.name)}
              onChange={(e) => change({ checked: e.target.checked })}
            />
            <input
              required={r.checked}
              aria-label="Nama class"
              value={r.name}
              onChange={(e) => change({ name: e.target.value })}
            />
            {exists(r.name) && ' Sudah ada'}
            {item && (
              <>
                <p>
                  {item.seen_in_frames} frame · {item.description}
                </p>
                {item.example_frame_ids?.map((x) => (
                  <img className="sample" key={x} alt="Contoh" src={image(x, true)} />
                ))}
              </>
            )}
          </fieldset>
        )
      })}
      <button type="button" onClick={() => set([...rows, { checked: true, name: '' }])}>
        Tambah class
      </button>
      <button className="primary" disabled={busy || !rows.some((r) => r.checked && !exists(r.name))}>
        Simpan class terpilih
      </button>
    </form>
  )
}
type AutoProps = Props & { counts: S['ProjectCounts'] }
export function Auto(props: AutoProps) {
  const { id } = props
  const params = path(id)
  const cal = useData([id, 'cal'], () =>
    optional(read(api.GET('/api/projects/{project_id}/calibrations/latest', { params }))),
  )
  const { run, busy } = useAction()
  return (
    <>
      <h1>Kalibrasi auto-label</h1>
      <button
        disabled={busy}
        onClick={() =>
          run(() => read(api.POST('/api/projects/{project_id}/calibrations', { params, body: {} })))
        }
      >
        Jalankan kalibrasi
      </button>
      <Thresholds key={cal?.id} cal={cal} {...props} />
    </>
  )
}
function Thresholds({ id, classes, counts, cal }: AutoProps & { cal: S['Calibration'] | null }) {
  const { run, busy } = useAction()
  const [search] = useSearchParams()
  const loop = search.get('engine') === 'active_loop'
  const [engine, set] = useState<S['AutoLabelEngine']>(loop || !cal ? 'active_loop' : cal.recommendation)
  const active = cal?.recommendation === 'active_loop'
  const { unlabeled = 0, auto = 0 } = counts
  const [override, toggle] = useState<boolean>()
  const relabel = auto > 0 && (override ?? (loop || !unlabeled))
  const total = unlabeled + (relabel ? auto : 0)
  const calibrated = cal?.classes.filter((c) => classes.some((x) => x.id === c.class_id)) || []
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        const data = new FormData(e.currentTarget)
        run(() =>
          read(
            api.POST('/api/projects/{project_id}/autolabel', {
              params: path(id),
              body: {
                engine,
                calibration_id: engine === 'zero_shot' ? cal?.id : null,
                relabel_auto: relabel,
                thresholds: Object.fromEntries(
                  calibrated.map((c) => [c.class_id, Number(data.get(c.class_id))]),
                ),
              },
            }),
          ),
        )
      }}
    >
      {cal && (
        <>
          <p>
            Perkiraan ini cenderung optimistis karena penyetelan dan penilaian memakai {cal.seed_frames}{' '}
            seed yang sama.
          </p>
          <p>
            Precision menunjukkan proporsi prediksi yang benar. Recall menunjukkan proporsi objek yang
            ditemukan. F1 menyeimbangkan keduanya.
          </p>
          <table>
            <thead>
              <tr>
                {['Class', 'Precision', 'Recall', 'F1', 'Penilaian', 'Ambang skor'].map((s) => (
                  <th key={s}>{s}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {calibrated.map((c) => (
                <tr key={c.class_id}>
                  <td>{classes.find((x) => x.id === c.class_id)?.name || c.prompt}</td>
                  <td>{pct(c.precision)}</td>
                  <td>{pct(c.recall)}</td>
                  <td>{pct(c.f1)}</td>
                  <td>
                    {
                      {
                        good: 'Cukup andal',
                        weak: 'Perlu diperiksa',
                        poor: 'Sering keliru',
                        no_examples: 'Belum ada contoh',
                      }[c.verdict]
                    }
                  </td>
                  <td>
                    <input
                      aria-label={'Ambang ' + c.prompt}
                      type="number"
                      required
                      min="0"
                      max="1"
                      step="any"
                      name={c.class_id}
                      defaultValue={c.threshold}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            {active
              ? 'Disarankan active loop agar model belajar langsung dari label Anda.'
              : 'Disarankan zero-shot dengan prompt hasil kalibrasi.'}
          </p>
        </>
      )}
      <h2>Label otomatis</h2>
      <p>
        Active loop belajar dari label manual dan hasil koreksi tanpa perlu kalibrasi. Zero-shot
        memerlukan kalibrasi.
      </p>
      <label>
        <input
          type="checkbox"
          checked={relabel}
          disabled={!auto}
          onChange={(e) => toggle(e.target.checked)}
        />
        Label ulang frame otomatis yang belum direview ({auto})
      </label>
      <p>
        {total} frame akan dilabel. Ada {unlabeled} frame tanpa label. Label manual dan hasil review
        tidak akan ditimpa.
      </p>
      <select aria-label="Mesin" value={engine} onChange={(e) => set(e.target.value as typeof engine)}>
        <option value="active_loop">Active loop</option>
        <option disabled={!calibrated.length} value="zero_shot">
          Zero-shot
        </option>
      </select>
      <button
        className="primary"
        disabled={busy || !total || !classes.length || (engine === 'zero_shot' && !calibrated.length)}
      >
        {relabel ? 'Label ulang frame' : 'Label sisa frame'}
      </button>
    </form>
  )
}
