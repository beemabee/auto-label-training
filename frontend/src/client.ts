import createClient from 'openapi-fetch'
import { QueryClient, useMutation, useSuspenseQuery } from '@tanstack/react-query'
import type { paths, components } from './api'
export type S = components['schemas']
export type Props = { id: string; classes: S['LabelClass'][] }
export const api = createClient<paths>()
export const cache = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
})
export const path = (project_id: string) => ({ path: { project_id } })
export const image = (id: string, thumb = false) =>
  '/api/frames/' + encodeURIComponent(id) + '/image' + (thumb ? '?size=thumb' : '')
export const pct = (x?: number | null) => (x == null ? '—' : (100 * x).toFixed(1) + '%')
export const status = {
  unlabeled: 'Unlabeled',
  labeled: 'Hand-labeled',
  auto: 'Auto-labeled',
  reviewed: 'Approved',
  rejected: 'Rejected',
}
export const jobs = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Done',
  failed: 'Failed',
  canceled: 'Canceled',
}
// One message at a time, shown by the shell above the page.
export type Notice = { text: string; error: boolean }
let current: Notice | undefined
const watchers = new Set<() => void>()
export const notice = {
  show(text: string, error = false) {
    current = { text, error }
    watchers.forEach((f) => f())
  },
  clear() {
    current = undefined
    watchers.forEach((f) => f())
  },
  read: () => current,
  watch(f: () => void) {
    watchers.add(f)
    return () => void watchers.delete(f)
  },
}
export function failure(code: number, message?: string) {
  return Object.assign(new Error(message || 'Request failed (' + code + ')'), { code })
}
export async function read<T>(
  request: Promise<{ data?: T; error?: S['ErrorBody']; response: Response }>,
) {
  const { response, data, error } = await request
  if (!response.ok) throw failure(response.status, error?.message)
  return data as T
}
export function useData<T>(key: unknown[], load: () => Promise<T>) {
  return useSuspenseQuery({ queryKey: key, queryFn: load }).data
}
export async function optional<T>(load: Promise<T>) {
  try {
    return await load
  } catch (e) {
    if ((e as { code: number }).code === 404) return null
    throw e
  }
}
export function useAction() {
  const m = useMutation({
    mutationFn: async (fn: () => Promise<unknown>) => {
      await fn()
    },
    onMutate: () => notice.clear(),
    onSuccess: () => cache.invalidateQueries(),
    onError: (e) => notice.show(e.message, true),
  })
  return { run: m.mutate, busy: m.isPending }
}
// XHR exposes upload progress, which fetch does not yet provide.
export function upload(url: string, file: File, progress?: (value: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) progress?.(e.loaded / e.total)
    }
    xhr.onerror = () => reject(new Error('Connection lost'))
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(failure(xhr.status, xhr.response?.message))
    const data = new FormData()
    data.append('file', file)
    xhr.send(data)
  })
}
