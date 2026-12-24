# Shadow (v2.0.0)

**Projects & deliveries:** Save a client brief, preview the processing plan,
enforce delivery budgets, inspect outputs and rebuild changed sources while
preserving earlier deliveries. See [Delivery workflow](DELIVERY_WORKFLOW.md).

**Agency Studio expansion:** Office/PDF conversion and previews, PDF operations,
English audio/video transcription, local neural text-to-speech, audio cleanup,
OCR, data conversion/cleanup, and archive/delivery packaging
are available through **Studio Tools**. See [AGENCY_STUDIO.md](AGENCY_STUDIO.md)
for supported formats, full engine setup, packaging, and fidelity limits.

**Clinic Face Blur:** Studio Tools now includes a face blur workspace for
children's privacy in event photos. Faces are detected locally with OpenCV
YuNet, the operator marks each one Child / Adult, and approved images are
exported with child faces blurred. Open it via **Studio Tools → Face blur /
privacy** or the command palette. See [FACE_BLUR.md](FACE_BLUR.md).

A native CustomTkinter desktop media conversion and compression suite for Windows. Media processing runs locally on your device. Model setup, the optional downloader, and publishing integrations use the network.

To create a QR code, open **Images → Generate QR code**. Make codes for links,
text, Wi-Fi networks, and contacts, choose colors, and add a logo. Save a PNG up
to 4096 pixels square for screens or an SVG for print. QR generation runs locally.

To put captions on a video, open **Video → Add captions to video**. Choose an SRT
or VTT file, or leave it empty: Shadow uses a subtitle file with the same name
beside the video, or transcribes the speech. The result is a new MP4.

To send a client a set of images to choose from, select them and open **Images →
Create contact sheet**. It places them on numbered PDF or PNG pages.

![Shadow](assets/icon.ico)

---

## 🌟 Executive Overview

**Shadow** transforms traditional image compression into a complete multi-media studio designed for web designers, photographers, developers, video editors, and digital agencies. It eliminates the need for expensive online subscription services while keeping all files securely on the user's machine.

---

## 🚀 Key Features

### 1. Multi-Format Image Studio
- **Input Formats**: JPG/JPEG/JFIF, PNG/APNG, WebP, AVIF, HEIC/HEIF, GIF,
  BMP/DIB, TIFF, ICO/ICNS/CUR, PSD, JPEG 2000, DDS, TGA, QOI, PCX/DCX,
  PPM/PGM/PBM/PNM/PFM, SGI, XBM/XPM, IM, and MSP.
- **Output Formats**:
  - **WEBP**: High-efficiency lossy and lossless compression with alpha channel preservation.
  - **AVIF / HEIC**: Modern high-efficiency image output with quality control.
  - **JPG / JPEG**: Optimized progressive JPEGs with fine-tuned quality control.
  - **PNG**: Lossless image compression with RGBA transparency.
  - **GIF, BMP, TIFF, JPEG 2000, TGA, DDS, QOI, PPM, PCX, ICNS, SGI, XBM**:
    Broad compatibility for web, print, icon, texture, and legacy workflows.
  - **ICO**: Multi-resolution Windows application & website favicon generation (16x16, 32x32, 48x48, 64x64, 128x128, 256x256).
  - **PDF Binder**: Convert single images or merge an entire batch of images into a single multi-page PDF document.

### 2. Video & Audio Engine (Powered by FFmpeg)
- **Input Media**: MP4, MKV, MOV, AVI, WEBM, FLV, MP3, WAV, AAC, OGG, M4A, OPUS.
- **Broad GPU Compatibility**: Capability-tests Intel QuickSync (`h264_qsv`), NVIDIA NVENC (`h264_nvenc`), AMD AMF (`h264_amf`), and Apple VideoToolbox (`h264_videotoolbox`) before use. Older, unsupported, integrated, virtual, or driver-limited GPUs automatically fall back to software H.264 (`libx264`). If a GPU fails on a real file after passing detection, that job is retried safely on the CPU.
- **Maximum-Compatibility Mode**: Set `SHADOW_DISABLE_GPU=1` before launch to force CPU encoding on systems with unstable or restricted graphics drivers.
- **Output Video**:
  - **WebM**: Modern VP9 video codec with Opus audio encoding for web streaming.
  - **MP4**: Universal H.264 video with AAC audio for cross-device compatibility.
  - **Animated WebP**: Multi-frame animated conversion from GIF and video clips, preserving timing and transparency.
  - **GIF**: Clean animated GIF generation with optimized color palettes.
