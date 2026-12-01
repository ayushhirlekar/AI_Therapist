import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  PieChart, Pie, Cell, LineChart, Line, BarChart, Bar,
  XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
} from 'recharts';
import { RefreshCw, Download, BarChart3, X } from 'lucide-react';
import AppShell from './AppShell';
import { fetchSessions } from '../api';
import './Insights.css';

const POSITIVE = ['joy', 'surprise'];
const NEGATIVE = ['sadness', 'anger', 'fear', 'anxiety'];

const titleCase = (s) => s.charAt(0).toUpperCase() + s.slice(1);

function toDate(value) {
  if (!value) return null;
  const d = new Date(value.includes?.('Z') ? value : `${value}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

const shortDate = (v) => {
  const d = toDate(v);
  return d ? d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : '—';
};

/** Reads an emotion colour from the token layer so both themes work. */
function emotionColor(label) {
  if (typeof window === 'undefined') return '#64748b';
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(`--emotion-${label}`)
    .trim();
  return value || '#64748b';
}

function Sparkline({ values }) {
  if (!values || values.length < 2) return null;
  const max = Math.max(...values, 1);
  return (
    <span className="spark" aria-hidden="true">
      {values.map((v, i) => (
        <i
          key={i}
          style={{
            height: `${Math.max(8, (v / max) * 100)}%`,
            background: i === values.length - 1 ? 'var(--brand-500)' : 'var(--brand-soft)',
          }}
        />
      ))}
    </span>
  );
}

function Insights() {
  const [sessions, setSessions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSessions(await fetchSessions());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // Recharts takes colours as props, so a theme change needs a re-render to
  // re-read the tokens.
  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const bump = () => setTick((t) => t + 1);
    mq.addEventListener?.('change', bump);
    const observer = new MutationObserver(bump);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => {
      mq.removeEventListener?.('change', bump);
      observer.disconnect();
    };
  }, []);

  const analysed = useMemo(
    () => sessions.filter((s) => (s.emotions || []).length > 0),
    [sessions]
  );

  const ordered = useMemo(
    () =>
      analysed.slice().sort((a, b) => {
        const da = toDate(a.ended_at || a.last_message_at);
        const db = toDate(b.ended_at || b.last_message_at);
        return (da?.getTime() || 0) - (db?.getTime() || 0);
      }),
    [analysed]
  );

  const distribution = useMemo(() => {
    const totals = {};
    analysed.forEach((s) => {
      (s.emotions || []).forEach(({ label, score }) => {
        totals[label] = (totals[label] || 0) + (score || 0);
      });
    });
    const sum = Object.values(totals).reduce((a, b) => a + b, 0);
    return Object.entries(totals)
      .map(([label, weight]) => ({
        label,
        name: titleCase(label),
        value: Number(weight.toFixed(3)),
        percentage: sum > 0 ? ((weight / sum) * 100).toFixed(1) : '0.0',
      }))
      .sort((a, b) => b.value - a.value);
  }, [analysed]);

  const trend = useMemo(() => {
    const score = (emotions, labels) =>
      emotions.filter((e) => labels.includes(e.label)).reduce((s, e) => s + (e.score || 0), 0);
    return ordered.map((s) => {
      const emotions = s.emotions || [];
      const positive = score(emotions, POSITIVE);
      const negative = score(emotions, NEGATIVE);
      return {
        date: shortDate(s.ended_at || s.last_message_at),
        positive: Number(positive.toFixed(2)),
        negative: Number(negative.toFixed(2)),
        net: Number((positive - negative).toFixed(2)),
      };
    });
  }, [ordered]);

  const stats = useMemo(() => {
    const totalMessages = sessions.reduce((sum, s) => sum + (s.message_count || 0), 0);
    const msgSeries = sessions.slice(0, 7).reverse().map((s) => s.message_count || 0);
    const netSeries = trend.slice(-7).map((t) => t.net + 1);
    const lastNet = trend.length ? trend[trend.length - 1].net : null;
    const prevNet = trend.length > 1 ? trend[trend.length - 2].net : null;
    return {
      total: sessions.length,
      totalMessages,
      avg: sessions.length ? Math.round(totalMessages / sessions.length) : 0,
      dominant: distribution[0] ? titleCase(distribution[0].label) : '—',
      msgSeries,
      netSeries,
      lastNet,
      delta: lastNet !== null && prevNet !== null ? Number((lastNet - prevNet).toFixed(2)) : null,
    };
  }, [sessions, distribution, trend]);

  const exportJson = () => {
    const payload = JSON.stringify({ sessions, exportedAt: new Date().toISOString() }, null, 2);
    const url = URL.createObjectURL(new Blob([payload], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `neo-insights-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const axis = { fontSize: 12, fill: 'var(--text-muted)' };
  const gridColor = 'var(--border)';

  return (
    <AppShell
      title="Insights"
      subtitle="Patterns across your saved conversations"
      actions={
        <>
          <button type="button" className="btn btn-secondary" onClick={load}>
            <RefreshCw size={15} aria-hidden="true" />
            Refresh
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={exportJson}
            disabled={sessions.length === 0}
          >
            <Download size={15} aria-hidden="true" />
            Export
          </button>
        </>
      }
    >
      <div className="insights" key={tick}>
        {loading && (
          <div className="tile-grid" aria-hidden="true">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="tile"><div className="skeleton" style={{ height: 58 }} /></div>
            ))}
          </div>
        )}

        {!loading && error && (
          <div className="empty-state">
            <span className="empty-icon" style={{ background: 'var(--bad-soft)', color: 'var(--bad)' }}>
              <X size={22} aria-hidden="true" />
            </span>
            <h3>Couldn&apos;t load your insights</h3>
            <p>{error}</p>
            <button type="button" className="btn btn-secondary" onClick={load}>Try again</button>
          </div>
        )}

        {!loading && !error && sessions.length === 0 && (
          <div className="empty-state">
            <span className="empty-icon"><BarChart3 size={22} aria-hidden="true" /></span>
            <h3>Nothing to show yet</h3>
            <p>Finish a conversation and NEO will analyse how it went. Patterns appear here once you have a couple saved.</p>
          </div>
        )}

        {!loading && !error && sessions.length > 0 && (
          <>
            <div className="tile-grid stagger">
              <div className="tile">
                <span className="label">Sessions</span>
                <span className="figure tile-value">{stats.total}</span>
                <Sparkline values={stats.msgSeries} />
              </div>
              <div className="tile">
                <span className="label">Messages</span>
                <span className="figure tile-value">{stats.totalMessages}</span>
                <span className="tile-note">{stats.avg} per session on average</span>
              </div>
              <div className="tile">
                <span className="label">Most common</span>
                <span className="figure tile-value tile-value-text">{stats.dominant}</span>
                {distribution[0] && (
                  <span className="tile-note">{distribution[0].percentage}% of all signal</span>
                )}
              </div>
              <div className="tile">
                <span className="label">Recent mood</span>
                <span className="figure tile-value">
                  {stats.lastNet === null ? '—' : stats.lastNet > 0 ? 'Up' : stats.lastNet < 0 ? 'Low' : 'Even'}
                </span>
                {stats.delta !== null && (
                  /* "Low" beside "+0.85" reads as a contradiction, so the
                     direction is stated in words rather than a signed number. */
                  <span className={`tile-delta${stats.delta >= 0 ? ' is-up' : ' is-down'}`}>
                    {stats.delta === 0
                      ? 'Same as last session'
                      : `${stats.delta > 0 ? 'Up' : 'Down'} ${Math.abs(stats.delta)} from last session`}
                  </span>
                )}
              </div>
            </div>

            {analysed.length === 0 ? (
              <div className="empty-state">
                <span className="empty-icon"><BarChart3 size={22} aria-hidden="true" /></span>
                <h3>No analysed sessions yet</h3>
                <p>Use “End session” in voice, or “Finish &amp; save” in chat — that&apos;s when NEO analyses how the conversation went.</p>
              </div>
            ) : (
              <div className="chart-grid">
                <section className="chart-card">
                  <h2>Emotion mix</h2>
                  <p className="chart-note">Weighted by how strongly each feeling came through.</p>
                  <ResponsiveContainer width="100%" height={260}>
                    <PieChart>
                      <Pie
                        data={distribution}
                        dataKey="value"
                        nameKey="name"
                        cx="50%"
                        cy="47%"
                        outerRadius={80}
                        labelLine={false}
                        label={({ percentage }) => (Number(percentage) >= 9 ? `${percentage}%` : '')}
                      >
                        {distribution.map((e) => (
                          <Cell key={e.label} fill={emotionColor(e.label)} stroke="var(--panel)" strokeWidth={2} />
                        ))}
                      </Pie>
                      <Legend verticalAlign="bottom" height={34} formatter={(v) => <span style={{ color: 'var(--text-soft)', fontSize: 12 }}>{v}</span>} />
                      <Tooltip
                        contentStyle={{ background: 'var(--panel)', border: '1px solid var(--border)', borderRadius: 12, color: 'var(--text)' }}
                      />
                    </PieChart>
                  </ResponsiveContainer>
                </section>

                <section className="chart-card">
                  <h2>Strength by feeling</h2>
                  <p className="chart-note">Total weight across every analysed session.</p>
                  <ResponsiveContainer width="100%" height={260}>
                    <BarChart data={distribution} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                      <XAxis dataKey="name" tick={axis} axisLine={false} tickLine={false} />
                      <YAxis tick={axis} axisLine={false} tickLine={false} />
                      <Tooltip
                        cursor={{ fill: 'var(--surface-sunk)' }}
                        contentStyle={{ background: 'var(--panel)', border: '1px solid var(--border)', borderRadius: 12, color: 'var(--text)' }}
                      />
                      <Bar dataKey="value" name="Weight" radius={[6, 6, 0, 0]}>
                        {distribution.map((e) => (
                          <Cell key={e.label} fill={emotionColor(e.label)} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </section>

                <section className="chart-card is-wide">
                  <h2>Over time</h2>
                  <p className="chart-note">
                    Each point is one session. Straight segments — nothing is measured between them.
                  </p>
                  {trend.length < 2 ? (
                    <p className="chart-placeholder">
                      One analysed session so far. The trend appears once there are two.
                    </p>
                  ) : (
                    <ResponsiveContainer width="100%" height={280}>
                      <LineChart data={trend} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke={gridColor} vertical={false} />
                        <XAxis dataKey="date" tick={axis} axisLine={false} tickLine={false} />
                        <YAxis tick={axis} axisLine={false} tickLine={false} />
                        <Tooltip
                          contentStyle={{ background: 'var(--panel)', border: '1px solid var(--border)', borderRadius: 12, color: 'var(--text)' }}
                        />
                        <Legend formatter={(v) => <span style={{ color: 'var(--text-soft)', fontSize: 12 }}>{v}</span>} />
                        <Line type="linear" dataKey="positive" name="Positive" stroke="var(--emotion-joy)" strokeWidth={2} dot={{ r: 3 }} />
                        <Line type="linear" dataKey="negative" name="Negative" stroke="var(--emotion-anger)" strokeWidth={2} dot={{ r: 3 }} />
                        <Line type="linear" dataKey="net" name="Net" stroke="var(--brand-500)" strokeWidth={2} strokeDasharray="4 3" dot={{ r: 3 }} />
                      </LineChart>
                    </ResponsiveContainer>
                  )}
                </section>
              </div>
            )}
          </>
        )}
      </div>
    </AppShell>
  );
}

export default Insights;
