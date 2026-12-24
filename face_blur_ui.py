"""Clinic Face Blur workspace — a Studio Tools window built with CustomTkinter.

Detects faces locally (OpenCV YuNet via face_blur.core), lets the operator mark
every face Child / Adult, previews the blur, and exports approved images to a
separate folder. All model/IO logic lives in face_blur.core; this module is
only the Tk presentation layer.
"""
from __future__ import annotations

import logging
import threading
import tkinter as tk
from collections import OrderedDict
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import numpy as np
from PIL import Image, ImageTk

from design_system import ACCENT, ACCENT_HOVER, DANGER_DARK, DANGER_LIGHT, MUTED_DARK, MUTED_LIGHT, style_dialog
from face_blur.core.blur import BlurSettings, blur_boxes
from face_blur.core.detector import Detection, FaceDetector
from face_blur.core.export import ExportResult, run_export, validate_output_folder
from face_blur.core.image_io import HEIC_AVAILABLE, list_images, load_oriented, make_preview, supported_extensions
from face_blur.core.logging_setup import log_file_path, setup_logging
from face_blur.core.project import (
    LABEL_ADULT,
    LABEL_CHILD,
    LABEL_UNREVIEWED,
    SOURCE_AUTO,
    SOURCE_MANUAL,
    STATUS_APPROVED,
    STATUS_ERROR,
    STATUS_NEEDS_REVIEW,
    STATUS_NO_FACES,
    STATUS_PENDING,
    FaceBox,
    ImageRecord,
    Project,
    default_project_path,
)
from ui_dispatch import TkEventBridge, cancel_widget_callbacks
from utils import open_file_or_folder
try:
    from drag_drop import hook_dropfiles, simulate_drop, unhook_dropfiles
    HAS_DRAG_DROP = True
except Exception:  # pragma: no cover - non-Windows
    HAS_DRAG_DROP = False
from visual_pages import fitted_rect

log = logging.getLogger(__name__)

PREVIEW_MAX_SIDE = 1800
PREVIEW_CACHE = 6
THUMB_SIZE = (150, 112)
HANDLE_MARGIN = 8
MIN_BOX = 8

LABEL_COLORS = {LABEL_UNREVIEWED: "#F5B700", LABEL_CHILD: "#FF4D6D", LABEL_ADULT: "#3DDC97"}
LABEL_TITLES = {LABEL_UNREVIEWED: "Unreviewed", LABEL_CHILD: "Child", LABEL_ADULT: "Adult"}
STATUS_COLORS = {STATUS_PENDING: "#6B6F7A", STATUS_ERROR: "#B04A5A", STATUS_NO_FACES: "#B37BFF",
                 STATUS_NEEDS_REVIEW: "#F5B700", STATUS_APPROVED: "#3DDC97"}
STATUS_TITLES = {STATUS_PENDING: "Detecting…", STATUS_ERROR: "Error", STATUS_NO_FACES: "No faces – verify",
                 STATUS_NEEDS_REVIEW: "Needs review", STATUS_APPROVED: "Approved"}
FILTERS = OrderedDict([("All images", None), ("Needs review", STATUS_NEEDS_REVIEW), ("No faces – verify", STATUS_NO_FACES),
                       ("Approved", STATUS_APPROVED), ("Errors", STATUS_ERROR), ("Not yet detected", STATUS_PENDING)])
MUTED = (MUTED_LIGHT, MUTED_DARK)


class _TkLogHandler(logging.Handler):
    def __init__(self, post) -> None:
        super().__init__(level=logging.INFO)
        self._post = post
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            self._post(line)
        except Exception:  # pragma: no cover
            pass


