import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Search, X, Trash2, RefreshCw, Inbox } from 'lucide-react';
import AppShell from './AppShell';
import ConfirmDialog from './ConfirmDialog';
import {
  fetchSessions,
  fetchSession,
  deleteSession as deleteSessionApi,
} from '../api';
import './History.css';

const FILTERS = ['All', 'Positive', 'Negative', 'Neutral'];
const POSITIVE = ['joy', 'surprise'];
const NEGATIVE = ['sadness', 'anger', 'fear', 'anxiety'];

/** All three buckets compete, neutral included. */
function sentimentOf(session) {
  const emotions = session.emotions || [];
  if (emotions.length === 0) return 'Neutral';

  const score = (labels) =>
    emotions.filter((e) => labels.includes(e.label)).reduce((s, e) => s + (e.score || 0), 0);

  const buckets = [
    ['Positive', score(POSITIVE)],
    ['Negative', score(NEGATIVE)],
    ['Neutral', score(['neutral'])],
  ];
  const [label, weight] = buckets.reduce((best, cur) => (cur[1] > best[1] ? cur : best));
  return weight > 0 ? label : 'Neutral';
}

const SENTIMENT_PILL = {
  Positive: 'pill-good',
  Negative: 'pill-bad',
  Neutral: 'pill-neutral',
};

