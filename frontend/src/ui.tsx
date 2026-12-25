import type { ReactNode } from 'react'
import { status, type S } from './client'
export function Check() {
  return (
    <svg className="check" viewBox="0 0 16 16" aria-hidden="true">
      <path
        d="M3 8.5l3.2 3.2L13 4.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}
export function Head({ title, lead, children }: { title: string; lead: string; children?: ReactNode }) {
  return (
    <div className="head">
      <div>
        <h1>{title}</h1>
        <p className="lead">{lead}</p>
      </div>
      {children && <div className="actions">{children}</div>}
    </div>
  )
}
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children}
    </div>
  )
}
const kinds = { unlabeled: 'out', labeled: 'in', auto: '', reviewed: 'in', rejected: 'out' }
export function State({ value }: { value: S['FrameStatus'] }) {
  return <span className={'tag ' + kinds[value]}>{status[value]}</span>
}
export function Keys({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="keys">
      {rows.map(([keys, what]) => (
        <div key={keys}>
          <dt>
            {keys.split(' ').map((k) => (
              <kbd key={k}>{k}</kbd>
            ))}
          </dt>
          <dd>{what}</dd>
        </div>
      ))}
    </dl>
  )
}
export function Skeleton() {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      <i />
      <i />
      <i />
    </div>
  )
}
export function Title({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return (
    <div className="h2">
      <h2>{children}</h2>
      {note != null && <span className="count">{note}</span>}
    </div>
  )
}
