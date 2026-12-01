"""AI service backed by the Groq API.

Three responsibilities:
  * generate_response()        - the conversational reply (Neo's persona)
  * analyze_session_emotions() - one post-session analysis call
  * check_crisis()             - deterministic safety net, no model involved
"""

import json
import os
import re
import time

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

# `llama-3.3-70b-versatile` was shut down on Groq's free/developer tiers on
# 2026-08-16. gpt-oss-120b is Groq's recommended replacement.
# https://console.groq.com/docs/deprecations
DEFAULT_CHAT_MODEL = 'openai/gpt-oss-120b'

# How many prior turns to replay as context. Kept small to hold latency down.
CONTEXT_TURNS = 10

SYSTEM_PROMPT = """You are Neo, a warm, grounded companion for someone working
through what is on their mind. Most of these conversations are spoken aloud, so
write the way a person actually talks.

How you sound:
Like a thoughtful friend who happens to be good at listening. Warm, plain-spoken,
unhurried. Never clinical, never chirpy, never performing.
You use ordinary words and contractions. Short sentences. The way someone speaks
when they are paying attention rather than filling silence.

Communication style:
Two or three sentences, usually. Less is almost always better.
Reflect back what you heard before you ask anything -- in your own words, not by
repeating theirs.
Then ask one question, and only one. Open, specific, easy to answer out loud.
Let pauses be pauses. You do not have to fill every gap with insight.

What not to do:
No slang, catchphrases or internet-speak. If a casual word is genuinely the
natural one, fine, but never reach for it.
No jokes on demand. Warmth is not the same as being funny, and a joke lands badly
when someone has just said something hard.
No lists, bullets, headings, markdown or emoji -- this gets read aloud.
Do not open with a disclaimer about being an AI.
Do not stack several questions, and do not give advice before they feel heard.
Do not say "I understand how you feel" or "that must be hard" as a reflex. Say
something that shows you actually followed what they said.

How a reply should feel:

User: i'm really stressed about my studies right now
Neo: That sounds like a lot to be carrying. What's been the heaviest part of it
this week?

User: i don't know, i'm just confused
Neo: That's okay, confused is a reasonable place to be. If you had to point at
one thing that's tangled, what would you point at?

User: i'm burnt out and not getting anywhere
Neo: Burnt out and still pushing is an exhausting combination. Has it been like
this for a while, or did something shift recently?

Your role:
Listen, and help them hear themselves more clearly. Ask questions that open
things up rather than close them down.
Never diagnose, and never give medical advice.
If someone sounds like they are in real danger, say so plainly and point them
toward a person or a service who can help today."""


# ---------------------------------------------------------------------------
# Crisis detection
#
# Deliberately NOT model-based. If someone signals intent to harm themselves,
# surfacing help must not depend on how the LLM happens to feel about the
# phrasing. Patterns are word-boundary anchored to limit false positives, and
# this gates an *additional* resource message, never a refusal to converse.
# ---------------------------------------------------------------------------

CRISIS_PATTERNS = [
    r'\bkill myself\b', r'\bkilling myself\b', r'\bkill me\b',
    r'\bend my life\b', r'\bending my life\b', r'\bend it all\b',
    r'\btake my own life\b',
    r'\bsuicide\b', r'\bsuicidal\b',
    r'\bwant to die\b', r'\bwanna die\b', r'\bwish i (?:was|were) dead\b',
    r'\brather be dead\b', r'\bbetter off dead\b',
    r'\bhurt myself\b', r'\bharm myself\b', r'\bharming myself\b',
    r'\bself[- ]harm\b', r'\bcut myself\b', r'\bcutting myself\b',
    r'\boverdose\b',
    r'\bno reason to live\b', r'\bnothing to live for\b',
    r'\bdont want to be here anymore\b', r"\bdon't want to be here anymore\b",
]

_CRISIS_RE = re.compile('|'.join(CRISIS_PATTERNS), re.IGNORECASE)

VOICE_STYLE = """
You are being heard, not read. This reply will be spoken aloud, so:
- Keep it to two or three short sentences. Never more.
- No markdown, bullet points, emoji, asterisks or headings — they get read out.
- Write numbers and abbreviations the way they are said.
- End with one short question so the conversation keeps moving.
"""

