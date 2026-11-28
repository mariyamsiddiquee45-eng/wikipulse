import type { SearchShard } from '../data/types'

export function slugify(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-zA-Z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .toLowerCase()
}

export function searchPrefix(query: string): string | null {
  const slug = slugify(query.trim())
  if (slug.length < 2) return null
  return slug.slice(0, 2)
}

export function searchArticles(
  articles: SearchShard['articles'],
  query: string,
): SearchShard['articles'] {
  const normalized = slugify(query)
  if (!normalized) return []
  const terms = normalized.split('-')
  return articles
    .map((article) => {
      const title = slugify(article.title)
      const words = `${title}-${slugify(article.description ?? '')}`.split('-')
      const matches = terms.every((term) => words.some((word) => word.startsWith(term)))
      const score = title === normalized ? 3 : title.startsWith(normalized) ? 2 : matches ? 1 : 0
      return { article, score }
    })
    .filter(({ score }) => score > 0)
    .sort((a, b) => b.score - a.score || b.article.last_day.localeCompare(a.article.last_day))
    .map(({ article }) => article)
}
