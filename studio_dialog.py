"""Agency tools with local PDF and speech workflows."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from design_system import ACCENT_TEXT_DARK, ACCENT_TEXT_LIGHT
from doc_converter import SUPPORTED_DOCUMENT_EXTENSIONS, to_plain_text
from audio_tools import ENCODERS, process_audio
from cloud_speech import CLOUD_VOICES, DELIVERY_STYLES, synthesize_cloud_speech
from elevenlabs_credentials import get_elevenlabs_key
from media_engine import SUPPORTED_AUDIO_EXTENSIONS, SUPPORTED_VIDEO_EXTENSIONS, get_ffmpeg_path
from natural_speech import DEFAULT_PARAGRAPH_PAUSE
from ollama_speech import FEATURE_KEY, download_description, speech_model, synthesize_ollama_speech
from pdf_tools import PDF_COMPRESSION_LEVELS, process_pdf
from settings import load_settings, update_setting
from speech_pronunciation import apply_pronunciations, load_pronunciations
from speech_engine import SPEECH_LANGUAGES, available_voices, available_whisper_models, default_voice, default_whisper_model, synthesize_speech, transcribe_media
from studio_runtime import StagedOutput, StudioCancelled, check_cancel, find_libreoffice
from ui_dispatch import TkEventBridge, cancel_widget_callbacks
from qr_generator import contact_payload, create_qr_image, save_qr, wifi_payload
from utils import format_file_size, format_saved_percentage, open_file_or_folder


_SPEECH_SPEEDS = ("0.5", "0.75", "1.0", "1.25", "1.5", "2.0")
_PARAGRAPH_PAUSES = {"Short": 0.1, "Standard": DEFAULT_PARAGRAPH_PAUSE, "Long": 0.65, "Extra long": 1.25}
_VOICE_EXPORT_FORMATS = ("WAV", "MP3")
_SPEECH_SETTINGS = "text_to_audio_preferences"
_PRONUNCIATION_SETTINGS = "speech_pronunciations"


class NavigationTabs(ctk.CTkTabview):
    def _grid_forget_all_tabs(self, exclude_name=None):
        # CTk queues tab cleanup for 100ms later. Rapid navigation must keep
        # the current page, rather than hiding it for an earlier selection.
        if exclude_name is not None:
            exclude_name = self.get()
        super()._grid_forget_all_tabs(exclude_name)


class StudioToolsPanel(ctk.CTkFrame):
    def __init__(self, master, back=None):
        super().__init__(master, fg_color="transparent")
        self._master = master
        self._bridge = TkEventBridge(self)
        self._cancel = threading.Event()
        self._busy = False
        self._actions = []
        self._last_output = None
        self._preview_output = None
        self._auto_play_preview = False
        self._playback_active = False
        self._playback_transition = None
        self._timeline_dragging = False
        self._playback_seconds = 0.0
        self._audio_duration = 0.0
        from audio_preview import WavPlayer
        self._player = WavPlayer()
        self._pdfs: list[Path] = []
        self._voice = None
        self._cloud_voice = None
        self._ollama_voice = None
        self._cloud_sharing_approved = False
        self._model = None
        self.output = tk.StringVar(master=self, value=master.output_directory.get() or str(Path.home() / "Documents" / "Shadow"))
        self.pdf_filename = tk.StringVar(master=self)
        self.source = tk.StringVar()
        self.transcript_format = tk.StringVar(value="TXT")
        self.language = tk.StringVar(value="English")
        self.pdf_operation = tk.StringVar(value="Merge PDFs")
        self.pdf_compression = tk.StringVar(value="Auto")
        self.pages = tk.StringVar(value="all")
        self.rotation = tk.StringVar(value="90")
        saved_settings = load_settings()
        self._pronunciations = load_pronunciations(saved_settings.get(_PRONUNCIATION_SETTINGS))
        preferences = saved_settings.get(_SPEECH_SETTINGS)
        preferences = preferences if isinstance(preferences, dict) else {}
        voice = preferences.get("voice")
        self._preferred_voice = tuple(voice) if (
            isinstance(voice, list) and len(voice) == 2 and all(isinstance(item, str) for item in voice)
        ) else None
        speed = preferences.get("speed")
        self.speed = tk.StringVar(master=self, value=speed if speed in _SPEECH_SPEEDS else "1.0")
        delivery = preferences.get("delivery")
        self.cloud_delivery = tk.StringVar(
            master=self, value=delivery if isinstance(delivery, str) and delivery in DELIVERY_STYLES else "Natural",
        )
        self.ollama_deess = tk.BooleanVar(master=self, value=preferences.get("soften_sounds") is True)
        self.ollama_english_numbers = tk.BooleanVar(master=self, value=preferences.get("english_numbers") is True)
        pause = preferences.get("paragraph_pause")
        self.paragraph_pause = tk.StringVar(
            master=self, value=pause if isinstance(pause, str) and pause in _PARAGRAPH_PAUSES else "Standard",
        )
        export_format = preferences.get("export_format")
        self.voice_export_format = tk.StringVar(
            master=self, value=export_format if export_format in _VOICE_EXPORT_FORMATS else "WAV",
        )
        self.audio_source = tk.StringVar()
        self.audio_format = tk.StringVar(value="WAV")
        self.audio_normalize = tk.BooleanVar(value=True)
        self.audio_denoise = tk.BooleanVar(value=False)
        self.audio_start = tk.StringVar(value="0")
        self.audio_duration = tk.StringVar()
        self.status = tk.StringVar(value="Ready.")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(14, 10))
        if back is not None:
            ctk.CTkButton(header, text="‹ Back", width=70, fg_color="transparent",
                          text_color=("#6652C2", "#C8BEF3"), command=back).pack(anchor="w")
        self.tool_title = ctk.CTkLabel(header, text="", font=ctk.CTkFont(family="Outfit", size=30, weight="bold"), anchor="w")
        self.tool_title.pack(fill="x", pady=(5, 0))
        tabs = NavigationTabs(self)
        self.tabs = tabs
        tabs.grid(row=1, column=0, sticky="nsew")
        for name, build in (("PDF Tools", self._pdf_tools),
                            ("Audio to Text", self._transcription), ("Text to Audio", self._synthesis),
                            ("Audio Tools", self._audio_tools), ("Face Blur", self._face_blur),
                            ("QR Code", self._qr_generator), ("Engines", self._engines)):
            body = ctk.CTkScrollableFrame(tabs.add(name), fg_color="transparent")
            body.pack(fill="both", expand=True)
            build(body)
        from studio_expansion_ui import build_expansion_pages
        self.panels = build_expansion_pages(self, tabs)
        tabs._segmented_button.grid_forget()
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=2, column=0, sticky="ew", pady=(12, 14))
        footer.grid_columnconfigure(1, weight=1)
        output_label = ctk.CTkLabel(footer, text="Output folder")
        output_entry = ctk.CTkEntry(footer, textvariable=self.output)
        output_browse = self._button(footer, "Browse", self._browse_output)
        output_label.grid(row=0, column=0, padx=(0, 10))
        output_entry.grid(row=0, column=1, sticky="ew")
        output_browse.grid(row=0, column=2, padx=8)
        self._output_controls = (output_label, output_entry, output_browse)
        self.open_output = ctk.CTkButton(footer, text="Open output", width=110, state="disabled", command=self._open_output)
        self.open_output.grid(row=1, column=0, pady=10)
        ctk.CTkLabel(footer, textvariable=self.status, wraplength=590, anchor="w").grid(row=1, column=1, sticky="ew", padx=10)
        self.cancel = ctk.CTkButton(footer, text="Cancel", width=90, state="disabled", command=self._cancel.set)
        self.cancel.grid(row=1, column=2)

    def show_page(self, name):
        self.tabs.set(name)
        for widget in self._output_controls:
            if name in {"Models", "Local AI"}:
                widget.grid_remove()
            else:
                widget.grid()
        self.open_output.configure(text="Feature folder" if name == "Models" else "Open output")

    def open_tool(self, key, paths=(), *, title=None, feature_key=None):
        if self._busy:
            self.status.set("Wait for the current operation to finish.")
            return False
        self.tool_title.configure(text=title or key)
        self.status.set("Ready")
        self._last_output = None
        self.open_output.configure(state="disabled")
        from studio_workflows import WORKFLOWS
        paths = list(paths)
        if key == "local-ai":
            self.show_page("Local AI")
            self.panels["Local AI"].select(paths[0] if paths else None)
            self.panels["Local AI"].show_setup_status()
        elif key == "image-object":
            self.show_page("Remove objects")
            self.panels["Remove objects"].select(paths[0] if paths else None)
        elif key in WORKFLOWS:
            self.panels["Advanced workflows"].select_tool(key, paths)
            self.show_page("Advanced workflows")
        elif key == "qr-generate":
            self.show_page("QR Code")
            self.qr_content.focus_set()
        elif key in {"ocr", "data-convert", "data-clean", "data-export-sheets", "archive-create", "archive-extract", "delivery-create", "delivery-verify"}:
            from studio_actions import ACTION_LABELS
            page = "OCR" if key == "ocr" else "Data" if key.startswith("data-") else "Archives"
            panel = self.panels[page]
            panel.select(paths)
            panel.action.set(ACTION_LABELS[key])
            panel.action_menu.pack_forget()
            self.show_page(page)
        elif key.startswith("pdf-"):
            self.pdf_operation.set({"pdf-merge": "Merge PDFs", "pdf-extract": "Extract pages", "pdf-rotate": "Rotate pages", "pdf-compress": "Compress PDF", "pdf-images": "Pages to PNG ZIP"}[key])
            self._set_pdfs(paths)
            self.show_page("PDF Tools")
        elif key == "transcribe":
            self.source.set(str(paths[0]) if paths else "")
            self._refresh_transcription_models()
            self.show_page("Audio to Text")
        elif key == "audio":
            self.audio_source.set(str(paths[0]) if paths else "")
            self.show_page("Audio Tools")
        elif key == "speak":
            self._refresh_voices()
            self.show_page("Text to Audio")
            if paths:
                source = paths[0]
                def work(progress):
                    text = to_plain_text(source, self._cancel.is_set)
                    self._bridge.post(lambda: self._set_script(text))
                self._run(work)
        else:
            page = {"models": "Models", "projects": "Projects", "reviews":"Reviews", "integrations": "Integrations", "engines": "Engines"}[key]
            self.show_page(page)
            if key == "models":
                self.panels[page].show(feature_key)
            if key == "engines":
                self._refresh_engines()
            if key == "projects" and paths:
                panel = self.panels[page]
                panel.sources = paths
                panel.report.configure(text="\n".join(str(p) for p in paths))
            if key=='reviews' and paths:
                self.panels[page].sources=paths
                self.panels[page].summary.configure(text=f'{len(paths)} files selected · create a campaign to start reviewing')
        return True

    def _button(self, parent, text, command, width=145):
        button = ctk.CTkButton(parent, text=text, command=command, width=width)
        if text in {"Generate speech", "Transcribe", "Process PDFs", "Process audio"}:
            button.configure(fg_color="#7561D4", hover_color="#8975E4", text_color="#ffffff")
        self._actions.append(button)
        return button

    def _copy(self, parent, text):
        ctk.CTkLabel(parent, text=text, wraplength=680, justify="left", anchor="w").pack(fill="x", padx=14, pady=(12, 8))

    def _pdf_tools(self, tab):
        choose = self._button(tab, "Select PDFs", self._choose_pdfs)
        choose.pack(anchor="w", padx=14, pady=(12, 4))
        self.pdf_list = ctk.CTkTextbox(tab, height=70)
        self.pdf_list.pack(fill="x", padx=14, pady=8)
        self.pdf_list.configure(state="disabled")
        options = ctk.CTkFrame(tab, fg_color="transparent")
        options.pack(fill="x", padx=14)
        compression = ctk.CTkFrame(options, fg_color="transparent")
        ctk.CTkLabel(compression, text="Compression level").pack(side="left", padx=(0, 8))
        ctk.CTkOptionMenu(compression, variable=self.pdf_compression, values=list(PDF_COMPRESSION_LEVELS)).pack(side="left")
        description = ctk.CTkLabel(options, text="", wraplength=440, justify="left", anchor="w")
        pages = ctk.CTkFrame(options, fg_color="transparent")
        ctk.CTkLabel(pages, text="Pages (all or 1,3-5)").pack(side="left", padx=(0, 8))
        ctk.CTkEntry(pages, textvariable=self.pages, width=150).pack(side="left")
        rotation = ctk.CTkFrame(pages, fg_color="transparent")
        ctk.CTkLabel(rotation, text="Rotation").pack(side="left", padx=12)
        ctk.CTkOptionMenu(rotation, variable=self.rotation, values=["90", "180", "270"], width=90).pack(side="left")
        filename = ctk.CTkFrame(tab, fg_color="transparent")
        filename.pack(fill="x", padx=14, pady=(8, 0))
        ctk.CTkLabel(filename, text="Output filename").pack(side="left", padx=(0, 8))
        ctk.CTkEntry(filename, textvariable=self.pdf_filename).pack(side="left", fill="x", expand=True)
        process = self._button(tab, "Process PDFs", self._process_pdf)
        process.pack(anchor="w", padx=14, pady=(10, 8))

        def update_options(*_):
            operation = self.pdf_operation.get()
            level = self.pdf_compression.get()
            compressing = operation == "Compress PDF"
            choose.configure(text="Select PDFs" if operation == "Merge PDFs" else "Select PDF")
            process.configure(text=operation)
            for control in (compression, description, pages, rotation):
                control.pack_forget()
            if compressing:
                compression.pack(anchor="w", pady=(4, 0))
                description.configure(text={
                    "Auto": "Protects links, forms, and other document features. Reduces large images when the savings are worthwhile.",
                    "Balanced": "Reduces image resolution for smaller scans and image-heavy PDFs.",
                    "Strong": "Reduces image resolution further. Fine details in scans may look softer.",
                    "Lossless": "Keeps image quality, forms, and links. File size savings may be smaller.",
                }[level])
                description.pack(fill="x", pady=(4, 0))
            if not compressing or level == "Lossless":
                pages.pack(fill="x", pady=4)
            if operation == "Rotate pages":
                rotation.pack(side="left")

        self.pdf_operation.trace_add("write", update_options)
        self.pdf_compression.trace_add("write", update_options)
        update_options()

    def _choose_pdfs(self):
        if self.pdf_operation.get() != "Merge PDFs":
            path = filedialog.askopenfilename(parent=self, title="Select PDF", filetypes=[("PDF", "*.pdf")])
            paths = (path,) if path else ()
        else:
            paths = filedialog.askopenfilenames(parent=self, title="Select PDFs in merge order", filetypes=[("PDF", "*.pdf")])
        if paths:
            self._set_pdfs([Path(p) for p in paths])

    def _set_pdfs(self, paths):
        self._pdfs = paths
        self.pdf_list.configure(state="normal")
        self.pdf_list.delete("1.0", "end")
        self.pdf_list.insert("1.0", "\n".join(p.name for p in paths) or "No PDFs selected")
        self.pdf_list.configure(state="disabled")
        operation = self.pdf_operation.get()
        suffix = ".zip" if operation == "Pages to PNG ZIP" else ".pdf"
        stem = f"{paths[0].stem}-compressed" if paths and operation == "Compress PDF" else "studio-result"
        self.pdf_filename.set(stem + suffix)

    def _process_pdf(self):
        operation = {"Merge PDFs": "merge", "Extract pages": "extract", "Rotate pages": "rotate", "Compress PDF": "compress", "Pages to PNG ZIP": "images"}[self.pdf_operation.get()]
        if not self._pdfs:
            self.status.set("Select PDF files first.")
            return
        if operation != "merge" and len(self._pdfs) != 1:
            self.status.set("Select one PDF for this operation.")
            return
        extension = ".zip" if operation == "images" else ".pdf"
        compression = self.pdf_compression.get()
        compressing = operation == "compress"
        filename = self.pdf_filename.get().strip()
        if not filename or any(character in filename for character in '/\\:<>|?*"') or Path(filename).suffix.lower() != extension:
            self.status.set(f"Enter a filename ending in {extension}.")
            return
        folder = self.output.get().strip()
        if not folder:
            self.status.set("Choose an output folder.")
            return
        output = Path(folder).expanduser() / filename
        sources, pages, rotation = list(self._pdfs), self.pages.get(), int(self.rotation.get())
        if compressing and compression != "Lossless":
            pages = "all"
        compression_report = {}

        def work(progress):
            return process_pdf(sources, output, operation, pages, rotation,
                               cancel_check=self._cancel.is_set, compression=compression, compression_report=compression_report)

        def describe_result(result):
            before, after = sources[0].stat().st_size, result.stat().st_size
            size_change = f"{format_file_size(before)} → {format_file_size(after)}"
            savings = f"{format_saved_percentage(before, after)} smaller" if after < before else "No size reduction"
            method = compression_report.get("method", compression)
            reason = compression_report.get("reason", "")
            return f"{result.name}\n{size_change} · {savings}\n{method}" + (f" · {reason}" if reason else "")

        self._run(work, describe_result if compressing else None)

    def _qr_generator(self, tab):
        self._copy(tab, "Create a QR code for a link, text, Wi-Fi network, or contact. Generation stays on this computer.")
        self.qr_kind = tk.StringVar(master=tab, value="Link or text")
        ctk.CTkSegmentedButton(tab, values=["Link or text", "Wi-Fi", "Contact"], variable=self.qr_kind,
                               command=self._show_qr_fields).pack(anchor="w", padx=14, pady=(8, 4))
        holder = ctk.CTkFrame(tab, fg_color="transparent")
        holder.pack(fill="x", padx=14)
        text = ctk.CTkFrame(holder, fg_color="transparent")
        ctk.CTkLabel(text, text="Text or URL", anchor="w").pack(fill="x")
        self.qr_content = ctk.CTkTextbox(text, height=85)
        self.qr_content.pack(fill="x")

        def form(names):
            frame = ctk.CTkFrame(holder, fg_color="transparent")
            frame.grid_columnconfigure((0, 1), weight=1, uniform="qr")
            values = {}
            for index, (key, label) in enumerate(names):
                row, column = index // 2 * 2, index % 2
                ctk.CTkLabel(frame, text=label, anchor="w").grid(row=row, column=column, sticky="ew", padx=(0, 10))
                values[key] = tk.StringVar(master=frame)
                ctk.CTkEntry(frame, textvariable=values[key]).grid(row=row + 1, column=column, sticky="ew", padx=(0, 10))
            return frame, values

        wifi, self.qr_wifi = form((("name", "Network name"), ("password", "Password")))
        self.qr_security = tk.StringVar(master=wifi, value="WPA")
        self.qr_hidden = tk.BooleanVar(master=wifi, value=False)
        options = ctk.CTkFrame(wifi, fg_color="transparent")
        options.grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ctk.CTkLabel(options, text="Security").pack(side="left", padx=(0, 8))
        ctk.CTkOptionMenu(options, variable=self.qr_security, values=["WPA", "WEP", "None"], width=90).pack(side="left")
        ctk.CTkCheckBox(options, text="Hidden network", variable=self.qr_hidden).pack(side="left", padx=14)
        contact, self.qr_contact = form((("name", "Full name"), ("company", "Company"), ("title", "Job title"),
                                         ("phone", "Phone"), ("email", "Email"), ("website", "Website")))
        self._qr_forms = {"Link or text": text, "Wi-Fi": wifi, "Contact": contact}
        self._show_qr_fields("Link or text")

        design = ctk.CTkFrame(tab, fg_color="transparent")
        design.pack(fill="x", padx=14, pady=(12, 0))
        self.qr_color = tk.StringVar(master=tab, value="#000000")
        self.qr_background = tk.StringVar(master=tab, value="#FFFFFF")
        self.qr_transparent = tk.BooleanVar(master=tab, value=False)
        for label, variable in (("Code color", self.qr_color), ("Background", self.qr_background)):
            ctk.CTkLabel(design, text=label).pack(side="left", padx=(0, 6))
            ctk.CTkEntry(design, textvariable=variable, width=84).pack(side="left")
            ctk.CTkButton(design, text="Pick", width=48,
                          command=lambda v=variable: self._pick_qr_color(v)).pack(side="left", padx=(4, 14))
        ctk.CTkCheckBox(design, text="Transparent background", variable=self.qr_transparent).pack(side="left")
        self.qr_logo = None
        logo = ctk.CTkFrame(tab, fg_color="transparent")
        logo.pack(fill="x", padx=14, pady=(8, 0))
        self._button(logo, "Add logo…", self._choose_qr_logo, width=100).pack(side="left")
        self.qr_logo_remove = ctk.CTkButton(logo, text="Remove", width=74, state="disabled", command=self._clear_qr_logo)
        self.qr_logo_remove.pack(side="left", padx=8)
        self.qr_logo_label = ctk.CTkLabel(logo, text="No logo", anchor="w")
        self.qr_logo_label.pack(side="left")

        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=12)
        ctk.CTkLabel(row, text="PNG size").pack(side="left", padx=(0, 8))
        self.qr_pixel_size = tk.StringVar(master=tab, value="2048")
        ctk.CTkOptionMenu(row, variable=self.qr_pixel_size, values=["512", "1024", "2048", "4096"], width=90).pack(side="left")
        self._button(row, "Preview QR code", self._preview_qr, width=130).pack(side="left", padx=12)
        self._button(row, "Save QR code…", self._save_qr, width=120).pack(side="left")
        self.qr_preview = ctk.CTkLabel(tab, text="Select Preview QR code to see it here", height=260)
        self.qr_preview.pack(padx=14, pady=(0, 10))
        self._copy(tab, "Save as PNG for screens or SVG for print. SVG stays sharp at any size. "
                   "Scan the saved code with a phone before you print it.")

    def _show_qr_fields(self, kind):
        for name, frame in self._qr_forms.items():
            if name == kind:
                frame.pack(fill="x")
            else:
                frame.pack_forget()

    def _pick_qr_color(self, variable):
        from tkinter import colorchooser
        try:
            chosen = colorchooser.askcolor(color=variable.get(), parent=self)[1]
        except tk.TclError:
            chosen = colorchooser.askcolor(parent=self)[1]
        if chosen:
            variable.set(chosen.upper())

    def _choose_qr_logo(self):
        name = filedialog.askopenfilename(parent=self, title="Choose a logo",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.webp")])
        if name:
            self.qr_logo = Path(name)
            self.qr_logo_label.configure(text=self.qr_logo.name)
            self.qr_logo_remove.configure(state="normal")

    def _clear_qr_logo(self):
        self.qr_logo = None
        self.qr_logo_label.configure(text="No logo")
        self.qr_logo_remove.configure(state="disabled")

    def _qr_values(self):
        kind = self.qr_kind.get()
        if kind == "Wi-Fi":
            content = wifi_payload(self.qr_wifi["name"].get(), self.qr_wifi["password"].get(),
                                   self.qr_security.get(), self.qr_hidden.get())
        elif kind == "Contact":
            values = {key: variable.get() for key, variable in self.qr_contact.items()}
            content = contact_payload(values.pop("name"), **values)
        else:
            content = self.qr_content.get("1.0", "end-1c")
        return content, {"color": self.qr_color.get().strip(), "logo": self.qr_logo,
                         "background": None if self.qr_transparent.get() else self.qr_background.get().strip()}

    def _render_qr(self):
        try:
            content, design = self._qr_values()
            return content, design, create_qr_image(content, pixel_size=512, **design)
        except (ValueError, OverflowError) as exc:
            messagebox.showerror("QR code", str(exc), parent=self)
            return None

    def _preview_qr(self):
        rendered = self._render_qr()
        if rendered is None:
            return
        _, _, image = rendered
        image = image.resize((250, 250), Image.Resampling.LANCZOS)
        self._qr_preview_image = ctk.CTkImage(light_image=image, dark_image=image, size=image.size)
        # Show transparent codes on white, the surface they need to scan.
        self.qr_preview.configure(image=self._qr_preview_image, text="", fg_color="#FFFFFF")
        self.status.set("QR code ready. Save it as a PNG or SVG.")

    def _save_qr(self):
        rendered = self._render_qr()
        if rendered is None:
            return
        content, design, _ = rendered
        pixel_size = int(self.qr_pixel_size.get())
        folder = Path(self.output.get()).expanduser()
        destination = filedialog.asksaveasfilename(
            parent=self, title="Save QR code", initialdir=str(folder if folder.is_dir() else Path.home()),
            initialfile="qr-code.png", defaultextension=".png",
            filetypes=[("PNG image", "*.png"), ("SVG vector", "*.svg")],
        )
        if not destination:
            return
        self._run(lambda _progress: save_qr(content, Path(destination), pixel_size=pixel_size, **design))

    def _face_blur(self, tab):
        self._copy(tab, "Protect children's privacy in event photos. Faces are detected locally with OpenCV YuNet, "
                   "you mark each one Child or Adult, and approved images are exported with the child faces strongly "
                   "blurred or pixelated. Originals are never modified and nothing is uploaded.")
        self._button(tab, "Open face blur workspace", lambda: self._master._open_face_blur_tool()).pack(anchor="w", padx=14, pady=8)
        self._button(tab, "Choose photo folder…", self._face_blur_folder).pack(anchor="w", padx=14, pady=8)
        self._copy(tab, "Workflow: import a folder → classify every face (C child · A adult) → mark each image reviewed (R) → "
                   "Export approved. Images with no detected faces are flagged for a manual look. Progress is saved "
                   "automatically so a 120-photo batch can be reviewed over several sessions.")
        self._copy(tab, "No face recognition or age estimation is used: every Child / Adult decision is made by you. "
                   "Exports keep the original resolution, colour profile and EXIF orientation.")

    def _face_blur_folder(self):
        folder = filedialog.askdirectory(parent=self, title="Choose the folder of event photos")
        if folder:
            self._master._open_face_blur_tool(folder)

    def _transcription(self, tab):
        self._copy(tab, "Transcribe recordings, interviews, voice notes, and video soundtracks locally. Export plain text, "
                   "timed subtitles, or timestamped JSON. English is the default; multilingual models can be selected.")
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=12)
        ctk.CTkEntry(row, textvariable=self.source).pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._button(row, "Choose media", self._choose_media).pack(side="left")
        ctk.CTkOptionMenu(tab, variable=self.transcript_format, values=["TXT", "SRT", "VTT", "JSON"]).pack(anchor="w", padx=14, pady=8)
        ctk.CTkOptionMenu(tab, variable=self.language, values=list(SPEECH_LANGUAGES),
                          command=lambda _: self._refresh_transcription_models()).pack(anchor="w", padx=14, pady=8)
        models = ctk.CTkFrame(tab, fg_color="transparent")
        models.pack(anchor="w", padx=14, pady=8)
        self.transcription_models = ctk.CTkOptionMenu(models, values=["Default model"], command=self._select_transcription_model)
        self.transcription_models.pack(side="left", padx=(0, 8))
        self._button(models, "Choose local model", self._choose_model).pack(side="left")
        self.model_label = ctk.CTkLabel(tab, text=str(default_whisper_model()), wraplength=680, anchor="w")
        self.model_label.pack(fill="x", padx=14)
        self._refresh_transcription_models()
        terms = ctk.CTkFrame(tab, fg_color="transparent")
        terms.pack(fill="x", padx=14, pady=(8, 0))
        ctk.CTkLabel(terms, text="Names and terms (optional)").pack(anchor="w")
        self.transcript_terms = ctk.CTkEntry(terms, placeholder_text="Separate names and terms you expect to hear with commas")
        self.transcript_terms.pack(fill="x", pady=(3, 0))
        self._button(tab, "Transcribe", self._transcribe).pack(anchor="w", padx=14, pady=16)
        self._copy(tab, "Choose the spoken language when you know it. For non-English audio or Auto-detect, "
                   "Default model uses an installed multilingual model.")

    def _choose_media(self):
        extensions = SUPPORTED_AUDIO_EXTENSIONS | SUPPORTED_VIDEO_EXTENSIONS
        source = filedialog.askopenfilename(parent=self, title="Choose audio or video", filetypes=[("Media", " ".join(f"*{e}" for e in sorted(extensions))), ("All files", "*.*")])
        if source:
            self.source.set(source)

    def _choose_model(self):
        name = filedialog.askdirectory(parent=self, title="Select faster-whisper model directory")
        if name:
            self._model = Path(name)
            self.model_label.configure(text=name)
            self._refresh_transcription_models()

    def _refresh_transcription_models(self):
        models = available_whisper_models()
        self.transcription_models.configure(values=["Default model", *models])
        selection = next((name for name, path in models.items() if path == self._model), None)
        self.transcription_models.set(selection or ("Custom model" if self._model else "Default model"))
        self.model_label.configure(text=str(self._model or default_whisper_model(multilingual=self.language.get() != "English")))

    def _select_transcription_model(self, name):
        self._model = available_whisper_models().get(name)
        self.model_label.configure(text=str(self._model or default_whisper_model(multilingual=self.language.get() != "English")))

    def _transcribe(self):
        source = Path(self.source.get())
        output, fmt, model = Path(self.output.get()), self.transcript_format.get(), self._model
        language = SPEECH_LANGUAGES.get(self.language.get())
        terms = self.transcript_terms.get()
        def work(progress):
            result = transcribe_media(source, output, fmt, model, language, cancel_check=self._cancel.is_set,
                                      progress=progress, terms=terms)
            if result.status == "Cancelled":
                raise StudioCancelled()
            if result.status != "Completed":
                raise RuntimeError(result.error)
            return result.output_path
        self._run(work)

    def _synthesis(self, tab):
        # Reserve the controls' rows; only the script editor shrinks on shorter
        # screens. Packing the expanding editor first could clip the action.
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(tab, text="Create a voiceover from a script. Select a passage to preview it before exporting.",
                     wraplength=500, justify="left", anchor="w").grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 4))
        self.script = ctk.CTkTextbox(tab, height=80, wrap="word")
        self.script.grid(row=1, column=0, sticky="nsew", padx=14, pady=4)
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.grid(row=2, column=0, sticky="ew", padx=14, pady=3)
        self._button(row, "Load script", self._load_script, width=86).pack(side="left", padx=(0, 8))
        self.save_script_button = self._button(row, "Save script", self._save_script, width=86)
        self.save_script_button.pack(side="left", padx=(0, 8))
        self.preview_voice = self._button(row, 'Preview voice', self._try_voice, width=110)
        self.preview_voice.pack(side='left')
        self.speech_speed_menu = ctk.CTkOptionMenu(row, variable=self.speed, values=list(_SPEECH_SPEEDS),
                                                   command=self._save_speech_preferences, width=85)
        self.speech_speed_menu.pack(side="right")
        self.speech_speed_label = ctk.CTkLabel(row, text="Speed")
        self.speech_speed_label.pack(side="right", padx=8)
        voices = ctk.CTkFrame(tab, fg_color="transparent")
        voices.grid(row=3, column=0, sticky="ew", padx=14, pady=3)
        voices.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(voices, text="Voice").grid(row=0, column=0, padx=(0, 8))
        self.voice_choice = tk.StringVar(master=self)
        self.voice_menu = ctk.CTkOptionMenu(voices, variable=self.voice_choice, values=["No installed voices"], command=self._remember_voice)
        self.voice_menu.grid(row=0, column=1, sticky="ew")
        self._button(voices, "Refresh", self._refresh_voices, width=75).grid(row=0, column=2, padx=8)
        self._button(voices, "Browse custom voice", self._choose_voice, width=175).grid(row=0, column=3)
        self.voice_label = ctk.CTkLabel(voices, text="", anchor="w", justify="left", wraplength=650)
        self.voice_label.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        self.cloud_controls = ctk.CTkFrame(voices, fg_color="transparent")
        self.cloud_controls.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        ctk.CTkLabel(self.cloud_controls, text="Delivery").pack(side="left", padx=(0, 8))
        ctk.CTkOptionMenu(self.cloud_controls, variable=self.cloud_delivery, values=list(DELIVERY_STYLES),
                          command=self._save_speech_preferences, width=135).pack(side="left")
        self.cloud_key_button = self._button(self.cloud_controls, "ElevenLabs connection", self._open_elevenlabs, width=160)
        self.cloud_key_button.pack(side="left", padx=(8, 0))
        self.local_voice_controls = ctk.CTkFrame(voices, fg_color="transparent")
        self.local_voice_controls.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ctk.CTkLabel(self.local_voice_controls, text="Paragraph pause").grid(row=0, column=0, padx=(0, 8))
        ctk.CTkOptionMenu(self.local_voice_controls, variable=self.paragraph_pause, values=list(_PARAGRAPH_PAUSES),
                          command=self._save_speech_preferences, width=115).grid(row=0, column=1, sticky="w")
        self.ollama_number_option = ctk.CTkCheckBox(
            self.local_voice_controls, text="Read dollar amounts and percentages in English",
            variable=self.ollama_english_numbers, command=self._save_speech_preferences,
        )
        self.ollama_number_option.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.ollama_deess_option = ctk.CTkCheckBox(
            self.local_voice_controls, text="Soften sharp S sounds",
            variable=self.ollama_deess, command=self._save_speech_preferences,
        )
        self.ollama_deess_option.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        voice_actions = ctk.CTkFrame(voices, fg_color="transparent")
        voice_actions.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self.enable_ai_speech = self._button(voice_actions, "Enable AI Text to Speech", self._enable_ai_voice, width=172)
        self.enable_ai_speech.pack(side="left", padx=(0, 8))
        self.pronunciation_button = self._button(voice_actions, "Pronunciation dictionary", self._edit_pronunciations, width=172)
        self.pronunciation_button.pack(side="left")
        # Keep the action parented to the tab for scaling/visibility checks.
        self.generate_speech = self._button(tab, "Generate speech", self._speak)
        self.generate_speech.grid(row=4, column=0, sticky="w", padx=14, pady=(4, 8))
        export = ctk.CTkFrame(tab, fg_color="transparent")
        export.grid(row=4, column=0, sticky="e", padx=14, pady=(4, 8))
        ctk.CTkLabel(export, text="Export format").pack(side="left", padx=(0, 8))
        ctk.CTkOptionMenu(export, variable=self.voice_export_format, values=list(_VOICE_EXPORT_FORMATS),
                          command=self._save_speech_preferences, width=87).pack(side="left")
        playback = ctk.CTkFrame(tab, fg_color="transparent")
        playback.grid(row=5, column=0, sticky="ew", padx=14, pady=(0, 8))
        playback.grid_columnconfigure(0, weight=1)
        self.audio_device = tk.StringVar(master=self, value="System default")
        try:
            from audio_preview import output_devices
            self._devices = output_devices()
        except Exception:
            self._devices = {"System default": None}
        self.device_menu = ctk.CTkOptionMenu(playback, variable=self.audio_device, values=list(self._devices))
        self.device_menu.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.play_audio = ctk.CTkButton(playback, text="Play", width=75, state="disabled", command=self._toggle_audio)
        self.play_audio.grid(row=0, column=1, padx=(0, 6))
        self.stop_audio = ctk.CTkButton(playback, text="Stop", width=65, state="disabled", command=self._stop_audio)
        self.stop_audio.grid(row=0, column=2)
        self.timeline_focus = ctk.CTkFrame(
            playback, fg_color="transparent", border_color=(ACCENT_TEXT_LIGHT, ACCENT_TEXT_DARK),
        )
        self.timeline_focus.grid(row=1, column=0, sticky="ew", pady=(4, 0), padx=(0, 8))
        # Bind the native frame; CTk widget bindings are forwarded to their internal canvas.
        tk.Frame.configure(self.timeline_focus, takefocus=False)
        tk.Misc.bind(self.timeline_focus, "<FocusIn>", lambda _event: self.timeline_focus.configure(border_width=2))
        tk.Misc.bind(self.timeline_focus, "<FocusOut>", lambda _event: self.timeline_focus.configure(border_width=0))
        tk.Misc.bind(self.timeline_focus, "<Left>", lambda _event: self._seek_timeline_by(-5))
        tk.Misc.bind(self.timeline_focus, "<Right>", lambda _event: self._seek_timeline_by(5))

        self.playback_timeline = ctk.CTkSlider(self.timeline_focus, from_=0, to=1, state="disabled",
                                               command=self._move_timeline)
        self.playback_timeline.set(0)
        self.playback_timeline.pack(fill="x", padx=4, pady=3)
        self.playback_timeline.bind("<Button-1>", self._focus_timeline, add="+")
        self.script.bind("<Tab>", self._focus_timeline, add="+")
        self.playback_timeline.bind("<ButtonRelease-1>", self._commit_timeline, add="+")
        self.playback_time = ctk.CTkLabel(playback, text="00:00 / 00:00", anchor="e")
        self.playback_time.grid(row=1, column=1, columnspan=2, sticky="e", pady=(6, 0))
        self.audio_preview_status = self.status
        self._refresh_voices()

    def _focus_timeline(self, event):
        if self._audio_duration and not (event.keysym == "Tab" and event.state & 1):
            self.timeline_focus.focus_set()
            return "break" if event.keysym == "Tab" else None

    def _seek_timeline_by(self, seconds):
        if self._audio_duration:
            position = min(self._audio_duration, max(0, self._playback_seconds + seconds))
            if position != self._playback_seconds:
                self._move_timeline(position)
                self._commit_timeline()
        return "break"

    def _show_playback_position(self, seconds):
        self._playback_seconds = min(self._audio_duration, max(0.0, seconds))
        self.playback_timeline.set(self._playback_seconds)
        elapsed = divmod(int(self._playback_seconds), 60)
        total = divmod(int(self._audio_duration), 60)
        self.playback_time.configure(text=f"{elapsed[0]:02}:{elapsed[1]:02} / {total[0]:02}:{total[1]:02}")

    def _move_timeline(self, seconds):
        self._timeline_dragging = True
        self._show_playback_position(seconds)

    def _commit_timeline(self, _event=None):
        if not self._timeline_dragging:
            return
        self._timeline_dragging = False
        if self._playback_active:
            if self._playback_transition in ("pause", "paused_seek"):
                self._playback_transition = "paused_seek"
                return
            self._playback_transition = "seek" if self._playback_seconds < self._audio_duration else "stop"
            self.play_audio.configure(state="disabled")
            self._player.stop()

    def _report_playback_position(self, source, seconds):
        if source == self._preview_output and not self._timeline_dragging and self._playback_transition in (None, "pause"):
            self._show_playback_position(seconds)

    def _load_playback_output(self, source, duration):
        self._stop_audio()
        self._preview_output = source
        self._audio_duration = duration
        self.playback_timeline.configure(to=duration or 1, state="normal" if duration else "disabled")
        tk.Frame.configure(self.timeline_focus, takefocus=bool(duration))
        self._show_playback_position(0)
        if not self._playback_active:
            self.play_audio.configure(text="Play", state="normal")

    def _toggle_audio(self):
        if not self._playback_active:
            self._play_audio()
        elif self._playback_transition is None:
            self._playback_transition = "pause"
            self.play_audio.configure(state="disabled")
            self._player.stop(drain=True)

    def _play_audio(self):
        source = self._preview_output
        if not source:
            return
        if self._playback_active:
            if self._playback_transition is not None:
                self._playback_transition = "seek"
            return
        if self._playback_seconds >= self._audio_duration:
            self._show_playback_position(0)
        self._playback_active = True
        try:
            self.play_audio.configure(text="Pause", state="normal")
            self.stop_audio.configure(state="normal")
            self.audio_preview_status.set(f"Playing through {self.audio_device.get()}")
            self._player.play(
                source, device=self._devices[self.audio_device.get()], start_at=self._playback_seconds,
                finished=lambda error: self._bridge.post(lambda: self._playback_finished(source, error)),
                position=lambda seconds: self._bridge.post(lambda: self._report_playback_position(source, seconds)),
            )
        except Exception as exc:
            self._playback_finished(source, str(exc))

    def _stop_audio(self):
        self._timeline_dragging = False
        self.play_audio.configure(text="Play")
        if self._playback_active:
            self._playback_transition = "stop"
            self.play_audio.configure(state="disabled")
            self._player.stop()
        else:
            self.stop_audio.configure(state="disabled")
            self.play_audio.configure(state="normal" if self._preview_output else "disabled")
        self._show_playback_position(0)
        if self._preview_output:
            self.audio_preview_status.set("Playback stopped.")

    def _playback_finished(self, source, error):
        transition, self._playback_transition = self._playback_transition, None
        self._playback_active = False
        if transition == "seek":
            self._play_audio()
            return
        paused = (source == self._preview_output and not error and transition in ("pause", "paused_seek")
                  and self._playback_seconds < self._audio_duration)
        self.stop_audio.configure(state="normal" if paused else "disabled")
        self.play_audio.configure(text="Resume" if paused else "Play",
                                  state="normal" if self._preview_output else "disabled")
        if source != self._preview_output:
            return
        if not error and transition is None and not self._timeline_dragging:
            self._show_playback_position(self._audio_duration)
        if self._busy:
            return
        if error:
            self.audio_preview_status.set(f"Playback failed: {error}. Try another output device.")
        elif paused:
            self.audio_preview_status.set("Playback paused.")
        elif transition == "stop":
            self.audio_preview_status.set("Playback stopped.")
        else:
            self.audio_preview_status.set("Playback finished.")

    def _refresh_voices(self):
        from model_catalog import catalog
        from natural_speech import voice_ready, voice_label
        labels = {entry.marker.removesuffix(".onnx.json"): entry.label for entry in catalog() if entry.kind == "voice"}
        paths = [voice for voice in available_voices() if voice_ready(voice)]
        self._voices = {voice_label(voice) or labels.get(voice.stem, voice.stem.replace('_', ' ').replace('-', ' ').title()): voice for voice in paths}
        self._voice_choices = {label: ("local", path.name) for label, path in self._voices.items()}
        if self._preferred_voice and self._preferred_voice[0] == "custom":
            custom = Path(self._preferred_voice[1])
            try:
                custom_ready = custom.is_absolute() and custom.suffix.lower() == ".onnx" and voice_ready(custom)
            except (OSError, ValueError):
                custom_ready = False
            if custom_ready:
                label = f"Custom: {custom.stem}"
                self._voices[label] = custom
                self._voice_choices[label] = ("custom", str(custom))
        selected = default_voice()
        choices = list(self._voices) or ["No installed local voices"]
        choice = next((label for label, path in self._voices.items() if path == selected), choices[0])
        model = speech_model()
        self._available_ollama_voice = model if model and model.manifest.is_file() else None
        ollama_choices = [model.voice_label] if self._available_ollama_voice else []
        if ollama_choices:
            self._voice_choices[model.voice_label] = ("ollama", model.tag)
        self._voice_choices.update({label: ("elevenlabs", voice) for label, voice in CLOUD_VOICES.items()})
        choice = next((label for label, ref in self._voice_choices.items() if ref == self._preferred_voice), choice)
        self.voice_menu.configure(values=[*choices, *ollama_choices, *CLOUD_VOICES])
        self.voice_menu.set(choice)
        self._select_voice(choice)

    def _enable_ai_voice(self):
        from model_catalog import find_entry, install, is_installed
        from ollama_runtime import find_runtime

        model = speech_model()
        entry = find_entry(FEATURE_KEY if model else "voice-kokoro-v1")

        def select_voice():
            self._refresh_voices()
            choice = self._available_ollama_voice.voice_label if self._available_ollama_voice else next(
                (label for label, path in self._voices.items() if path.name.endswith(".voice.json")), None,
            )
            if choice:
                self._remember_voice(choice)

        if is_installed(entry) and (not model or find_runtime()):
            select_voice()
            return
        details = download_description(model) if model else f"About {entry.size_mb} MB for Kokoro’s offline English voices."
        if not messagebox.askyesno("Enable AI Text to Speech", f"Download {entry.label}?\n\n{details}",
                                   parent=self.winfo_toplevel()):
            return

        def work(progress):
            install(entry, progress, self._cancel.is_set)
            self._bridge.post(select_voice)

        self._run(work, describe_result=lambda _: "The AI voice is ready for offline use.")

    def _save_speech_preferences(self, _choice=None):
        saved = update_setting(_SPEECH_SETTINGS, {
            "voice": list(self._preferred_voice) if self._preferred_voice else None,
            "speed": self.speed.get(),
            "delivery": self.cloud_delivery.get(),
            "english_numbers": self.ollama_english_numbers.get(),
            "soften_sounds": self.ollama_deess.get(),
            "paragraph_pause": self.paragraph_pause.get(),
            "export_format": self.voice_export_format.get(),
        })
        if not saved:
            self.status.set("Voice settings could not be saved for next time.")

    def _remember_voice(self, choice):
        self.voice_menu.set(choice)
        self._select_voice(choice)
        self._preferred_voice = self._voice_choices.get(choice)
        self._save_speech_preferences()

    def _select_voice(self, choice):
        self._voice = self._voices.get(choice)
        self._cloud_voice = CLOUD_VOICES.get(choice)
        model = self._available_ollama_voice
        self._ollama_voice = model if model and choice == model.voice_label else None
        if self._ollama_voice:
            self.ollama_number_option.grid()
            self.ollama_deess_option.grid()
        else:
            self.ollama_number_option.grid_remove()
            self.ollama_deess_option.grid_remove()
        ready = model or (not speech_model() and any(path.name.endswith(".voice.json") for path in self._voices.values()))
        self.enable_ai_speech.configure(text="Select AI voice" if ready else "Enable AI Text to Speech")
        if self._cloud_voice:
            self.local_voice_controls.grid_remove()
            self.cloud_controls.grid()
            self.voice_label.configure(text="Cloud voice with Eleven v4. Preview and export send your script to ElevenLabs and use account credits.")
        else:
            self.cloud_controls.grid_remove()
            self.local_voice_controls.grid()
            if self._ollama_voice:
                self.voice_label.configure(text=f"{model.name} generates speech on this device with Ollama.")
            else:
                self.voice_label.configure(text="Natural local voices use Kokoro. Other local voices use Piper." if self._voices
                                           else "Download a local voice in Preferences → Extra features, or select a cloud voice.")
        if self._cloud_voice or self._ollama_voice:
            self.speech_speed_label.pack_forget()
            self.speech_speed_menu.pack_forget()
        else:
            self.speech_speed_menu.pack(side="right")
            self.speech_speed_label.pack(side="right", padx=8)

    def _open_elevenlabs(self):
        from elevenlabs_ui import ElevenLabsDialog
        return ElevenLabsDialog(self.winfo_toplevel())

    def _edit_pronunciations(self):
        from pronunciation_dialog import PronunciationDialog

        return PronunciationDialog(self.winfo_toplevel(), self._pronunciations, self._save_pronunciations)

    def _save_pronunciations(self, rules):
        if not update_setting(_PRONUNCIATION_SETTINGS, rules):
            return False
        self._pronunciations = rules
        return True

    def _prepare_voiceover(self, text):
        text = apply_pronunciations(text, self._pronunciations)
        paragraph_pause = _PARAGRAPH_PAUSES[self.paragraph_pause.get()]
        model = self._ollama_voice
        if model:
            english_numbers = self.ollama_english_numbers.get()
            deess = self.ollama_deess.get()
            return lambda output, progress, overwrite=False: synthesize_ollama_speech(
                text, output, model, english_numbers=english_numbers, paragraph_pause=paragraph_pause, overwrite=overwrite,
                deess=deess,
                cancel_check=self._cancel.is_set, progress=progress)
        cloud_voice = self._cloud_voice
        if not cloud_voice:
            voice, speed = self._voice, float(self.speed.get())
            return lambda output, progress, overwrite=False: synthesize_speech(
                text, output, voice, speed, overwrite=overwrite, cancel_check=self._cancel.is_set,
                progress=progress, paragraph_pause=paragraph_pause)

        key = get_elevenlabs_key()
        if not key:
            self.wait_window(self._open_elevenlabs())
            key = get_elevenlabs_key()
            if not key:
                return None
        if not self._cloud_sharing_approved:
            self._cloud_sharing_approved = messagebox.askyesno(
                "Use ElevenLabs cloud voice?",
                "Shadow will send the script for this preview or export to ElevenLabs. Generations may use account credits. Continue?",
                parent=self.winfo_toplevel(),
            )
            if not self._cloud_sharing_approved:
                return None
        delivery = self.cloud_delivery.get()
        return lambda output, progress, overwrite=False: synthesize_cloud_speech(
            text, output, cloud_voice, key, delivery=delivery, overwrite=overwrite,
            cancel_check=self._cancel.is_set, progress=progress)

    def _try_voice(self):
        if self._busy:return
        if not (self._voice or self._cloud_voice or self._ollama_voice):
            self.status.set('Install or choose a voice first.')
            return
        from settings import get_app_data_dir
        from natural_speech import preview_script

        try:
            selected_text = self.script.get("sel.first", "sel.last").strip()
        except tk.TclError:
            selected_text = ""
        sample = preview_script(selected_text or self.script.get("1.0", "end-1c"))
        sample = sample or "Oh, that is wonderful news! Take your time, and tell me what happened. We will work it out together."
        render = self._prepare_voiceover(sample)
        if render is None:
            return
        output = get_app_data_dir() / 'voice-previews' / 'sample.wav'
        self._stop_audio()
        self._auto_play_preview = True
        self._run(lambda progress: render(output, progress, overwrite=True))

    def _choose_voice(self):
        name = filedialog.askopenfilename(parent=self, title="Select Piper voice", filetypes=[("Piper voice", "*.onnx")])
        if name:
            if not Path(name + ".json").is_file():
                self.status.set("The voice needs its matching .onnx.json file in the same folder.")
                return
            custom = Path(name).absolute()
            installed_label = next((label for label, path in self._voices.items() if path == custom), None)
            if installed_label:
                self._remember_voice(installed_label)
                return
            self._preferred_voice = ("custom", str(custom))
            self._refresh_voices()
            self._save_speech_preferences()

    def _load_script(self):
        name = filedialog.askopenfilename(parent=self, title="Read script from document", filetypes=[("Documents", " ".join(f"*{e}" for e in sorted(SUPPORTED_DOCUMENT_EXTENSIONS)))])
        if name:
            def work(progress):
                text = to_plain_text(Path(name), self._cancel.is_set)
                self._bridge.post(lambda: self._set_script(text))
                return None
            self._run(work)

    def _save_script(self):
        text = self.script.get("1.0", "end-1c")
        if not text.strip():
            self.status.set("Write or load a script first.")
            return
        name = filedialog.asksaveasfilename(
            parent=self, title="Save voiceover script", initialdir=self.output.get(),
            initialfile="script.txt", defaultextension=".txt",
            filetypes=[("Text file", "*.txt")], confirmoverwrite=True,
        )
        if not name:
            return
        destination = Path(name)
        confirmed_extension = bool(destination.suffix)
        if not destination.suffix:
            destination = destination.with_suffix(".txt")
        if destination.suffix.lower() != ".txt":
            self.status.set("Choose a filename ending in .txt.")
            return

        def work(_progress):
            check_cancel(self._cancel.is_set)
            with StagedOutput(destination, overwrite=confirmed_extension) as stage:
                stage.path.write_bytes(text.encode("utf-8"))
                check_cancel(self._cancel.is_set)
            return stage.output

        self._run(work, describe_result=lambda output: f"Script saved: {output.name}")

    def _set_script(self, text):
        self.script.delete("1.0", "end")
        self.script.insert("1.0", text)

    def _speak(self):
        self._auto_play_preview = False
        text = self.script.get("1.0", "end-1c")
        if not text.strip():
            self.status.set("Write or load a script first.")
            return
        fmt = self.voice_export_format.get()
        extension = ENCODERS[fmt][0]
        if fmt == "MP3" and not get_ffmpeg_path():
            self.status.set("MP3 export needs FFmpeg. Choose WAV or install FFmpeg.")
            return
        output = filedialog.asksaveasfilename(
            parent=self, title="Save voiceover", initialdir=self.output.get(),
            initialfile="voiceover" + extension, defaultextension=extension, filetypes=[(fmt + " audio", "*" + extension)],
        )
        if not output:
            return
        destination = Path(output)
        if not destination.suffix:
            destination = destination.with_suffix(extension)
        if destination.suffix.lower() != extension:
            self.status.set(f"Choose a filename ending in {extension}.")
            return
        render = self._prepare_voiceover(text)
        if render is None:
            return
        self._stop_audio()

        def work(progress):
            if fmt == "WAV":
                return render(destination, progress)
            with TemporaryDirectory(prefix="shadow-voiceover-") as folder:
                source = render(Path(folder) / "voiceover.wav", progress)
                progress("Encoding MP3…")
                return process_audio(source, destination, "MP3", normalize=False, cancel_check=self._cancel.is_set)

        self._run(work)

    def _audio_tools(self, tab):
        self._copy(tab, "Prepare voiceovers, podcasts, and video soundtracks: normalize loudness, reduce steady background "
                   "noise, trim a segment, and export delivery formats. Original files are kept.")
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=12)
        ctk.CTkEntry(row, textvariable=self.audio_source).pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._button(row, "Choose media", self._choose_audio).pack(side="left")
        ctk.CTkOptionMenu(tab, variable=self.audio_format, values=list(ENCODERS)).pack(anchor="w", padx=14, pady=8)
        ctk.CTkCheckBox(tab, text="Normalize loudness for spoken content", variable=self.audio_normalize).pack(anchor="w", padx=14, pady=8)
        ctk.CTkCheckBox(tab, text="Reduce rumble and steady background noise", variable=self.audio_denoise).pack(anchor="w", padx=14, pady=8)
        trim = ctk.CTkFrame(tab, fg_color="transparent")
        trim.pack(fill="x", padx=14, pady=12)
        ctk.CTkLabel(trim, text="Start (seconds)").pack(side="left", padx=(0, 8))
        ctk.CTkEntry(trim, textvariable=self.audio_start, width=85).pack(side="left")
        ctk.CTkLabel(trim, text="Duration (empty = rest)").pack(side="left", padx=12)
        ctk.CTkEntry(trim, textvariable=self.audio_duration, width=85).pack(side="left")
        self._button(tab, "Process audio", self._process_audio).pack(anchor="w", padx=14, pady=12)
        self._copy(tab, "Noise reduction works best on consistent hum or hiss. Listen to the output before delivery; "
                   "strong noise and overlapping voices cannot always be cleaned completely.")

    def _choose_audio(self):
        extensions = SUPPORTED_AUDIO_EXTENSIONS | SUPPORTED_VIDEO_EXTENSIONS
        name = filedialog.askopenfilename(parent=self, title="Choose audio or video", filetypes=[("Media", " ".join(f"*{e}" for e in sorted(extensions)))])
        if name:
            self.audio_source.set(name)

    def _process_audio(self):
        try:
            start = float(self.audio_start.get())
            duration = float(self.audio_duration.get()) if self.audio_duration.get().strip() else None
        except ValueError:
            self.status.set("Enter start and duration as seconds.")
            return
        source, fmt = Path(self.audio_source.get()), self.audio_format.get()
        normalize, denoise = self.audio_normalize.get(), self.audio_denoise.get()
        ext = ENCODERS[fmt][0]
        output = filedialog.asksaveasfilename(parent=self, title="Save processed audio", initialdir=self.output.get(), initialfile="audio-master" + ext, defaultextension=ext, filetypes=[(fmt, "*" + ext)])
        if output:
            self._run(lambda progress: process_audio(source, Path(output), fmt, normalize, denoise, start, duration,
                                                    cancel_check=self._cancel.is_set))

    def _engines(self, tab):
        self._copy(tab, "Engine readiness")
        self.engine_status = ctk.CTkTextbox(tab, height=230, wrap="word")
        self.engine_status.pack(fill="x", padx=14, pady=12)
        self._button(tab, "Refresh engines", self._refresh_engines).pack(anchor="w", padx=14, pady=8)
        self._button(tab, "Test image scaling GPU", self._probe_image_gpu, width=180).pack(anchor="w", padx=14, pady=8)
        self._button(tab, "Check local AI", self._check_local_ai).pack(anchor="w", padx=14, pady=8)
        self._copy(tab, "Download missing optional engines and models in Preferences → Extra features.")
        self._refresh_engines()

    def _probe_image_gpu(self):
        from image_exports import cuda_scaling_ready

        status = ""
        def work(progress):
            nonlocal status
            progress("Testing CUDA image scaling…")
            status = ("CUDA image scaling is ready." if cuda_scaling_ready(self._cancel.is_set)
                      else "CUDA image scaling is unavailable. Upscaling uses the CPU.")
        self._run(work, describe_result=lambda _: status)

    def _check_local_ai(self):
        from local_ai_text import list_local_models

        models = []

        def work(progress):
            progress("Checking local-only Ollama…")
            models.extend(list_local_models(self._cancel.is_set))

        self._run(work, describe_result=lambda _: "Local Ollama models: " + ", ".join(models[:3]) if models
                  else "Ollama is ready. Download a local text model to use AI text tools.")

    def _refresh_engines(self):
        from studio_readiness import speech_readiness
        def available(name):
            return importlib.util.find_spec(name) is not None
        entries = [
            ("Office engine", find_libreoffice() or "Download Office conversion in Preferences → Extra features"),
            ("FFmpeg", get_ffmpeg_path() or "Missing"),
            ("PDF page viewer", "Ready" if available("pypdfium2") else "Missing package pypdfium2"),
            ("Transcription engine", "Ready" if available("faster_whisper") else "Missing package faster-whisper"),
            ("English transcription model", "Ready" if (default_whisper_model() / "model.bin").is_file() else "Missing — run setup_studio.ps1"),
            ("Speech synthesis engine", speech_readiness()),
            ("Voice models", ", ".join(p.stem for p in available_voices()) or "Missing — run setup_studio.ps1"),
        ]
        from ocr_engine import available_ocr_languages
        from translation_engine import installed_pairs
        from speech_engine import diarization_models
        from audio_tools import voice_isolation_model
        from print_tools import ghostscript_path
        entries.extend([
            ("OCR scripts", ", ".join(available_ocr_languages()) if available("rapidocr") else "Missing rapidocr"),
            ("Translation pairs", ", ".join(f"{a}-{b}" for a, b in installed_pairs()) or "Install pairs in More Tools > Models"),
            ("Speaker labels", "Ready" if all(p.is_file() for p in diarization_models()) else "Install speaker models"),
            ("Voice isolation", "Ready" if voice_isolation_model().is_file() else "Install isolation model"),
            ("Print engine", ghostscript_path() or "Missing Ghostscript"),
            ("Local AI text", "Enable Local AI in Shadow to set up a local runtime and model."),
        ])
        self.engine_status.configure(state="normal")
        self.engine_status.delete("1.0", "end")
        self.engine_status.insert("1.0", "\n\n".join(f"{name}: {value}" for name, value in entries))
        self.engine_status.configure(state="disabled")

    def _browse_output(self):
        name = filedialog.askdirectory(parent=self, title="Output folder")
        if name:
            self.output.set(name)

    def _open_output(self):
        if self._last_output:
            open_file_or_folder(self._last_output if self._last_output.is_dir() else self._last_output.parent)

    def _run(self, work, describe_result=None):
        if self._busy:
            return
        self._busy = True
        self._cancel.clear()
        for action in self._actions:
            action.configure(state="disabled")
        self.cancel.configure(state="normal")
        self.status.set("Processing…")
        def progress(message):
            self._bridge.post(lambda: self.status.set(message))
        def worker():
            try:
                result = work(progress)
                message = describe_result(result) if describe_result else None
                self._bridge.post(lambda: self._finish(result, None, message))
            except StudioCancelled:
                self._bridge.post(lambda: self._finish(None, "Cancelled"))
            except Exception as exc:
                message = str(exc)
                self._bridge.post(lambda: self._finish(None, message))
        threading.Thread(target=worker, daemon=True).start()

    def _finish(self, output, error, message=None):
        autoplay, self._auto_play_preview = self._auto_play_preview, False
        self._busy = False
        for action in self._actions:
            action.configure(state="normal")
        if "Models" in self.panels:
            self.panels["Models"].refresh()
        self.cancel.configure(state="disabled")
        if error:
            self.status.set(error)
        else:
            self.status.set(message or (f"Completed: {output.name}" if output else "Completed"))
            if output:
                self._last_output = output
                self.open_output.configure(state="normal")
                if output.suffix.lower() == ".wav":
                    from audio_preview import wav_info
                    info = wav_info(output)
                    self._load_playback_output(output, info["duration"])
                    message = f"{output.name} · {info['duration']:.1f}s audio ready · choose output and press Play"
                    if info['peak'] < 0.001: message = "This audio is silent or very quiet. Try another voice."
                    self.audio_preview_status.set(message)
                    if autoplay and info['peak'] >= .001:self._play_audio()
                elif output.suffix.lower() == ".mp3":
                    from audio_preview import audio_duration
                    self._load_playback_output(output, audio_duration(output))
                    self.audio_preview_status.set(f"{output.name} · audio ready · choose output and press Play")

    def destroy(self):
        self._player.stop()
        self._cancel.set()
        server = getattr(self, "_automation_server", None)
        if server:
            server.stop()
        self._bridge.close()
        cancel_widget_callbacks(self)
        super().destroy()