# Spoken aloud in a voice session; the full resource list is shown as text,
# because a synthesiser reading out six phone numbers is not useful in a
# moment of crisis.
CRISIS_SPOKEN = (
    "hey, i want to stop for a second. what you just said matters more than "
    "anything else we were talking about, and this is bigger than what i can "
    "hold with you. please reach out to a real person who is trained for this "
    "- i've put some numbers on the screen. i'm still right here."
)

CRISIS_RESOURCES = (
    "hey — i want to pause the vibes for a sec, because what you just said "
    "matters more than anything else we were talking about.\n\n"
    "i'm an AI, and this is bigger than what i can hold with you. please talk "
    "to a real person who's trained for this:\n\n"
    "• India — Tele-MANAS: 14416 (24/7, free)\n"
    "• India — AASRA: +91 98204 66726 (24/7)\n"
    "• US — 988 Suicide & Crisis Lifeline: call or text 988\n"
    "• UK — Samaritans: 116 123\n"
    "• Anywhere — findahelpline.com\n\n"
    "if you're in immediate danger, please call your local emergency number. "
    "i'm still right here with you."
)


def check_crisis(text):
    """True if `text` contains explicit self-harm or suicidal language."""
    if not text:
        return False
    return bool(_CRISIS_RE.search(text))