- **Lossless Video Trimmer**: High-speed clip cutter using sub-second stream copying without re-encoding quality loss.
- **Audio Extraction & Compression**: Extract and convert audio tracks directly into MP3, AAC, Opus, or WAV.

### 3. Personal Media Stream Downloader (VIP Power Feature)
- Dedicated offline media downloader for offline viewing.
- Unlocked exclusively with the VIP Master Key.
- Download presets: **4K Ultra HD (2160p)**, **1080p Full HD**, **720p HD**, **480p SD**, or standalone high-fidelity audio tracks (**320 kbps Studio**, **192 kbps High**, **128 kbps Standard**).
- Automatically queues downloaded files into the media engine for instant conversion or trimming.

### 4. Smart Sizer (Target Size Solver)
- Automatically computes optimal quality parameters using a binary search quality solver.
- Simply specify your target file size in **KB** or **MB** (e.g. `200 KB` for web banners or `5 MB` for email attachments), and the engine will iteratively converge on the target size.

### 5. Pro Batch Watermarking (Text & Image Logo)
- Protect your creative assets with custom text or high-resolution PNG/JPEG logo watermarking.
- Supports 5 anchor positions: **Bottom-Right**, **Bottom-Left**, **Top-Right**, **Top-Left**, and **Center**.
- Includes automatic contrast drop-shadows, proportional aspect-ratio scaling (5%-50%), and configurable alpha opacity.

### 6. Auto-Watch Folder Background Pipeline
- Background daemon monitoring incoming folders.
- Automatic file write debounce stabilization so files being transferred are safely processed once completed.
- Continuous auto-compression into your chosen format and destination.

### 7. Interactive Visual Diff Split Slider & Inspector
- Double-click any row or select **Preview & Compare** from the context menu.
- Interactive mouse-draggable curtain slider comparing Original vs Compressed in real-time.
- Amplified 10x Difference Map highlighting exact compression compression artifacts.
- Real-time display of dimensions, file sizes, and percentage savings.

### 8. Animated GIF to High-Efficiency WebP Converter
- Converts heavy, legacy animated GIFs into compact, modern animated WebP files.
- Preserves all animation frames, custom millisecond delay durations, transparency, and infinite loops.
- Delivers up to 80-90% file size reductions.

### 9. Resolution & Scale Controls
- **Upscale images** in Images adds 2×, 3×, 4×, and custom sizes for still RGB/RGBA images. Auto uses CUDA Lanczos when available and falls back to CPU. Choose Nearest for pixel art. Check batch lists planned outputs and memory estimates before export.
- **Export responsive web images** produces WebP, AVIF, or JPEG at multiple widths and writes an HTML `srcset` snippet. An optional target in KiB applies to each image; the export report flags missed targets.
- **Remove background** works offline once the optional model is downloaded in **Preferences → Extra features → AI image tools**.
- **AI Restore** is a separate optional download in the same menu. It uses Real-ESRGAN to restore photos at their original size or enlarge them up to 4×. Review the new PNG beside the original because the model can generate textures that differ from the source.
- **Remove objects** lets you brush over an object, undo or clear strokes, and fill the area offline with the optional LaMa model from **Preferences → Extra features → AI image tools**. Shadow saves a separate PNG at the original dimensions.
- **Max Dimension Resizing**: Constrain images to maximum bounding dimensions (e.g. `1920px`, `1200px`) while strictly preserving aspect ratio.
- **Scale Percentage**: Scale entire image batches by relative percentages (e.g. `50%`, `75%`).
- By default, original resolution is always maintained (1:1).

