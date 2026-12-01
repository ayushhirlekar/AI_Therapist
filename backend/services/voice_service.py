"""Speech-to-text via the Groq Whisper API."""

import os
import time

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

# Turbo measured 0.29s against 0.72s for the plain model on the same clip,
# with an identical transcript. In a spoken conversation that 0.4s is the
# difference between a reply and a pause, so turbo is the default; set
# GROQ_STT_MODEL=whisper-large-v3 if you need the extra accuracy.
DEFAULT_STT_MODEL = 'whisper-large-v3-turbo'


class VoiceService:
    def __init__(self):
        api_key = os.getenv('GROQ_API_KEY')
        if not api_key:
            raise ValueError(
                'GROQ_API_KEY not found. Copy backend/.env.example to '
                'backend/.env and add your key.'
            )
        self.client = Groq(api_key=api_key)
        self.model = os.getenv('GROQ_STT_MODEL', DEFAULT_STT_MODEL)
        print(f'✅ Groq Whisper ready (model: {self.model})', flush=True)

    def transcribe_audio(self, audio_path):
        """Transcribe an audio file. Returns text, or '' on failure.

        The filename matters: Groq infers the container format from the
        extension, and browser `MediaRecorder` output is WebM/Opus even
        though it is often mislabelled .wav.
        """
        started = time.time()
        try:
            with open(audio_path, 'rb') as audio_file:
                transcription = self.client.audio.transcriptions.create(
                    file=(os.path.basename(audio_path), audio_file.read()),
                    model=self.model,
                    response_format='text',
                    language='en',
                )
            text = (transcription or '').strip()
            print(
                f'✅ Transcribed in {time.time() - started:.2f}s: {text[:60]}',
                flush=True,
            )
            return text
        except Exception as exc:
            print(f'❌ Transcription error: {exc}', flush=True)
            return ''
