import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { alpacaRequest } from '../lib/alpaca';
import { formatAtlanticDate } from '../lib/dateTime';
import NumberTicker from './ui/NumberTicker';

/* Account value over time, straight from Alpaca's portfolio history endpoint.
   Every number here is paper money. The dashed line is the value on the first
   mark of the range, so "profit or loss" is measured from a real start point. */
const PERIODS = [
  { id: '1W', short: '1W', label: 'last 7 days', period: '1W', timeframe: '1H' },
  { id: '1M', short: '1M', label: 'last 30 days', period: '1M', timeframe: '1D' },
  { id: '3M', short: '3M', label: 'last 3 months', period: '3M', timeframe: '1D' },
  { id: 'ALL', short: 'All', label: 'since account start', period: 'all', timeframe: '1D' },
];

const DEFAULT_PERIOD = '1M';

function money(value, digits = 2) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '—';
  const sign = num < 0 ? '-' : '';
  return `${sign}$${Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

/* Alpaca returns one array per field. Drop empty marks, then keep a single
   point drawable by repeating it so the chart still shows a flat line. */
function parseHistory(payload) {
  const stamps = Array.isArray(payload?.timestamp) ? payload.timestamp : [];
  const equities = Array.isArray(payload?.equity) ? payload.equity : [];
  const points = [];
  const count = Math.min(stamps.length, equities.length);
  for (let i = 0; i < count; i += 1) {
    const value = Number(equities[i]);
    const time = Number(stamps[i]) * 1000;
    if (!Number.isFinite(value) || value <= 0 || !Number.isFinite(time)) continue;
    points.push({ t: time, value });
  }
  if (points.length === 1) points.push({ ...points[0] });
  return points;
}

function EquityChart({ points, startValue, tone, label }) {
  const gradientId = `perf${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const W = 1000;
  const H = 180;
  const pad = 14;

  const values = [...points.map(p => p.value), startValue];
  let min = Math.min(...values);
  let max = Math.max(...values);
  const span = max - min;
  const margin = span > 0 ? span * 0.14 : Math.max(Math.abs(max) * 0.004, 1);
  min -= margin;
  max += margin;

  const xAt = i => (i / (points.length - 1)) * W;
  const yAt = v => pad + (1 - (v - min) / (max - min)) * (H - pad * 2);
  const line = points.map((p, i) => `${i ? 'L' : 'M'}${xAt(i).toFixed(2)} ${yAt(p.value).toFixed(2)}`).join(' ');
  const area = `${line} L${W} ${H} L0 ${H} Z`;
  const baseY = yAt(startValue).toFixed(2);

  return (
    <svg
      className="perf-hist__chart"
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={label}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={tone} stopOpacity="0.20" />
          <stop offset="100%" stopColor={tone} stopOpacity="0" />
        </linearGradient>
      </defs>
      <line
        className="perf-hist__baseline"
        x1="0"
        x2={W}
        y1={baseY}
        y2={baseY}
        vectorEffect="non-scaling-stroke"
      />
      <path d={area} fill={`url(#${gradientId})`} stroke="none" />
      <path
        d={line}
        fill="none"
        stroke={tone}
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

export default function PortfolioHistory({ fetchHistory }) {
  const [periodId, setPeriodId] = useState(DEFAULT_PERIOD);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ status: 'loading', points: [], error: null });
  const cache = useRef(new Map());

  const load = useCallback(
    cfg => (fetchHistory
      ? fetchHistory({ period: cfg.period, timeframe: cfg.timeframe })
      : alpacaRequest('portfolio_history', { period: cfg.period, timeframe: cfg.timeframe })),
    [fetchHistory],
  );

  useEffect(() => {
    let cancelled = false;
    const cfg = PERIODS.find(p => p.id === periodId) || PERIODS[1];
    const cached = cache.current.get(cfg.id);
    if (cached) {
      setState({ status: 'ready', points: cached, error: null });
      return undefined;
    }

    setState({ status: 'loading', points: [], error: null });
    load(cfg)
      .then(payload => {
        if (cancelled) return;
        const points = parseHistory(payload);
        cache.current.set(cfg.id, points);
        setState({ status: 'ready', points, error: null });
      })
      .catch(err => {
        if (cancelled) return;
        setState({ status: 'error', points: [], error: err?.message || 'The request failed.' });
      });

    return () => { cancelled = true; };
  }, [periodId, attempt, load]);

  const cfg = PERIODS.find(p => p.id === periodId) || PERIODS[1];
  const { status, points, error } = state;
  const startValue = points.length ? points[0].value : 0;
  const nowValue = points.length ? points[points.length - 1].value : 0;
  const delta = nowValue - startValue;
  const up = delta >= 0;
  const tone = up ? 'var(--primary)' : 'var(--secondary)';
  const pct = startValue > 0 ? (delta / startValue) * 100 : 0;

  const retry = () => {
    cache.current.delete(periodId);
    setAttempt(n => n + 1);
  };

  return (
    <section className="glass-card hub-section perf-hist" aria-labelledby="perf-hist-title">
      <div className="perf-hist__head">
        <div>
          <h2 id="perf-hist-title" className="hub-section-title">Profit and loss</h2>
          <div className="hub-section-sub">Alpaca paper account · {cfg.label}</div>
        </div>
        <div className="perf-hist__periods" role="group" aria-label="Choose a time range">
          {PERIODS.map(p => (
            <button
              key={p.id}
              type="button"
              className={`sector-pill ${periodId === p.id ? 'active' : ''}`}
              aria-pressed={periodId === p.id}
              aria-label={p.label}
              onClick={() => setPeriodId(p.id)}
            >
              {p.short}
            </button>
          ))}
        </div>
      </div>

      {status === 'loading' && (
        <div className="perf-hist__skeleton" role="status" aria-label="Loading account history" />
      )}

      {status === 'error' && (
        <div className="perf-hist__state">
          <div className="meta-value">Account history is not available</div>
          <p className="perf-hist__note">{error}</p>
          <div>
            <button type="button" className="apple-btn apple-btn-secondary" onClick={retry}>
              Try again
            </button>
          </div>
        </div>
      )}

      {status === 'ready' && points.length < 2 && (
        <div className="perf-hist__state">
          <div className="meta-value">No value marks for this range yet</div>
          <p className="perf-hist__note">
            Alpaca records one account value mark for each trading day. Try a wider range.
          </p>
        </div>
      )}

      {status === 'ready' && points.length > 1 && (
        <>
          <div className="perf-hist__delta" style={{ color: tone }}>
            <span>{up ? '+$' : '−$'}</span>
            <NumberTicker
              value={Math.abs(delta)}
              format={{ minimumFractionDigits: 2, maximumFractionDigits: 2 }}
              duration={900}
            />
            <span className="perf-hist__delta-pct">
              ({up ? '+' : '−'}{Math.abs(pct).toFixed(2)}%)
            </span>
          </div>

          <div className="perf-hist__ends">
            <span className="perf-hist__end">
              <i className="perf-hist__swatch" aria-hidden="true" />
              Start <b>{money(startValue)}</b>
              <span>· {formatAtlanticDate(new Date(points[0].t).toISOString())}</span>
            </span>
            <span className="perf-hist__end">
              <i
                className="perf-hist__swatch perf-hist__swatch--now"
                style={{ borderTopColor: tone }}
                aria-hidden="true"
              />
              Now <b>{money(nowValue)}</b>
              <span>· {formatAtlanticDate(new Date(points[points.length - 1].t).toISOString())}</span>
            </span>
          </div>

          <EquityChart
            points={points}
            startValue={startValue}
            tone={tone}
            label={`Account value, ${cfg.label}: start ${money(startValue)}, now ${money(nowValue)}`}
          />

          <p className="perf-hist__note">
            Dashed line = the start value. Values come from the Alpaca paper account. Paper money,
            not real cash.
          </p>
        </>
      )}
    </section>
  );
}
