import React, { useState } from 'react';
import { Send, Check } from 'lucide-react';
import AppShell from './AppShell';
import './Feedback.css';

const FEEDBACK_KEY = 'neo_feedback';

const RATINGS = [
  { value: 'great', label: 'Helpful' },
  { value: 'okay', label: 'Mixed' },
  { value: 'poor', label: 'Not helpful' },
];

function Feedback() {
  const [rating, setRating] = useState('');
  const [comment, setComment] = useState('');
  const [submitted, setSubmitted] = useState(false);

  // Kept in the browser for now: there is no feedback endpoint yet, and
  // silently discarding what someone wrote would be worse.
  const handleSubmit = (event) => {
    event.preventDefault();
    if (!rating && !comment.trim()) return;
    try {
      const existing = JSON.parse(localStorage.getItem(FEEDBACK_KEY) || '[]');
      existing.push({ rating, comment: comment.trim(), submittedAt: new Date().toISOString() });
      localStorage.setItem(FEEDBACK_KEY, JSON.stringify(existing));
    } catch {
      /* storage unavailable — still acknowledge */
    }
    setSubmitted(true);
    setRating('');
    setComment('');
  };

  return (
    <AppShell title="Feedback" subtitle="Tell us how NEO is doing">
      <div className="feedback">
        {submitted ? (
          <div className="feedback-done" role="status">
            <span className="empty-icon" style={{ background: 'var(--good-soft)', color: 'var(--good)' }}>
              <Check size={22} aria-hidden="true" />
            </span>
            <h2>Thanks — that&apos;s saved</h2>
            <p>Your notes are stored in this browser for now.</p>
            <button type="button" className="btn btn-secondary" onClick={() => setSubmitted(false)}>
              Leave more feedback
            </button>
          </div>
        ) : (
          <form className="feedback-form" onSubmit={handleSubmit}>
            <fieldset className="feedback-group">
              <legend>How have your sessions been?</legend>
              <div className="feedback-ratings">
                {RATINGS.map((option) => (
                  <button
                    type="button"
                    key={option.value}
                    className={`feedback-rating${rating === option.value ? ' is-active' : ''}`}
                    aria-pressed={rating === option.value}
                    onClick={() => setRating(option.value)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </fieldset>

            <div className="feedback-group">
              <label className="feedback-legend" htmlFor="feedback-comment">
                Anything else you&apos;d like to tell us?
              </label>
              <textarea
                id="feedback-comment"
                className="field feedback-textarea"
                rows={6}
                value={comment}
                maxLength={2000}
                placeholder="What worked, what didn't, what you wish NEO could do…"
                onChange={(e) => setComment(e.target.value)}
              />
            </div>

            <div className="feedback-actions">
              <span className="feedback-count">{comment.length}/2000</span>
              <button type="submit" className="btn btn-primary" disabled={!rating && !comment.trim()}>
                <Send size={15} aria-hidden="true" />
                Submit
              </button>
            </div>
          </form>
        )}
      </div>
    </AppShell>
  );
}

export default Feedback;
