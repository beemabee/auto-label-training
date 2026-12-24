import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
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
      navigate('/' + id + '/hasil?run=' + model.id)
    })
  }
  function number(
    key: keyof S['TrainConfig'],
    title: string,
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
          placeholder="Otomatis"
          value={String(config[key] ?? '')}
          onChange={(e) => set({ ...config, [key]: e.target.value === '' ? null : +e.target.value })}
        />
      </label>
    )
  }
  const split = config.split || {}
  return (
    <>
      <h1>Train model</h1>
      <h2>
        {recommended?.label} · {trainable_frames} frame siap train
      </h2>
      <p>
        {reason} {recommended?.license}
      </p>
      {warnings?.map((w) => (
        <p role="alert" key={w}>
          {w}
        </p>
      ))}
      <button className="primary large" disabled={busy} onClick={() => start(defaults)}>
        Train dengan pengaturan bawaan
      </button>
      <details>
        <summary>Lanjutan</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            start(config)
          }}
        >
          <label>
            Pilih arsitektur dan ukuran model{' '}
            <select
              value={config.model_id}
              onChange={(e) => set({ ...config, model_id: e.target.value })}
            >
              {models.map((m) => (
                <option value={m.id} key={m.id}>
                  {m.label} · {m.license}
                </option>
              ))}
            </select>
          </label>
          <div className="fields">
            {number('epochs', 'Epoch · batas putaran', 1, 2000)}
            {number('patience', 'Patience · tunggu perbaikan (0 untuk nonaktif)', 0)}
            {number('batch', 'Batch · gambar per langkah, kosong sesuai VRAM', 1, undefined, 1, true)}
            {number('imgsz', 'Ukuran input dalam piksel, kosong mengikuti model', 128, 2048, 1, true)}
            {number(
              'learning_rate',
              'Learning rate · besar langkah optimasi',
              1e-12,
              undefined,
              'any',
              true,
            )}
            {number('workers', 'Worker · proses pemuat data', 0, 16)}
            {number('seed', 'Seed · ulangi pengacakan yang sama')}
            {number(
              'include_auto_above',
              'Ambang frame otomatis tanpa review, kosong untuk abaikan',
              0,
              1,
              'any',
              true,
            )}
            <label>
              <input
                type="checkbox"
                checked={config.augment}
                onChange={(e) => set({ ...config, augment: e.target.checked })}
              />
              Augmentasi untuk menambah variasi gambar
            </label>
          </div>
          <fieldset>
            <legend>Class yang dilatih · kosong berarti semua</legend>
            {classes.map((c) => (
              <label key={c.id}>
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
          </fieldset>
          <fieldset>
            <legend>Pembagian data · total harus 1</legend>
            <label>
              Strategi{' '}
              <select
                value={split.strategy}
                onChange={(e) =>
                  set({
                    ...config,
                    split: { ...split, strategy: e.target.value as typeof split.strategy },
                  })
                }
              >
                <option value="by_segment">Per segmen agar frame berdekatan tetap bersama</option>
                <option value="random">Acak (skor bisa terlalu tinggi)</option>
              </select>
            </label>
            {(['train', 'val', 'test', 'segment_seconds'] as const).map((k) => (
              <label key={k}>
                {
                  {
                    train: ' Latih',
                    val: ' Validasi',
                    test: ' Uji',
                    segment_seconds: ' Durasi segmen (detik)',
                  }[k]
                }{' '}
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
          </fieldset>
          <button className="primary" disabled={busy}>
            Train dengan penyesuaian
          </button>
        </form>
      </details>
      <h2>Lisensi model</h2>
      <table>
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
    </>
  )
}
export function Results({ runs, classes }: Props & { runs: S['ModelRun'][] }) {
  const [selected, set] = useState(new URLSearchParams(location.hash.split('?')[1]).get('run'))
  const run = runs.find((r) => r.id === selected) || runs[0]
  if (!run) return <p>Belum ada run. Mulai train untuk melihat hasil.</p>
  return (
    <>
      <div className="row">
        <h1>Hasil</h1>
        <select aria-label="Run" value={run.id} onChange={(e) => set(e.target.value)}>
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name} · {jobs[r.status]} · {new Date(r.created_at).toLocaleString('id')}
            </option>
          ))}
        </select>
        {run.config.model_id} · Latih {run.split_counts.train} / Validasi {run.split_counts.val} / Uji{' '}
        {run.split_counts.test}
      </div>
      <Metrics key={run.id} run={run} />
      {run.status === 'succeeded' && (
        <Report key={'report' + run.id} run_id={run.id} classes={classes} />
      )}
    </>
  )
}
function Chart({
  points,
  title,
  maxX,
  maxY = 1,
}: {
  points: number[][]
  title: string
  maxX: number
  maxY?: number
}) {
  return (
    <figure>
      <figcaption>
        {title} · {points.at(-1)?.[1].toFixed(3) ?? 'Menunggu data'}
      </figcaption>
      <svg role="img" aria-label={title} viewBox="0 0 360 148">
        <path d="M45 10V124H350 M45 67H350 M45 10H350" stroke="#bac6cc" fill="none" />
        <g fontSize="12">
          <text x="2" y="15">
            {maxY.toFixed(2)}
          </text>
          <text x="28" y="140">
            0
          </text>
          <text x="350" textAnchor="end" y="140">
            {maxX}
          </text>
        </g>
        <polyline
          points={points
            .map(([x, y]) => 45 + (305 * x) / maxX + ',' + (124 - (114 * y) / maxY))
            .join(' ')}
          fill="none"
          stroke="#087264"
          strokeWidth="2.5"
        />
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
    <>
      <h2>
        Epoch {metrics.at(-1)?.epoch || 0} / {run.config.epochs}
      </h2>
      <div className="plots">
        {(['train_loss', 'val_loss', 'map50', 'map50_95'] as const).map((k) => {
          const points = metrics.flatMap((m) => (m[k] == null ? [] : [[m.epoch, m[k]]]))
          return (
            <Chart
              key={k}
              title={
                {
                  train_loss: 'Loss latih',
                  val_loss: 'Loss validasi',
                  map50: 'mAP50',
                  map50_95: 'mAP50–95',
                }[k]
              }
              points={points}
              maxX={run.config.epochs || 100}
              maxY={Math.max(1, ...points.map((p) => p[1]))}
            />
          )
        })}
      </div>
    </>
  )
}
function Report({ run_id, classes }: { run_id: string; classes: Props['classes'] }) {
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
  const { labels, matrix } = report.confusion
  const [index, set] = useState(0)
  const frame = previews[index]
  return (
    <>
      <h2>
        Evaluasi pada data {report.evaluated_on} · Epoch terbaik {report.best_epoch}
      </h2>
      <div className="row">
        <span>mAP50 {pct(report.map50)}</span>
        <span>mAP50–95 {pct(report.map50_95)}</span>
        <span>Precision {pct(report.precision)}</span>
        <span>Recall {pct(report.recall)}</span>
      </div>
      <div className="row">
        {report.artifacts.map((a) => (
          <a key={a.name} href={a.url} download>
            ↓ {a.name} (
            {a.size_bytes > 0 && a.size_bytes < 10000
              ? '< 0,01'
              : (a.size_bytes / 1e6).toLocaleString('id-ID', { maximumFractionDigits: 2 })}{' '}
            MB)
          </a>
        ))}
      </div>
      <h2>Coba model</h2>
      <label>
        Gambar atau video baru{' '}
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
      {predictions.map((p) => (
        <div key={p.id}>
          {p.filename} · {jobs[p.status]}
          {p.media_url && (
            <>
              <a href={p.media_url} download>
                {' '}
                Unduh
              </a>
              {p.kind === 'video' ? (
                <video controls src={p.media_url} />
              ) : (
                <img className="result" alt="Prediksi" src={p.media_url} />
              )}
            </>
          )}
        </div>
      ))}
      <div className="columns">
        <section>
          <h2>Metrik per class</h2>
          <table>
            <thead>
              <tr>
                {['Class', 'Precision', 'Recall', 'AP50', 'AP50–95', 'Objek'].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {report.per_class.map((c) => (
                <tr key={c.class_id}>
                  <th>{c.name}</th>
                  {[c.precision, c.recall, c.ap50, c.ap50_95].map((x, i) => (
                    <td key={i}>{pct(x)}</td>
                  ))}
                  <td>{c.support}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section>
          <h2>Confusion matrix</h2>
          <table>
            <thead>
              <tr>
                <th>Label ↓ / Prediksi →</th>
                {labels.map((l, i) => (
                  <th key={i}>{l}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.map((row, i) => (
                <tr key={i}>
                  <th>{labels[i]}</th>
                  {row.map((n, j) => (
                    <td key={j} style={{ background: i === j ? '#ccebe4' : undefined }}>
                      {n}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>
      <h2>Kurva PR · precision terhadap recall</h2>
      <div className="plots">
        {report.per_class.map((c) => (
          <Chart key={c.class_id} title={c.name} points={c.pr_curve} maxX={1} />
        ))}
      </div>
      {frame && (
        <>
          <h2>Perbandingan frame</h2>
          <select aria-label="Contoh frame" value={index} onChange={(e) => set(+e.target.value)}>
            {previews.map((x, i) => (
              <option key={x.frame_id} value={i}>
                Frame {i + 1}
              </option>
            ))}
          </select>
          <div className="columns">
            {(['truth', 'predicted'] as const).map((kind) => (
              <Preview key={kind + frame.frame_id} frame={frame} kind={kind} classes={classes} />
            ))}
          </div>
        </>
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
    <figure>
      <figcaption>{kind === 'truth' ? 'Label' : 'Prediksi'}</figcaption>
      <div className="overlay">
        <img
          alt="Frame evaluasi"
          src={image(frame.frame_id)}
          onLoad={(e) => set([e.currentTarget.naturalWidth, e.currentTarget.naturalHeight])}
        />
        <svg viewBox={'0 0 ' + size.join(' ')}>
          {frame[kind].map(({ bbox: [x, y, w, h], class_id, score }, i) => {
            const c = classes.find((c) => c.id === class_id)
            return (
              <g key={i}>
                <rect
                  x={x}
                  y={y}
                  width={w}
                  height={h}
                  stroke={c?.color || 'yellow'}
                  strokeWidth="3"
                  fill="none"
                />
                <text x={x} y={y + 18} fill="white" stroke="black" strokeWidth="3" paintOrder="stroke">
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
