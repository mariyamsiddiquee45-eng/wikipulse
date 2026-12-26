# Methods and limitations

This page describes what the code does. The website reads the same numbers from
`data/export/methods.json`; it does not invent metrics.

## Sources

- English Wikipedia, all-access, top 1000 articles per day. Data starts 2015-07-01.
- Per-article daily views for the user agent only, used for candidate history.
- Daily top-100 edited content pages. Publication lags pageviews by roughly one to two
  months, so edit surge is missing for recent days.
- Article summaries from the Wikipedia REST API, rendered as plain text and attributed
  CC BY-SA 4.0.

Pageview and edit data are CC0. Missing days are recorded and excluded from baselines.

## Filtering and candidates

Main page and non-main namespaces are removed, plus a configurable denylist. Titles that
merely contain a colon are kept. The candidate pool is new entrants to the top 1000 absent
for 28 days, articles whose rank improved by at least 100 places, and articles that spiked
in the previous 14 days. Each day is capped to keep history fetches inside the machine
budget.

## Features

- Robust z-score: median and MAD over the previous 28 days, with a weekday factor derived
  from the same weekday in that window.
- STL residual z-score when at least 365 days of history exist (period 7, robust).
- Same-day-last-year ratio, rise days, time to peak, half-life, peak-to-baseline ratio,
  rank jump, days since the last spike, weekly ratio, minimum-views flag and edit surge.
- Half-life is unknown when a spike is detected on its peak day; no future data is used.
- A zero MAD falls back to unit scale so the score is always finite.
- Scale invariance holds when the baseline has non-zero dispersion; this is tested with
  Hypothesis.

## Detection

Baseline A, the shipped detector, fires when the robust z-score is at least 3 and the day
has at least 1000 views. Baselines for comparison are:

- B: raw rank in the top 1000 (rank at most 100).
- C: the day's views at least twice the previous seven-day median.

Synthetic tests plant spikes of known magnitude over article-days. The gate is event recall
of at least 0.85 in the 5x and 10x bands and a false-positive rate at or below 3 percent.
The two-million article-day performance test is marked `slow` and excluded from the default
run.

## Classifier

Labels are human judgments in `labels/labels.csv`, with classes `event`, `noise` and
`recurring`. The target is 300 labels across the archive. Logistic regression and LightGBM
are trained inside scikit-learn pipelines with class weights and fixed seeds. Evaluation
uses expanding-window time-series splits only, never random splits, and reports per-class
precision, recall and F1, a confusion matrix, calibration, precision at k, a Brier score,
permutation importance and LightGBM gain importance against baselines A to C.

Model selection uses earlier expanding windows. The most recent reserved dates are
scored separately against the majority guess and simple rules on the same rows. The
classifier is opt-in and must pass held-out event F1, macro F1 and per-class checks.
Only labels matching current archived spikes are usable. This test cannot measure
how many real events the initial detector missed.

Direct-match AI research trains a separate experimental trigger model. Test dates are
later and exclude articles seen in training. Its accuracy measures agreement with
provisional tags, not human-verified causes. Unknown triggers are not negative examples.
The event page links dated research separately; these are not classifier predictions.

## Events and spike types

For each UTC day, grouping uses title overlap, TF-IDF similarity of current article
text and recent traffic patterns. Conflicting edition years prevent a match. Every pair
in a group must qualify. Metadata is not a historical snapshot. An event’s score sums
positive excess over the stored baseline; missing baselines contribute zero. Its largest
contributor supplies the title. Shapes:

- Always-on: high baseline and peak ratio below 2.
- Recurring: three comparable bursts separated by observed returns toward baseline,
  with both gaps in the same 6–8, 13–15, 20–22 or 27–32 day band. This describes
  recent traffic, not whether the subject is an annual holiday.
- Slow burn: rise time at least 3 days.
- Flash: half-life at most 2 days, otherwise peak ratio at least 2.

## Next-day view benchmark

`wikipulse benchmark-forecast` selects a cohort from the top-article list preceding the
evaluation start, so inclusion does not use holdout data. It uses a two-day availability
lag by default. The lag is an assumption for historical replay, since publication times
of individual historical counts are not recorded. Every method is scored on the same
eligible article-days. The report records observed, eligible and expected holdout counts.

Ridge regression and histogram gradient boosting predict log-transformed views. Features
include calendar lags, recent and weekly medians, trend, volatility, history coverage and
weekday. The ridge comparison with lags alone measures the effect of the feature groups.
The comparison also includes three transparent baselines. Validation chooses the model,
a later calibration block estimates a nominal 80% interval and the final holdout measures
MAE, WAPE and observed interval coverage. The holdout remains separate from model selection.

## Local replay

`train-local` runs without network calls. A pooled LightGBM model estimates the median
change in log(1 + views) from yesterday. It uses a complete 28-day window, lagged counts,
weekday effects, volatility, trend, previous rank and recent jumps. Independent 10th and
90th percentile fits define the interval, adjusted on fourteen later calibration days.
The calibration factor is chosen slightly conservatively so later held-out coverage stays
near the nominal 80%.
The model assumes yesterday is available. Fitted parameters stay fixed within a window;
each daily forecast uses observations through the preceding day. Tree contributions
explain the forecast adjustment, not the cause of a jump.

Two 14-day evaluation windows precede the final 14-day test. The training window is
56 days. Each test pool requires a prior top-list appearance and prior usable history.
Missing outcomes are excluded. Archive collection is biased toward popular and rising
pages and often ends near a spike. Retrospective backfills are not proof of live accuracy.

