import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import {
  api,
  read,
  useAction,
  useData,
  path,
  upload,
  jobs,
  image,
  pct,
  type Props,
  type S,
} from './client'
import { Empty, Head, Title } from './ui'
export function Train({ id, classes }: Props) {
  const params = path(id)
  const options = useData([id, 'options'], () =>
    read(api.GET('/api/projects/{project_id}/training/options', { params })),
  )
  const { defaults, models, reason, warnings, trainable_frames, recommended_model_id } = options
  const recommended = models.find((m) => m.id === recommended_model_id)
  const [config, set] = useState(defaults)
  const { run, busy } = useAction()
  const navigate = useNavigate()
  function start(config: S['TrainConfig']) {
    run(async () => {
      const model = await read(api.POST('/api/projects/{project_id}/runs', { params, body: { config } }))
      navigate('/' + id + '/results?run=' + model.id)
    })
  }
  function number(
    key: keyof S['TrainConfig'],
    title: string,
    help: string,
    min?: number,
    max?: number,
    step: number | 'any' = 1,
    nullable = false,
  ) {
    return (
      <label className="field">
        {title}
        <input
          type="number"
          required={!nullable}
          min={min}
          max={max}
          step={step}
          placeholder={nullable ? 'Auto' : undefined}
          value={String(config[key] ?? '')}
          onChange={(e) => set({ ...config, [key]: e.target.value === '' ? null : +e.target.value })}
        />
        <span className="help">{help}</span>
      </label>
    )
  }
  const split = config.split || {}
  return (
    <>
      <Head
        title="Train"
        lead="Train a detector on every frame you labeled or approved. The defaults are chosen from your answers on the Classes step."
      />
      {trainable_frames < 3 ? (
        <p className="note" role="alert">
          Training needs at least 3 frames you labeled or approved. You have {trainable_frames}.{' '}
          <Link to={'/' + id + '/label'}>Label seed frames</Link> or{' '}
          <Link to={'/' + id + '/review'}>review auto-labeled frames</Link>.
        </p>
      ) : (
        warnings?.map((w) => (
          <p className="note" role="alert" key={w}>
            {w}
          </p>
        ))
      )}
      <div className="pick">
        <div>
          <h2>{recommended?.label}</h2>
          <p>
            {reason} {trainable_frames} frames are ready to train. Licence: {recommended?.license}.
          </p>
        </div>
        <button
          type="button"
          className="primary large"
          disabled={busy || trainable_frames < 3}
          onClick={() => start(defaults)}
        >
          Start training
        </button>
      </div>
      <details style={{ marginTop: 'var(--space-lg)' }}>
        <summary>Advanced settings</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            start(config)
          }}
        >
          <label className="field" style={{ maxWidth: 480, marginBottom: 'var(--space-md)' }}>
            Model
            <select
              value={config.model_id}
              onChange={(e) => set({ ...config, model_id: e.target.value })}
            >
              {models.map((m) => (
                <option value={m.id} key={m.id}>
                  {m.label} ({m.license})
                </option>
              ))}
            </select>
            <span className="help">Architecture and size. Bigger models are more accurate and slower.</span>
          </label>
          <div className="fields">
            {number('epochs', 'Epochs', 'Most passes over the data.', 1, 2000)}
            {number('patience', 'Patience', 'Stop after this many epochs with no gain. 0 turns it off.', 0)}
            {number('batch', 'Batch size', 'Images per step. Empty fits it to GPU memory.', 1, undefined, 1, true)}
            {number('imgsz', 'Image size', 'Input size in pixels. Empty uses the model default.', 128, 2048, 1, true)}
            {number('learning_rate', 'Learning rate', 'Step size of the optimizer. Empty uses the default.', 1e-12, undefined, 'any', true)}
            {number('workers', 'Workers', 'Processes that load data.', 0, 16)}
            {number('seed', 'Random seed', 'The same seed repeats the same shuffle.')}
            {number(
              'include_auto_above',
              'Use unreviewed frames scoring at least',
              'Adds auto-labeled frames nobody reviewed. Empty leaves them out.',
              0,
              1,
              'any',
              true,
            )}
            <label className="tick">
              <input
                type="checkbox"
                checked={config.augment}
                onChange={(e) => set({ ...config, augment: e.target.checked })}
              />
              Augment images to add variety
            </label>
          </div>
          <fieldset>
            <legend>Classes to train</legend>
            <span className="help">Tick none to train all of them.</span>
            <div className="options">
              {classes.map((c) => (
                <label className="tick" key={c.id}>
                  <input
                    type="checkbox"
                    checked={config.class_ids?.includes(c.id) || false}
                    onChange={(e) => {
                      const ids = config.class_ids || []
                      const next = e.target.checked ? [...ids, c.id] : ids.filter((i) => i !== c.id)
                      set({ ...config, class_ids: next.length ? next : null })
                    }}
                  />
                  {c.name}
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend>Data split</legend>
            <span className="help">The three shares must add up to 1.</span>
            <div className="fields">
              <label className="field">
                Strategy
                <select
                  value={split.strategy}
                  onChange={(e) =>
                    set({
                      ...config,
                      split: { ...split, strategy: e.target.value as typeof split.strategy },
                    })
                  }
                >
                  <option value="by_segment">By segment, keeps neighbouring frames together</option>
                  <option value="random">Random (scores can look too good)</option>
                </select>
              </label>
              {(['train', 'val', 'test', 'segment_seconds'] as const).map((k) => (
                <label className="field" key={k}>
                  {
                    {
                      train: 'Train share',
                      val: 'Validation share',
                      test: 'Test share',
                      segment_seconds: 'Segment length (seconds)',
                    }[k]
                  }
                  <input
                    type="number"
                    required
                    min={k === 'segment_seconds' ? 1 : 0}
                    step={k === 'segment_seconds' ? 1 : 'any'}
                    value={split[k] ?? ''}
                    onChange={(e) => set({ ...config, split: { ...split, [k]: +e.target.value } })}
                  />
                </label>
              ))}
            </div>
          </fieldset>
          <p style={{ marginTop: 'var(--space-md)' }}>
            <button disabled={busy}>Start training with these settings</button>
          </p>
        </form>
      </details>
      <section>
        <h2>Model licences</h2>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Model</th>
                <th>Licence</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {models.map((m) => (
                <tr key={m.id}>
                  <th>{m.label}</th>
                  <td>{m.license}</td>
                  <td>{m.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
export function Results({ runs, classes }: Props & { runs: S['ModelRun'][] }) {
  const [selected, set] = useState(new URLSearchParams(location.hash.split('?')[1]).get('run'))
  const run = runs.find((r) => r.id === selected) || runs[0]
  if (!run)
    return (
      <>
        <Head title="Results" lead="Scores, charts and downloads for each training run." />
        <Empty title="No training runs yet">Start a run on the Train step to see its results here.</Empty>
      </>
    )
  return (
    <>
      <Head title="Results" lead="Scores, charts and downloads for each training run.">
        <label className="field">
          Run
          <select value={run.id} onChange={(e) => set(e.target.value)}>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}, {jobs[r.status].toLowerCase()},{' '}
                {new Date(r.created_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })}
              </option>
            ))}
          </select>
        </label>
      </Head>
      <dl className="facts">
        <div>
          <dt>Model</dt>
          <dd>{run.config.model_id}</dd>
        </div>
        <div>
          <dt>Train frames</dt>
          <dd>{run.split_counts.train}</dd>
        </div>
        <div>
          <dt>Validation frames</dt>
          <dd>{run.split_counts.val}</dd>
        </div>
        <div>
          <dt>Test frames</dt>
          <dd>{run.split_counts.test}</dd>
        </div>
      </dl>
      {run.status === 'succeeded' && (
        <Report key={'report' + run.id} run_id={run.id} classes={classes}>
          <Metrics key={run.id} run={run} />
        </Report>
      )}
      {run.status !== 'succeeded' && <Metrics key={run.id} run={run} />}
    </>
  )
}
// Drawn at the element's own pixel width, so axis text is the same size in every card.
function Chart({
  points,
  title,
  maxX,
  maxY = 1,
  unit = 'Epoch',
}: {
  points: number[][]
  title: string
  maxX: number
  maxY?: number
  unit?: string
}) {
  const ref = useRef<HTMLElement>(null)
  const [w, resize] = useState(320)
  const [at, point] = useState<number[]>()
  useEffect(() => {
    const observer = new ResizeObserver(([e]) => resize(Math.max(200, e.contentRect.width)))
    observer.observe(ref.current!)
    return () => observer.disconnect()
  }, [])
  const h = 150
  const left = 36
  const bottom = h - 22
  const x = (v: number) => left + ((w - left - 8) * v) / maxX
  const y = (v: number) => bottom - ((bottom - 8) * v) / maxY
  const last = points.at(-1)
  const shown = at || last
  return (
    <figure className="chart" ref={ref}>
      <figcaption>
        {title}
        <span>
          {shown
            ? (at ? unit + ' ' + +shown[0].toFixed(2) + ': ' : '') + shown[1].toFixed(3)
            : 'Waiting for data'}
        </span>
      </figcaption>
      <svg
        role="img"
        aria-label={title + (last ? ', latest value ' + last[1].toFixed(3) : '')}
        width={w}
        height={h}
        viewBox={'0 0 ' + w + ' ' + h}
        onMouseLeave={() => point(undefined)}
        onMouseMove={(e) => {
          if (!points.length) return
          const px = e.clientX - e.currentTarget.getBoundingClientRect().left
          point(points.reduce((a, b) => (Math.abs(x(b[0]) - px) < Math.abs(x(a[0]) - px) ? b : a)))
        }}
      >
        <path
          className="axis"
          d={'M' + left + ' 8V' + bottom + 'H' + (w - 8) + ' M' + left + ' ' + y(maxY / 2) + 'H' + (w - 8) + ' M' + left + ' 8H' + (w - 8)}
        />
        <text x={left - 6} y="12" textAnchor="end">
          {+maxY.toFixed(2)}
        </text>
        <text x={left - 6} y={bottom} textAnchor="end">
          0
        </text>
        <text x={left} y={h - 4}>
          0
        </text>
        <text x={w - 8} y={h - 4} textAnchor="end">
          {maxX}
        </text>
        <polyline className="line" points={points.map(([a, b]) => x(a) + ',' + y(b)).join(' ')} />
        {at && (
          <>
            <path className="axis at" d={'M' + x(at[0]) + ' 8V' + bottom} />
            <circle cx={x(at[0])} cy={y(at[1])} r="4" />
          </>
        )}
      </svg>
    </figure>
  )
}
function Metrics({ run }: { run: S['ModelRun'] }) {
  const saved = useData(['metrics', run.id], () =>
    read(api.GET('/api/runs/{run_id}/metrics', { params: { path: { run_id: run.id } } })),
  )
  const { data = [] } = useQuery<S['EpochMetric'][]>({ queryKey: ['live', run.job_id], enabled: false })
  const metrics = [...new Map([...saved, ...data].map((m) => [m.epoch, m])).values()].sort(
    (a, b) => a.epoch - b.epoch,
  )
  return (
    <section>
      <Title note={'epoch ' + (metrics.at(-1)?.epoch || 0) + ' of ' + run.config.epochs}>Training progress</Title>
      <div className="plots">
        {(['train_loss', 'val_loss', 'map50', 'map50_95'] as const).map((k) => {
          const points = metrics.flatMap((m) => (m[k] == null ? [] : [[m.epoch, m[k]]]))
          return (
            <Chart
              key={k}
              title={
                {
                  train_loss: 'Training loss',
                  val_loss: 'Validation loss',
                  map50: 'mAP50',
                  map50_95: 'mAP50-95',
                }[k]
              }
              points={points}
              maxX={run.config.epochs || 100}
              maxY={Math.max(1, ...points.map((p) => p[1]))}
            />
          )
        })}
      </div>
    </section>
  )
}
function Report({
  run_id,
  classes,
  children,
}: {
  run_id: string
  classes: Props['classes']
  children: React.ReactNode
}) {
  const params = { path: { run_id } }
  const report = useData(['report', run_id], () =>
    read(api.GET('/api/runs/{run_id}/report', { params })),
  )
  const previews = useData(['previews', run_id], () =>
    read(api.GET('/api/runs/{run_id}/previews', { params })),
  )
  const predictions = useData(['predictions', run_id], () =>
    read(api.GET('/api/runs/{run_id}/predictions', { params })),
  )
  const { run, busy } = useAction()
  const demo = useData(['health'], () => read(api.GET('/api/health'))).mode === 'mock'
  const { labels, matrix } = report.confusion
  const [index, set] = useState(0)
  const frame = previews[index]
  const size = (bytes: number) =>
    bytes > 0 && bytes < 10000
      ? 'under 0.01 MB'
      : (bytes / 1e6).toLocaleString('en-US', { maximumFractionDigits: 2 }) + ' MB'
  return (
    <>
      <section>
        <Title note={'best epoch ' + report.best_epoch}>
          Scores on the {report.evaluated_on === 'test' ? 'test' : 'validation'} set
        </Title>
        <dl className="stats">
          <div>
            <dt>mAP50</dt>
            <dd>{pct(report.map50)}</dd>
          </div>
          <div>
            <dt>mAP50-95</dt>
            <dd>{pct(report.map50_95)}</dd>
          </div>
          <div>
            <dt>Precision</dt>
            <dd>{pct(report.precision)}</dd>
          </div>
          <div>
            <dt>Recall</dt>
            <dd>{pct(report.recall)}</dd>
          </div>
        </dl>
        <p className="help" style={{ marginTop: 'var(--space-sm)' }}>
          mAP is the overall detection score, higher is better. Precision is the share of detections that
          are right. Recall is the share of objects found.
        </p>
      </section>
      <div className="columns" style={{ marginTop: 'var(--space-xl)' }}>
        <section>
          <h2>Downloads</h2>
          {demo && <p className="help">In demo mode these are placeholder files, not a trained model.</p>}
          <ul className="ruled">
            {report.artifacts.map((a) => (
              <li key={a.name}>
                <span className="grow name">{a.name}</span>
                <span className="muted num">{size(a.size_bytes)}</span>
                <a className="btn" href={a.url} download>
                  Download
                </a>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h2>Try the model</h2>
          {demo && <p className="help">In demo mode your file comes back unchanged, with no boxes drawn.</p>}
          <label className="field">
            New image or video
            <input
              disabled={busy}
              type="file"
              accept="image/*,video/*"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) run(() => upload('/api/runs/' + run_id + '/predictions', f))
                e.target.value = ''
              }}
            />
          </label>
          {predictions.length > 0 && (
            <ul className="ruled" style={{ marginTop: 'var(--space-sm)' }}>
              {predictions.map((p) => (
                <li key={p.id} style={{ flexWrap: 'wrap' }}>
                  <span className="grow name">{p.filename}</span>
                  <span className={'tag ' + (p.status === 'succeeded' ? 'in' : '')}>{jobs[p.status]}</span>
                  {p.media_url && (
                    <>
                      <a className="btn" href={p.media_url} download>
                        Download
                      </a>
                      {p.kind === 'video' ? (
                        <video className="result" controls preload="metadata" src={p.media_url} />
                      ) : (
                        <img className="result" alt={'Prediction for ' + p.filename} src={p.media_url} />
                      )}
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      {children}
      <div className="columns" style={{ marginTop: 'var(--space-xl)' }}>
        <section>
          <h2>Scores by class</h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Class</th>
                  {['Precision', 'Recall', 'AP50', 'AP50-95', 'Objects'].map((x) => (
                    <th className="num" key={x}>
                      {x}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {report.per_class.map((c) => (
                  <tr key={c.class_id}>
                    <th>{c.name}</th>
                    {[c.precision, c.recall, c.ap50, c.ap50_95].map((x, i) => (
                      <td className="num" key={i}>
                        {pct(x)}
                      </td>
                    ))}
                    <td className="num">{c.support}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <section>
          <h2>Confusion matrix</h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Labeled as, by row</th>
                  {labels.map((l, i) => (
                    <th className="num" key={i}>
                      {l}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {matrix.map((row, i) => (
                  <tr key={i}>
                    <th>{labels[i]}</th>
                    {row.map((n, j) => (
                      <td key={j} className={'num' + (i === j ? ' hit' : '')}>
                        {n}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="help" style={{ marginTop: 'var(--space-xs)' }}>
            Columns are what the model predicted. The shaded cells are correct.
          </p>
        </section>
      </div>
      <section>
        <h2>Precision against recall</h2>
        <div className="plots">
          {report.per_class.map((c) => (
            <Chart key={c.class_id} title={c.name} points={c.pr_curve} maxX={1} unit="Recall" />
          ))}
        </div>
      </section>
      {frame && (
        <section>
          <div className="title">
            <h2>Compare on a frame</h2>
            <select aria-label="Example frame" value={index} onChange={(e) => set(+e.target.value)}>
              {previews.map((x, i) => (
                <option key={x.frame_id} value={i}>
                  Frame {i + 1}
                </option>
              ))}
            </select>
          </div>
          <div className="columns">
            {(['truth', 'predicted'] as const).map((kind) => (
              <Preview key={kind + frame.frame_id} frame={frame} kind={kind} classes={classes} />
            ))}
          </div>
        </section>
      )}
    </>
  )
}
function Preview({
  frame,
  kind,
  classes,
}: {
  frame: S['FramePrediction']
  kind: 'truth' | 'predicted'
  classes: Props['classes']
}) {
  const [size, set] = useState([1, 1])
  return (
    <figure className="compare">
      <figcaption>{kind === 'truth' ? 'Your labels' : 'Model prediction'}</figcaption>
      <div className="overlay">
        <img
          alt=""
          src={image(frame.frame_id)}
          onLoad={(e) => set([e.currentTarget.naturalWidth, e.currentTarget.naturalHeight])}
        />
        <svg viewBox={'0 0 ' + size.join(' ')} role="img" aria-label={frame[kind].length + ' boxes'}>
          {frame[kind].map(({ bbox: [x, y, w, h], class_id, score }, i) => {
            const c = classes.find((c) => c.id === class_id)
            return (
              <g key={i}>
                <rect
                  x={x}
                  y={y}
                  width={w}
                  height={h}
                  stroke={c?.color || 'currentColor'}
                  strokeWidth="3"
                  fill="none"
                />
                <text x={x} y={y + 18}>
                  {c?.name} {kind === 'predicted' && pct(score)}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
    </figure>
  )
}
