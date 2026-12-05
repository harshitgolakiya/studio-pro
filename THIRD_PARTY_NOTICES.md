# Agency Studio third-party notices

Bundled third-party components and model assets retain their own licenses.
The application EULA does not replace their license terms.

- LibreOffice: MPL 2.0 and component licenses; `vendor/libreoffice/license.txt`
  and `LICENSE.html` accompany the runtime. Source: https://www.libreoffice.org/.
- FFmpeg: GPL build and notices in `bin/LICENSE-ffmpeg-GPLv3.txt`.
  Source: https://ffmpeg.org/.
- Ghostscript: GNU AGPLv3; runtime notices and COPYING are under
  `vendor/ghostscript/doc`. Corresponding source for the bundled Windows release:
  https://github.com/ArtifexSoftware/ghostpdl-downloads/releases/tag/gs10080.
- Piper: GPLv3; source https://github.com/OHF-Voice/piper1-gpl.
  Voice model cards are staged under `vendor/models/licenses` or `voices`.
  Each voice retains its model/dataset license.
- sounddevice and PortAudio: MIT; sources
  https://github.com/spatialaudio/python-sounddevice and https://github.com/PortAudio/portaudio.
  Bundled notices are in `licenses/sounddevice.txt`, `licenses/portaudio.txt`,
  and the PortAudio data directory.
- faster-whisper and CTranslate2: MIT; sources
  https://github.com/SYSTRAN/faster-whisper and https://github.com/OpenNMT/CTranslate2.
  Whisper model source: https://github.com/openai/whisper.
- RapidOCR: Apache 2.0; source https://github.com/RapidAI/RapidOCR.
  Recognition model metadata is retained with the installed package.
- sherpa-onnx: Apache 2.0 and upstream model licenses; source
  https://github.com/k2-fsa/sherpa-onnx.
- RNNoise models: retain the upstream model notices;
  https://github.com/GregorR/rnnoise-models.
- OPUS-MT translation models: retain their individual model cards and licenses;
  https://huggingface.co/Helsinki-NLP and the catalog's linked model repositories.
- PDFium, pyHanko, pypdf, pdfplumber, Pillow, python-docx, python-pptx,
  openpyxl, fontTools, ONNX Runtime, and cloud SDKs retain their upstream licenses.
  Installed package metadata and bundled runtime resources contain their notices.

Model download provenance is recorded by `setup_model_notices.py` in
`vendor/models/licenses/catalog.json`. Optional downloads use the catalog's
published source URLs and retain downloaded notices alongside their assets.

Optional Background removal downloads the U²-Netp ONNX weights from the rembg
project. Inference uses the already installed ONNX Runtime and runs locally.
Upstream model and license: https://github.com/xuebinqin/U-2-Net
Download source and model integration: https://github.com/danielgatis/rembg

High-detail Background removal uses BiRefNet General Lite with the ONNX export
from the rembg project. The MIT notice is bundled in `licenses/BiRefNet-MIT.txt`.
Original weights and license: https://huggingface.co/ZhengPeng7/BiRefNet_lite
Model conversion: https://github.com/danielgatis/rembg

Optional AI Restore downloads an ONNX conversion of Real-ESRGAN General x4v3.
The BSD-3-Clause notice is bundled in `licenses/Real-ESRGAN-BSD-3-Clause.txt`.
Original project: https://github.com/xinntao/Real-ESRGAN
Model conversion: https://huggingface.co/thisismert/real-esrgan-onnx

Optional Object removal uses the quantized LaMa 512 ONNX conversion by g-ronimo.
LaMa was introduced by Roman Suvorov and colleagues at WACV 2022. The Apache 2.0
license is bundled in `licenses/LaMa-Apache-2.0.txt`. The upstream model was
trained on Places2 by Bolei Zhou and colleagues.
Research and original project: https://github.com/advimman/lama
Model conversion: https://huggingface.co/g-ronimo/lama
Training dataset attribution: https://places2.csail.mit.edu/

Optional Local AI setup can download Ollama’s official portable runtime and the
Qwen2.5 1.5B starter model. These downloads retain their upstream licenses.
Runtime: https://github.com/ollama/ollama
Starter model: https://ollama.com/library/qwen2.5:1.5b

Optional AI Text to Speech downloads Liquid AI LFM3 Audio (LFM Open License
v1.0) on supported Windows devices or the Gradium Phonon 31M English model
(Apache 2.0) on Apple silicon. Models are downloaded from Ollama on request.
- LFM3 Audio: https://ollama.com/library/lfm3-audio:2b-q4_K_M
- Phonon 31M English: https://ollama.com/library/phonon:31m-en
