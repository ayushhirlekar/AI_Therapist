import React, { useState, useRef, useEffect, useCallback } from 'react';
import { Send, AlertTriangle, Check } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import AppShell from './AppShell';
import ConfirmDialog from './ConfirmDialog';
import { sendChatMessage, fetchHealth, getSessionId, endSession } from '../api';
import './Conversation.css';

/* Openers for the empty state. A blank box is the hardest thing to face when
   you are not feeling well, so the page offers somewhere to start. */
const STARTERS = [
  "I've had a rough day",
  "I can't switch my brain off",
  'Something good happened',
  "I don't really know where to start",
];

function timeOf(date) {
  return date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function ChatInterface() {
  const navigate = useNavigate();
  const [messages, setMessages] = useState([]);
  const [inputText, setInputText] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [serverStatus, setServerStatus] = useState('checking');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const endRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, isLoading]);

  useEffect(() => {
    let cancelled = false;
    fetchHealth()
      .then((h) => !cancelled && setServerStatus(h.status === 'degraded' ? 'degraded' : 'online'))
      .catch(() => !cancelled && setServerStatus('offline'));
    return () => { cancelled = true; };
  }, []);

  const send = useCallback(async (text) => {
    const userMessage = (text ?? '').trim();
    if (!userMessage || isLoading) return;

    setInputText('');
    setMessages((prev) => [...prev, { role: 'user', text: userMessage, at: new Date() }]);
    setIsLoading(true);

    try {
      const data = await sendChatMessage(userMessage);
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', text: data.reply, crisis: data.crisis, at: new Date() },
      ]);
      if (serverStatus !== 'online') setServerStatus('online');
    } catch (error) {
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          text: error.hint ? `${error.message}\n\n${error.hint}` : error.message,
          isError: true,
          at: new Date(),
        },
      ]);
      if (error.status === 0) setServerStatus('offline');
      else if (error.status === 503) setServerStatus('degraded');
    } finally {
      setIsLoading(false);
      inputRef.current?.focus();
    }
  }, [isLoading, serverStatus]);

  const finish = async () => {
    const id = getSessionId();
    setSaving(true);
    try {
      if (id) await endSession(id);
    } catch {
      /* the transcript is already saved server-side */
    }
    setConfirmOpen(false);
    navigate('/history');
  };

  const status = {
    checking: { label: 'Connecting', cls: 'is-checking' },
    online: { label: 'NEO is listening', cls: 'is-online' },
    degraded: { label: 'AI model not configured', cls: 'is-warn' },
    offline: { label: 'Server offline', cls: 'is-bad' },
  }[serverStatus];

  const hasConversation = messages.length > 0;

  return (
    <AppShell
      bleed
      title="Chat"
      actions={
        <>
          <span className={`conv-status ${status.cls}`}>
            <span className="conv-dot" aria-hidden="true" />
            {status.label}
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setConfirmOpen(true)}
            disabled={!hasConversation}
          >
            Finish &amp; save
          </button>
        </>
      }
    >
      <div className="conv">
        <div className="conv-scroll scroll-area">
          <div className="conv-thread">
            {!hasConversation && !isLoading && (
              <div className="conv-opening">
                <h2>How are things today?</h2>
                <p>
                  Whatever is on your mind is a fine place to begin. Nothing here is
                  shared with anyone, and NEO is a companion rather than a clinician.
                </p>
                <div className="conv-starters">
                  {STARTERS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className="conv-starter"
                      onClick={() => send(s)}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg, i) => {
              const prev = messages[i - 1];
              const grouped = prev && prev.role === msg.role && !prev.crisis && !msg.crisis;
              return (
                <div
                  key={i}
                  className={`bubble-row is-${msg.role}${grouped ? ' is-grouped' : ''}`}
                >
                  <div
                    className={`bubble${msg.isError ? ' is-error' : ''}${msg.crisis ? ' is-crisis' : ''}`}
                  >
                    {msg.crisis && (
                      <p className="bubble-flag">
                        <AlertTriangle size={14} aria-hidden="true" />
                        Support resources
                      </p>
                    )}
                    {msg.text}
                  </div>
                  <time className="bubble-time" dateTime={msg.at.toISOString()}>
                    {timeOf(msg.at)}
                  </time>
                </div>
              );
            })}

            {isLoading && (
              <div className="bubble-row is-assistant">
                <div className="bubble is-typing" aria-label="NEO is typing">
                  <span /><span /><span />
                </div>
              </div>
            )}

            <div ref={endRef} />
          </div>
        </div>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send(inputText);
          }}
        >
          <div className="composer-inner">
            <label className="visually-hidden" htmlFor="chat-input">Message NEO</label>
            <input
              id="chat-input"
              ref={inputRef}
              className="composer-field"
              type="text"
              placeholder="Say what's on your mind…"
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              disabled={isLoading}
              autoComplete="off"
            />
            <button
              type="submit"
              className="btn btn-primary btn-icon composer-send"
              disabled={!inputText.trim() || isLoading}
              aria-label="Send message"
            >
              <Send size={17} aria-hidden="true" />
            </button>
          </div>
          <p className="composer-note">
            NEO can get things wrong and isn't a substitute for professional care.
          </p>
        </form>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="Finish this conversation?"
        body="It'll be saved to your history and analysed so it shows up in Insights. You can start a new one any time."
        confirmLabel={saving ? 'Saving…' : 'Finish & save'}
        confirmIcon={<Check size={16} aria-hidden="true" />}
        onConfirm={finish}
        onCancel={() => setConfirmOpen(false)}
      />
    </AppShell>
  );
}

export default ChatInterface;
