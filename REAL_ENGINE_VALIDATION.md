# Local engine validation — 13 November 2026

Validated from source on Windows with Python 3.14.8, the existing bundled
LibreOffice/FFmpeg engines and installed local models. No setup downloads were
needed. This record does not certify a rebuilt installer or every possible input.

| Workflow | Result and evidence |
| --- | --- |
| Office exports | DOCX/PPTX/XLSX to PDF passed with expected page counts. |
| Legacy Office | DOC/PPT/XLS exports and subsequent PDF conversion passed. XLSX to CSV retained the expected text. |
| Editable PDF import | PDF to DOCX/PPTX passed, retaining two slides/pages and editable imported text. |
| Voice to transcript | Generated speech transcribed to SRT with expected words and timestamps. |
| Voice isolation | Eight repeated isolation/normalization runs produced identical output hashes. |
| Speaker labels | The generated single-speaker sample was classified as one speaker. |
| Subtitle translation | English to Spanish retained speaker labels and expected translated words. |
| Installed voices | All four Kokoro voices produced non-silent WAV audio longer than one second. |
| Installed translation pairs | All 25 installed direct pairs loaded and returned nonempty text using source-language samples. This is a runtime smoke check, not a linguistic quality rating. |

Detailed local evidence lives in ignored `studio-verification/` files:
`real-office-tests.log`, `real-speech-tests.log`,
`voice-translation-matrix.json`, and `engine-setup-regressions.log`.

Setup reliability fixes accompanying this run:

- Engine status follows the selected Kokoro/Piper voice instead of always
  checking Piper. It describes installation rather than claiming a successful
  execution from the mere presence of a package.
- Missing speech runtimes and incomplete voices provide explicit setup guidance
  without publishing incomplete audio.
- Empty natural voice binaries and incomplete translation pairs are not offered
  as available models.

Repeat the real integration checks from `webp-compressor/` with the active
project environment:

```powershell
$env:SHADOW_TEST_FULL_STUDIO = '1'
python -m unittest tests.test_agency_studio.LocalEngineIntegrationTests tests.test_data_archive_edit.PdfLayoutEngineTests tests.test_speech_expansion.LocalSpeechEngineTests -v
```

Remaining release validation includes clean installation, supported display
scales, long/noisy/multiple-speaker recordings, representative complex Office
documents, translation review by fluent speakers, and packaged-runtime checks.
Successful synthetic samples do not establish Office pixel parity, diarization
accuracy across recordings, or translation accuracy across subjects.
