import React, { useState, useRef, useEffect, useCallback } from 'react';
import { Square, Pause, Play, AlertTriangle, MessageSquare } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import AppShell from './AppShell';
import ConfirmDialog from './ConfirmDialog';
import Orb from './Orb';
import { sendVoiceClip, audioUrl, getSessionId, endSession } from '../api';
import { createTurnDetector } from './turnTaking';
import './Conversation.css';
import './VoiceChat.css';

// Thresholds and timings now live in turnTaking.js, where they are tested.
const MIN_CLIP_BYTES = 2000;

function pickMimeType() {
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/ogg;codecs=opus',
    'audio/mp4',
  ];
  if (typeof MediaRecorder === 'undefined') return '';
  return candidates.find((t) => MediaRecorder.isTypeSupported(t)) || '';
}

const PHASE_COPY = {
  idle: { label: 'Getting ready…', hint: '' },
  listening: { label: 'Listening', hint: 'Just start talking — NEO waits for you to finish.' },
  speaking: { label: 'Hearing you', hint: 'Take your time; a short pause is fine.' },
  thinking: { label: 'Thinking…', hint: '' },
  replying: { label: 'NEO is speaking', hint: 'Talk over NEO any time to cut in.' },
  paused: { label: 'Paused', hint: 'The microphone is off.' },
  error: { label: 'Microphone unavailable', hint: '' },
};

