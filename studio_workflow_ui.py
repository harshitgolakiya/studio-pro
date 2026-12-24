"""Forms for advanced tools and explicit local model management."""
from pathlib import Path
import json
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from design_system import ACCENT, ACCENT_HOVER, ACCENT_TEXT_DARK, ACCENT_TEXT_LIGHT, BORDER, ELEVATED_DARK, ELEVATED_LIGHT, MUTED, style_dialog
from studio_actions import run_action
from studio_workflows import WORKFLOWS
from utils import format_file_size


class WorkflowPanel:
    def __init__(self, dialog, parent):
        self.dialog = dialog
        self.sources = []
        self.variables = {}
        self.translation_choice = None
        self.preview_paths = None
        self.group = tk.StringVar(master=parent, value="PDF")
        self.action = tk.StringVar(master=parent)
        row = ctk.CTkFrame(parent, fg_color="transparent")
        self.selectors = row
        row.pack(fill="x", padx=12, pady=8)
        ctk.CTkOptionMenu(row, variable=self.group, values=list(dict.fromkeys(d[0] for d in WORKFLOWS.values())), command=self.change_group).pack(side="left", padx=(0, 12))
        self.menu = ctk.CTkOptionMenu(row, variable=self.action, width=300, command=self.change_action)
        self.menu.pack(side="left")
        self.body = ctk.CTkScrollableFrame(parent)
        self.body.pack(fill="both", expand=True, padx=12)
        self.inputs = ctk.CTkLabel(self.body, text="No inputs selected", wraplength=650, anchor="w")
        self.inputs.pack(fill="x", padx=10, pady=5)
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", pady=5)
        dialog._button(row, "Choose files", self.choose_files).pack(side="left", padx=10)
        dialog._button(row, "Choose folder", self.choose_folder).pack(side="left")
        self.fields = ctk.CTkFrame(self.body, fg_color="transparent")
        self.fields.pack(fill="x")
        actions = ctk.CTkFrame(self.body, fg_color="transparent")
        actions.pack(fill="x", padx=10, pady=10)
        dialog._button(actions, "Run action", self.run).pack(side="left", padx=(0, 8))
        self.preflight_button = dialog._button(actions, "Check batch", lambda: self.run(preflight=True))
        self.compare_button = dialog._button(actions, "Compare first result", self.compare_image)
        self.report = ctk.CTkTextbox(self.body, height=160)
        self.report.pack(fill="x", padx=10, pady=8)
        self.report.configure(state="disabled")
        self.change_group("PDF")

    def change_group(self, group):
        values = [d[1] for d in WORKFLOWS.values() if d[0] == group]
        self.menu.configure(values=values)
        self.action.set(values[0])
        self.change_action(values[0])

    def select_tool(self, action, sources):
        group, label, _ = WORKFLOWS[action]
        self.group.set(group)
        self.action.set(label)
        self.change_action(label)
        self.selectors.pack_forget()
        self.sources = list(sources)
        self.inputs.configure(text="\n".join(str(p) for p in sources) or "Choose inputs for this tool")

    def change_action(self, label):
        for child in self.fields.winfo_children():
            child.destroy()
        self.variables = {}
        self.translation_choice = None
        self.preview_paths = None
        action = next(k for k, d in WORKFLOWS.items() if d[1] == label)
        self.preflight_button.pack_forget()
        self.compare_button.pack_forget()
        if action in {"image-upscale", "image-responsive"}:
            self.preflight_button.pack(side="left", padx=(0, 8))
        if action in {"image-upscale", "image-restore", "image-background"}:
            self.compare_button.pack(side="left")
        notes = {
            "image-background": "Auto uses BiRefNet when installed. Clean edge colors reduces background tint around soft edges. Use Compare first result to check the cutout on light and dark backgrounds.",
            "image-restore": "Natural blends the AI result with the source image to soften changes to texture and lettering. Full uses the model output as-is. Use 1× to keep the original size.",
            "image-contact-sheet": "Place the selected images on numbered pages, in the order listed, so a client can choose by number.",
            "video-captions": "Saves an MP4 with the captions drawn into the picture. With no file chosen, Shadow uses an SRT or VTT with the same name beside the video, or transcribes the speech and saves that transcript too. To fix wording, edit the transcript and run this again with it selected.",
            "ai-clean-text": "Clean up TXT, Markdown, SRT, or VTT files. Subtitle timings and speaker labels are carried into the new file. First-time setup is available in Local AI.",
            "ai-summarize-text": "Pick key passages from a TXT, Markdown, SRT, or VTT file and save them as a Markdown summary. Subtitle excerpts include their source timestamps.",
            "pdf-redact": "Redacted pages are flattened. Regions use PDF points from the top-left: [page,left,top,right,bottom].",
            "pdf-identity": "Creates a self-signed identity. Readers will show it as untrusted unless the recipient trusts the certificate. No input is required.",
            "print-import": "EPS and PostScript AI use Ghostscript. PDF-compatible AI preserves its PDF pages. INDD uses installed InDesign or a matching PDF sidecar; export PDF from InDesign for reliable layout.",
            "print-cmyk": "PDF delivery converts through Ghostscript; images use the selected ICC press profile. Inspect the result before print delivery.",
        }
        if action in notes:
            self.dialog._copy(self.fields, notes[action])
        if action in {"subtitle-translate", "text-translate"}:
            from model_catalog import LANGUAGE_NAMES
            from translation_engine import available_routes
            routes = {f"{LANGUAGE_NAMES.get(source, source)} → {LANGUAGE_NAMES.get(target, target)}": (source, target)
                      for source, target in available_routes()}
            if routes:
                row = ctk.CTkFrame(self.fields, fg_color="transparent")
                row.pack(fill="x", padx=10, pady=5)
                ctk.CTkLabel(row, text="Translation direction").pack(anchor="w")
                choice = tk.StringVar(master=row, value=next(iter(routes)))
                ctk.CTkOptionMenu(row, variable=choice, values=list(routes), width=300).pack(anchor="w")
                self.translation_choice = (choice, routes)
            else:
                self.dialog._copy(self.fields, "Download a language direction in Preferences → Extra features.")
        for field in WORKFLOWS[action][2]:
            if field.key == "plan_only":
                continue
            if action in {"subtitle-translate", "text-translate"} and field.key in {"source_language", "target_language"}:
                continue
            row = ctk.CTkFrame(self.fields, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=5)
            if field.kind == "bool":
                variable = tk.BooleanVar(master=row, value=field.default)
                ctk.CTkCheckBox(row, text=field.label, variable=variable).pack(anchor="w")
            else:
                ctk.CTkLabel(row, text=field.label, anchor="w", wraplength=600).pack(fill="x")
                variable = tk.StringVar(master=row, value=str(field.default))
                if field.kind in {"json", "lines"}:
                    widget = ctk.CTkTextbox(row, height=70)
                    widget.pack(fill="x")
                    widget.insert("1.0", str(field.default))
                    variable = widget
                elif field.kind == "ollama_model":
                    variable.set("Auto")
                    menu = ctk.CTkOptionMenu(row, variable=variable, values=["Auto"], width=240)
                    menu.pack(side="left", padx=(0, 8))
                    ctk.CTkButton(row, text="Refresh models", width=110,
                                  command=lambda m=menu, v=variable: self.refresh_local_models(m, v)).pack(side="left")
                elif field.choices:
                    ctk.CTkOptionMenu(row, variable=variable, values=list(field.choices), width=260).pack(anchor="w")
                else:
                    ctk.CTkEntry(row, textvariable=variable, show="*" if field.kind == "password" else "").pack(side="left", fill="x", expand=True)
                    if field.kind in {"file", "folder"}:
                        ctk.CTkButton(row, text="Browse", width=85,
                                      command=lambda v=variable, kind=field.kind: self.browse(v, kind)).pack(side="right", padx=5)
            self.variables[field.key] = variable

    def refresh_local_models(self, menu, selection):
        from local_ai_text import list_local_models

        count = 0

        def work(progress):
            nonlocal count
            progress("Checking Ollama for local text models…")
            models = list_local_models(self.dialog._cancel.is_set)
            count = len(models)

            def update():
                if menu.winfo_exists():
                    menu.configure(values=["Auto", *models])
                    if selection.get() not in models:
                        selection.set("Auto")

            self.dialog._bridge.post(update)

        self.dialog._run(work, describe_result=lambda _: f"Found {count} local text model(s)." if count else "Download a local text model in Ollama, then refresh.")

    def browse(self, variable, kind):
        value = filedialog.askdirectory(parent=self.dialog) if kind == "folder" else filedialog.askopenfilename(parent=self.dialog)
        if value:
            variable.set(value)

    def choose_files(self):
        names = filedialog.askopenfilenames(parent=self.dialog)
        if names:
            self.sources = [Path(p) for p in names]
            self.inputs.configure(text="\n".join(str(p) for p in self.sources))

    def choose_folder(self):
        name = filedialog.askdirectory(parent=self.dialog)
        if name:
            self.sources = [Path(name)]
            self.inputs.configure(text=name)

    def show_report(self, result, action):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        if result.ok and action == "image-background":
            count = len(result.outputs)
            edge_cleanup = "On" if result.details["edge_color_cleanup"] else "Off"
            lines = [f"Saved {count} transparent {'PNG' if count == 1 else 'PNGs'}",
                     f"Model · {result.details['model']}", f"Processing · {result.details['backend']}",
                     f"Edge color cleanup · {edge_cleanup}", "", *(str(path) for path in result.outputs)]
            self.report.insert("1.0", "\n".join(lines))
        else:
            self.report.insert("1.0", json.dumps({"ok": result.ok, "outputs": [str(p) for p in result.outputs], **result.details}, indent=2, ensure_ascii=False, default=str))
        self.report.configure(state="disabled")

    def compare_image(self):
        if not self.preview_paths:
            self.dialog.status.set("Process an image to compare the first output.")
            return
        from converter import ConversionResult
        from preview_modal import ImagePreviewDialog
        source, output, label = self.preview_paths
        if source.is_file() and output.is_file():
            result = ConversionResult(source, output, source.stat().st_size, output.stat().st_size, "", "Completed")
            ImagePreviewDialog(self.dialog, source, result, native_output=True, output_label=label, cutout_preview=label == "CUTOUT")

    def run(self, *, preflight=False):
        action = next(k for k, d in WORKFLOWS.items() if d[1] == self.action.get())
        options = {k: v.get("1.0", "end-1c") if isinstance(v, ctk.CTkTextbox) else v.get() for k, v in self.variables.items()}
        if action in {"ai-clean-text", "ai-summarize-text"} and options.get("model") == "Auto":
            options["model"] = ""
        if action in {"subtitle-translate", "text-translate"}:
            if self.translation_choice is None:
                self.dialog.status.set("Download a language direction in Preferences → Extra features.")
                return
            choice, routes = self.translation_choice
            options["source_language"], options["target_language"] = routes[choice.get()]
        sources, output = list(self.sources), Path(self.dialog.output.get())
        if action in {"image-upscale", "image-responsive"}:
            options["plan_only"] = preflight
        def work(progress):
            result = run_action(action, sources, output, options=options,
                                cancel_check=self.dialog._cancel.is_set, progress=progress)
            def show():
                self.show_report(result, action)
                if action in {"image-upscale", "image-restore", "image-background"} and result.outputs:
                    labels = {"image-upscale": "UPSCALED", "image-restore": "RESTORED", "image-background": "CUTOUT"}
                    self.preview_paths = sources[0], result.outputs[0], labels[action]
            self.dialog._bridge.post(show)
            if not result.ok:
                raise RuntimeError("The checks found problems. See the report and saved JSON for details.")
            return result.outputs[0] if result.outputs else None
        if preflight:
            self.dialog._run(work, describe_result=lambda _: "Preflight ready. Review the report before running the batch.")
        else:
            self.dialog._run(work)


