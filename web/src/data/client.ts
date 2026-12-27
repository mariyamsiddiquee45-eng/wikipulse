import type { Article, Day } from './types'

const BASE = `${import.meta.env.BASE_URL}data`

export class NotFoundError extends Error {
  constructor(path: string) {
    super(`Not found: ${path}`)
    this.name = 'NotFoundError'
  }
}

export async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${BASE}/${path}`, { signal })
  if (response.status === 404) throw new NotFoundError(path)
  if (!response.ok) throw new Error(`Request failed with status ${response.status}`)
  const contentType = response.headers.get('content-type') ?? ''
  if (!contentType.includes('application/json')) throw new NotFoundError(path)
  return (await response.json()) as T
}

export function getDay(day: string, signal?: AbortSignal): Promise<Day> {
  return fetchJson<Day>(`days/${day}.json`, signal)
}

export function getArticle(slug: string, signal?: AbortSignal): Promise<Article> {
  return fetchJson<Article>(`articles/${slug.slice(0, 2)}/${slug}.json`, signal)
}