### 10. Privacy & SEO Engine
- **EXIF & GPS Scrubber**: Strip sensitive metadata (camera serial, GPS coordinates, capture date/time) before publishing online.
- **Metadata Preservation**: Retain camera color profiles (ICC) and EXIF data when required for photography workflows.
- **SEO Filename Slugifier**: Convert messy file names into clean, URL-friendly kebab-case strings (e.g., `IMG_2026 09 14 (Copy).jpg` -> `img-2026-09-14-copy.webp`).

### 11. Windows Explorer Shell Integration
- Seamless right-click context menu integration in Windows Explorer:
  - Right-click any supported file -> **"Compress with Shadow"**
  - Right-click any folder -> **"Compress folder with Shadow"**
- Ingests selected items directly into the compression queue on launch.

### 12. Commercial Licensing & Trial Mode
- **Free Trial Mode**: Allows processing up to 5 items per batch with full access to all features.
- **Pro Lifetime License**: Unlocks unlimited batch processing with an Ed25519-signed offline license key.
- License keys are verified with public-key cryptography: the shipped app only ever contains the *public* key (`licensing.py`), so it can check a key's signature but cannot forge new ones. Real keys are produced with `keygen_tool.py`, a seller-only script that holds the private signing key and **must never be distributed** (it is excluded from the PyInstaller build and from `.gitignore`).
  ```powershell
  python keygen_tool.py pro --note "buyer@example.com"
  python keygen_tool.py vip --note "internal test"
  ```
  Each generated key is logged locally to `sales_log.csv` for your own records.
