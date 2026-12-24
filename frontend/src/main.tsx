import { Component, Suspense, useEffect, useState, lazy, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, Routes, Route, useParams } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { cache, api, path, read, image, useAction, useData, pct, type S, jobs } from './client'
import { Data, Interview, Auto } from './Prepare'
import { Train, Results } from './Training'
import './style.css'
const Editor = lazy(() => import('./Editor'))
class Boundary extends Component<{ children: ReactNode }> {
  state = { error: '' }
  static getDerivedStateFromError(error: Error) {
    return { error: error.message }
  }
  render() {
    return this.state.error ? (
      <p role="alert">
        {this.state.error} <button onClick={() => location.reload()}>Coba lagi</button>
      </p>
    ) : (
      <Suspense fallback={<p role="status">Memuat…</p>}>{this.props.children}</Suspense>
    )
  }
}
function Projects() {
  const list = useData(['projects'], () => read(api.GET('/api/projects')))
  const { run, busy } = useAction()
  return (
    <>
      <h1>Project</h1>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget
          const name = String(new FormData(form).get('name')).trim()
          if (name)
            run(async () => {
              await read(api.POST('/api/projects', { body: { name } }))
              form.reset()
            })
        }}
      >
        <input
          name="name"
          placeholder="Nama project baru"
          aria-label="Nama project baru"
          required
          maxLength={120}
        />
        <button className="primary" disabled={busy}>
          Buat project
        </button>
      </form>
      {!list.length && <p>Belum ada project.</p>}
      <div className="cards">
        {list.map(({ id, name, counts: c, cover_frame_id }) => {
          const completed = (c.labeled || 0) + (c.reviewed || 0)
          return (
            <article key={id}>
              <Link to={'/' + id + '/data'}>
                {cover_frame_id ? (
                  <img alt="" src={image(cover_frame_id, true)} />
                ) : (
                  <div className="blank">Belum ada gambar</div>
                )}
                <h2>{name}</h2>
              </Link>
              {completed} dari {c.frames || 0} frame siap train
              <progress value={completed} max={c.frames || 1} />
              <button
                disabled={busy}
                onClick={() => {
                  const next = prompt('Nama project', name)?.trim()
                  if (next)
                    run(() =>
                      read(
                        api.PATCH('/api/projects/{project_id}', {
                          params: path(id),
                          body: { name: next },
                        }),
                      ),
                    )
                }}
              >
                Ubah nama
              </button>
              <button
                disabled={busy}
                onClick={() => {
                  if (confirm('Hapus project ' + name + ' beserta seluruh datanya?'))
                    run(() => read(api.DELETE('/api/projects/{project_id}', { params: path(id) })))
                }}
              >
                Hapus
              </button>
            </article>
          )
        })}
      </div>
    </>
  )
}
function Live({ job }: { job: S['Job'] }) {
  const [event, set] = useState<S['JobEvent']>()
  const [offline, connectionLost] = useState(false)
  const { run, busy } = useAction()
  useEffect(() => {
    const stream = new EventSource('/api/jobs/' + job.id + '/stream')
    stream.onerror = () => {
      connectionLost(true)
      void cache.invalidateQueries({ queryKey: [job.project_id, 'jobs'] })
    }
    stream.onopen = () => connectionLost(false)
    function update(e: MessageEvent) {
      const data: S['JobEvent'] = JSON.parse(e.data)
      set(data)
      if (data.type === 'end') {
        stream.close()
        void cache.invalidateQueries()
      }
      if (data.metric)
        cache.setQueryData<S['EpochMetric'][]>(['live', job.id], (old) => [
          ...(old || []).filter((x) => x.epoch !== data.metric!.epoch),
          data.metric!,
        ])
    }
    for (const name of ['progress', 'metric', 'end'])
      stream.addEventListener(name, update as EventListener)
    return () => stream.close()
  }, [job.id, job.project_id])
  const value = event || job
  return (
    <div className="row">
      {offline ? 'Koneksi terputus, mencoba lagi…' : value.message || jobs[value.status]}{' '}
      <progress value={value.progress} /> {pct(value.progress)}
      <button
        disabled={busy}
        onClick={() =>
          run(() =>
            read(api.POST('/api/jobs/{job_id}/cancel', { params: { path: { job_id: job.id } } })),
          )
        }
      >
        Batal
      </button>
    </div>
  )
}
const stages = ['Data', 'Interview', 'Label', 'Auto-label', 'Review', 'Train', 'Hasil']
function Project() {
  const { id = '', stage } = useParams()
  const params = path(id)
  const p = useData([id], () => read(api.GET('/api/projects/{project_id}', { params })))
  const classes = useData([id, 'classes'], () =>
    read(api.GET('/api/projects/{project_id}/classes', { params })),
  )
  const history = useData([id, 'jobs'], () =>
    read(api.GET('/api/projects/{project_id}/jobs', { params })),
  )
  const runs = useData([id, 'runs'], () => read(api.GET('/api/projects/{project_id}/runs', { params })))
  const c = p.counts
  const seeds = useData([id, 'pendingSeeds'], () =>
    read(
      api.GET('/api/projects/{project_id}/frames', {
        params: { ...params, query: { is_seed: true, status: 'unlabeled', limit: 1 } },
      }),
    ),
  )
  const done = [
    !!c.frames,
    !!classes.length,
    !!c.seeds && !seeds.total,
    history.some((j) => j.kind === 'autolabel' && j.status === 'succeeded') ||
      !!(c.auto || c.reviewed || c.rejected),
    !c.auto && !!(c.reviewed || c.rejected),
    runs.some((r) => r.status === 'succeeded'),
    runs.some((r) => r.status === 'succeeded'),
  ]
  const current = stages.findIndex((s) => s.toLowerCase() === stage)
  const next = stages[done.indexOf(false)]
  const props = { id, classes }
  return (
    <>
      <header>
        <div className="row">
          <strong>{p.name}</strong>
          <small>
            {c.frames} frame · {classes.length} class
          </small>
          {next ? (
            <Link to={'/' + id + '/' + next.toLowerCase()}>Lanjut ke {next} →</Link>
          ) : (
            'Semua tahap selesai'
          )}
        </div>
        <nav>
          {stages.map((s, i) => (
            <Link
              key={s}
              aria-current={current === i ? 'step' : undefined}
              to={'/' + id + '/' + s.toLowerCase()}
            >
              <span aria-label={done[i] ? 'Selesai' : 'Belum selesai'}>{done[i] ? '✓' : i + 1}</span> {s}
            </Link>
          ))}
        </nav>
        {history
          .filter((j) => ['queued', 'running'].includes(j.status))
          .map((job) => (
            <Live key={job.id} job={job} />
          ))}
        {history[0]?.status === 'failed' && <p role="alert">{history[0].error || history[0].message}</p>}
      </header>
      <Boundary key={id + stage}>
        {[
          <Data {...props} />,
          <Interview {...props} />,
          <Editor {...props} />,
          <Auto {...props} counts={c} />,
          <Editor {...props} review />,
          <Train {...props} />,
          <Results {...props} runs={runs} />,
        ][current] || 'Tahap tidak ditemukan'}
      </Boundary>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={cache}>
    <HashRouter>
      <main>
        <Link className="brand" to="/">
          AL&T　/　Project
        </Link>
        <Boundary>
          <Routes>
            <Route path="/" element={<Projects />} />
            <Route path="/:id/:stage" element={<Project />} />
          </Routes>
        </Boundary>
      </main>
    </HashRouter>
  </QueryClientProvider>,
)