class FaceBlurDialog(ctk.CTkToplevel):
    """The face blur workspace. One instance per Shadow window (see main.py)."""

    def __init__(self, master, folder: str | None = None):
        super().__init__(master)
        style_dialog(self, master)
        self.title("Shadow — Clinic Face Blur")
        scale = self._get_window_scaling()
        width = min(1500, max(960, int((self.winfo_screenwidth() - 60) / scale)))
        height = min(920, max(640, int((self.winfo_screenheight() - 90) / scale)))
        self.geometry(f"{width}x{height}+{max(0, int((self.winfo_screenwidth() - width * scale) / 2))}+{max(0, int((self.winfo_screenheight() - height * scale - 60) / 2))}")
        self.minsize(960, 640)
        self._master = master
        self._bridge = TkEventBridge(self)
        self._closed = False
        self._log_path = setup_logging()
        self._log_handler = _TkLogHandler(lambda line: self._bridge.post(lambda: self._append_log(line)))
        logging.getLogger("face_blur").addHandler(self._log_handler)
        logging.getLogger(__name__).addHandler(self._log_handler)

        self.project: Project | None = None
        self.current_index = -1
        self.selected_face: str | None = None
        self.show_after = tk.BooleanVar(master=self, value=False)
        self.draw_mode = tk.BooleanVar(master=self, value=False)
        self.filter_name = tk.StringVar(master=self, value="All images")
        self.blur_mode = tk.StringVar(master=self, value="Gaussian blur")
        self.blur_shape = tk.StringVar(master=self, value="Soft oval")
        self.intensity = tk.IntVar(master=self, value=70)
        self.expand = tk.IntVar(master=self, value=35)
        self.status = tk.StringVar(master=self, value="Import a folder of event photos to begin. Nothing leaves this computer.")

        self._preview_cache: "OrderedDict[str, tuple[np.ndarray, float]]" = OrderedDict()
        self._thumbs: dict[str, ctk.CTkImage] = {}
        self._thumb_buttons: dict[int, ctk.CTkButton] = {}
        self._face_buttons: dict[str, ctk.CTkButton] = {}
        self._photo: ImageTk.PhotoImage | None = None
        self._display_cache: tuple[tuple, ImageTk.PhotoImage] | None = None
        self._blurred_preview: np.ndarray | None = None
        self._zoom = 1.0
        self._pan = [0.0, 0.0]
        self._view: tuple[float, float, float, float] | None = None  # left, top, scale (display px per preview px), unused
        self._drag: dict | None = None
        self._draw_job = None
        self._after_job = None
        self._autosave_job = None
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._exporting = False
        self._loading = False

        self._build()
        self._bind_keys()
        self._prefetching: set[str] = set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        if HAS_DRAG_DROP:
            try:
                hook_dropfiles(self, self._on_drop_files)
            except Exception:
                log.debug("drag and drop unavailable for the face blur window", exc_info=True)
        log.info("Clinic Face Blur ready. HEIC: %s. Formats: %s", "yes" if HEIC_AVAILABLE else "no", ", ".join(sorted(supported_extensions())))
        if folder:
            self.after(100, lambda: self.import_folder(folder))

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=3, sticky="ew", padx=16, pady=(14, 6))
        ctk.CTkLabel(header, text="Clinic Face Blur", font=ctk.CTkFont(family="Outfit", size=22, weight="bold")).pack(side="left", padx=(0, 16))
        self._toolbar_buttons: list[ctk.CTkButton] = []

        def tb(text, command, primary=False, width=130):
            b = ctk.CTkButton(header, text=text, command=command, width=width)
            if primary:
                b.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff")
            b.pack(side="left", padx=3)
            self._toolbar_buttons.append(b)
            return b

        self.btn_import = tb("Import folder…", lambda: self.import_folder())
        self.btn_output = tb("Output folder…", self.choose_output_folder)
        self.btn_detect = tb("Detect faces", self.detect_missing, width=110)
        self.btn_after = ctk.CTkSwitch(header, text="Show blurred (B)", variable=self.show_after, command=self._schedule_after)
        self.btn_after.pack(side="left", padx=10)
        self.btn_export = tb("Export approved…", self.export_approved, primary=True, width=150)
        self.btn_cancel = ctk.CTkButton(header, text="Cancel", width=80, state="disabled", command=self.cancel_work)
        self.btn_cancel.pack(side="left", padx=3)
        self.log_toggle = ctk.CTkSwitch(header, text="Log", command=self._toggle_log, width=60)
        self.log_toggle.pack(side="right")

        # ---- left: image grid ---------------------------------------------
        left = ctk.CTkFrame(self, width=350)
        left.grid(row=1, column=0, sticky="nsw", padx=(16, 4), pady=4)
        left.grid_propagate(False)
        left.grid_rowconfigure(2, weight=1)
        left.grid_columnconfigure(0, weight=1)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 2))
        self.grid_title = ctk.CTkLabel(top, text="Images", font=ctk.CTkFont(weight="bold"), anchor="w")
        self.grid_title.pack(side="left")
        ctk.CTkOptionMenu(top, variable=self.filter_name, values=list(FILTERS), width=150, command=lambda _v: self._rebuild_grid()).pack(side="right")
        self.grid_summary = ctk.CTkLabel(left, text="", anchor="w", justify="left", wraplength=320, text_color=MUTED)
        self.grid_summary.grid(row=1, column=0, sticky="ew", padx=10)
        self.grid_frame = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.grid_frame.grid(row=2, column=0, sticky="nsew", padx=4, pady=4)
        self.grid_frame.grid_columnconfigure((0, 1), weight=1, uniform="thumbs")

        # ---- centre: canvas -------------------------------------------------
        centre = ctk.CTkFrame(self)
        centre.grid(row=1, column=1, sticky="nsew", padx=4, pady=4)
        centre.grid_rowconfigure(0, weight=1)
        centre.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(centre, background="#0E0F12", highlightthickness=0, cursor="fleur")
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.canvas.bind("<Configure>", lambda _e: self._schedule_draw())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Double-Button-1>", lambda _e: self.fit_view())
        nav = ctk.CTkFrame(centre, fg_color="transparent")
        nav.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))
        ctk.CTkButton(nav, text="◀ Previous", width=100, command=self.prev_image).pack(side="left")
        ctk.CTkButton(nav, text="Next ▶", width=100, command=self.next_image).pack(side="left", padx=6)
        ctk.CTkButton(nav, text="Fit (F)", width=70, command=self.fit_view).pack(side="left", padx=6)
        self.canvas_hint = ctk.CTkLabel(nav, text="Drag box to move · edge/corner to resize · wheel zooms · drag background to pan", text_color=MUTED, anchor="e", wraplength=420, justify="right")
        self.canvas_hint.pack(side="right")

        # ---- right: inspector ----------------------------------------------
        right = ctk.CTkScrollableFrame(self, width=330)
        right.grid(row=1, column=2, sticky="nsew", padx=(4, 16), pady=4)
        self.name_label = ctk.CTkLabel(right, text="No image selected", font=ctk.CTkFont(size=15, weight="bold"), anchor="w", wraplength=300, justify="left")
        self.name_label.pack(fill="x", padx=8, pady=(8, 0))
        self.meta_label = ctk.CTkLabel(right, text="", anchor="w", text_color=MUTED)
        self.meta_label.pack(fill="x", padx=8)
        self.status_label = ctk.CTkLabel(right, text="", anchor="w", font=ctk.CTkFont(weight="bold"))
        self.status_label.pack(fill="x", padx=8, pady=(0, 6))

        review = self._group(right, "Review")
        self.review_hint = ctk.CTkLabel(review, text="", anchor="w", justify="left", wraplength=290, text_color=MUTED)
        self.review_hint.pack(fill="x", padx=8, pady=(4, 4))
        self.btn_reviewed = ctk.CTkButton(review, text="Mark image as reviewed (R)", fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff", command=self._toggle_reviewed)
        self.btn_reviewed.pack(fill="x", padx=8, pady=(0, 8))

        faces = self._group(right, "Faces")
        self.face_list = ctk.CTkFrame(faces, fg_color="transparent")
        self.face_list.pack(fill="x", padx=6, pady=4)
        ctk.CTkLabel(faces, text="Select a face, then: C child · A adult · U unreviewed · Del remove", wraplength=290, justify="left", anchor="w", text_color=MUTED).pack(fill="x", padx=8)
        row = ctk.CTkFrame(faces, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=4)
        row.grid_columnconfigure((0, 1, 2), weight=1, uniform="labels")
        self.label_buttons: dict[str, ctk.CTkButton] = {}
        for col, label in enumerate((LABEL_CHILD, LABEL_ADULT, LABEL_UNREVIEWED)):
            b = ctk.CTkButton(row, text=LABEL_TITLES[label], width=90, border_width=2, border_color=LABEL_COLORS[label], fg_color="transparent",
                              text_color=("#282833", "#F0EFF6"), hover_color=("#EEEEF4", "#292932"), command=lambda l=label: self._label_selected(l))
            b.grid(row=0, column=col, padx=2, sticky="ew")
            self.label_buttons[label] = b
        row2 = ctk.CTkFrame(faces, fg_color="transparent")
        row2.pack(fill="x", padx=6, pady=(0, 6))
        row2.grid_columnconfigure((0, 1), weight=1, uniform="all")
        ctk.CTkButton(row2, text="All → Adult", command=lambda: self._set_all_labels(LABEL_ADULT)).grid(row=0, column=0, padx=2, sticky="ew")
        ctk.CTkButton(row2, text="All → Child", command=lambda: self._set_all_labels(LABEL_CHILD)).grid(row=0, column=1, padx=2, sticky="ew")

        boxes = self._group(right, "Face boxes")
        grid = ctk.CTkFrame(boxes, fg_color="transparent")
        grid.pack(fill="x", padx=6, pady=4)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="boxes")
        self.btn_draw = ctk.CTkSwitch(grid, text="Draw box (N)", variable=self.draw_mode, command=self._on_draw_toggle)
        self.btn_draw.grid(row=0, column=0, padx=4, pady=3, sticky="w")
        ctk.CTkButton(grid, text="Add centred box", command=self._add_centered_box).grid(row=0, column=1, padx=2, pady=3, sticky="ew")
        ctk.CTkButton(grid, text="Delete box (Del)", command=self._delete_selected).grid(row=1, column=0, padx=2, pady=3, sticky="ew")
        ctk.CTkButton(grid, text="Re-run detection", command=self._redetect_current).grid(row=1, column=1, padx=2, pady=3, sticky="ew")

        blur = self._group(right, "Blur (applies to all Child faces)")
        brow = ctk.CTkFrame(blur, fg_color="transparent")
        brow.pack(fill="x", padx=6, pady=4)
        ctk.CTkLabel(brow, text="Method", width=80, anchor="w").pack(side="left")
        ctk.CTkOptionMenu(brow, variable=self.blur_mode, values=["Gaussian blur", "Pixelate"], command=lambda _v: self._on_blur_settings()).pack(side="left", fill="x", expand=True)
        srow = ctk.CTkFrame(blur, fg_color="transparent")
        srow.pack(fill="x", padx=6, pady=4)
        ctk.CTkLabel(srow, text="Shape", width=80, anchor="w").pack(side="left")
        ctk.CTkOptionMenu(srow, variable=self.blur_shape, values=["Soft oval", "Rectangle"], command=lambda _v: self._on_blur_settings()).pack(side="left", fill="x", expand=True)
        for text, var, lo, hi, suffix in (("Intensity", self.intensity, 1, 100, ""), ("Expand box", self.expand, 0, 100, "%")):
            r = ctk.CTkFrame(blur, fg_color="transparent")
            r.pack(fill="x", padx=6, pady=4)
            ctk.CTkLabel(r, text=text, width=80, anchor="w").pack(side="left")
            value = ctk.CTkLabel(r, text=f"{var.get()}{suffix}", width=40, anchor="e")
            value.pack(side="right")
            ctk.CTkSlider(r, from_=lo, to=hi, variable=var, number_of_steps=hi - lo,
                          command=lambda v, lab=value, s=suffix: (lab.configure(text=f"{int(float(v))}{s}"), self._on_blur_settings())).pack(side="left", fill="x", expand=True, padx=4)

        # ---- bottom: status + progress + log --------------------------------
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(2, 10))
        bottom.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(bottom, textvariable=self.status, anchor="w", justify="left", wraplength=1000).grid(row=0, column=0, sticky="ew")
        self.progress = ctk.CTkProgressBar(bottom, width=260)
        self.progress.set(0)
        self.progress.grid(row=0, column=1, padx=(10, 0))
        self.progress.grid_remove()
        self.log_box = ctk.CTkTextbox(bottom, height=110)
        self.log_box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.log_box.configure(state="disabled")
        self.log_box.grid_remove()
        self._set_record(None)

    @staticmethod
    def _group(parent, title):
        frame = ctk.CTkFrame(parent)
        frame.pack(fill="x", padx=4, pady=5)
        ctk.CTkLabel(frame, text=title, anchor="w", text_color=MUTED, font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", padx=8, pady=(6, 0))
        return frame

    def _bind_keys(self) -> None:
        keys = {
            "<Left>": self.prev_image, "<Right>": self.next_image, "<Prior>": self.prev_image, "<Next>": self.next_image,
            "<Delete>": self._delete_selected, "<BackSpace>": self._delete_selected,
            "<Escape>": self.cancel_work,
        }
        for seq, fn in keys.items():
            self.bind(seq, lambda _e, f=fn: self._key(f))
        for key, label in (("c", LABEL_CHILD), ("a", LABEL_ADULT), ("u", LABEL_UNREVIEWED)):
            self.bind(f"<KeyPress-{key}>", lambda _e, l=label: self._key(lambda: self._label_selected(l)))
            self.bind(f"<KeyPress-{key.upper()}>", lambda _e, l=label: self._key(lambda: self._label_selected(l)))
        self.bind("<KeyPress-r>", lambda _e: self._key(self._toggle_reviewed))
        self.bind("<KeyPress-n>", lambda _e: self._key(lambda: (self.draw_mode.set(not self.draw_mode.get()), self._on_draw_toggle())))
        self.bind("<KeyPress-b>", lambda _e: self._key(lambda: (self.show_after.set(not self.show_after.get()), self._schedule_after())))
        self.bind("<KeyPress-f>", lambda _e: self._key(self.fit_view))

    def _key(self, fn) -> None:
        focus = self.focus_get()
        if isinstance(focus, (tk.Entry, tk.Text, ctk.CTkEntry, ctk.CTkTextbox)):
            return
        fn()

    # ------------------------------------------------------------------ state helpers
    @property
    def busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def current_record(self) -> ImageRecord | None:
        if self.project is None or not (0 <= self.current_index < len(self.project.images)):
            return None
        return self.project.images[self.current_index]

    def _blur_settings(self) -> BlurSettings:
        return BlurSettings("pixelate" if self.blur_mode.get() == "Pixelate" else "gaussian", int(self.intensity.get()), int(self.expand.get()) / 100.0,
                            "rect" if self.blur_shape.get() == "Rectangle" else "oval").clamp()

    def _update_state(self) -> None:
        has = self.project is not None and bool(self.project.images)
        busy = self.busy
        self.btn_detect.configure(state="normal" if has and not busy else "disabled")
        self.btn_export.configure(state="normal" if has and not busy else "disabled")
        self.btn_cancel.configure(state="normal" if busy else "disabled")
        self.btn_import.configure(state="disabled" if self._exporting else "normal")
        self.btn_output.configure(state="normal" if self.project is not None and not self._exporting else "disabled")
        if self.project is not None:
            c = self.project.counts()
            out = self.project.output_folder or "(no output folder yet)"
            self.status.set(f"{Path(self.project.source_folder).name}: {len(self.project.images)} images · {c['approved']} approved · "
                            f"{c['needs_review']} need review · {c['no_faces']} no faces · output → {out}")
            self.grid_title.configure(text=f"Images ({len(self.project.images)})")
            parts = [f"{c['approved']} approved", f"{c['needs_review']} need review", f"{c['no_faces']} no faces"]
            if c["pending"]:
                parts.append(f"{c['pending']} detecting")
            if c["error"]:
                parts.append(f"{c['error']} errors")
            self.grid_summary.configure(text=" · ".join(parts))

    def _mark_dirty(self) -> None:
        if self._autosave_job:
            self.after_cancel(self._autosave_job)
        self._autosave_job = self.after(1500, self.save_project)

    def save_project(self) -> None:
        self._autosave_job = None
        if self.project is None:
            return
        try:
            self.project.blur = self._blur_settings()
            self.project.save()
        except Exception as exc:  # noqa: BLE001
            log.exception("project save failed")
            self.status.set(f"Could not save project: {exc}")

    # ------------------------------------------------------------------ project
    def import_folder(self, folder: str | None = None) -> None:
        if self._exporting:
            return
        if not folder:
            folder = filedialog.askdirectory(parent=self, title="Choose the folder of event photos")
        if not folder:
            return
        files = list_images(folder)
        if not files:
            messagebox.showwarning("Clinic Face Blur", f"No supported images found in:\n{folder}\n\nSupported: {', '.join(sorted(supported_extensions()))}", parent=self)
            return
        self._stop_worker()
        autosave = default_project_path(folder)
        project: Project | None = None
        if autosave.is_file():
            if messagebox.askyesno("Resume project?", "A saved review for this folder was found. Resume where you left off?\n\n(No starts fresh; the saved review is replaced.)", parent=self):
                try:
                    project = Project.load(autosave)
                except Exception as exc:  # noqa: BLE001
                    log.exception("could not load autosave")
                    messagebox.showwarning("Clinic Face Blur", f"Could not load the saved project, starting fresh.\n{exc}", parent=self)
        if project is None:
            project = Project(source_folder=folder)
            project.project_path = str(autosave)
            project.output_folder = str(Path(folder).parent / f"{Path(folder).name}_blurred")
        project.source_folder = folder
        added, removed = project.sync_with_folder(files)
        if added or removed:
            log.info("folder sync: %d new, %d missing", added, removed)
        self._load_project(project)
        self.save_project()

    def _on_drop_files(self, dropped: list[str]) -> None:
        """Dropping a folder (or photos) imports that folder for review."""
        if self._exporting:
            self.status.set("Finish or cancel the export before importing another folder.")
            return
        exts = supported_extensions()
        folder = None
        for raw in dropped:
            p = Path(str(raw))
            if p.is_dir():
                folder = p
                break
            if p.is_file() and p.suffix.lower() in exts:
                folder = p.parent
                break
        if folder is None:
            self.status.set("Drop a folder of photos, or JPG/PNG files.")
            return
        self.lift()
        self.import_folder(str(folder))

    def _load_project(self, project: Project) -> None:
        self.project = project
        self.current_index = -1
        self.selected_face = None
        self._preview_cache.clear()
        self._thumbs.clear()
        self.blur_mode.set("Pixelate" if project.blur.mode == "pixelate" else "Gaussian blur")
        self.blur_shape.set("Rectangle" if project.blur.shape == "rect" else "Soft oval")
        self.intensity.set(project.blur.intensity)
        self.expand.set(int(round(project.blur.expand_ratio * 100)))
        self.title(f"Shadow — Clinic Face Blur — {Path(project.source_folder).name}")
        self._rebuild_grid()
        self._update_state()
        log.info("loaded %d images from %s", len(project.images), project.source_folder)
        self._start_load([(i, r.path, not r.detected) for i, r in enumerate(project.images)])
        if project.images:
            self.show_image(0)

    def choose_output_folder(self) -> None:
        if self.project is None:
            return
        folder = filedialog.askdirectory(parent=self, title="Choose the output folder for blurred copies", initialdir=self.project.output_folder or self.project.source_folder)
        if not folder:
            return
        err = validate_output_folder(self.project.source_folder, folder)
        if err:
            messagebox.showwarning("Clinic Face Blur", err, parent=self)
            return
        self.project.output_folder = folder
        self._mark_dirty()
        self._update_state()

    # ------------------------------------------------------------------ detection worker
    def _start_load(self, tasks: list[tuple[int, str, bool]]) -> None:
        if not tasks:
            return
        self._stop_worker()
        self._cancel.clear()
        self._loading = True
        total = len(tasks)
        self._show_progress(0, total, "Detecting faces")

        def worker():
            detector = None
            done = 0
            for index, path, detect in tasks:
                if self._cancel.is_set():
                    break
                outcome = {"index": index, "path": path, "error": None, "detections": None, "thumb": None, "size": (0, 0)}
                try:
                    loaded = load_oriented(path)
                    rgb = loaded.to_rgb_array()
                    outcome["size"] = (loaded.width, loaded.height)
                    small, _ = make_preview(rgb, max(THUMB_SIZE))
                    outcome["thumb"] = Image.fromarray(np.ascontiguousarray(small))
                    if detect:
                        if detector is None:
                            detector = FaceDetector()
                        outcome["detections"] = detector.detect(rgb)
                except Exception as exc:  # noqa: BLE001
                    log.exception("failed to load %s", path)
                    outcome["error"] = f"{type(exc).__name__}: {exc}"
                done += 1
                self._bridge.post(lambda o=outcome, d=done: self._on_load_done(o, d, total))
            self._bridge.post(lambda: self._on_load_finished(self._cancel.is_set()))

        self._worker = threading.Thread(target=worker, daemon=True, name="face-blur-detect")
        self._worker.start()
        self._update_state()

    def _on_load_done(self, o: dict, done: int, total: int) -> None:
        if self.project is None:
            return
        idx = o["index"]
        if not (0 <= idx < len(self.project.images)) or self.project.images[idx].path != o["path"]:
            idx = self.project.index_of(o["path"])
            if idx < 0:
                return
        rec = self.project.images[idx]
        if o["error"]:
            rec.error = o["error"]
            rec.detected = False
            log.error("%s: %s", rec.name, o["error"])
        else:
            rec.error = None
            rec.width, rec.height = o["size"]
            if o["detections"] is not None:
                manual = [f for f in rec.faces if f.source == SOURCE_MANUAL]
                auto = [FaceBox(d.x, d.y, d.w, d.h, LABEL_UNREVIEWED, d.score, SOURCE_AUTO) for d in o["detections"]]
                rec.faces = auto + manual
                rec.detected = True
                rec.reviewed = False
                if not auto:
                    log.warning("%s: no faces detected — flagged for manual verification", rec.name)
        if o["thumb"] is not None:
            thumb: Image.Image = o["thumb"]
            thumb.thumbnail(THUMB_SIZE)
            self._thumbs[rec.path] = ctk.CTkImage(light_image=thumb, dark_image=thumb, size=thumb.size)
        self._refresh_thumb(idx)
        if idx == self.current_index:
            self._refresh_current()
        self._show_progress(done, total, "Detecting faces")
        self._mark_dirty()
        self._update_state()

    def _on_load_finished(self, cancelled: bool) -> None:
        self._loading = False
        self._hide_progress()
        if self.project is not None:
            c = self.project.counts()
            log.info("detection %s: %d need review, %d with no faces, %d errors", "cancelled" if cancelled else "finished", c["needs_review"], c["no_faces"], c["error"])
        self._update_state()

    def detect_missing(self) -> None:
        if self.project is None or self.busy:
            return
        tasks = [(i, r.path, True) for i, r in enumerate(self.project.images) if not r.detected or r.error]
        if not tasks:
            messagebox.showinfo("Clinic Face Blur", "Every image has already been processed.\nUse \"Re-run detection\" in the side panel to redo a single image.", parent=self)
            return
        for i, _p, _d in tasks:
            self.project.images[i].error = None
        self._start_load(tasks)

    def _redetect_current(self) -> None:
        rec = self.current_record()
        if rec is None or self.busy:
            return
        rec.detected = False
        rec.error = None
        self._refresh_thumb(self.current_index)
        self._set_record(rec)
        self._start_load([(self.current_index, rec.path, True)])

    # ------------------------------------------------------------------ grid
    def _rebuild_grid(self) -> None:
        for child in list(self.grid_frame.winfo_children()):
            child.destroy()
        self._thumb_buttons.clear()
        if self.project is None:
            return
        wanted = FILTERS.get(self.filter_name.get())
        pos = 0
        for idx, rec in enumerate(self.project.images):
            if wanted is not None and rec.status != wanted:
                continue
            b = ctk.CTkButton(self.grid_frame, text="", width=THUMB_SIZE[0] + 10, height=THUMB_SIZE[1] + 44, compound="top",
                              border_width=3, fg_color="transparent", hover_color=("#EEEEF4", "#292932"),
                              font=ctk.CTkFont(size=11), command=lambda i=idx: self.show_image(i))
            b.grid(row=pos // 2, column=pos % 2, padx=4, pady=4, sticky="n")
            self._thumb_buttons[idx] = b
            self._apply_thumb(b, rec, idx == self.current_index)
            pos += 1

    def _apply_thumb(self, button: ctk.CTkButton, rec: ImageRecord, current: bool) -> None:
        status = rec.status
        line = STATUS_TITLES[status]
        if status == STATUS_NEEDS_REVIEW and rec.unreviewed_count:
            line = f"{rec.unreviewed_count} unreviewed"
        elif status == STATUS_APPROVED:
            line = f"Approved · {rec.child_count} blurred"
        name = rec.name if len(rec.name) <= 22 else rec.name[:19] + "…"
        button.configure(text=f"{name}\n{line}", image=self._thumbs.get(rec.path), border_color=STATUS_COLORS[status],
                         fg_color=("#E2DDF3", "#2B2639") if current else "transparent",
                         text_color=STATUS_COLORS[status] if status != STATUS_APPROVED else ("#282833", "#F0EFF6"))

    def _refresh_thumb(self, index: int) -> None:
        if self.project is None:
            return
        rec = self.project.images[index]
        button = self._thumb_buttons.get(index)
        wanted = FILTERS.get(self.filter_name.get())
        if button is None:
            if wanted is None or rec.status == wanted:
                self._rebuild_grid()
            return
        if wanted is not None and rec.status != wanted:
            self._rebuild_grid()
            return
        self._apply_thumb(button, rec, index == self.current_index)

    def _visible_indices(self) -> list[int]:
        if not self._thumb_buttons:
            return list(range(len(self.project.images))) if self.project else []
        return sorted(self._thumb_buttons)

    # ------------------------------------------------------------------ navigation
    def show_image(self, index: int) -> None:
        if self.project is None or not (0 <= index < len(self.project.images)):
            return
        if self.draw_mode.get():
            self.draw_mode.set(False)
            self._on_draw_toggle()
        previous = self.current_index
        self.current_index = index
        self.selected_face = None
        self._zoom = 1.0
        self._pan = [0.0, 0.0]
        self._display_cache = None
        self._blurred_preview = None
        rec = self.project.images[index]
        if previous in self._thumb_buttons and 0 <= previous < len(self.project.images):
            self._apply_thumb(self._thumb_buttons[previous], self.project.images[previous], False)
        if index in self._thumb_buttons:
            self._apply_thumb(self._thumb_buttons[index], rec, True)
        self._preview_for(rec)
        self._set_record(rec)
        self._schedule_after() if self.show_after.get() else self._schedule_draw()
        self.focus_set()
        self._prefetch_neighbours()

    def _refresh_current(self) -> None:
        rec = self.current_record()
        if rec is None:
            return
        if self.selected_face and rec.find_face(self.selected_face) is None:
            self.selected_face = None
        self._set_record(rec)
        self._refresh_thumb(self.current_index)
        self._blurred_preview = None
        self._schedule_after() if self.show_after.get() else self._schedule_draw()

    def next_image(self) -> None:
        order = self._visible_indices()
        if not order:
            return
        if self.current_index in order:
            pos = order.index(self.current_index)
            if pos + 1 < len(order):
                self.show_image(order[pos + 1])
        else:
            self.show_image(order[0])

    def prev_image(self) -> None:
        order = self._visible_indices()
        if not order:
            return
        if self.current_index in order:
            pos = order.index(self.current_index)
            if pos > 0:
                self.show_image(order[pos - 1])
        else:
            self.show_image(order[-1])

    def _prefetch_neighbours(self) -> None:
        """Decode the next (and previous) image in the background so navigation is instant."""
        order = self._visible_indices()
        if self.project is None or self.current_index not in order:
            return
        pos = order.index(self.current_index)
        for idx in (order[pos + 1] if pos + 1 < len(order) else None, order[pos - 1] if pos > 0 else None):
            if idx is None:
                continue
            rec = self.project.images[idx]
            if rec.error or rec.path in self._preview_cache or rec.path in self._prefetching:
                continue
            self._prefetching.add(rec.path)
            path = rec.path

            def worker(path=path):
                try:
                    loaded = load_oriented(path)
                    small, scale = make_preview(np.ascontiguousarray(loaded.to_rgb_array()), PREVIEW_MAX_SIDE)
                    small = np.ascontiguousarray(small)
                except Exception:
                    small, scale = None, 1.0
                self._bridge.post(lambda: self._store_prefetch(path, small, scale))

            threading.Thread(target=worker, daemon=True, name="face-blur-prefetch").start()

    def _store_prefetch(self, path: str, small, scale: float) -> None:
        self._prefetching.discard(path)
        if small is None or self._closed or path in self._preview_cache:
            return
        self._preview_cache[path] = (small, scale)
        while len(self._preview_cache) > PREVIEW_CACHE:
            self._preview_cache.popitem(last=False)

    def _preview_for(self, rec: ImageRecord) -> tuple[np.ndarray, float] | None:
        cached = self._preview_cache.get(rec.path)
        if cached is not None:
            self._preview_cache.move_to_end(rec.path)
            return cached
        try:
            loaded = load_oriented(rec.path)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: cannot display (%s)", rec.name, exc)
            rec.error = f"{type(exc).__name__}: {exc}"
            return None
        if not rec.width:
            rec.width, rec.height = loaded.width, loaded.height
        arr = loaded.to_rgb_array()
        small, scale = make_preview(np.ascontiguousarray(arr), PREVIEW_MAX_SIDE)
        self._preview_cache[rec.path] = (np.ascontiguousarray(small), scale)
        while len(self._preview_cache) > PREVIEW_CACHE:
            self._preview_cache.popitem(last=False)
        return self._preview_cache[rec.path]

    # ------------------------------------------------------------------ inspector
    def _set_record(self, rec: ImageRecord | None) -> None:
        for child in list(self.face_list.winfo_children()):
            child.destroy()
        self._face_buttons.clear()
        if rec is None:
            self.name_label.configure(text="No image selected")
            self.meta_label.configure(text="")
            self.status_label.configure(text="")
            self.review_hint.configure(text="Import a folder to start reviewing.")
            self.btn_reviewed.configure(state="disabled", text="Mark image as reviewed (R)")
            self._sync_label_buttons(None)
            return
        self.name_label.configure(text=rec.name)
        self.meta_label.configure(text=f"{rec.width} × {rec.height} px" if rec.width else rec.path)
        self.status_label.configure(text=f"● {STATUS_TITLES[rec.status]}", text_color=STATUS_COLORS[rec.status])
        for i, face in enumerate(rec.faces, start=1):
            src = "manual" if face.source == SOURCE_MANUAL else (f"{face.score:.0%}" if face.score is not None else "auto")
            b = ctk.CTkButton(self.face_list, text=f"Face {i} · {LABEL_TITLES[face.label]} · {src}", anchor="w", height=28,
                              fg_color=("#E2DDF3", "#2B2639") if face.id == self.selected_face else "transparent",
                              text_color=("#282833", "#F0EFF6"), hover_color=("#EEEEF4", "#292932"),
                              border_width=2, border_color=LABEL_COLORS[face.label], command=lambda fid=face.id: self._select_face(fid))
            b.pack(fill="x", pady=2)
            self._face_buttons[face.id] = b
        if not rec.faces:
            ctk.CTkLabel(self.face_list, text="No face boxes on this image.", text_color=MUTED, anchor="w").pack(fill="x")
        self._sync_label_buttons(rec.find_face(self.selected_face) if self.selected_face else None)
        self.btn_reviewed.configure(state="normal" if rec.detected and not rec.error else "disabled",
                                    text="Un-mark reviewed (R)" if rec.reviewed else "Mark image as reviewed (R)")
        if rec.status == STATUS_APPROVED:
            hint = f"Approved. {rec.child_count} face(s) will be blurred on export."
        elif rec.error:
            hint = f"This image could not be loaded: {rec.error}"
        elif not rec.detected:
            hint = "Waiting for face detection…"
        elif not rec.faces:
            hint = "No faces were detected. Look carefully: draw boxes for any faces you see, then mark the image reviewed to confirm."
        elif rec.unreviewed_count:
            hint = f"{rec.unreviewed_count} face(s) still Unreviewed. Classify every face before this image can be exported."
        else:
            hint = "All faces classified. Mark the image reviewed to approve it for export."
        self.review_hint.configure(text=hint)

    def _sync_label_buttons(self, face: FaceBox | None) -> None:
        for label, b in self.label_buttons.items():
            active = face is not None and face.label == label
            b.configure(state="normal" if face is not None else "disabled",
                        fg_color=LABEL_COLORS[label] if active else "transparent",
                        text_color="#ffffff" if (active and label == LABEL_CHILD) else ("#111111" if active else ("#282833", "#F0EFF6")))

    def _select_face(self, face_id: str | None) -> None:
        rec = self.current_record()
        self.selected_face = face_id if (rec and face_id and rec.find_face(face_id)) else None
        for fid, b in self._face_buttons.items():
            b.configure(fg_color=("#E2DDF3", "#2B2639") if fid == self.selected_face else "transparent")
        self._sync_label_buttons(rec.find_face(self.selected_face) if (rec and self.selected_face) else None)
        self._draw_boxes()

    # ------------------------------------------------------------------ face edits
    def _label_selected(self, label: str) -> None:
        rec = self.current_record()
        if rec is None or not self.selected_face:
            return
        face = rec.find_face(self.selected_face)
        if face is None:
            return
        if face.label != label:
            face.label = label
            self._after_edit(rec)
        nxt = next((f.id for f in rec.faces if f.label == LABEL_UNREVIEWED), None)
        if nxt:
            self._select_face(nxt)

    def _set_all_labels(self, label: str) -> None:
        rec = self.current_record()
        if rec is None or not rec.faces:
            return
        for f in rec.faces:
            f.label = label
        self._after_edit(rec)

    def _on_draw_toggle(self) -> None:
        self.canvas.configure(cursor="crosshair" if self.draw_mode.get() else "fleur")

    def _add_centered_box(self) -> None:
        rec = self.current_record()
        if rec is None or not rec.width:
            return
        size = max(24.0, min(rec.width, rec.height) * 0.15)
        face = FaceBox((rec.width - size) / 2, (rec.height - size) / 2, size, size, LABEL_UNREVIEWED, None, SOURCE_MANUAL)
        rec.faces.append(face)
        self.selected_face = face.id
        log.info("%s: manual box added", rec.name)
        self._after_edit(rec)

    def _delete_selected(self) -> None:
        rec = self.current_record()
        if rec is None or not self.selected_face:
            return
        before = len(rec.faces)
        rec.faces = [f for f in rec.faces if f.id != self.selected_face]
        self.selected_face = None
        if len(rec.faces) != before:
            log.info("%s: box removed", rec.name)
            self._after_edit(rec)

    def _after_edit(self, rec: ImageRecord) -> None:
        self._set_record(rec)
        self._refresh_thumb(self.current_index)
        self._blurred_preview = None
        self._mark_dirty()
        self._update_state()
        self._schedule_after() if self.show_after.get() else self._schedule_draw()

    def _on_blur_settings(self) -> None:
        if self.project is None:
            return
        self.project.blur = self._blur_settings()
        self._blurred_preview = None
        self._mark_dirty()
        self._schedule_after()

    def _toggle_reviewed(self) -> None:
        rec = self.current_record()
        if rec is None or not rec.detected or rec.error:
            return
        if not rec.reviewed and rec.unreviewed_count:
            messagebox.showinfo("Clinic Face Blur", f"{rec.unreviewed_count} face(s) are still Unreviewed.\nClassify every face as Child or Adult first.", parent=self)
            return
        rec.reviewed = not rec.reviewed
        self._set_record(rec)
        self._refresh_thumb(self.current_index)
        self._mark_dirty()
        self._update_state()
        if rec.reviewed:
            log.info("%s: reviewed (%d child, %d adult)", rec.name, rec.child_count, rec.adult_count)
            self.next_image()

    # ------------------------------------------------------------------ canvas drawing
    def _schedule_draw(self) -> None:
        if self._draw_job:
            self.after_cancel(self._draw_job)
        self._draw_job = self.after(20, self._draw)

    def _schedule_after(self) -> None:
        if self._after_job:
            self.after_cancel(self._after_job)
        self._after_job = self.after(100, self._draw)

    def _current_pixels(self) -> tuple[np.ndarray, float] | None:
        rec = self.current_record()
        if rec is None:
            return None
        cached = self._preview_cache.get(rec.path)
        if cached is None:
            return None
        arr, scale = cached
        if not self.show_after.get():
            return arr, scale
        if self._blurred_preview is None:
            boxes = [(f.x * scale, f.y * scale, f.w * scale, f.h * scale) for f in rec.faces if f.label == LABEL_CHILD]
            self._blurred_preview = blur_boxes(arr, boxes, self._blur_settings()) if boxes else arr
        return self._blurred_preview, scale

    def _draw(self) -> None:
        self._draw_job = None
        self._after_job = None
        self.canvas.delete("all")
        pixels = self._current_pixels()
        if pixels is None:
            self._view = None
            rec = self.current_record()
            msg = "Import a folder to begin" if self.project is None else (f"Cannot display: {rec.error}" if rec and rec.error else "")
            if msg:
                self.canvas.create_text(self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2, text=msg, fill="#9A9DA8", font=("Segoe UI", 13))
            return
        arr, _ = pixels
        h, w = arr.shape[:2]
        cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        left, top, fw, fh = fitted_rect((w, h), cw, ch)
        disp_scale = (fw / w) * self._zoom
        dw, dh = max(1, int(w * disp_scale)), max(1, int(h * disp_scale))
        left = (cw - dw) / 2 + self._pan[0]
        top = (ch - dh) / 2 + self._pan[1]
        self._view = (left, top, disp_scale, 0.0)
        key = (id(arr), dw, dh)
        if self._display_cache is None or self._display_cache[0] != key:
            img = Image.fromarray(arr)
            if (dw, dh) != (w, h):
                img = img.resize((dw, dh), Image.Resampling.BILINEAR if disp_scale < 1 else Image.Resampling.NEAREST)
            self._display_cache = (key, ImageTk.PhotoImage(img))
        self._photo = self._display_cache[1]
        self.canvas.create_image(left, top, image=self._photo, anchor="nw", tags="image")
        self._draw_boxes()

    def _box_to_canvas(self, face: FaceBox) -> tuple[float, float, float, float] | None:
        rec = self.current_record()
        if self._view is None or rec is None:
            return None
        cached = self._preview_cache.get(rec.path)
        if cached is None:
            return None
        pscale = cached[1]
        left, top, s, _ = self._view
        k = pscale * s
        return left + face.x * k, top + face.y * k, left + (face.x + face.w) * k, top + (face.y + face.h) * k

    def _canvas_to_orig(self, x: float, y: float) -> tuple[float, float]:
        rec = self.current_record()
        left, top, s, _ = self._view
        pscale = self._preview_cache[rec.path][1]
        k = pscale * s
        return (x - left) / k, (y - top) / k

    def _draw_boxes(self) -> None:
        self.canvas.delete("box")
        rec = self.current_record()
        if rec is None or self._view is None:
            return
        for face in rec.faces:
            r = self._box_to_canvas(face)
            if r is None:
                continue
            colour = LABEL_COLORS[face.label]
            selected = face.id == self.selected_face
            self.canvas.create_rectangle(*r, outline=colour, width=3 if selected else 2, tags=("box", f"box:{face.id}"))
            if selected:
                x0, y0, x1, y1 = r
                self.canvas.create_rectangle(x0 - 3, y0 - 3, x1 + 3, y1 + 3, outline="#FFFFFF", dash=(4, 3), tags="box")
                for px, py in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                    self.canvas.create_rectangle(px - 4, py - 4, px + 4, py + 4, fill="#FFFFFF", outline="", tags="box")
            self.canvas.create_text(r[0] + 4, r[1] - 2, text=LABEL_TITLES[face.label], anchor="sw", fill=colour, font=("Segoe UI", 9, "bold"), tags="box")

    # ------------------------------------------------------------------ canvas interaction
    def _hit(self, x: float, y: float) -> tuple[FaceBox | None, str | None]:
        """Return (face, zone) under the pointer; zone is tl/tr/bl/br/l/r/t/b/move."""
        rec = self.current_record()
        if rec is None or self._view is None:
            return None, None
        best = None
        for face in rec.faces:
            r = self._box_to_canvas(face)
            if r is None:
                continue
            x0, y0, x1, y1 = r
            m = HANDLE_MARGIN
            if not (x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m):
                continue
            area = (x1 - x0) * (y1 - y0)
            if face.id == self.selected_face:
                area = -1  # selected box wins ties
            if best is None or area < best[0]:
                l, rr, t, b = abs(x - x0) <= m, abs(x - x1) <= m, abs(y - y0) <= m, abs(y - y1) <= m
                zone = ("t" if t else "b" if b else "") + ("l" if l else "r" if rr else "")
                best = (area, face, zone or "move")
        return (best[1], best[2]) if best else (None, None)

    _CURSORS = {"tl": "size_nw_se", "br": "size_nw_se", "tr": "size_ne_sw", "bl": "size_ne_sw", "l": "size_we", "r": "size_we", "t": "size_ns", "b": "size_ns", "move": "hand2"}

    def _on_hover(self, event) -> None:
        if self._drag is not None:
            return
        if self.draw_mode.get():
            self.canvas.configure(cursor="crosshair")
            return
        _face, zone = self._hit(event.x, event.y)
        self.canvas.configure(cursor=self._CURSORS.get(zone, "fleur"))

    def _on_press(self, event) -> None:
        self.focus_set()
        if self._view is None:
            return
        if self.draw_mode.get():
            self._drag = {"kind": "draw", "x": event.x, "y": event.y}
            self.canvas.create_rectangle(event.x, event.y, event.x, event.y, outline=LABEL_COLORS[LABEL_UNREVIEWED], dash=(4, 3), width=2, tags=("rubber",))
            return
        face, zone = self._hit(event.x, event.y)
        if face is not None:
            if face.id != self.selected_face:
                self._select_face(face.id)
            self._drag = {"kind": zone, "face": face, "x": event.x, "y": event.y, "orig": (face.x, face.y, face.w, face.h), "moved": False}
            return
        self._select_face(None)
        self._drag = {"kind": "pan", "x": event.x, "y": event.y, "pan": list(self._pan)}

    def _on_motion(self, event) -> None:
        if self._drag is None or self._view is None:
            return
        d = self._drag
        if d["kind"] == "draw":
            self.canvas.coords("rubber", d["x"], d["y"], event.x, event.y)
            return
        if d["kind"] == "pan":
            self._pan = [d["pan"][0] + event.x - d["x"], d["pan"][1] + event.y - d["y"]]
            self._schedule_draw()
            return
        rec = self.current_record()
        face: FaceBox = d["face"]
        ox, oy = self._canvas_to_orig(d["x"], d["y"])
        nx, ny = self._canvas_to_orig(event.x, event.y)
        dx, dy = nx - ox, ny - oy
        x, y, w, h = d["orig"]
        zone = d["kind"]
        if zone == "move":
            x, y = x + dx, y + dy
        else:
            x0, y0, x1, y1 = x, y, x + w, y + h
            if "l" in zone:
                x0 = min(x0 + dx, x1 - MIN_BOX)
            if "r" in zone:
                x1 = max(x1 + dx, x0 + MIN_BOX)
            if "t" in zone:
                y0 = min(y0 + dy, y1 - MIN_BOX)
            if "b" in zone:
                y1 = max(y1 + dy, y0 + MIN_BOX)
            x, y, w, h = x0, y0, x1 - x0, y1 - y0
        w = min(w, rec.width)
        h = min(h, rec.height)
        x = min(max(0.0, x), rec.width - w)
        y = min(max(0.0, y), rec.height - h)
        face.x, face.y, face.w, face.h = x, y, w, h
        d["moved"] = True
        self._draw_boxes()

    def _on_release(self, event) -> None:
        d, self._drag = self._drag, None
        if d is None or self._view is None:
            return
        rec = self.current_record()
        if d["kind"] == "draw":
            self.canvas.delete("rubber")
            self.draw_mode.set(False)
            self._on_draw_toggle()
            if rec is None:
                return
            x0, y0 = self._canvas_to_orig(min(d["x"], event.x), min(d["y"], event.y))
            x1, y1 = self._canvas_to_orig(max(d["x"], event.x), max(d["y"], event.y))
            x0, y0 = max(0.0, x0), max(0.0, y0)
            x1, y1 = min(float(rec.width), x1), min(float(rec.height), y1)
            if x1 - x0 >= MIN_BOX and y1 - y0 >= MIN_BOX:
                face = FaceBox(x0, y0, x1 - x0, y1 - y0, LABEL_UNREVIEWED, None, SOURCE_MANUAL)
                rec.faces.append(face)
                self.selected_face = face.id
                log.info("%s: manual box drawn", rec.name)
                self._after_edit(rec)
            return
        if d["kind"] != "pan" and d.get("moved"):
            self._blurred_preview = None
            self._mark_dirty()
            self._schedule_after() if self.show_after.get() else self._draw_boxes()

    def _on_wheel(self, event) -> None:
        if self._view is None:
            return
        factor = 1.15 if event.delta > 0 else 1 / 1.15
        new = self._zoom * factor
        if not (0.2 <= new <= 16):
            return
        # Zoom around the pointer: keep the image point under the cursor fixed.
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        px, py = event.x - cw / 2 - self._pan[0], event.y - ch / 2 - self._pan[1]
        self._pan = [self._pan[0] - px * (factor - 1), self._pan[1] - py * (factor - 1)]
        self._zoom = new
        self._schedule_draw()

    def fit_view(self) -> None:
        self._zoom = 1.0
        self._pan = [0.0, 0.0]
        self._schedule_draw()

    # ------------------------------------------------------------------ export
    def export_approved(self) -> None:
        if self.project is None or self.busy:
            return
        if not self.project.output_folder:
            self.choose_output_folder()
            if not self.project.output_folder:
                return
        err = validate_output_folder(self.project.source_folder, self.project.output_folder)
        if err:
            messagebox.showwarning("Clinic Face Blur", err, parent=self)
            return
        approved = self.project.approved_images()
        blocked = self.project.blocked_images()
        if not approved:
            messagebox.showwarning("Clinic Face Blur", "No images are approved yet.\nReview each image and mark it reviewed before exporting.", parent=self)
            return
        if blocked:
            lines = "\n".join(f"• {rec.name}: {reason}" for rec, reason in blocked[:10])
            more = f"\n… and {len(blocked) - 10} more" if len(blocked) > 10 else ""
            if not messagebox.askyesno("Some images are not approved",
                                       f"{len(blocked)} of {len(self.project.images)} images are not approved and will NOT be exported:\n\n{lines}{more}\n\n"
                                       f"Export the {len(approved)} approved image(s) now?", parent=self):
                return
        self.save_project()
        self._stop_worker()
        self._cancel.clear()
        self._exporting = True
        project = self.project
        total = len(approved)
        self._show_progress(0, total, "Exporting")
        log.info("export started: %d images → %s", total, project.output_folder)

        def progress(done: int, _total: int, res: ExportResult) -> None:
            self._bridge.post(lambda: self._on_export_progress(done, total, res))

        def worker():
            summary = {"results": [], "error": None}
            try:
                summary["results"] = run_export(project, records=approved, progress=progress, cancel=self._cancel)
            except Exception as exc:  # noqa: BLE001
                log.exception("export aborted")
                summary["error"] = f"{type(exc).__name__}: {exc}"
            self._bridge.post(lambda: self._on_export_finished(summary, self._cancel.is_set()))

        self._worker = threading.Thread(target=worker, daemon=True, name="face-blur-export")
        self._worker.start()
        self._update_state()

    def _on_export_progress(self, done: int, total: int, res: ExportResult) -> None:
        self._show_progress(done, total, "Exporting")
        if res.ok:
            log.info("exported %s", res.record.name)
        else:
            log.error("export failed for %s: %s", res.record.name, res.error)

    def _on_export_finished(self, summary: dict, cancelled: bool) -> None:
        self._exporting = False
        self._hide_progress()
        self._rebuild_grid()
        self._mark_dirty()
        self._update_state()
        if summary["error"]:
            messagebox.showerror("Clinic Face Blur", f"Export stopped:\n{summary['error']}", parent=self)
            return
        results = summary["results"]
        ok = sum(1 for r in results if r.ok)
        failed = [r for r in results if not r.ok]
        text = f"{ok} image(s) written to:\n{self.project.output_folder if self.project else ''}"
        if failed:
            text += f"\n\n{len(failed)} failed — see the log for details."
        log.info("export %s: %d ok, %d failed", "cancelled" if cancelled else "finished", ok, len(failed))
        if messagebox.askyesno("Export cancelled" if cancelled else "Export complete", text + "\n\nOpen the output folder?", parent=self):
            self._open_output_folder()

    def _open_output_folder(self) -> None:
        if self.project is None or not self.project.output_folder:
            return
        Path(self.project.output_folder).mkdir(parents=True, exist_ok=True)
        open_file_or_folder(Path(self.project.output_folder))

    def cancel_work(self) -> None:
        if self.draw_mode.get():
            self.draw_mode.set(False)
            self._on_draw_toggle()
            return
        if self.busy:
            self._cancel.set()
            self.status.set("Cancelling…")

    def _stop_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._cancel.set()
            self._worker.join(timeout=30)
        self._worker = None

    # ------------------------------------------------------------------ progress / log
    def _show_progress(self, done: int, total: int, label: str) -> None:
        self.progress.grid()
        self.progress.set(done / total if total else 0)
        self.status.set(f"{label}: {done} / {total}")

    def _hide_progress(self) -> None:
        self.progress.grid_remove()
        self._update_state()

    def _toggle_log(self) -> None:
        if self.log_toggle.get():
            self.log_box.grid()
        else:
            self.log_box.grid_remove()

    def _append_log(self, line: str) -> None:
        if self._closed:
            return
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------ lifecycle
    def destroy(self) -> None:
        if self._closed:
            return
        if self._exporting and not messagebox.askyesno("Clinic Face Blur", "An export is still running. Cancel it and close?", parent=self):
            return
        self._closed = True
        if HAS_DRAG_DROP:
            try:
                unhook_dropfiles(self)
            except Exception:
                pass
        self._stop_worker()
        if self._autosave_job:
            self.after_cancel(self._autosave_job)
            self._autosave_job = None
        if self.project is not None:
            self.save_project()
        logging.getLogger("face_blur").removeHandler(self._log_handler)
        logging.getLogger(__name__).removeHandler(self._log_handler)
        self._bridge.close()
        cancel_widget_callbacks(self)
        super().destroy()
