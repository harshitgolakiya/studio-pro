"""Cancellable WAV and MP3 playback with an explicit output device."""
from pathlib import Path
import threading
import wave


def output_devices():
    import sounddevice as sd
    devices = {'System default': None}
    # Show one host API on Windows to avoid repeating each speaker four times.
    hosts = sd.query_hostapis()
    preferred = next((i for i, host in enumerate(hosts) if host['name'] == 'Windows WASAPI'), None)
    for index, device in enumerate(sd.query_devices()):
        if device['max_output_channels'] > 0 and (preferred is None or device['hostapi'] == preferred):
            label = device['name']
            if label in devices: label = f'{label} ({index})'
            devices[label] = index
    return devices


def wav_info(path):
    import numpy as np
    with wave.open(str(path)) as wav:
        if wav.getsampwidth() != 2:
            raise ValueError('Preview supports 16-bit WAV audio.')
        peak = square_sum = 0.0
        count = 0
        while block := wav.readframes(65536):
            samples = np.frombuffer(block, dtype='<i2').astype(np.float32) / 32768
            peak = max(peak, float(np.max(np.abs(samples))))
            square_sum += float(np.sum(samples ** 2, dtype=np.float64))
            count += samples.size
        return {'duration': wav.getnframes() / wav.getframerate(),
                'peak': peak, 'rms': (square_sum / count) ** 0.5 if count else 0.0}


def audio_duration(path: Path) -> float:
    import av

    with av.open(str(path)) as container:
        audio = next(iter(container.streams.audio), None)
        if audio and audio.duration is not None:
            return float(audio.duration * audio.time_base)
        return float(container.duration or 0) / av.time_base


class WavPlayer:
    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._active = False
        self._drain_on_stop = False

    def stop(self, *, drain=False):
        with self._lock:
            self._drain_on_stop = drain
            self._stop.set()

    def play(self, path: Path, device=None, volume=1.0, finished=lambda error: None, *,
             start_at=0.0, position=lambda seconds: None):
        with self._lock:
            if self._active:
                raise RuntimeError('Stop the current preview before playing another one.')
            self._active = True
            self._drain_on_stop = False
            stop = self._stop = threading.Event()
        def worker():
            error = None
            try:
                import numpy as np
                import sounddevice as sd
                import av
                with av.open(str(path)) as container:
                    audio = next(iter(container.streams.audio), None)
                    if audio is None:
                        raise ValueError('The file has no audio track.')
                    if path.suffix.lower() == '.wav' and audio.codec_context.name != 'pcm_s16le':
                        raise ValueError('Preview supports 16-bit WAV audio.')
                    channels = audio.codec_context.channels
                    if channels not in (1, 2):
                        raise ValueError('Preview supports mono or stereo audio.')
                    origin = float((audio.start_time or 0) * audio.time_base)
                    if start_at:
                        # Allow MP3 to restore its decoder state before the requested sample.
                        preroll = max(0.0, start_at - 0.25)
                        offset = int((origin + preroll) / float(audio.time_base))
                        container.seek(offset, stream=audio, backward=True)
                    # WASAPI shared outputs often require the device's mix
                    # rate (usually 48kHz), while Piper voices use 22.05kHz.
                    # Resample only playback; the exported WAV stays intact.
                    output_rate = int(sd.query_devices(device, 'output')['default_samplerate'])
                    layout = 'mono' if channels == 1 else 'stereo'
                    resampler = av.AudioResampler(format='fltp', layout=layout, rate=output_rate)
                    gain = max(0.0, min(1.0, volume))
                    frames_written = 0
                    next_report = 0
                    with sd.OutputStream(device=device, samplerate=output_rate, channels=channels, dtype='float32') as stream:
                        def write_frame(converted):
                            nonlocal frames_written, next_report
                            skip = 0
                            if start_at and converted.time is not None:
                                skip = max(0, round((origin + start_at - converted.time) * output_rate))
                            if skip >= converted.samples or stop.is_set():
                                return
                            samples = np.ascontiguousarray(converted.to_ndarray()[:, skip:].T)
                            stream.write(samples * gain)
                            frames_written += len(samples)
                            if frames_written >= next_report:
                                position(start_at + frames_written / output_rate)
                                next_report = frames_written + output_rate // 10

                        for frame in container.decode(audio):
                            if stop.is_set():
                                break
                            for converted in resampler.resample(frame):
                                write_frame(converted)
                        if not stop.is_set():
                            for converted in resampler.resample(None):
                                write_frame(converted)
                        if stop.is_set():
                            with self._lock:
                                drain = self._drain_on_stop
                            if not drain:
                                stream.abort()
                    position(start_at + frames_written / output_rate)
            except Exception as exc:
                error = str(exc)
            with self._lock:
                self._active = False
            finished(error)
        self._thread = threading.Thread(target=worker, daemon=True)
        try:
            self._thread.start()
        except RuntimeError:
            with self._lock:
                self._active = False
            raise
