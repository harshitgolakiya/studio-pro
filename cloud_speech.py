"""Explicit ElevenLabs narration requests from Text to Audio."""
from __future__ import annotations

from contextlib import contextmanager
from http.client import HTTPException, HTTPSConnection
import json
from pathlib import Path
import socket
import threading
import wave

from studio_runtime import StagedOutput, check_cancel


CLOUD_VOICES = {
    "Talia · Cloud, warm and soft": "OZ0L6eISlOejga3XjDFt",
    "Darian · Cloud, grounded storyteller": "gOupLcAkjEnguROwi4oS",
    "Elara · Cloud, clear narration": "WQP7cQUF5aAS6Axh5yaa",
    "Eldrin · Cloud, British baritone": "6WwXjDDEMyNmFG95zycZ",
}
DELIVERY_STYLES = {
    "Natural": "",
    "Warm": "[Warm, conversational narration] ",
    "Professional": "[Clear, composed professional narration] ",
    "Storytelling": "[Expressive storytelling with a measured pace] ",
}
_AUDIO_RATE = 24000
_MAX_AUDIO_BYTES = 512 * 1024 * 1024
_CONNECTION_ERROR = "The connection to ElevenLabs was interrupted. Check your connection before trying again."
_ERRORS = {
    400: "ElevenLabs rejected the narration request. Check the script and voice.",
    401: "ElevenLabs rejected the API key. Check that the key is active and has Text to Speech access.",
    402: "This ElevenLabs request requires credits or a supported subscription.",
    403: "Your ElevenLabs account or API key does not have access to this voice or model.",
    404: "This ElevenLabs voice or model is unavailable for your account.",
    422: "ElevenLabs could not process this script.",
    429: "ElevenLabs reached an account limit. Check your credits or try again later.",
}


def _narration_text(text: str, delivery: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("Enter text to speak")
    script = DELIVERY_STYLES[delivery] + text
    if len(script) > 100_000:
        raise ValueError("ElevenLabs accepts up to 100,000 characters per narration. Split the script into shorter sections.")
    return script


def _validated_key(api_key: str) -> str:
    api_key = api_key.strip()
    if not api_key or not all("!" <= char <= "~" for char in api_key):
        raise ValueError("Enter a valid ElevenLabs API key.")
    return api_key


def check_elevenlabs_connection(api_key: str) -> str:
    """Authenticate without generating audio. Return the account tier."""
    api_key = _validated_key(api_key)
    connection = HTTPSConnection("api.elevenlabs.io", timeout=10)
    response = None
    try:
        connection.request("GET", "/v1/user/subscription", headers={"xi-api-key": api_key})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise RuntimeError("ElevenLabs denied access. Check that the key is active and has User set to Read.")
        if response.status != 200:
            raise RuntimeError(f"ElevenLabs could not check the connection (HTTP {response.status}). Try again.")
        data = json.loads(response.read(256 * 1024))
        tier = data.get("tier") if isinstance(data, dict) else None
        if not isinstance(tier, str) or not tier:
            raise ValueError("Missing subscription tier")
        return tier
    except (OSError, HTTPException):
        raise RuntimeError(_CONNECTION_ERROR) from None
    except ValueError:
        raise RuntimeError("ElevenLabs returned an unexpected response. Try again.") from None
    finally:
        if response is not None:
            response.close()
        connection.close()


@contextmanager
def _speech_response(voice_id, api_key, payload, cancel_check):
    endpoint = f"/v1/text-to-speech/{voice_id}/stream?output_format=pcm_24000"
    connection = HTTPSConnection("api.elevenlabs.io", timeout=15)
    response = None
    finished = threading.Event()
    try:
        try:
            connection.connect()
            check_cancel(cancel_check)
            active_socket = connection.sock
            active_socket.settimeout(90)
            if cancel_check:
                def interrupt():
                    while not finished.wait(0.15):
                        if cancel_check():
                            try:
                                active_socket.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            return

                threading.Thread(target=interrupt, daemon=True).start()

            connection.request("POST", endpoint, body=payload,
                               headers={"xi-api-key": api_key, "Content-Type": "application/json"})
            response = connection.getresponse()
        except (OSError, HTTPException) as exc:
            check_cancel(cancel_check)
            raise RuntimeError(_CONNECTION_ERROR) from exc
        if response.status != 200:
            raise RuntimeError(_ERRORS.get(response.status, f"ElevenLabs could not generate audio (HTTP {response.status})."))
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if not (content_type.startswith("audio/") or content_type == "application/octet-stream"):
            raise RuntimeError("ElevenLabs returned an unexpected response instead of audio.")
        yield response
    finally:
        finished.set()
        if response is not None:
            response.close()
        connection.close()


def _pcm_chunks(response, cancel_check):
    try:
        while chunk := response.read(64 * 1024):
            check_cancel(cancel_check)
            yield chunk
    except (OSError, HTTPException) as exc:
        check_cancel(cancel_check)
        raise RuntimeError(_CONNECTION_ERROR) from exc


def synthesize_cloud_speech(text: str, destination: Path, voice_id: str, api_key: str, *, delivery: str = "Natural",
                            overwrite: bool = False, cancel_check=None, progress=None) -> Path:
    check_cancel(cancel_check)
    if voice_id not in CLOUD_VOICES.values() or delivery not in DELIVERY_STYLES:
        raise ValueError("Choose a listed cloud voice and delivery style.")
    if destination.suffix.lower() != ".wav":
        raise ValueError("Cloud narration exports WAV audio.")
    api_key = _validated_key(api_key)
    payload = json.dumps({"model_id": "eleven_v4", "text": _narration_text(text, delivery)}, ensure_ascii=False).encode("utf-8")
    with StagedOutput(destination, overwrite=overwrite) as stage:
        if progress:
            progress("Generating narration with ElevenLabs…")
        with _speech_response(voice_id, api_key, payload, cancel_check) as response, wave.open(str(stage.path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(_AUDIO_RATE)
            received = 0
            leftover = b""
            for chunk in _pcm_chunks(response, cancel_check):
                if not received and chunk.startswith((b"RIFF", b"ID3", b"OggS")):
                    raise RuntimeError("ElevenLabs returned an unexpected audio encoding.")
                received += len(chunk)
                if received > _MAX_AUDIO_BYTES:
                    raise RuntimeError("The returned audio is too large. Split the script into shorter sections.")
                buffer = leftover + chunk
                boundary = len(buffer) // 2 * 2
                wav.writeframesraw(buffer[:boundary])
                leftover = buffer[boundary:]
            check_cancel(cancel_check)
            if leftover or not received:
                raise RuntimeError("ElevenLabs returned incomplete audio.")
    return stage.output
