-- Mental Health Assistant Database Schema

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    ended_at TIMESTAMP NULL,
    -- Matches the Supabase shape: the owner's user id. 'anonymous' is the
    -- pre-accounts default and is migrated to a real id later.
    user_id TEXT NOT NULL DEFAULT 'anonymous',
    session_summary TEXT NULL,
    emotion_summary TEXT NULL          -- JSON array of {label, score}
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    audio_path TEXT NULL,
    emotion_labels TEXT NULL,          -- JSON array of {label, score}
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (session_id) REFERENCES sessions (id)
);

-- Transcript lookups are always scoped to one session.
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns (session_id, id);

-- History/Insights list one user's sessions by recency.
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id, ended_at);

CREATE TABLE IF NOT EXISTS knowledge_base (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    category TEXT NULL,
    tags TEXT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