function VoiceChat() {
  const navigate = useNavigate();
  const [messages, setMessages] = useState([]);
  const [phase, setPhase] = useState('idle');
  const [level, setLevel] = useState(0);
  const [micError, setMicError] = useState(null);
  const [showTranscript, setShowTranscript] = useState(true);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const mediaRecorderRef = useRef(null);
  // The recording in progress: its own chunk array and its own discard flag,
  // so a finished turn cannot be clobbered by the next one starting.
  const recordingRef = useRef(null);
  const audioContextRef = useRef(null);
  const analyserRef = useRef(null);
  const frameRef = useRef(null);
  const streamRef = useRef(null);
  const endRef = useRef(null);
  const playbackRef = useRef(null);
  const mimeTypeRef = useRef('');
  const levelThrottleRef = useRef(0);

  const stateRef = useRef({
    isRecording: false,
    isProcessing: false,
    isPaused: false,
    isReplying: false,
  });

  // The turn-taking state machine. Tested on its own in turnTaking.test.js.
  const detectorRef = useRef(createTurnDetector());

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages]);

  /**
   * Handle one finished recording.
   *
   * It is handed the recording it belongs to rather than reading a shared
   * buffer. MediaRecorder fires `onstop` asynchronously, so with one shared
   * array the next turn could start and clear it before the finished turn
   * had been read -- and that turn was then silently dropped. With a 1.5s
   * end-of-turn pause that was rare; once the pause came down to the length
   * of an ordinary mid-thought breath it happened constantly, and looked
   * like NEO ignoring what you had just said.
   */
  const processAudio = useCallback(async (recording) => {
    const chunks = (recording && recording.chunks) || [];
    if (chunks.length === 0 || stateRef.current.isProcessing) return;

    // The turn detector judged this too short to be speech -- a cough, a
    // click, a chair. Throwing it away here avoids a round trip and a reply
    // to nothing.
    if (recording.discard) {
      setPhase(stateRef.current.isPaused ? 'paused' : 'listening');
      return;
    }

    const type = mimeTypeRef.current || 'audio/webm';
    const blob = new Blob(chunks, { type });

    if (blob.size < MIN_CLIP_BYTES) {
      setPhase(stateRef.current.isPaused ? 'paused' : 'listening');
      return;
    }

    stateRef.current.isProcessing = true;
    setPhase('thinking');

    const resume = () => {
      stateRef.current.isProcessing = false;
      stateRef.current.isReplying = false;
      playbackRef.current = null;
      setPhase(stateRef.current.isPaused ? 'paused' : 'listening');
    };

    try {
      const ext = type.includes('ogg') ? 'ogg' : type.includes('mp4') ? 'm4a' : 'webm';
      const data = await sendVoiceClip(blob, `clip.${ext}`);

      setMessages((prev) => [
        ...prev,
        { role: 'user', text: data.transcribed_text || '(could not transcribe)', at: new Date() },
        { role: 'assistant', text: data.reply, crisis: data.crisis, at: new Date() },
      ]);

      const url = audioUrl(data.audio_url);
      if (url) {
        const audio = new Audio(url);
        playbackRef.current = audio;

        // The reply text now arrives before its audio exists -- the server
        // holds /audio open while synthesis finishes. So stay in 'thinking'
        // until sound actually starts, or the orb mimes speaking in silence.
        // `isReplying` is what lets the detector listen for an interruption.
        // It is set when sound actually starts, not when the URL arrives, so
        // the person is never "interrupting" silence.
        audio.onplaying = () => {
          stateRef.current.isReplying = true;
          setPhase('replying');
        };
        audio.onended = resume;
        audio.onerror = resume;
        audio.play().catch(resume);
      } else {
        resume();
      }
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
      resume();
    }
  }, []);

  /** Stop any reply that is currently being spoken. */
  const stopPlayback = useCallback(() => {
    const audio = playbackRef.current;
    playbackRef.current = null;
    if (audio) {
      // Drop the handlers first: pausing fires neither `ended` nor `error`,
      // and a stale `onended` arriving later would reset the phase under a
      // turn that has already started.
      audio.onended = null;
      audio.onerror = null;
      audio.onplaying = null;
      try {
        audio.pause();
      } catch {
        /* already gone */
      }
    }
  }, []);

  /**
   * Start a turn. Returns false when the recorder was not ready.
   *
   * Each turn gets a fresh buffer and its own `onstop`, so the handler that
   * fires always receives the audio it was recording -- never whatever the
   * next turn has started collecting.
   */
  const beginRecording = useCallback(() => {
    const recorder = mediaRecorderRef.current;
    if (!recorder || recorder.state !== 'inactive') return false;

    const recording = { chunks: [], discard: false };
    recordingRef.current = recording;

    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) recording.chunks.push(event.data);
    };
    recorder.onstop = () => processAudio(recording);

    recorder.start();
    stateRef.current.isRecording = true;
    setPhase('speaking');
    return true;
  }, [processAudio]);

  const detectVoice = useCallback(() => {
    const analyser = analyserRef.current;
    if (!analyser) return;

    const data = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(data);

    let sum = 0;
    for (let i = 0; i < data.length; i += 1) sum += data[i] * data[i];
    const rms = Math.sqrt(sum / data.length);

    const s = stateRef.current;
    const recorder = mediaRecorderRef.current;

    // Drive the orb from the real input level, so it is visible that the mic
    // is working. Throttled to ~20fps: this runs inside requestAnimationFrame
    // and a setState every frame would re-render the whole page 60x a second.
    const now = performance.now();
    if (now - levelThrottleRef.current > 50) {
      levelThrottleRef.current = now;
      const muted = s.isPaused || s.isProcessing;
      setLevel(muted ? 0 : Math.min(1, rms / 70));
    }

    const event = detectorRef.current.feed(rms, now, {
      replying: s.isReplying,
      thinking: s.isProcessing,
      paused: s.isPaused,
    });

    if (event) {
      if (event.type === 'start') {
        beginRecording();
      } else if (event.type === 'end' || event.type === 'discard') {
        // `discard` is a cough or a click: stop, but throw the clip away
        // instead of spending a round trip replying to it.
        if (recordingRef.current) {
          recordingRef.current.discard = event.type === 'discard';
        }
        s.isRecording = false;
        if (recorder && recorder.state === 'recording') recorder.stop();
      } else if (event.type === 'bargein') {
        // Talked over. A real conversation lets you do this, so cut the
        // reply off and start listening immediately.
        stopPlayback();
        s.isReplying = false;
        s.isProcessing = false;
        if (!beginRecording()) setPhase('listening');
      }
    }

    frameRef.current = requestAnimationFrame(detectVoice);
  }, [stopPlayback, beginRecording]);

  const cleanup = useCallback(() => {
    if (frameRef.current) cancelAnimationFrame(frameRef.current);
    stopPlayback();
    if (mediaRecorderRef.current?.state === 'recording') mediaRecorderRef.current.stop();
    streamRef.current?.getTracks().forEach((t) => t.stop());
    if (audioContextRef.current && audioContextRef.current.state !== 'closed') {
      audioContextRef.current.close().catch(() => {});
    }
  }, [stopPlayback]);

  useEffect(() => {
    let cancelled = false;

    const init = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
        });
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;

        const Ctx = window.AudioContext || window.webkitAudioContext;
        audioContextRef.current = new Ctx();
        analyserRef.current = audioContextRef.current.createAnalyser();
        analyserRef.current.fftSize = 256;
        audioContextRef.current.createMediaStreamSource(stream).connect(analyserRef.current);

        const mimeType = pickMimeType();
        mimeTypeRef.current = mimeType;
        // `ondataavailable` and `onstop` are attached per turn, in
        // beginRecording, so each recording keeps its own buffer.
        const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
        mediaRecorderRef.current = recorder;

        setPhase('listening');
        detectVoice();
      } catch (error) {
        setMicError(
          error && error.name === 'NotAllowedError'
            ? 'NEO needs microphone access to hear you. Allow it in your browser settings and reload, or switch to text chat.'
            : 'No microphone was found. Connect one and reload, or switch to text chat.'
        );
        setPhase('error');
      }
    };

    init();
    return () => {
      cancelled = true;
      cleanup();
    };
  }, [detectVoice, processAudio, cleanup]);

  const togglePause = () => {
    const next = !stateRef.current.isPaused;
    stateRef.current.isPaused = next;

    if (next) {
      // Pausing mid-turn throws the partial clip away rather than sending
      // half a sentence.
      if (recordingRef.current) recordingRef.current.discard = true;
      stateRef.current.isRecording = false;
      if (mediaRecorderRef.current?.state === 'recording') mediaRecorderRef.current.stop();
      stopPlayback();
      stateRef.current.isReplying = false;
      detectorRef.current.reset();
      setLevel(0);
      setPhase('paused');
    } else {
      detectorRef.current.reset();
      setPhase('listening');
    }
  };

  const finish = async () => {
    cleanup();
    const id = getSessionId();
    if (id) {
      try {
        await endSession(id);
      } catch {
        /* transcript already persisted */
      }
    }
    setConfirmOpen(false);
    navigate('/history');
  };

  const isPaused = phase === 'paused';
  const copy = PHASE_COPY[phase] || PHASE_COPY.idle;

  // While idle the orb breathes on the 4-7-8 cadence; once it hears you the
  // live level takes over.
  const orbState =
    phase === 'thinking' ? 'thinking'
    : phase === 'replying' ? 'speaking'
    : phase === 'paused' || phase === 'error' || phase === 'idle' ? 'idle'
    : 'listening';

  return (
    <AppShell
      bleed
      title="Voice"
      actions={
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => setShowTranscript((v) => !v)}
          aria-pressed={showTranscript}
        >
          <MessageSquare size={15} aria-hidden="true" />
          Conversation
        </button>
      }
    >
      <div className={`voice${showTranscript ? ' has-transcript' : ''}`}>
        <section className="voice-stage" aria-live="polite">
          <Orb size={188} state={orbState} level={level} />

          <div className="voice-copy">
            <p className="voice-phase">{copy.label}</p>
            {copy.hint && <p className="voice-hint">{copy.hint}</p>}
          </div>

          {micError && (
            <p className="voice-error" role="alert">
              <AlertTriangle size={15} aria-hidden="true" />
              {micError}
            </p>
          )}

          <div className="voice-controls">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={togglePause}
              disabled={!!micError}
            >
              {isPaused ? <Play size={16} aria-hidden="true" /> : <Pause size={16} aria-hidden="true" />}
              {isPaused ? 'Resume' : 'Pause'}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => setConfirmOpen(true)}>
              <Square size={16} aria-hidden="true" />
              End session
            </button>
          </div>
        </section>

        {showTranscript && (
          <aside className="voice-transcript" aria-label="Conversation">
            <header className="voice-transcript-head">
              <h2>Conversation</h2>
              <span className="voice-transcript-count">
                {messages.length} {messages.length === 1 ? 'message' : 'messages'}
              </span>
            </header>
            <div className="voice-transcript-body scroll-area">
              {messages.length === 0 ? (
                <p className="voice-transcript-empty">
                  What you say and what NEO says back will appear here.
                </p>
              ) : (
                messages.map((msg, i) => (
                  <div key={i} className={`bubble-row is-${msg.role}`}>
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
                  </div>
                ))
              )}
              <div ref={endRef} />
            </div>
          </aside>
        )}
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="End this session?"
        body="The conversation will be saved to your history and analysed for Insights."
        confirmLabel="End session"
        onConfirm={finish}
        onCancel={() => setConfirmOpen(false)}
      />
    </AppShell>
  );
}

export default VoiceChat;
