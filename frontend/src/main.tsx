import { Component, Suspense, useEffect, useState, useSyncExternalStore, lazy, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, Navigate, Routes, Route, useLocation, useParams } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import '@fontsource-variable/epilogue'
import { cache, api, path, read, image, useAction, useData, pct, notice, type S, jobs } from './client'
import { Data, Interview, Auto } from './Prepare'
import { Train, Results } from './Training'
import { Check, Empty, Head, Skeleton } from './ui'
import './style.css'
const Editor = lazy(() => import('./Editor'))
class Boundary extends Component<{ children: ReactNode }> {
  state = { error: '' }
  static getDerivedStateFromError(error: Error) {
    return { error: error.message }
  }
  render() {
    return this.state.error ? (
      <div className="alert" role="alert">
        <p>This screen could not load. {this.state.error}</p>
        <p>
          <button type="button" onClick={() => location.reload()}>
            Reload
          </button>
        </p>
      </div>
    ) : (
      <Suspense fallback={<Skeleton />}>{this.props.children}</Suspense>
    )
  }
}
function Banner() {
  const message = useSyncExternalStore(notice.watch, notice.read)
  const { pathname } = useLocation()
  useEffect(() => notice.clear(), [pathname])
  if (!message) return null
  return (
    <div className={'banner' + (message.error ? ' error' : '')} role={message.error ? 'alert' : 'status'}>
      {message.text}
      <button type="button" onClick={notice.clear}>
        Dismiss
      </button>
    </div>
  )
}
function Demo() {
  const health = useData(['health'], () => read(api.GET('/api/health')))
  if (health.mode !== 'mock') return null
  return (
    <p className="demo">
      <strong>Demo mode.</strong> Labels, scores, exports and model files are simulated, and all data
      resets when the server restarts.
    </p>
  )
}
function Projects() {
  const list = useData(['projects'], () => read(api.GET('/api/projects')))
  const { run, busy } = useAction()
  return (
    <>
      <Head
        title="Projects"
        lead="One project takes a set of images or video and turns it into one object detection model."
      />
      <form
        className="create"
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
        <label className="field">
          New project
          <input name="name" placeholder="Warehouse helmets" autoComplete="off" required maxLength={120} />
        </label>
        <button className="primary" disabled={busy}>
          Create project
        </button>
      </form>
      {!list.length && (
        <Empty title="No projects yet">Name your first project above. You add images or video next.</Empty>
      )}
      <ul className="ruled">
        {list.map(({ id, name, counts: c, cover_frame_id }) => {
          const completed = (c.labeled || 0) + (c.reviewed || 0)
          return (
            <li key={id}>
              <Link className="thumb" to={'/' + id + '/data'} tabIndex={-1} aria-hidden="true">
                {cover_frame_id ? <img alt="" src={image(cover_frame_id, true)} /> : 'No images yet'}
              </Link>
              <div className="grow">
                <Link className="name" to={'/' + id + '/data'}>
                  {name}
                </Link>
                <div className="ready">
                  <progress aria-label={name + ', frames ready to train'} value={completed} max={c.frames || 1} />
                  {completed} of {c.frames || 0} frames ready to train
                </div>
              </div>
              <div className="actions">
                <Link className="btn" to={'/' + id + '/data'}>
                  Open
                </Link>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    const next = prompt('Project name', name)?.trim()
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
                  Rename
                </button>
                <button
                  type="button"
                  className="danger"
                  disabled={busy}
                  onClick={() => {
                    if (confirm('Delete project ' + name + ' and all of its data?'))
                      run(() => read(api.DELETE('/api/projects/{project_id}', { params: path(id) })))
                  }}
                >
                  Delete
                </button>
              </div>
            </li>
          )
        })}
      </ul>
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
    <div className="job" role="status">
      <strong>{work[job.kind] || job.kind}</strong>
      <span>{offline ? 'Connection lost, retrying' : value.message || jobs[value.status]}</span>
      <progress aria-label={(work[job.kind] || job.kind) + ' progress'} value={value.progress} />
      <span className="num">{pct(value.progress)}</span>
      <button
        type="button"
        disabled={busy}
        onClick={() =>
          run(() =>
            read(api.POST('/api/jobs/{job_id}/cancel', { params: { path: { job_id: job.id } } })),
          )
        }
      >
        Cancel
      </button>
    </div>
  )
}
const work: Record<string, string> = {
  extract: 'Extracting frames',
  suggest: 'Suggesting classes',
  calibrate: 'Calibrating',
  autolabel: 'Auto-labeling',
  train: 'Training',
  predict: 'Running the model',
  export: 'Exporting',
}
const steps = [
  ['data', 'Data'],
  ['classes', 'Classes'],
  ['label', 'Label'],
  ['auto-label', 'Auto-label'],
  ['review', 'Review'],
  ['train', 'Train'],
  ['results', 'Results'],
]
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
  const assets = useData([id, 'assets'], () =>
    read(api.GET('/api/projects/{project_id}/assets', { params })),
  )
  const trained = runs.filter((r) => r.status === 'succeeded').length
  // A step is done when nothing is left for it to do, not because it ran once.
  const waiting = assets.filter((a) => !a.frame_count).length
  const machine = Math.max(0, (c.unlabeled || 0) - seeds.total)
  const labeled = !!c.frames && !machine
  const done = [
    !!c.frames && !waiting,
    !!classes.length,
    !!c.seeds && !seeds.total,
    labeled,
    !c.auto && !!(c.reviewed || c.rejected || labeled),
    !!trained,
    !!trained,
  ]
  const some = (n = 0, word = '') => n + ' ' + word + (n === 1 ? '' : 's')
  const hints = [
    waiting ? some(waiting, 'file') + ' to extract' : some(c.frames, 'frame'),
    some(classes.length, 'class').replace('classs', 'classes'),
    c.seeds ? c.seeds - seeds.total + ' of ' + some(c.seeds, 'seed') : 'No seeds yet',
    machine + ' to label',
    (c.auto || 0) + ' to review',
    some(runs.length, 'run'),
    trained ? trained + ' trained' : 'No model yet',
  ]
  const current = steps.findIndex(([slug]) => slug === stage)
  const next = steps[done.indexOf(false)]
  const active = history.filter((j) => ['queued', 'running'].includes(j.status))
  const props = { id, classes }
  return (
    <>
      <div className="top">
        <header className="bar">
          <div>
            <Link className="brand" to="/" aria-label="AL&T, all projects">
              AL&T
            </Link>
            <div className="crumb">
              <strong>{p.name}</strong>
            </div>
            <span className="push muted">{next ? '' : 'Every step is done'}</span>
            {next && next[0] !== stage && (
              <Link className="btn" to={'/' + id + '/' + next[0]}>
                Continue to {next[1]}
              </Link>
            )}
          </div>
        </header>
        <nav className="rail" aria-label="Steps">
          <ol>
            {steps.map(([slug, label], i) => (
              <li key={slug}>
                <Link aria-current={current === i ? 'step' : undefined} to={'/' + id + '/' + slug}>
                  <span className={'mark' + (done[i] ? ' done' : '')}>
                    {done[i] ? <Check /> : i + 1}
                    <span className="visually-hidden">{done[i] ? 'Done' : 'Not done'}</span>
                  </span>
                  <span>
                    <b>{label}</b>
                    <small>{hints[i]}</small>
                  </span>
                </Link>
              </li>
            ))}
          </ol>
        </nav>
        {active.length > 0 && (
          <div className="jobs">
            {active.map((job) => (
              <Live key={job.id} job={job} />
            ))}
          </div>
        )}
        <Demo />
        <Banner />
      </div>
      <main className="page">
        {history[0]?.status === 'failed' && (
          <div className="alert" role="alert">
            The last job failed. {history[0].error || history[0].message}
          </div>
        )}
        <Boundary key={id + stage}>
          {[
            <Data {...props} />,
            <Interview {...props} />,
            <Editor {...props} frames={c.frames || 0} />,
            <Auto {...props} counts={c} pending={seeds.total} />,
            <Editor {...props} frames={c.frames || 0} review />,
            <Train {...props} />,
            <Results {...props} runs={runs} />,
          ][current] || <Empty title="This step does not exist">Pick a step from the rail above.</Empty>}
        </Boundary>
      </main>
    </>
  )
}
function Home() {
  return (
    <>
      <div className="top">
        <header className="bar">
          <div>
            <Link className="brand" to="/" aria-label="AL&T, all projects">
              AL&T
            </Link>
            <span className="muted">Auto Label & Training</span>
          </div>
        </header>
        <Demo />
        <Banner />
      </div>
      <main className="page">
        <Boundary>
          <Projects />
        </Boundary>
      </main>
    </>
  )
}
// Older links used Indonesian step names.
function Moved({ to }: { to: string }) {
  const { id = '' } = useParams()
  return <Navigate replace to={'/' + id + '/' + to + useLocation().search} />
}
createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={cache}>
    <HashRouter>
      <Boundary>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/:id/interview" element={<Moved to="classes" />} />
          <Route path="/:id/hasil" element={<Moved to="results" />} />
          <Route path="/:id/:stage" element={<Project />} />
        </Routes>
      </Boundary>
    </HashRouter>
  </QueryClientProvider>,
)
