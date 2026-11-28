import { describe, expect, it } from 'vitest'
import { toCsv } from './csv'

describe('toCsv', () => {
  it('quotes commas, quotes, and newlines', () => {
    expect(
      toCsv(
        ['date', 'title'],
        [
          ['2026-11-25', 'Comma, value'],
          ['2026-11-26', 'Quote "value"'],
          ['2026-11-27', 'Two\nlines'],
        ],
      ),
    ).toBe(
      'date,title\n' +
        '2026-11-25,"Comma, value"\n' +
        '2026-11-26,"Quote ""value"""\n' +
        '2026-11-27,"Two\nlines"\n',
    )
  })

  it('writes missing values as empty fields', () => {
    expect(toCsv(['views', 'expected'], [[null, 12]])).toBe('views,expected\n,12\n')
  })
})