- Built-in license key validator and activation modal dialog (paste the full key; it's a long signed token, not a short serial).

### 13. Enterprise Audit & Reporting
- Export full conversion sessions to standard **CSV spreadsheets** with original size, converted size, bytes saved, compression ratio, resolution, and output paths.

### 14. Agency Document Studio
- Convert **DOC/DOCX, PPT/PPTX, XLS/XLSX, OpenDocument, and RTF** files to PDF through LibreOffice's native layout exporters. Convert legacy and modern Office files within their document family.
- Shadow uses an existing LibreOffice installation or downloads its own copy from **Preferences → Extra features → Office conversion**. Office conversion runs offline after setup.
- Extract supported document text as **Markdown, TXT, or HTML**, and render text documents as DOCX or PDF. Text extraction/reflow does not retain the original page layout or all embedded media.
- Preview Office/PDF pages inside the app; merge, extract, rotate, compress, and export PDF pages through **Studio Tools**.
- To shrink a large PDF, open **Documents & PDF → Compress PDF** in the workspace. Choose **Balanced** for scans, **Strong** for smaller files, or **Lossless** to keep full image quality, forms, and links. Balanced and Strong use Shadow's local Ghostscript engine. Set the output folder and filename on the tool page. Shadow saves a separate PDF and shows the original and output sizes.
- PDF text extraction uses the existing text layer and falls back to local OCR for scanned pages. **Studio Tools > More Tools > OCR** also exports searchable PDFs.
- Runs through the same batch queue, destination folder, renaming, and overwrite-protection rules as image/video conversions.

### 15. Persistent Preferences
- Automatically remembers your selected output directory, theme, quality preset, resize settings, watermark text, and audio/video preferences across app restarts in `%APPDATA%\Shadow\settings.json`.
- **Preferences & recipe backup** exports portable conversion preferences and saved recipes. A restore keeps recipes already on the machine. Restart Shadow to apply restored preferences.

### 16. Offline Speech & Audio Tools
- Transcribe English audio/video as **TXT, SRT, VTT, or timestamped JSON** using a local faster-whisper model.
- Generate neural English voiceovers from typed text or extracted documents using a local Piper voice; export WAV with adjustable speaking speed.
- Trim audio, reduce steady background noise, normalize loudness, and export **WAV, MP3, FLAC, AAC/M4A, or Opus**.
- Setup and models are documented in [AGENCY_STUDIO.md](AGENCY_STUDIO.md). Local speech generation and recognition work offline after setup.

### 17. Local AI

- Open **Local AI** in the sidebar for drafting, rewriting, questions, and work with text files or transcripts.
- **Enable Local AI** reuses compatible Ollama installations and local models or downloads the optional runtime and starter model. Shadow’s own runtime uses a local-only connection and starts when needed.
- In **Text to Audio**, choose **Enable AI Text to Speech** to download an offline voice. The same download appears in **Preferences → Extra features**. Shadow uses LFM3 Audio on 64-bit Intel/AMD Windows and Phonon on Apple silicon with macOS 14 or later. The existing Kokoro pack is available on other supported devices.
- Voice setup can reuse the Ollama runtime or download it when needed. It downloads only the speech model, and preserves models in the user's regular Ollama library when the Shadow voice pack is removed.

---

## 🛠️ Installation & Setup

### Requirements
- Windows 10 / 11 (64-bit)
- Python 3.10+ (for source installation)
- FFmpeg: bundled automatically in the packaged .exe/installer (see below), so
  end users never need to install it separately. Running from source instead
  needs a local copy in `vendor\ffmpeg\` (fetched with `fetch_ffmpeg.ps1`) or
  FFmpeg on your system PATH.

### Install from Source
```powershell
git clone <repository_url>
cd webp-compressor
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\fetch_ffmpeg.ps1   # one-time, ~200MB
```

### Run the App
```powershell
python main.py
```

### Headless CLI

The GUI is not required for scripted conversion. Use a saved recipe for
repeatable settings and one JSON result per input:

```powershell
python -m headless_cli .\input --output .\output --recipe .\web-recipe.shadow-recipe.json --json
```

JSON mode writes newline-delimited objects with `started`, `progress`,
`result`, and `finished` events. A successful run exits `0`; an input or
conversion failure exits nonzero. Watch mode emits `watch` events using the
same stream.

To run the same recipe as a local watched-folder service, stop it with
`Ctrl+C`:

```powershell
python -m headless_cli --watch .\incoming --watch-output .\optimized --recipe .\web-recipe.shadow-recipe.json
```

Watched folders can route files to different recipes and destinations with a
JSON rules file. Rules are evaluated in order; omit `default` to use the CLI
fallback, or set it to `null` to skip unmatched files:

```json
{
  "rules": [
    {
      "extensions": [".png"],
      "recipe": "recipes/web.shadow-recipe.json",
      "output": "web"
    },
    {
      "glob": "*_print.*",
      "recipe": "recipes/print.shadow-recipe.json",
      "output": "print"
    }
  ],
  "default": null
}
```

Use it with `--rules rules.json`. Rules also support `name_contains`,
`min_bytes`, and `max_bytes` conditions.

---

## 📦 Building the Standalone Executable & Installer

For a single-file sharing installer, first build the current full application,
then run `pwsh -File .\build_share_installer.ps1`. This stages the verified
`agency-build\dist\Shadow` app with default speech/OCR assets and compiles
`share-build\installer\Shadow-Setup.exe` with compression and no companion BIN
files. It installs per user so **Models** can download additional OCR scripts,
translation pairs, and larger speech models without administrator access.
Downloaded models run locally afterward. Use a fresh `-WorkRoot` for each build.

### 1. Fetch bundled FFmpeg (one-time, or whenever you want to update it)
```powershell
powershell -ExecutionPolicy Bypass -File .\fetch_ffmpeg.ps1
```
Downloads the FFmpeg "essentials" build into `vendor\ffmpeg\`. It's GPLv3-licensed;
the app invokes it as a separate subprocess (never linked into the Python code) and
ships its LICENSE file alongside it -- see `EULA.txt` for the attribution notice.

### 2. Build Executable (`PyInstaller`)
```powershell
python -m PyInstaller --clean "Shadow.spec"
```
Produces a **folder** build at `dist\Shadow\` (onedir, not onefile) with
`Shadow.exe` plus the bundled FFmpeg binaries under `_internal\bin\`. Onedir is
used instead of a single-file exe because the ~200MB of bundled FFmpeg binaries
would otherwise be re-extracted to a temp folder on every single launch.

### 3. Build Windows Setup Installer (`Inno Setup 6`)
```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer.iss
```
The setup wizard installer will be generated at `installer\Shadow-Media-Studio-Setup.exe`
(~75MB compressed).

### 4. One-Click Release Pipeline
Run the included release script to execute the full unit test suite, compile the executable, and build the installer package:
```powershell
powershell -ExecutionPolicy Bypass -File .\build_release.ps1
```

---

## 🍎 macOS Build

Shadow also runs on macOS, but **PyInstaller cannot cross-compile** -- a
`.app`/`.dmg` has to be built while actually running on macOS. Two ways to
get one:

### Option A: GitHub Actions (no Mac required)
`.github/workflows/build-macos.yml` builds Intel and Apple Silicon DMGs on
GitHub's hosted macOS runners.
- **Manual run**: open the repo on GitHub -> Actions -> "Build macOS App" -> Run workflow.
- **Automatic on release**: push a version tag, e.g. `git tag v2.0.0 && git push --tags`,
  which also attaches both DMGs to a GitHub Release.
- Download the `Shadow-macOS-apple-silicon` or `Shadow-macOS-intel` artifact from the run.
  The apple-silicon build is arm64 and covers every Apple-chip Mac: the M-series
  (M1 onward) as well as the A18 Pro-based MacBook Neo. Only pre-2020 Intel Macs
  need the intel build.

### Option B: Build locally on a Mac
```bash
git clone <repository_url>
cd webp-compressor
python3 -m venv ../.venv
source ../.venv/bin/activate
pip install -r requirements.txt
brew install ffmpeg
mkdir -p vendor/ffmpeg-mac
cp "$(command -v ffmpeg)" vendor/ffmpeg-mac/ffmpeg
cp "$(command -v ffprobe)" vendor/ffmpeg-mac/ffprobe

python -m unittest discover -s tests -p "test_*.py" -v
python -m PyInstaller --clean Shadow-mac.spec
```
This produces `dist/Shadow.app`. To package it as a DMG:
```bash
mkdir -p installer dmg_staging
cp -R dist/Shadow.app dmg_staging/
ln -s /Applications dmg_staging/Applications
hdiutil create -volname "Shadow Media Studio Pro" -srcfolder dmg_staging \
  -ov -format UDZO installer/Shadow-Media-Studio-Setup.dmg
```

### Gatekeeper warning (unsigned build)
This build isn't code-signed or notarized (that requires a paid Apple
Developer account). On first launch, macOS will refuse to open it via a
normal double-click. To run it anyway:
- **macOS 15 Sequoia and later** (this includes the MacBook Neo): double-click
  `Shadow.app` once and dismiss the "not opened" dialog, then go to
  **System Settings -> Privacy & Security**, scroll down to the
  *"Shadow" was blocked* notice and click **Open Anyway**. This is needed once.
- **macOS 14 and earlier**: right-click (or Control-click) `Shadow.app` ->
  **Open** -> **Open** again in the dialog.
- Either version: run `xattr -cr /Applications/Shadow.app` in Terminal after
  installing, which removes the quarantine flag entirely.

Signing and notarizing for a friction-free install is a separate step --
it needs an Apple Developer Program membership and a Developer ID
certificate; ask if you want the workflow extended to do that.

---

## 🧪 Automated Testing

MediaCompressor Studio Pro includes automated test coverage covering all conversion engines, licensing cryptography, watermark generation, and media conversion:

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

The regression suite runs without network access. Real Office/speech integration
tests can be enabled with `SHADOW_TEST_FULL_STUDIO=1` after engine/model setup.

---

## 📄 License & Privacy Guarantee

- **Local processing**: Conversion, previews, transcription, and speech generation run on your device. Initial engine/model setup downloads public assets; the optional media downloader and publishing integrations contact the services you select.
- **Secure**: All transformations occur in-memory or directly on local disk storage.
- **Fonts**: The UI uses Inter (body text) and Outfit (headings), both bundled in `assets/fonts/` and registered as process-private fonts at startup (see `font_loader.py`) so rendering doesn't depend on what's installed on the customer's machine. Both are SIL Open Font License fonts from Google Fonts; their `OFL-*.txt` license files ship alongside them.