The separate daily highlights rank articles exceeding the upper bound and views floor,
even if the original rule did not flag that date. A log-residual detector flags a page
when observed log views exceed its expected log count by more than 0.5 (about 65%),
with the same views floor. This detector, the robust z-score and Isolation Forest are
compared on the same simulated peak days and non-peak days. The forest fits only an
earlier portion of the simulation. Ramp days outside the designated peak count as
non-peaks. These are controlled detection tests, not real-world news labels.

## Dated watchlists

The watchlist starts from a rolling pool: the newest ranked articles, prior top movers,
the frozen forward cohort, and optional manually pinned pages. Each issued edition stores
a fixed cutoff and target day. Every count used by a model is at or before the cutoff, so
future observations never enter the snapshot. The same pipeline can replay a historical
cutoff, but replays are labeled separately from issues made in advance.

For +1, +3 and +7 days from issue, the latest complete counts are one day older:
Monday inputs, for example, predict Wednesday, Friday and the next Tuesday.
Each horizon fits two pooled LightGBM predictions in log space. One estimates
the change from the recent median, the other the change from the last count,
each with uniform or 365-day half-life recency sample weights.
Each fits on up to 730 days of mature targets. Inputs include the same weekday
52 weeks ago, the last two calendar anniversaries when available and a rolling
29-day median volume group (under 1,000, under 10,000, or higher). The 14-day
calibration window first chooses the origin blend and sample weighting by raw-count
error, then supplies the 80% quantile of volatility-scaled absolute log errors.
That choice never sees the reported block. Ranges are estimates, not a guarantee
of future coverage. A separate ranker
orders eligible pages by breakout potential. The target threshold is the greater
of 1,000 views and three times the median of the previous four matching weekdays.
Pages already hot on the input day are not eligible.

The new ranker can abstain. After fitting on earlier outcomes, it checks up to
42 later origins whose outcomes were available before forecasting. At each
origin it ranks all eligible pages before excluding unknown outcomes. It tries
score floors of 0.05, 0.10, 0.20, 0.35, 0.50, 0.65 and 0.80, taking the lowest
with at least ten checked top-ten calls on five distinct days and at least
25% hits. If none qualifies, it makes no picks. Otherwise it recommends only
top-ten pages clearing that floor. This is a selection rule, not a calibrated
probability or a guarantee. The growth comparison gets the same number of
slots each day. Old issues keep their original selection rule. All unpicked
eligible breakouts still count as misses, even when there were no picks.

Activity in other languages enters through daily and weekly log changes from
completed days. Linked current events, ceremony dates, Premier League fixtures
and US film releases can bring pages into the candidate pool immediately.
Their indicators and distance from the target date can inform fitted forecasts
only as archived snapshots and later outcomes accumulate. Each training origin
uses only the snapshot collected on its own issue day. No snapshot means
unknown, not no event. These feeds are selective, not comprehensive. Later
headlines used to explain page activity are not forecasting inputs.

The optional historical benchmark uses 192 complete daily counts per article.
At each cutoff it orders pages by their trailing 28-day median and samples
12 titles by a fixed hash in each of three equal-sized traffic groups. Every
model predicts the same 36 pages at all three horizons. All predictions are
rounded to nonnegative integer counts before comparing against the same
observed targets. The older English Monash all-agent data and the newer
Wikimedia user-only counts are reported separately. The weekly exponential
smoother uses fixed level and seasonal smoothing on log counts. N-HiTS gets
100 training steps per cutoff; Chronos-Bolt tiny and TimesFM 2.5 are used
without fine-tuning. Neither pretraining data overlap nor selection effects
can be ruled out. These are count comparisons, not breakout predictions.

Replay comparisons use up to three 14-day blocks and start no earlier than eight
days after roster selection so even the +7 origin cannot precede selection.
No shared targets means no historical score. Older snapshots with no selection
date remain intact and display a warning. The +1 comparison with other languages
uses only paired cases. Advance results require an issue generated on its stated
UTC day before the target. Errors compare forecasts and copying the last count
on identical observed article-days. Coverage counts both range endpoints.
Missing outcomes enter neither denominator. Growth picks are frozen before
checking outcomes, so a missing result cannot promote the eleventh page.

Possible sources are matched only against dated, publisher-allowlisted headlines
published on or shortly before a page's first detected rise. A headline must name the
page (with disambiguation when the title has a parenthetical suffix) and score on
TF-IDF similarity. An empty result is shown as unknown, not as evidence of no cause.
The trigger labels describe headline wording, not verified causes.

Related pages require both similar movement (correlation of log views at least 0.65 and
peaks within one day) and an explicit connection: the same dated report naming both
pages, or a lead-section Wikipedia link seen in a revision dated on or before the cutoff.
Pages linked only because they rose at the same time are not shown as related.

## Limitations

- Human labels are imbalanced. Check support for rare classes before interpreting accuracy.
- Edit surge is unavailable for recent days and only covers the daily top 100 edited pages.
- Text similarity can miss related pages or merge unrelated stories. Groups are candidates.
- Single-article events are not independently confirmed as real-world events.
- The manifest reports actual coverage. Do not extrapolate from it to a five-year archive.
- Cloudflare Pages Free allows 20,000 files. The export caps article files at 12,000, so an
  article that was capped falls back to its Wikipedia source.
