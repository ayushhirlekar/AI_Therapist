"""Every configured voice must still exist upstream.

`ashley`, `ryan` and `ryan_multi` sat in the voice map after Microsoft
retired them. Nothing failed until someone actually selected one, and then
synthesis broke with no obvious cause. This checks the map against the live
catalogue so that rots loudly instead of quietly.

The catalogue check needs the network and is skipped when it is unavailable;
the rest of the file does not.
"""

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.tts_service import TTSService  # noqa: E402


def test_default_voice_is_in_the_map():
    assert TTSService.DEFAULT_VOICE in TTSService.VOICES


def test_voice_names_are_lowercase_keys():
    """`generate_speech` lowercases what it is given before looking it up."""
    for name in TTSService.VOICES:
        assert name == name.lower()


def test_every_voice_is_a_us_english_neural_name():
    for name, short_name in TTSService.VOICES.items():
        assert short_name.startswith('en-US-'), f'{name} -> {short_name}'
        assert short_name.endswith('Neural'), f'{name} -> {short_name}'


def test_unknown_voice_falls_back_to_the_default(monkeypatch):
    """A bad TTS_VOICE must not take the server down at startup."""
    monkeypatch.setenv('TTS_VOICE', 'nonexistent-voice')
    service = TTSService()
    assert service.default_voice == TTSService.DEFAULT_VOICE


@pytest.mark.parametrize('name,short_name', sorted(TTSService.VOICES.items()))
def test_voice_exists_in_the_live_catalogue(name, short_name):
    import edge_tts

    try:
        voices = asyncio.run(edge_tts.list_voices())
    except Exception as exc:  # offline, or Edge unreachable
        pytest.skip(f'voice catalogue unavailable: {exc}')

    available = {v['ShortName'] for v in voices}
    assert short_name in available, (
        f'"{name}" maps to {short_name}, which Edge no longer offers. '
        'Selecting it would break synthesis.'
    )
