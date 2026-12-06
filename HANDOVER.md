# Shadow handover

## Start here on another PC

1. Pull `main` with `git pull --ff-only origin main`. For a fresh checkout, clone `https://github.com/harshitgolakiya/studio-pro.git`.
2. Follow the platform setup in [AGENCY_STUDIO.md](AGENCY_STUDIO.md). For source development, install `requirements-studio.txt` in a Python 3.12 virtual environment and run `python main.py`.
3. Open **Audio → Text to Audio**. Use **Preferences → Extra features** for downloadable voices. The Ollama voice install can reuse an existing runtime or download one. On Windows x64 the voice is LFM3 Audio. On Apple Silicon with macOS 14 or later it is Phonon.
4. Configure ElevenLabs through **Preferences → Connect to ElevenLabs** if you need cloud voices. Models, settings, and API keys belong to each device. To move a script between PCs, use **Save script** and transfer the text file separately.

## What works now

- **Preview voice** reads the highlighted passage, or the opening of the script when nothing is selected.
- The pronunciation dictionary applies case-sensitive whole-term replacements to previews and exports. Ollama also has an opt-in English pronunciation mode for dollar amounts and percentages.
- Offline voices support paragraph pause presets. Text to Audio remembers the selected voice, speed, cloud delivery, paragraph pause, English number option, and export format.
- **Save script** writes the editable script as UTF-8 plain text. **Load script** reopens it or extracts text from a supported document.
- Audio exports support WAV and MP3. Both play in Shadow and support timeline seeking, pause, resume, and stop.

## Continue from here

Add keyboard access for the playback timeline next. Give the timeline a visible focus state and support arrow-key seeking. Keep Space available for typing when the script editor has focus. Use the same player actions for keyboard and mouse input.

The navigation and playback controls are in `studio_dialog.py`. Decoding, seeking, and audio output are in `audio_preview.py`. The speech engines share pacing code in `natural_speech.py`. Pronunciation and number handling are in `speech_pronunciation.py` and `spoken_numbers.py`.

Run the focused checks with the virtual environment active:

```text
python -m unittest discover -s tests -p test_studio_speech_ui.py
python -m unittest discover -s tests -p test_audio_preview.py
python -m unittest discover -s tests -p test_natural_speech.py
python -m unittest discover -s tests -p test_ollama_speech.py
python -m unittest discover -s tests -p test_cloud_speech.py
python -m unittest discover -s tests -p test_speech_expansion.py
python -m unittest discover -s tests -p test_settings_reliability.py
```

Windows was used for live Kokoro, Piper, and Ollama narration checks. WAV and MP3 seeking were verified with real encoded audio through the playback decoder. Run a live Phonon generation and playback check on Apple Silicon. ElevenLabs connection and generation have been tested with simulated API responses.
