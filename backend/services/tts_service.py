"""Text-to-speech via Microsoft Edge neural voices (`edge-tts`).

Note on TLS: an earlier version of this file disabled SSL certificate
verification *globally* to work around an Edge TTS handshake failure. That
also disabled verification for the Groq API calls carrying our API key. The
correct fix is a current trust store, which `certifi` provides — see
`_ssl_context()` below.
"""

import asyncio
import os
import ssl
import time
import uuid

import certifi
import edge_tts

AUDIO_DIR = os.path.join('static', 'audio')
MAX_AUDIO_AGE_SECONDS = 1800  # 30 minutes


def _ssl_context():
    """TLS context using certifi's CA bundle, with verification intact."""
    return ssl.create_default_context(cafile=certifi.where())


class TTSService:
    # Neural voices, grouped by character.
    # Every entry is checked against Edge's live catalogue by
    # tests/test_voices.py. `ashley`, `ryan` and `ryan_multi` used to be here
    # and no longer exist upstream, so choosing one broke synthesis outright.
    #
    # The Multilingual voices are Microsoft's newer generation and sound
    # markedly less synthetic. They cost nothing extra: measured first-audio
    # was ~0.6s for every voice here once the connection is warm.
    VOICES = {
        # Female
        'ava': 'en-US-AvaMultilingualNeural',        # expressive, caring
        'emma': 'en-US-EmmaMultilingualNeural',      # clear, conversational
        'jenny': 'en-US-JennyNeural',                # friendly, considerate
        'michelle': 'en-US-MichelleNeural',          # friendly, pleasant
        'aria': 'en-US-AriaNeural',                  # positive, confident
        'ana': 'en-US-AnaNeural',                    # young
        # Male
        'andrew': 'en-US-AndrewMultilingualNeural',  # warm, authentic
        'brian': 'en-US-BrianMultilingualNeural',    # approachable, sincere
        'christopher': 'en-US-ChristopherNeural',
        'eric': 'en-US-EricNeural',
        'guy': 'en-US-GuyNeural',
        'roger': 'en-US-RogerNeural',
        'steffan': 'en-US-SteffanNeural',
    }

    # Ava: "expressive, caring, pleasant" in Microsoft's own tagging, and the
    # closest of the set to someone actually listening rather than reading.
    DEFAULT_VOICE = 'ava'

    def __init__(self, default_voice=None):
        requested = (default_voice or os.getenv('TTS_VOICE') or self.DEFAULT_VOICE).lower()
        if requested not in self.VOICES:
            print(
                f'⚠️  Unknown TTS voice "{requested}", falling back to '
                f'{self.DEFAULT_VOICE}',
                flush=True,
            )
            requested = self.DEFAULT_VOICE

        self.default_voice = requested
        # certifi's bundle is what edge-tts will validate against.
        os.environ.setdefault('SSL_CERT_FILE', certifi.where())
        print(f'✅ TTS ready (voice: {requested})', flush=True)

    # -- housekeeping -----------------------------------------------------

    def _cleanup_old_audio(self, directory, max_age_seconds=MAX_AUDIO_AGE_SECONDS):
        """Delete generated clips older than `max_age_seconds`."""
        try:
            if not os.path.exists(directory):
                return
            now = time.time()
            for filename in os.listdir(directory):
                # Also sweeps the .part and .failed sidecars, which earlier
                # only ever accumulated.
                if not (filename.startswith('response_')
                        and filename.endswith(('.mp3', '.part', '.failed'))):
                    continue
                path = os.path.join(directory, filename)
                if os.path.isfile(path) and (now - os.path.getmtime(path)) > max_age_seconds:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        except Exception as exc:
            print(f'⚠️  Audio cleanup warning: {exc}', flush=True)

    # -- synthesis --------------------------------------------------------

    async def _synthesize_async(self, text, voice, out_path=None):
        os.makedirs(AUDIO_DIR, exist_ok=True)
        self._cleanup_old_audio(AUDIO_DIR)

        if out_path:
            filepath = out_path
        else:
            filename = f'response_{uuid.uuid4().hex[:12]}.mp3'
            filepath = os.path.join(AUDIO_DIR, filename)

        communicate = edge_tts.Communicate(
            text=text,
            voice=voice,
            rate='-2%',     # a touch slower reads as calmer
            volume='+0%',
            pitch='+0Hz',
        )

        # Synthesise to a sidecar and rename into place. A client may be
        # waiting on this exact filename, and a rename is atomic -- so it
        # never sees a half-written mp3.
        #
        # Written chunk by chunk with an explicit flush rather than through
        # `communicate.save()`, because the endpoint streams this file while
        # it grows: buffered writes would leave the reader seeing nothing
        # until synthesis finished, which is the delay we are removing.
        partial = filepath + '.part'
        with open(partial, 'wb') as handle:
            async for chunk in communicate.stream():
                if chunk['type'] == 'audio' and chunk.get('data'):
                    handle.write(chunk['data'])
                    handle.flush()
        os.replace(partial, filepath)
        return filepath

    @staticmethod
    def reserve_path():
        """A filename to synthesise into later, so a caller can return the
        URL before the audio exists."""
        os.makedirs(AUDIO_DIR, exist_ok=True)
        return os.path.join(AUDIO_DIR, f'response_{uuid.uuid4().hex[:12]}.mp3')

    def generate_speech(self, text, voice_name=None, out_path=None):
        """Synthesise `text`. Returns a filepath, or None on failure.

        Pass `out_path` (from `reserve_path()`) to synthesise into a known
        filename, which lets a caller hand the URL to the client first and
        produce the audio afterwards.

        There is no multi-voice retry loop: every voice goes to the same
        endpoint, so a transport failure fails all of them while multiplying
        the latency.
        """
        if not text or not text.strip():
            return None

        name = (voice_name or self.default_voice).lower()
        voice = self.VOICES.get(name, self.VOICES[self.default_voice])

        try:
            return asyncio.run(
                self._synthesize_async(_prepare_text(text), voice, out_path))
        except Exception as exc:
            print(f'❌ TTS failed ({name}): {exc}', flush=True)
            if out_path:
                # Unblock anyone waiting on this filename.
                try:
                    with open(out_path + '.failed', 'w') as marker:
                        marker.write(str(exc))
                except OSError:
                    pass
            return None

    def set_voice(self, voice_name):
        name = (voice_name or '').lower()
        if name in self.VOICES:
            self.default_voice = name
            return True
        return False


def _prepare_text(text):
    """Tidy text so the synthesiser phrases it naturally.

    Ellipses and doubled periods make Edge TTS clip oddly, and markdown
    emphasis gets read aloud as literal asterisks.
    """
    cleaned = text.strip()
    cleaned = cleaned.replace('...', '. ').replace('..', '. ')
    cleaned = cleaned.replace('**', '').replace('*', '')
    cleaned = cleaned.replace('•', '')
    # Collapse whitespace the replacements may have introduced.
    return ' '.join(cleaned.split())