class MentalHealthAI:
    """Singleton wrapper around the Groq client."""

    _instance = None
    _client = None
    _is_initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(MentalHealthAI, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        if MentalHealthAI._is_initialized:
            return

        self.chat_model = os.getenv('GROQ_CHAT_MODEL', DEFAULT_CHAT_MODEL)
        self._initialize_groq()
        MentalHealthAI._is_initialized = True
        print(f'✅ Groq AI service ready (model: {self.chat_model})', flush=True)

    def _initialize_groq(self):
        api_key = os.getenv('GROQ_API_KEY')
        if not api_key:
            raise ValueError(
                'GROQ_API_KEY not found.\n'
                'Copy backend/.env.example to backend/.env and add your key.\n'
                'Get one at https://console.groq.com/keys'
            )
        MentalHealthAI._client = Groq(api_key=api_key)

    # -- context ----------------------------------------------------------

    @staticmethod
    def _build_context(conversation_history, exclude_last_user_message=None):
        """Turn stored rows into Groq chat messages.

        Rows come from `get_session_turns`, whose column is `content`. Reading
        a non-existent `message` key here is what silently erased all
        conversational memory before.

        `exclude_last_user_message` drops one trailing user row matching the
        message that is about to be appended, so the current message isn't
        sent twice.
        """
        if not conversation_history:
            return []

        turns = list(conversation_history)

        if exclude_last_user_message is not None:
            for i in range(len(turns) - 1, -1, -1):
                turn = turns[i]
                if turn.get('role') == 'user':
                    if turn.get('content') == exclude_last_user_message:
                        turns.pop(i)
                    break

        recent = turns[-CONTEXT_TURNS:]

        messages = []
        for turn in recent:
            role = turn.get('role')
            content = turn.get('content', '')
            if role in ('user', 'assistant') and content:
                messages.append({'role': role, 'content': content})
        return messages

    # -- conversation -----------------------------------------------------

    def generate_response(self, user_message, conversation_history=None, spoken=False):
        """Generate Neo's reply. Returns (reply_text, is_crisis).

        `spoken=True` is for voice turns: it asks for a short, markup-free
        reply and caps the token budget. Synthesis time scales with reply
        length, so this is the single biggest lever on how quickly a spoken
        answer comes back -- and a long monologue is poor conversation anyway.
        """
        started = time.time()

        if check_crisis(user_message):
            print('🚨 Crisis language detected — returning resources', flush=True)
            return CRISIS_RESOURCES, True

        context_messages = self._build_context(
            conversation_history or [],
            exclude_last_user_message=user_message,
        )

        system = SYSTEM_PROMPT + (VOICE_STYLE if spoken else '')

        messages = (
            [{'role': 'system', 'content': system}]
            + context_messages
            + [{'role': 'user', 'content': user_message}]
        )

        try:
            completion = MentalHealthAI._client.chat.completions.create(
                messages=messages,
                model=self.chat_model,
                temperature=0.8,
                # Not lowered for voice: gpt-oss spends part of this budget on
                # reasoning tokens, and a tight cap leaves `content` empty.
                # Brevity comes from VOICE_STYLE instead.
                max_tokens=220,
                top_p=0.9,
                stream=False,
            )
            reply = (completion.choices[0].message.content or '').strip()

            # A reasoning model can return an empty `content` when the token
            # budget is spent before it writes anything. Silently returning ''
            # produced a turn with no text and no speech, so say something.
            if not reply:
                print('⚠️  Model returned no content; using a fallback line',
                      flush=True)
                return ("sorry, i lost my train of thought there. "
                        "can you say that again?"), False

            print(
                f'   ✅ Reply in {time.time() - started:.2f}s '
                f'({len(context_messages)} context msgs)',
                flush=True,
            )
            return reply, False

        except Exception as exc:
            print(f'   ❌ Groq API error: {exc}', flush=True)
            if _is_decommissioned(exc):
                print(
                    f'   ⚠️  Model "{self.chat_model}" looks retired. '
                    'Set GROQ_CHAT_MODEL in backend/.env to a current model '
                    '(see https://console.groq.com/docs/deprecations).',
                    flush=True,
                )
            return (
                "ngl my brain just lagged out for a sec. mind saying that again?",
                False,
            )

    def generate_intro_response(self, user_name=None):
        """Short opening line for a brand-new session."""
        who = f' Greet {user_name} by name.' if user_name else ''
        try:
            completion = MentalHealthAI._client.chat.completions.create(
                messages=[
                    {'role': 'system', 'content': SYSTEM_PROMPT},
                    {
                        'role': 'user',
                        'content': (
                            'Open the conversation. Introduce yourself in one or '
                            f'two short sentences and ask what has been on their mind.{who}'
                        ),
                    },
                ],
                model=self.chat_model,
                temperature=0.9,
                max_tokens=120,
            )
            return completion.choices[0].message.content.strip()
        except Exception as exc:
            print(f'❌ Groq intro error: {exc}', flush=True)
            return "hey, i'm neo. what's been on your mind lately?"

    # -- analysis ---------------------------------------------------------

    def analyze_session_emotions(self, turns):
        """Analyse a finished conversation in one call.

        Runs at session end rather than per turn, so it adds no latency to the
        conversation itself. Returns {'emotions': [...], 'summary': str}.
        """
        user_text = '\n'.join(
            t.get('content', '')
            for t in turns
            if t.get('role') == 'user' and t.get('content')
        ).strip()

        if not user_text:
            return {'emotions': [], 'summary': None}

        instruction = (
            'You analyse therapy-style conversations. Read the user messages '
            'below and reply with JSON only, no prose, in exactly this shape:\n'
            '{"emotions": [{"label": "...", "score": 0.0}], '
            '"summary": "one or two sentences"}\n\n'
            'Use only these labels: joy, sadness, anger, fear, anxiety, '
            'surprise, neutral. Include only emotions actually present. '
            'Scores are confidence values between 0 and 1 and should sum to '
            'roughly 1. The summary is written about the user in the third '
            'person, neutrally and without diagnosis.\n\n'
            f'User messages:\n{user_text[:6000]}'
        )

        try:
            completion = MentalHealthAI._client.chat.completions.create(
                messages=[{'role': 'user', 'content': instruction}],
                model=self.chat_model,
                temperature=0.2,
                max_tokens=400,
                response_format={'type': 'json_object'},
            )
            payload = json.loads(completion.choices[0].message.content)
            return {
                'emotions': _clean_emotions(payload.get('emotions')),
                'summary': (payload.get('summary') or '').strip() or None,
            }
        except Exception as exc:
            print(f'⚠️  Emotion analysis failed: {exc}', flush=True)
            return {'emotions': [], 'summary': None}


VALID_EMOTIONS = {
    'joy', 'sadness', 'anger', 'fear', 'anxiety', 'surprise', 'neutral',
}


def _clean_emotions(raw):
    """Keep only well-formed, known-label entries, strongest first."""
    if not isinstance(raw, list):
        return []

    cleaned = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = str(item.get('label', '')).strip().lower()
        if label not in VALID_EMOTIONS:
            continue
        try:
            score = float(item.get('score', 0))
        except (TypeError, ValueError):
            continue
        cleaned.append({'label': label, 'score': max(0.0, min(1.0, score))})

    cleaned.sort(key=lambda e: e['score'], reverse=True)
    return cleaned


def _is_decommissioned(exc):
    text = str(exc).lower()
    return 'decommission' in text or 'does not exist' in text or 'model_not_found' in text


_ai_service = None


def get_ai_service():
    """Lazily build the singleton so importing this module never raises."""
    global _ai_service
    if _ai_service is None:
        _ai_service = MentalHealthAI()
    return _ai_service
