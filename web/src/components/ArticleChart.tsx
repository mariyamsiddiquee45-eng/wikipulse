import { scaleLinear } from 'd3-scale'
import { line } from 'd3-shape'
import { useState } from 'react'
import type { Article } from '../data/types'
import { downloadCsv, toCsv } from '../lib/csv'
import { formatDate, formatNumber } from '../lib/format'

const DAY = 86_400_000
const WIDTH = 760
const HEIGHT = 248
const MARGIN = { top: 16, right: 12, bottom: 34, left: 70 }
const ranges = [30, 90, 365, 0]

function chartPoints(history: Article['history']) {
  const observed = new Map(history.map((point) => [Date.parse(point.d) / DAY, point]))
  const first = Date.parse(history[0].d) / DAY
  const last = Date.parse(history[history.length - 1].d) / DAY
  return Array.from({ length: last - first + 1 }, (_, offset) => {
    const day = first + offset
    const point = observed.get(day)
    const lags = [7, 14, 21, 28]
      .map((lag) => observed.get(day - lag)?.v)
      .filter((value): value is number => value !== undefined)
      .sort((a, b) => a - b)
    const middle = Math.floor(lags.length / 2)
    const expected =
      lags.length < 3 ? null : (lags[middle] + lags[Math.floor((lags.length - 1) / 2)]) / 2
    return {
      day,
      date: new Date(day * DAY).toISOString().slice(0, 10),
      views: point?.v ?? null,
      spike: point?.s ?? false,
      expected,
    }
  })
}

export function ArticleChart({ article }: { article: Article }) {
  const [range, setRange] = useState(90)
  const [showValues, setShowValues] = useState(false)
  if (article.history.length < 2) return <p>Too few observations for a traffic chart.</p>

  const all = chartPoints(article.history)
  const points = range ? all.slice(-range) : all
  const first = points[0]
  const last = points[points.length - 1]
  const x = scaleLinear()
    .domain([first.day, last.day])
    .range([MARGIN.left, WIDTH - MARGIN.right])
  const maximum = points.reduce(
    (peak, point) => Math.max(peak, point.views ?? 0, point.expected ?? 0),
    1,
  )
  const y = scaleLinear()
    .domain([0, maximum])
    .nice()
    .range([HEIGHT - MARGIN.bottom, MARGIN.top])
  const path = (metric: 'views' | 'expected') =>
    line<(typeof points)[number]>()
      .defined((point) => point[metric] !== null)
      .x((point) => x(point.day))
      .y((point) => y(point[metric] ?? 0))(points)
  const ticks = Array.from(new Set([first, points[Math.floor(points.length / 2)], last]))
  const exportCsv = () => {
    const rows = points.map((point) => [
      point.date,
      point.views,
      point.expected === null ? null : Math.round(point.expected),
      point.spike ? 'true' : 'false',
    ])
    downloadCsv(
      `${article.slug}-pageviews.csv`,
      toCsv(['date_utc', 'views', 'weekday_median', 'detected_spike'], rows),
    )
  }

  return (
    <>
      <div className="chart-controls">
        <h2>Daily pageviews</h2>
        <label>
          Period{' '}
          <select value={range} onChange={(event) => setRange(Number(event.target.value))}>
            {ranges.map((days) => (
              <option key={days} value={days}>
                {days ? `Last ${days} days` : 'All available dates'}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="button" onClick={exportCsv}>
          Download CSV
        </button>
      </div>
      <figure className="chart-card">
        <svg
          className="chart"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          role="img"
          aria-label={`Daily pageviews from ${formatDate(first.date)} to ${formatDate(last.date)} UTC`}
        >
          {y.ticks(4).map((value) => (
            <g key={value}>
              <line
                className="chart-axis"
                x1={MARGIN.left}
                x2={WIDTH - MARGIN.right}
                y1={y(value)}
                y2={y(value)}
              />
              <text className="chart-label" x={MARGIN.left - 8} y={y(value) + 3} textAnchor="end">
                {formatNumber(value)}
              </text>
            </g>
          ))}
          <path className="chart-expected" d={path('expected') ?? undefined} />
          <path className="chart-line" d={path('views') ?? undefined} />
          {points.map(({ day, date, views, spike }, index) => {
            const isolated = points[index - 1]?.views == null && points[index + 1]?.views == null
            if (views === null || (!spike && !isolated)) return null
            return (
              <circle
                key={date}
                className={spike ? 'chart-spike' : 'chart-dot'}
                cx={x(day)}
                cy={y(views)}
                r={spike ? 4 : 2}
              >
                <title>{`${formatDate(date)} · ${formatNumber(views)} views`}</title>
              </circle>
            )
          })}
          {ticks.map((point, index) => (
            <text
              key={point.day}
              className="chart-label"
              x={x(point.day)}
              y={HEIGHT - 10}
              textAnchor={index === 0 ? 'start' : index === ticks.length - 1 ? 'end' : 'middle'}
            >
              {formatDate(point.date)}
            </text>
          ))}
        </svg>
        <figcaption className="chart-caption">
          <span>Observed</span>
          <span>Recent weekday median</span>
          <span>Detected spike</span>
        </figcaption>
      </figure>
      <details className="chart-data" onToggle={(event) => setShowValues(event.currentTarget.open)}>
        <summary>Daily values</summary>
        {showValues ? (
          <div className="ranking-scroll">
            <table className="ranking-table">
              <thead>
                <tr>
                  <th scope="col">Date (UTC)</th>
                  <th scope="col">Observed</th>
                  <th scope="col">Weekday median</th>
                </tr>
              </thead>
              <tbody>
                {[...points].reverse().map(({ date, views, expected }) => (
                  <tr key={date}>
                    <th scope="row">{formatDate(date)}</th>
                    <td>{views === null ? 'Unavailable' : formatNumber(views)}</td>
                    <td>
                      {expected === null ? 'Unavailable' : formatNumber(Math.round(expected))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </details>
      <p className="attribution">
        The weekday median uses at least three of the prior four matching weekdays. Breaks in the
        observed line show missing source dates.
      </p>
    </>
  )
}
