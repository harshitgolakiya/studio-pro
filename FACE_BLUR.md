# Clinic Face Blur (Studio Tools)

A Shadow Studio Tools workspace for protecting children's privacy in event
photos. It finds every face in a folder of photos, lets an operator mark each
face **Child** or **Adult**, and writes copies with the child faces strongly
blurred or pixelated. Everything runs on the local machine.

What it deliberately does **not** do:

- No cloud or network calls. Photos never leave the computer.
- No face *recognition* (identity matching) and no automatic age guessing.
  Classification is always an explicit human decision.
- No modification of originals. Output always goes to a separate folder and
  existing files are never overwritten.

Open it from **Studio Tools → Face blur / privacy**, or from the command
palette (**Face blur (child privacy)…**).

---

## 1. Windows installation (from source)

1. **Install Python 3.11 or newer** from
   <https://www.python.org/downloads/windows/>. Tick *Add python.exe to PATH*.
2. **Open PowerShell** in the `webp-compressor` folder of this repository.
3. **Create and activate a virtual environment**

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   If activation is blocked, run once:
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

4. **Install the dependencies** (face blur needs `opencv-python` and `numpy`,
   both listed in the main requirements file)

   ```powershell
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```

   `pillow-heif` provides iPhone `.heic`/`.heif` input. If it fails to
   install, remove that line and re-run; HEIC simply won't be listed.

5. **Run Shadow**

   ```powershell
   python main.py
   ```

   then open *Studio Tools → Face blur / privacy → Open face blur workspace*.

6. **Run the tests** (optional, no GUI needed)

   ```powershell
   python -m unittest tests.test_face_blur_core -v
   ```

The YuNet detector model (`face_blur/models/face_detection_yunet_2023mar.onnx`,
~230 KB, Apache-2.0 from the OpenCV Zoo) ships with the repo; no download is
required at runtime.

---

## 2. Operator workflow

1. **Import folder…** – choose the folder containing the event photos, or
   simply drag the folder (or any photo from it) from Explorer onto the window
   (`.jpg`, `.jpeg`, `.png`, plus `.heic` when supported). Sub-folders are
   not scanned. If the folder was reviewed before, you are offered to resume
   the saved progress.
2. Detection runs in the background. The left grid shows every image with a
   coloured border:
   - **amber – Needs review**: faces found, some still *Unreviewed*
   - **purple – No faces – verify**: nothing detected; look at the photo
     yourself, draw boxes for any missed faces, then mark it reviewed
   - **green – Approved**: reviewed, every face classified
   - **red – Error**: the file could not be read (see the Log)
   Use the filter drop-down to work through one category at a time.
3. For each image, classify every box:
   - click a box on the photo (or a row in the *Faces* list) and press **C**
     (Child), **A** (Adult) or **U** (Unreviewed); the next unreviewed face
     is selected automatically
   - *All → Adult* / *All → Child* set every box at once
   - **N** (or the *Draw box* switch) then drag on the photo to add a missed
     face; drag a box to move it, drag an edge or corner to resize;
     **Delete** removes the selected box; *Re-run detection* refreshes the
     automatic boxes but keeps manual ones
   - mouse wheel zooms, dragging an empty area pans, **F** or double-click
     fits the image
4. Toggle **Show blurred** (**B**) at any time to preview the result. The
   *Blur* panel sets the method (Gaussian / Pixelate), the shape (soft oval
   with a feathered edge, or a hard rectangle), intensity, and how far
   the blurred area extends beyond the box so hair, ears and chin are
   covered. These settings apply to every image in the project.
5. Press **R** (*Mark image as reviewed*). An image cannot be marked reviewed
   while any face is still Unreviewed. The workspace moves to the next image.
6. **Output folder…** – pick where blurred copies go (default:
   `<photos folder>_blurred` next to the source). The source folder itself is
   refused.
7. **Export approved…** If some images are not approved you are shown which
   ones and why; only approved images are written. Export runs in the
   background with a progress bar and can be cancelled. Output files are
   named `<original>_blurred.jpg|png`; if a name already exists a numeric
   suffix is added instead of overwriting.
8. **Log** switch shows every warning and error. The same log is written to
   `%LOCALAPPDATA%\ClinicFaceBlur\logs\face_blur.log`.

Progress (boxes, labels, review state, blur settings, output folder) is
auto-saved to `%LOCALAPPDATA%\ClinicFaceBlur\projects\` a moment after every
change and again when the window closes.

### Output fidelity

- Written at the original pixel dimensions, with the EXIF orientation applied
  to the pixels and the orientation tag reset, so nothing double-rotates.
- JPEG output: quality 95, 4:4:4 chroma, ICC profile and EXIF preserved.
- PNG output: lossless, alpha channel preserved, ICC profile preserved.
- HEIC input is exported as JPEG.
- No colour-space conversion is performed anywhere in the pipeline.

---

## 3. Packaging (PyInstaller)

Face blur is part of the normal Shadow build; nothing extra is needed.
`Shadow.spec` bundles the ONNX model (`face_blur_datas`) and lists `cv2`,
`face_blur` and `face_blur_ui` as hidden imports. Build as usual:

```powershell
.\build_release.ps1
```

or directly:

```powershell
python -m PyInstaller Shadow.spec --noconfirm
```

A "model not found" error inside the packaged app means the `face_blur_datas`
entry was removed from the spec. The app also honours a `FACE_BLUR_MODEL`
environment variable pointing at the `.onnx` file.

---

## 4. Code layout

```
face_blur_ui.py              CustomTkinter workspace window (FaceBlurDialog)
studio_dialog.py             "Face Blur" page in Studio Tools (opens the workspace)
main.py                      _open_face_blur_tool() + command-palette action
face_blur/
  core/                      GUI-free logic, fully unit-tested
    image_io.py              load with EXIF orientation, HEIC, save with metadata
    detector.py              OpenCV YuNet wrapper (bounding boxes only)
    blur.py                  Gaussian / pixelate with expanded region
    project.py               FaceBox / ImageRecord / Project + JSON persistence
    export.py                batch export, never-overwrite naming, cancellation
    logging_setup.py         rotating log file in %LOCALAPPDATA%
  models/                    face_detection_yunet_2023mar.onnx
tests/test_face_blur_core.py
```

### Privacy / data handling summary

- Only file names, dimensions, box coordinates and labels are stored in the
  project JSON. No pixel data or thumbnails are persisted.
- Logs contain file names and error messages only.
- Nothing is sent over the network; the feature has no network code at all.