/** SQLite returns naive UTC strings; mark them so they aren't read as local. */
function toDate(value) {
  if (!value) return null;
  const d = new Date(value.includes?.('Z') ? value : `${value}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

function formatDate(value) {
  const d = toDate(value);
  if (!d) return 'Unknown date';
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  if (sameDay) return `Today, ${d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function History() {
  const [sessions, setSessions] = useState([]);
  const [searchTerm, setSearchTerm] = useState('');
  const [filter, setFilter] = useState('All');
  const [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);

  const detailRef = useRef(null);
  const restoreRef = useRef(null);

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

  // Escape closes the detail sheet, and focus returns to the row that opened it.
  useEffect(() => {
    if (!selected) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') setSelected(null);
    };
    document.addEventListener('keydown', onKey);
    detailRef.current?.focus();
    return () => {
      document.removeEventListener('keydown', onKey);
      if (restoreRef.current instanceof HTMLElement) restoreRef.current.focus();
    };
  }, [selected]);

  const filtered = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return sessions.filter((s) => {
      if (filter !== 'All' && sentimentOf(s) !== filter) return false;
      if (!term) return true;
      return [s.summary || '', ...(s.emotions || []).map((e) => e.label)]
        .join(' ')
        .toLowerCase()
        .includes(term);
    });
  }, [sessions, searchTerm, filter]);

  const open = async (session, event) => {
    restoreRef.current = event?.currentTarget || null;
    setSelected({ ...session, messages: null, loading: true });
    try {
      setSelected({ ...(await fetchSession(session.id)), loading: false });
    } catch (err) {
      setSelected({ ...session, messages: [], loading: false, error: err.message });
    }
  };

  const confirmDelete = async () => {
    const session = pendingDelete;
    setPendingDelete(null);
    if (!session) return;
    try {
      await deleteSessionApi(session.id);
      setSessions((prev) => prev.filter((s) => s.id !== session.id));
      if (selected?.id === session.id) setSelected(null);
    } catch (err) {
      setError(`Could not delete: ${err.message}`);
    }
  };

  return (
    <AppShell
      title="History"
      subtitle={
        loading ? 'Loading your conversations' : `${sessions.length} saved conversation${sessions.length === 1 ? '' : 's'}`
      }
      actions={
        <button type="button" className="btn btn-secondary" onClick={load}>
          <RefreshCw size={15} aria-hidden="true" />
          Refresh
        </button>
      }
    >
      <div className="history">
        <div className="history-controls">
          <div className="history-search">
            <Search size={17} aria-hidden="true" />
            <label className="visually-hidden" htmlFor="history-search">Search conversations</label>
            <input
              id="history-search"
              type="search"
              placeholder="Search summaries and emotions…"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />
          </div>
          <div className="history-filters" role="group" aria-label="Filter by sentiment">
            {FILTERS.map((f) => (
              <button
                key={f}
                type="button"
                className={`history-filter${filter === f ? ' is-active' : ''}`}
                aria-pressed={filter === f}
                onClick={() => setFilter(f)}
              >
                {f}
              </button>
            ))}
          </div>
        </div>

        {loading && (
          <div className="history-list" aria-hidden="true">
            {[0, 1, 2].map((i) => (
              <div key={i} className="session-row is-skeleton">
                <div className="skeleton" style={{ height: 15, width: '32%' }} />
                <div className="skeleton" style={{ height: 12, width: '68%' }} />
              </div>
            ))}
          </div>
        )}

        {!loading && error && (
          <div className="empty-state">
            <span className="empty-icon" style={{ background: 'var(--bad-soft)', color: 'var(--bad)' }}>
              <X size={22} aria-hidden="true" />
            </span>
            <h3>Couldn&apos;t load your history</h3>
            <p>{error}</p>
            <button type="button" className="btn btn-secondary" onClick={load}>Try again</button>
          </div>
        )}

        {!loading && !error && filtered.length === 0 && (
          <div className="empty-state">
            <span className="empty-icon"><Inbox size={22} aria-hidden="true" /></span>
            <h3>{sessions.length === 0 ? 'No conversations yet' : 'Nothing matches'}</h3>
            <p>
              {sessions.length === 0
                ? 'Finish a voice or text session and it will be saved here, with a short summary.'
                : 'Try a different search or filter.'}
            </p>
          </div>
        )}

        {!loading && !error && filtered.length > 0 && (
          <ul className="history-list">
            {filtered.map((session) => {
              const sentiment = sentimentOf(session);
              return (
                <li key={session.id}>
                  <div className="session-row">
                    <button
                      type="button"
                      className="session-main"
                      onClick={(e) => open(session, e)}
                    >
                      <span className="session-head">
                        <span className="session-date">
                          {formatDate(session.ended_at || session.last_message_at)}
                        </span>
                        <span className={`pill ${SENTIMENT_PILL[sentiment]}`}>{sentiment}</span>
                      </span>
                      <span className="session-summary">
                        {session.summary || 'No summary for this conversation.'}
                      </span>
                      <span className="session-meta">{session.message_count} messages</span>
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-icon session-delete"
                      onClick={() => setPendingDelete(session)}
                      aria-label={`Delete conversation from ${formatDate(session.ended_at || session.last_message_at)}`}
                    >
                      <Trash2 size={16} aria-hidden="true" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {selected && (
        <div className="sheet-backdrop" onMouseDown={() => setSelected(null)}>
          <div
            className="sheet"
            role="dialog"
            aria-modal="true"
            aria-label="Conversation details"
            tabIndex={-1}
            ref={detailRef}
            onMouseDown={(e) => e.stopPropagation()}
          >
            <header className="sheet-head">
              <div>
                <h2>Conversation</h2>
                <p className="sheet-sub">
                  {formatDate(selected.ended_at || selected.last_message_at)}
                  {' · '}
                  {selected.message_count || 0} messages
                  {' · '}
                  {sentimentOf(selected)}
                </p>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-icon"
                onClick={() => setSelected(null)}
                aria-label="Close"
              >
                <X size={20} aria-hidden="true" />
              </button>
            </header>

            {selected.summary && <p className="sheet-summary">{selected.summary}</p>}

            <div className="sheet-body scroll-area">
              {selected.loading && (
                <>
                  <div className="skeleton" style={{ height: 38, width: '62%' }} />
                  <div className="skeleton" style={{ height: 38, width: '48%', marginLeft: 'auto' }} />
                  <div className="skeleton" style={{ height: 38, width: '70%' }} />
                </>
              )}
              {selected.error && <p className="sheet-empty">{selected.error}</p>}
              {!selected.loading && !selected.error &&
                (selected.messages || []).map((msg, i) => (
                  <div key={i} className={`bubble-row is-${msg.role === 'assistant' ? 'assistant' : 'user'}`}>
                    <div className="bubble">{msg.content}</div>
                  </div>
                ))}
              {!selected.loading && !selected.error && (selected.messages || []).length === 0 && (
                <p className="sheet-empty">No messages in this conversation.</p>
              )}
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={!!pendingDelete}
        destructive
        title="Delete this conversation?"
        body="The transcript and its analysis will be removed permanently. This can't be undone."
        confirmLabel="Delete"
        onConfirm={confirmDelete}
        onCancel={() => setPendingDelete(null)}
      />
    </AppShell>
  );
}

export default History;