class ModelsPanel:
    def __init__(self, dialog, parent):
        self.dialog = dialog
        self.parent = parent
        self.cards = {}
        self.sections = []
        self.active_key = None
        self.download_status = None
        self.download_fraction = None
        self.download_bars = {}
        self.columns = 0
        self.wrap_width = 0
        self.visible_keys = set()
        self.sizes = {}
        self.feature_key = None

    def show(self, feature_key=None):
        if not self.cards:
            self.build()
        if self.feature_key and not feature_key:
            self.removable_only.set(False)
        self.feature_key = feature_key
        if feature_key:
            self.removable_filter.pack_forget()
            self.show_all.pack(anchor="w")
        else:
            self.show_all.pack_forget()
            self.removable_filter.pack(anchor="w")
        self.refresh()

    def build(self):
        from feature_files import transferable
        from image_exports import RESTORATION_GPU_PROVIDERS, restoration_gpu_provider
        from model_catalog import KIND_LABELS, catalog

        dialog = self.dialog
        toolbar = ctk.CTkFrame(self.parent, fg_color="transparent")
        toolbar.pack(fill="x", padx=14, pady=(12, 8))
        self.storage_summary = ctk.CTkLabel(toolbar, text="", anchor="w", justify="left", wraplength=380,
                                            font=ctk.CTkFont(size=13, weight="bold"))
        self.storage_summary.pack(side="left", fill="x", expand=True, padx=(0, 8))
        dialog._button(toolbar, "Install from file…", self.import_file, width=128).pack(side="right")
        dialog._button(toolbar, "Local AI setup", lambda: dialog._master._file_workspace.nav_buttons['Local AI'].invoke(),
                       width=110).pack(side="right", padx=(0, 8))
        ctk.CTkLabel(self.parent, text="Download the models you need. They run offline once installed.",
                     text_color=MUTED, anchor="w").pack(fill="x", padx=14, pady=(0, 8))
        filter_row = ctk.CTkFrame(self.parent, fg_color="transparent")
        filter_row.pack(fill="x", padx=14, pady=(0, 4))
        self.removable_only = tk.BooleanVar(master=filter_row, value=False)
        self.removable_filter = ctk.CTkCheckBox(filter_row, text="Show only removable features",
                                               variable=self.removable_only, command=self.refresh)
        self.show_all = dialog._button(filter_row, "Show all extra features", self.show, width=154)
        scroll = ctk.CTkScrollableFrame(self.parent, fg_color="transparent", corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=(10, 4), pady=(0, 4))
        self.empty = ctk.CTkLabel(scroll, text="No removable features installed.")
        entries = catalog()
        has_ollama_speech = any(entry.kind == "speech-ai" for entry in entries)
        by_kind = {}
        for entry in entries:
            kind = "speech-ai" if not has_ollama_speech and entry.key == "voice-kokoro-v1" else entry.kind
            by_kind.setdefault(kind, []).append(entry)
        acceleration = RESTORATION_GPU_PROVIDERS.get(restoration_gpu_provider())
        order = ["speech-ai", "image-ai", *(kind for kind in KIND_LABELS if kind not in {"speech-ai", "image-ai", "translation"}), "translation"]
        for kind in order:
            items = by_kind.get(kind)
            if not items:
                continue
            group = ctk.CTkFrame(scroll, fg_color="transparent")
            ctk.CTkLabel(group, text=KIND_LABELS[kind], font=ctk.CTkFont(size=16, weight="bold"),
                         anchor="w").pack(fill="x", padx=6, pady=(12, 4))
            section = ctk.CTkFrame(group, fg_color="transparent")
            section.pack(fill="x", padx=(0, 4), pady=(0, 4))
            self.sections.append((group, section, items))
            for entry in items:
                tile = ctk.CTkFrame(section, fg_color=(ELEVATED_LIGHT, ELEVATED_DARK), border_color=BORDER,
                                    border_width=1, corner_radius=12)
                tile.grid_columnconfigure(0, weight=1)
                tile.grid_rowconfigure(2, weight=1)
                label = ctk.CTkLabel(tile, text=entry.label, font=ctk.CTkFont(size=14, weight="bold"),
                                     justify="left", anchor="w", height=20)
                label.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(12, 0))
                details = [entry.language] if entry.language and entry.language != entry.label else []
                if entry.key == "image-restore" and acceleration:
                    details.append(f"Processing · {acceleration} option, CPU fallback")
                elif entry.kind not in {"office", "color", "speech-ai"}:
                    details.append("Processing · CPU")
                description = ctk.CTkLabel(tile, text="\n".join(details),
                                           text_color=MUTED, font=ctk.CTkFont(size=11), justify="left", anchor="w", height=16)
                if details:
                    description.grid(row=1, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 0))
                status = ctk.CTkLabel(tile, text="", text_color=MUTED, font=ctk.CTkFont(size=11), justify="left", anchor="w", height=18)
                status.grid(row=2, column=0, columnspan=2, sticky="sw", padx=14, pady=(10, 0))
                bar = ctk.CTkProgressBar(tile, height=6, progress_color=ACCENT)
                bar.grid(row=3, column=0, columnspan=2, sticky="ew", padx=14, pady=(5, 0))
                bar.grid_remove()
                self.download_bars[entry.key] = bar
                button = dialog._button(tile, "Download", lambda item=entry: self.install(item), width=82)
                button.grid(row=4, column=1, sticky="se", padx=(4, 12), pady=(6, 10))
                if transferable(entry):
                    save = dialog._button(tile, "Save file…", lambda item=entry: self.choose_save(item), width=74)
                    save.configure(fg_color="transparent", hover_color=BORDER, text_color=(ACCENT_TEXT_LIGHT, ACCENT_TEXT_DARK))
                    save.grid(row=4, column=0, sticky="w", padx=(12, 0), pady=(6, 10))
                self.cards[entry.key] = (entry, tile, label, description, status, button)
        self.parent.bind("<Configure>", self.layout, add="+")
        self.layout()

    def layout(self, _event=None, *, force=False):
        width = round(self.parent.winfo_width() / self.parent._get_widget_scaling())
        columns = 3 if width >= 940 else 2 if width >= 590 else 1
        wrap_width = max(160, (width - 44) // columns - 44)
        if force or columns != self.columns:
            self.columns = columns
            for group, section, entries in self.sections:
                visible = [entry for entry in entries if entry.key in self.visible_keys]
                if force:
                    group.pack_forget()
                    if visible:
                        group.pack(fill="x")
                    for entry in entries:
                        self.cards[entry.key][1].grid_remove()
                for column in range(3):
                    section.grid_columnconfigure(column, weight=int(column < columns), uniform="models" if column < columns else "")
                for index, entry in enumerate(visible):
                    self.cards[entry.key][1].grid(row=index // columns, column=index % columns,
                                                  padx=5, pady=5, sticky="nsew")
        if abs(wrap_width - self.wrap_width) >= 8:
            self.wrap_width = wrap_width
            for _, _, label, description, status, _ in self.cards.values():
                label.configure(wraplength=wrap_width)
                description.configure(wraplength=wrap_width)
                status.configure(wraplength=wrap_width)

    def refresh(self):
        from model_catalog import is_bundled, is_installed, installed_bytes

        if not self.dialog._busy:
            self.active_key = None
            self.download_status = None
            self.download_fraction = None
        if not self.cards:
            return
        included_bytes = 0
        self.sizes.clear()
        for entry, _, _, _, status, button in self.cards.values():
            installed = is_installed(entry)
            bundled = installed and is_bundled(entry)
            download = f"Download · about {entry.size_mb} MB"
            if entry.kind == "speech-ai" and not installed:
                from ollama_speech import download_description, speech_model

                download = download_description(speech_model())
            availability = download
            if installed:
                size = installed_bytes(entry)
                if bundled:
                    included_bytes += size
                    availability = "Available on this computer" if entry.kind == "office" else f"Included · {format_file_size(size)}"
                else:
                    self.sizes[entry.key] = size
                    availability = f"Installed · {format_file_size(size)}\n{download}"
            if entry.key == self.active_key:
                availability = self.download_status or ("Removing…" if installed else "Downloading…")
            status.configure(text=availability)
            bar = self.download_bars[entry.key]
            if entry.key == self.active_key and self.download_status is not None:
                self._show_download_bar(bar)
            else:
                bar.stop()
                bar.configure(mode="determinate")
                bar.grid_remove()
            if bundled:
                button.grid_remove()
                continue
            button.grid()
            command = self.remove if installed else self.install
            button.configure(text="Remove" if installed else "Download", command=lambda item=entry, action=command: action(item),
                             fg_color="transparent" if installed else ACCENT, hover_color=BORDER if installed else ACCENT_HOVER,
                             text_color=(ACCENT_TEXT_LIGHT, ACCENT_TEXT_DARK) if installed else "#FFFFFF",
                             state="disabled" if self.dialog._busy else "normal")
        removable = format_file_size(sum(self.sizes.values()))
        included = format_file_size(included_bytes)
        self.storage_summary.configure(text=f"Removable features · {removable}\nIncluded features · {included}")
        if self.feature_key:
            visible = {self.feature_key}
        else:
            visible = set(self.sizes if self.removable_only.get() else self.cards)
        if self.download_status is not None:
            visible.add(self.active_key)
        if visible != self.visible_keys:
            self.visible_keys = visible
            self.layout(force=True)
        if visible:
            self.empty.pack_forget()
        else:
            self.empty.pack(anchor="w", padx=12, pady=12)

    def _show_download_bar(self, bar):
        if self.download_fraction is None:
            if bar.cget("mode") != "indeterminate":
                bar.configure(mode="indeterminate")
                bar.start()
        else:
            if bar.cget("mode") != "determinate":
                bar.stop()
                bar.configure(mode="determinate")
            bar.set(self.download_fraction)
        bar.grid()

    def _report_download(self, key, message, fraction=None):
        if key != self.active_key or not self.dialog._busy:
            return
        self.download_status = message
        self.download_fraction = fraction
        self.cards[key][4].configure(text=message)
        self._show_download_bar(self.download_bars[key])

    def install(self, entry):
        from model_catalog import install

        if self.dialog._busy:
            return
        self.active_key = entry.key
        self.download_status = "Preparing download…"

        def work(progress):
            def report(message, fraction=None):
                progress(message)
                self.dialog._bridge.post(lambda: self._report_download(entry.key, message, fraction))

            def transfer(label, received, total):
                size = format_file_size(received)
                if total > 0:
                    fraction = max(0.0, min(received / total, 1.0))
                    percent = min(received * 100 // total, 100)
                    report(f"{label}…\n{size} of {format_file_size(total)} · {percent}%", fraction)
                else:
                    report(f"{label}…\n{size} downloaded")

            return install(entry, report, self.dialog._cancel.is_set, download_progress=transfer)

        self.dialog._run(work, describe_result=lambda _: f"Installed {entry.label}. Available offline.")
        if self.dialog._busy:
            self.dialog.status.set(f"Preparing to download {entry.label}…")
        self.refresh()

    def remove(self, entry):
        from model_catalog import remove

        size = format_file_size(self.sizes.get(entry.key))
        if self.dialog._busy or not messagebox.askyesno("Remove feature", f"Remove {entry.label} to free {size}?", parent=self.dialog):
            return
        self.active_key = entry.key
        def work(progress):
            remove(entry)
        self.dialog._run(work)
        self.refresh()

    def import_file(self):
        from feature_files import install_feature_file

        if self.dialog._busy:
            return
        name = filedialog.askopenfilename(parent=self.dialog, title="Install an Extra feature",
                                          filetypes=[("Shadow feature downloads", ("*.onnx", "*.msi", "*.dmg")), ("All files", "*")])
        if not name:
            return
        installed_label = ""

        def work(progress):
            nonlocal installed_label
            entry, folder = install_feature_file(Path(name), progress=progress, cancel_check=self.dialog._cancel.is_set)
            installed_label = entry.label
            return folder

        self.dialog._run(work, describe_result=lambda _: f"{installed_label} is ready for offline use.")

    def choose_save(self, entry):
        if self.dialog._busy:
            return
        if entry.kind != "office":
            self.save_file(entry)
            return

        from office_pack import office_downloads
        from ui_dispatch import set_dialog_owner

        owner = self.dialog.winfo_toplevel()
        chooser = ctk.CTkToplevel(owner)
        chooser.title("Save LibreOffice for another computer")
        chooser.resizable(False, False)
        style_dialog(chooser, owner)
        set_dialog_owner(chooser, owner)
        ctk.CTkLabel(chooser, text="Which computer will install this file?").pack(anchor="w", padx=18, pady=(14, 8))

        def select(release):
            chooser.destroy()
            self.save_file(entry, office=release)

        for release in office_downloads():
            ctk.CTkButton(chooser, text=f"{release.architecture} · about {release.size_mb} MB",
                          command=lambda item=release: select(item)).pack(fill="x", padx=18, pady=(0, 8))
        chooser.grab_set()

    def save_file(self, entry, *, office=None):
        from feature_files import save_feature_file

        filename = office.filename if office else entry.files[0][1]
        extension = Path(filename).suffix
        name = filedialog.asksaveasfilename(parent=self.dialog, title="Save feature download",
                                            initialfile=filename, defaultextension=extension,
                                            filetypes=[("Feature file", "*" + extension)])
        if not name:
            return

        def work(progress):
            return save_feature_file(entry, Path(name), office=office, progress=progress,
                                     cancel_check=self.dialog._cancel.is_set)

        self.dialog._run(work, describe_result=lambda path: f"Saved {path.name}. Open it with Install from file on the other computer.")
