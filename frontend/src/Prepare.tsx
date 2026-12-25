import { Link, useSearchParams } from 'react-router-dom'
import { useState, type ReactNode } from 'react'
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
import { Empty, Head, State, Title } from './ui'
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
  const health = useData(['health'], () => read(api.GET('/api/health')))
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
    if (!confirm('Delete ' + asset.filename + '? This also deletes ' + count + ' frames and ' + labels + ' boxes.'))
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
  const pages = Math.ceil(frames.total / limit) || 1
  return (
    <>
      <Head
        title="Data"
        lead="Add the images or video you want to learn from. Video is cut into frames, and frames that look alike are dropped."
      />
      <label
        className="drop"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault()
          void add(e.dataTransfer.files)
        }}
      >
        <strong>Drop images or video here</strong>
        <input
          type="file"
          multiple
          accept="image/*,video/*"
          aria-label="Choose images or video"
          disabled={sending}
          onChange={(e) => {
            if (e.target.files) void add(e.target.files)
            e.target.value = ''
          }}
        />
      </label>
      {files.length > 0 && (
        <ul className="ruled uploads">
          {files.map((f, i) => (
            <li key={i}>
              <span className="grow name">{f.name}</span>
              <progress aria-label={'Upload of ' + f.name} value={f.value} />
              <span className="num">{f.error || pct(f.value)}</span>
            </li>
          ))}
        </ul>
      )}
      <section>
        <div className="title">
          <Title note={assets.length}>Source files</Title>
        </div>
        {!assets.length ? (
          <Empty title="No files yet">Add images or video above. Nothing leaves this computer.</Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>File</th>
                <th>Type</th>
                <th className="num">Frames</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {assets.map((a) => (
                <tr key={a.id}>
                  <th>{a.filename}</th>
                  <td>{a.kind === 'video' ? 'Video' : 'Image'}</td>
                  <td className="num">{a.frame_count || 'Not extracted'}</td>
                  <td className="num">
                    <button
                      type="button"
                      className="danger"
                      disabled={busy || sending}
                      onClick={() => run(() => removeAsset(a))}
                    >
                      Delete file
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <form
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
          <details>
            <summary>Extraction settings</summary>
            <div className="fields">
              <label className="field">
                Frames per second
                <input required type="number" name="fps" min=".01" step="any" max="30" defaultValue="1" />
                <span className="help">How many frames to take from each second of video.</span>
              </label>
              <label className="field">
                Frame limit per file
                <input required type="number" name="max" min="1" defaultValue="2000" />
                <span className="help">Stops a long video from flooding the project.</span>
              </label>
              <label className="field">
                Similarity threshold
                <input required type="number" name="threshold" min="0" max="32" defaultValue="6" />
                <span className="help">
                  Only applies when dropping near-duplicate frames. Higher values (0 to 32) drop more frames.
                </span>
              </label>
              <div className="field">
                <label className="tick">
                  <input type="checkbox" name="dedupe" aria-describedby="dedupe-help" />
                  Drop near-duplicate frames
                </label>
                <span className="help" id="dedupe-help">
                  Off by default. With a fixed camera, this filter can drop frames that contain small objects,
                  such as people.
                </span>
              </div>
            </div>
          </details>
          <div className="row" style={{ marginTop: 'var(--space-md)' }}>
            <button disabled={busy || sending || !assets.length} className="primary">
              Extract frames
            </button>
            <span className="help">Turns new files into frames. Files already extracted are skipped.</span>
          </div>
        </form>
      </section>
      <section>
        <div className="title">
          <Title note={frames.total}>Frames</Title>
          <div className="row">
            <select
              aria-label="Show frames by status"
              value={filter || ''}
              onChange={(e) => {
                setFilter((e.target.value as S['FrameStatus']) || undefined)
                move(0)
              }}
            >
              <option value="">All frames</option>
              {Object.entries(status).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <button type="button" disabled={!offset} onClick={() => move(offset - limit)}>
              Previous
            </button>
            <span className="pos">
              {offset / limit + 1} of {pages}
            </span>
            <button type="button" disabled={offset + limit >= frames.total} onClick={() => move(offset + limit)}>
              Next
            </button>
          </div>
        </div>
        {!frames.total && (
          <Empty title="No frames here">
            {filter ? 'No frame has this status. Pick another filter.' : 'Add files, then extract frames.'}
          </Empty>
        )}
        <ul className="gallery">
          {frames.items.map((f, i) => (
            <li key={f.id}>
              <a href={image(f.id)} target="_blank" rel="noreferrer">
                <img loading={i < 6 ? 'eager' : 'lazy'} src={image(f.id, true)} alt={'Frame ' + f.index} />
                <span>
                  #{f.index} <State value={f.status} />
                  {f.is_seed && <span className="tag on">Seed</span>}
                </span>
              </a>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Export dataset</h2>
        <p className="help">
          Download the frames and their labels to use outside AL&T.
          {health.mode === 'mock' && ' In demo mode the archive holds a sample file only.'}
        </p>
        <div className="row">
          {(['coco', 'yolo'] as const).map((format) => (
            <a
              className="btn"
              key={format}
              href={'/api/projects/' + encodeURIComponent(id) + '/export?format=' + format}
              download
            >
              Download {format.toUpperCase()}
            </a>
          ))}
        </div>
      </section>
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
    <>
      <Head
        title="Classes"
        lead="Describe the job, then choose what the model should find. A class is one kind of object, such as person or helmet."
      />
      <div className="columns">
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const suggest = (e.nativeEvent as SubmitEvent).submitter?.id === 'suggest'
            run(async () => {
              await save()
              notify('Answers saved')
              if (suggest) await read(api.POST('/api/projects/{project_id}/suggestions', { params }))
            })
          }}
        >
          <h2>About this job</h2>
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
                {q.help && <span className="help">{q.help}</span>}
                {q.type === 'objects' ? (
                  <>
                    {objects.map((o, i) => (
                      <div key={i} className="pair">
                        {(['name', 'description'] as const).map((k) => (
                          <input
                            key={k}
                            aria-label={k === 'name' ? 'Object name' : 'Object description'}
                            placeholder={k === 'name' ? 'Name' : 'Description'}
                            required={k === 'name'}
                            value={o[k] || ''}
                            onChange={(e) =>
                              update(objects.map((x, j) => (i === j ? { ...o, [k]: e.target.value } : x)))
                            }
                          />
                        ))}
                        <button type="button" onClick={() => update(objects.filter((_, j) => j !== i))}>
                          Remove
                        </button>
                      </div>
                    ))}
                    <button type="button" onClick={() => update([...objects, { name: '' }])}>
                      Add object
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
                  <div className="options">
                    {q.options?.map((o) => (
                      <label className="tick" key={o.value}>
                        <input
                          type="checkbox"
                          checked={chosen.includes(o.value)}
                          onChange={(e) =>
                            update(
                              e.target.checked ? [...chosen, o.value] : chosen.filter((x) => x !== o.value),
                            )
                          }
                        />
                        {o.label}
                      </label>
                    ))}
                  </div>
                ) : q.type === 'bool' ? (
                  <label className="tick">
                    <input type="checkbox" checked={!!v} onChange={(e) => update(e.target.checked)} />
                    Yes
                  </label>
                ) : (
                  <input
                    aria-label={q.title}
                    required={q.required || q.id === 'min_object_px'}
                    type={q.type}
                    min="1"
                    style={q.type === 'text' ? { width: '100%' } : undefined}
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
            <fieldset key={q.id}>
              <label className="field">
                {q.question}
                <span className="help">{q.why}</span>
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
              </label>
              <datalist id={q.id}>
                {q.options?.map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </datalist>
            </fieldset>
          ))}
          {health.advisor === 'claude' && (
            <p className="note" role="alert">
              Asking for suggestions sends about 20 frames and your answers to the Claude API.
            </p>
          )}
          <div className="row" style={{ marginTop: 'var(--space-md)' }}>
            <button id="suggest" disabled={busy} className="primary">
              Save and suggest classes
            </button>
            <button disabled={busy}>Save answers</button>
            <span className="said" role="status">
              {notice}
            </span>
          </div>
        </form>
        <div>
          <Title note={classes.length}>Classes in this project</Title>
          {classes.length ? (
            <div style={{ borderTop: '1px solid var(--color-ink)', marginTop: 'var(--space-sm)' }}>
              {classes.map((c) => (
                <ClassEditor key={c.id} label={c} />
              ))}
            </div>
          ) : (
            <Empty title="No classes yet">
              Ask for suggestions on the left, or add your own below. You need at least one class to label.
            </Empty>
          )}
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
          {classes.length > 0 && (
            <p style={{ marginTop: 'var(--space-lg)' }}>
              <Link className="btn" to={'/' + id + '/label'}>
                Continue to Label
              </Link>
            </p>
          )}
        </div>
      </div>
    </>
  )
}
function ClassEditor({ label }: { label: S['LabelClass'] }) {
  const { run, busy } = useAction()
  const params = { path: { class_id: label.id } }
  return (
    <details>
      <summary>
        <span className="swatch" style={{ background: label.color }} />
        {label.name}
        <span className="count">{label.box_count ?? 0} boxes</span>
      </summary>
      <form
        className="stack"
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
        <div className="row end">
          <label className="field">
            Name <input name="name" maxLength={60} required defaultValue={label.name} />
          </label>
          <label className="field">
            Colour <input name="color" type="color" defaultValue={label.color} />
          </label>
        </div>
        <label className="field">
          Prompts
          <span className="help">Words the AI searches for, one per line. Used by auto-label.</span>
          <textarea name="prompts" rows={3} defaultValue={label.prompts.join('\n')} />
        </label>
        <div className="row">
          <button disabled={busy}>Save class</button>
          <button
            type="button"
            className="danger"
            disabled={busy}
            onClick={() => {
              if (
                confirm(
                  'Delete class ' + label.name + '? Its ' + (label.box_count ?? 0) + ' boxes are deleted too.',
                )
              )
                run(() => read(api.DELETE('/api/classes/{class_id}', { params })))
            }}
          >
            Delete class
          </button>
        </div>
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
      <h2 style={{ marginTop: 'var(--space-xl)' }}>{choices.length ? 'Suggested classes' : 'Add a class'}</h2>
      {choices.length > 0 && (
        <p className="help">Tick the ones you want. You can rename a class before adding it.</p>
      )}
      {rows.map((r, i) => {
        const item = choices[i]
        const change = (patch: Partial<typeof r>) =>
          set(rows.map((x, j) => (i === j ? { ...x, ...patch } : x)))
        return (
          <div className="suggestion" key={i}>
            <input
              aria-label={'Add ' + r.name}
              type="checkbox"
              checked={r.checked && !exists(r.name)}
              disabled={exists(r.name)}
              onChange={(e) => change({ checked: e.target.checked })}
            />
            <div className="row">
              <input
                required={r.checked}
                aria-label="Class name"
                placeholder="Class name"
                value={r.name}
                onChange={(e) => change({ name: e.target.value })}
              />
              {exists(r.name) && <span className="tag in">Added</span>}
              {item?.recommended && !exists(r.name) && <span className="tag">Recommended</span>}
            </div>
            {item && (
              <>
                <span className="help">
                  Seen in {item.seen_in_frames} frames. {item.description}
                </span>
                <div className="samples">
                  {item.example_frame_ids?.map((x) => (
                    <img key={x} alt="" src={image(x, true)} />
                  ))}
                </div>
              </>
            )}
          </div>
        )
      })}
      <div className="row" style={{ marginTop: 'var(--space-md)' }}>
        <button className="primary" disabled={busy || !rows.some((r) => r.checked && !exists(r.name))}>
          Add selected classes
        </button>
        <button type="button" onClick={() => set([...rows, { checked: true, name: '' }])}>
          Add another row
        </button>
      </div>
    </form>
  )
}
type AutoProps = Props & { counts: S['ProjectCounts']; pending: number }
export function Auto(props: AutoProps) {
  const { id } = props
  const params = path(id)
  const cal = useData([id, 'cal'], () =>
    optional(read(api.GET('/api/projects/{project_id}/calibrations/latest', { params }))),
  )
  const { run, busy } = useAction()
  return (
    <>
      <Head
        title="Auto-label"
        lead="Let the AI label the frames you have not labeled yet. Frames you labeled or reviewed are never changed."
      />
      <Thresholds key={cal?.id} cal={cal} {...props}>
        <button
          type="button"
          disabled={busy || !props.classes.length}
          onClick={() =>
            run(() => read(api.POST('/api/projects/{project_id}/calibrations', { params, body: {} })))
          }
        >
          {cal ? 'Run calibration again' : 'Run calibration'}
        </button>
      </Thresholds>
    </>
  )
}
function Thresholds({
  id,
  classes,
  counts,
  pending,
  cal,
  children,
}: AutoProps & { cal: S['Calibration'] | null; children: ReactNode }) {
  const { run, busy } = useAction()
  const [search] = useSearchParams()
  const loop = search.get('engine') === 'active_loop'
  const [engine, set] = useState<S['AutoLabelEngine']>(loop || !cal ? 'active_loop' : cal.recommendation)
  const active = cal?.recommendation === 'active_loop'
  const { auto = 0 } = counts
  // Seed frames still waiting for a person are never labeled by the machine.
  const unlabeled = Math.max(0, (counts.unlabeled || 0) - pending)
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
                // The active loop sets its own thresholds, so the calibrated ones only go with zero-shot.
                thresholds:
                  engine === 'zero_shot'
                    ? Object.fromEntries(calibrated.map((c) => [c.class_id, Number(data.get(c.class_id))]))
                    : {},
              },
            }),
          ),
        )
      }}
    >
      <h2>How to label</h2>
      <div className="choices" role="radiogroup" aria-label="Method" style={{ marginTop: 'var(--space-sm)' }}>
        <label className="choice">
          <input
            type="radio"
            name="engine"
            checked={engine === 'active_loop'}
            onChange={() => set('active_loop')}
          />
          <strong>
            Learn from my labels
            {(!cal || active) && <span className="tag in">Recommended</span>}
          </strong>
          <span className="help">
            Active loop. Trains a quick model on the frames you labeled and corrected, then labels the rest.
            Needs no calibration.
          </span>
        </label>
        <label className="choice">
          <input
            type="radio"
            name="engine"
            checked={engine === 'zero_shot'}
            disabled={!calibrated.length}
            onChange={() => set('zero_shot')}
          />
          <strong>
            Search by text prompt
            {cal && !active && <span className="tag in">Recommended</span>}
          </strong>
          <span className="help">
            Zero-shot. Finds objects from the prompts of each class, without training.{' '}
            {calibrated.length ? 'Uses the thresholds below.' : 'Run a calibration first.'}
          </span>
        </label>
      </div>
      <p className="summary">
        {total} {total === 1 ? 'frame' : 'frames'} will be labeled
      </p>
      <p className="help">
        {unlabeled} have no labels yet. Your own labels and reviewed frames stay as they are.
        {pending > 0 &&
          ' ' + pending + ' seed ' + (pending === 1 ? 'frame is' : 'frames are') + ' skipped until you label them on the Label step.'}
      </p>
      <label className="tick">
        <input
          type="checkbox"
          checked={relabel}
          disabled={!auto}
          onChange={(e) => toggle(e.target.checked)}
        />
        Also relabel the {auto} auto-labeled frames nobody has reviewed
      </label>
      <div className="row" style={{ marginTop: 'var(--space-sm)' }}>
        <button
          className="primary large"
          disabled={busy || !total || !classes.length || (engine === 'zero_shot' && !calibrated.length)}
        >
          {relabel ? 'Relabel frames' : 'Label remaining frames'}
        </button>
        {!classes.length && <span className="help">Add a class first.</span>}
      </div>
      <section>
        <div className="title">
          <h2>Calibration</h2>
          {children}
        </div>
        <p className="help">
          Calibration tests the text prompts of each class against your seed frames and picks a score
          threshold. Only the text prompt method needs it.
        </p>
        {!cal ? (
          <Empty title="Not calibrated yet">Label your seed frames, then run a calibration.</Empty>
        ) : (
          <>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Class</th>
                    <th className="num">Precision</th>
                    <th className="num">Recall</th>
                    <th className="num">F1</th>
                    <th>Verdict</th>
                    <th>Score threshold</th>
                  </tr>
                </thead>
                <tbody>
                  {calibrated.map((c) => (
                    <tr key={c.class_id}>
                      <th>{classes.find((x) => x.id === c.class_id)?.name || c.prompt}</th>
                      <td className="num">{pct(c.precision)}</td>
                      <td className="num">{pct(c.recall)}</td>
                      <td className="num">{pct(c.f1)}</td>
                      <td>
                        <span className={'tag ' + (c.verdict === 'good' ? 'in' : 'out')}>
                          {
                            {
                              good: 'Reliable',
                              weak: 'Check the results',
                              poor: 'Often wrong',
                              no_examples: 'No examples yet',
                            }[c.verdict]
                          }
                        </span>
                      </td>
                      <td>
                        <input
                          aria-label={'Threshold for ' + c.prompt}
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
            </div>
            <p className="help" style={{ marginTop: 'var(--space-sm)' }}>
              Precision is the share of predictions that are right. Recall is the share of objects found.
              F1 balances the two. These numbers run optimistic, because the same {cal.seed_frames} seed
              frames were used to tune and to score.
            </p>
          </>
        )}
      </section>
    </form>
  )
}
