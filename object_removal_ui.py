"""Paint an object mask directly over the source image."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk
from PIL import Image, ImageOps, ImageTk

from design_system import ACCENT, BACKGROUND_DARK
from image_exports import _source_size, _valid_size
from image_inpaint import remove_objects
from visual_pages import fitted_rect, normalized_point


class ObjectRemovalPanel:
    def __init__(self, studio, parent):
        self.studio = studio
        self.source = None
        self.revision = None
        self.result = None
        self.thumbnail = None
        self.photo = None
        self.rect = None
        self.strokes = []
        self.current = None
        self.brush = tk.IntVar(master=parent, value=4)

        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        controls = ctk.CTkFrame(parent, fg_color="transparent")
        controls.grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        studio._button(controls, "Choose image", self.choose).pack(side="left", padx=(0, 8))
        self.filename = ctk.CTkLabel(controls, text="Paint over the object you want to remove", anchor="w")
        self.filename.pack(side="left", fill="x", expand=True)

        self.canvas = tk.Canvas(parent, height=270, bg=BACKGROUND_DARK, highlightthickness=0, cursor="crosshair")
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=12)
        self.canvas.bind("<Configure>", self.redraw)
        self.canvas.bind("<ButtonPress-1>", self.begin_stroke)
        self.canvas.bind("<B1-Motion>", self.extend_stroke)
        self.canvas.bind("<ButtonRelease-1>", self.end_stroke)

        tools = ctk.CTkFrame(parent, fg_color="transparent")
        tools.grid(row=2, column=0, sticky="ew", padx=12, pady=8)
        self.brush_label = ctk.CTkLabel(tools, text="Brush 4%", width=75, anchor="w")
        self.brush_label.pack(side="left")
        slider = ctk.CTkSlider(tools, from_=1, to=18, number_of_steps=17, variable=self.brush, width=110,
                               command=lambda size: self.brush_label.configure(text=f"Brush {round(size)}%"))
        slider.pack(side="left", padx=(0, 8))
        studio._button(tools, "Undo", self.undo, width=60).pack(side="left", padx=(0, 6))
        studio._button(tools, "Clear", self.clear, width=60).pack(side="left", padx=(0, 6))
        actions = ctk.CTkFrame(parent, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))
        studio._button(actions, "Remove painted area", self.run, width=165).pack(side="left", padx=(0, 8))
        studio._button(actions, "Compare result", self.compare, width=120).pack(side="left")

    def choose(self):
        name = filedialog.askopenfilename(parent=self.studio, title="Choose an image")
        if name:
            self.select(Path(name))

    def select(self, source):
        self.source = self.thumbnail = self.result = None
        self.clear()
        self.filename.configure(text="Paint over the object you want to remove")
        if source is None:
            return
        try:
            revision = source.stat()
            with Image.open(source) as image:
                _valid_size(_source_size(image))
                thumbnail = ImageOps.exif_transpose(image)
                thumbnail.thumbnail((1400, 950))
                thumbnail = thumbnail.convert("RGBA")
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            self.studio.status.set(str(exc))
            return
        self.source = source
        self.revision = revision.st_mtime_ns, revision.st_size
        self.thumbnail = thumbnail
        self.filename.configure(text=source.name)
        self.studio.status.set("Paint over the object you want to remove.")
        self.redraw()

    def redraw(self, _event=None):
        self.canvas.delete("all")
        self.rect = None
        self.photo = None
        if self.thumbnail is None:
            return
        self.rect = fitted_rect(self.thumbnail.size, self.canvas.winfo_width(), self.canvas.winfo_height(), padding=6)
        left, top, width, height = self.rect
        display = self.thumbnail.resize((max(1, round(width)), max(1, round(height))), Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(display, master=self.canvas)
        self.canvas.create_image(left, top, anchor="nw", image=self.photo)
        for fraction, points in self.strokes:
            self.draw_segment(fraction, points[0], points[0])
            for start, end in zip(points, points[1:]):
                self.draw_segment(fraction, start, end)

    def draw_segment(self, fraction, start, end):
        left, top, width, height = self.rect
        radius = max(1, min(width, height) * fraction / 2)
        x0, y0 = left + start[0] * width, top + start[1] * height
        x1, y1 = left + end[0] * width, top + end[1] * height
        if start == end:
            self.canvas.create_oval(x0 - radius, y0 - radius, x0 + radius, y0 + radius, fill=ACCENT, outline="", stipple="gray50")
        else:
            self.canvas.create_line(x0, y0, x1, y1, fill=ACCENT, width=2 * radius, capstyle="round", stipple="gray50")

    def begin_stroke(self, event):
        if self.rect is None or self.studio._busy:
            return
        point = normalized_point(self.rect, event.x, event.y)
        if point is not None:
            self.current = self.brush.get() / 100, [point]
            self.strokes.append(self.current)
            self.draw_segment(self.current[0], point, point)

    def extend_stroke(self, event):
        if self.current is None or self.studio._busy or self.rect is None:
            return
        point = normalized_point(self.rect, event.x, event.y)
        if point is not None:
            fraction, points = self.current
            self.draw_segment(fraction, points[-1], point)
            points.append(point)

    def end_stroke(self, _event=None):
        self.current = None

    def undo(self):
        if self.strokes:
            self.strokes.pop()
        self.end_stroke()
        self.redraw()

    def clear(self):
        self.strokes.clear()
        self.end_stroke()
        self.redraw()

    def run(self):
        if self.source is None or not self.strokes:
            self.studio.status.set("Choose an image and paint over the object first.")
            return
        if not self.studio.output.get().strip():
            self.studio.status.set("Choose an output folder.")
            return
        source, output, revision = self.source, Path(self.studio.output.get()), self.revision
        strokes = tuple((fraction, tuple(points)) for fraction, points in self.strokes)

        def work(progress):
            current = source.stat()
            if (current.st_mtime_ns, current.st_size) != revision:
                raise ValueError("The source image changed. Choose it again before painting a new mask.")
            path = remove_objects(source, output, strokes=strokes, cancel_check=self.studio._cancel.is_set, progress=progress)
            self.studio._bridge.post(lambda: setattr(self, "result", path))
            return path

        self.studio._run(work)

    def compare(self):
        if not self.source or not self.result or not self.source.is_file() or not self.result.is_file():
            self.studio.status.set("Remove an object before comparing the result.")
            return
        from converter import ConversionResult
        from preview_modal import ImagePreviewDialog

        source, result = self.source, self.result
        conversion = ConversionResult(source, result, source.stat().st_size, result.stat().st_size, "", "Completed")
        ImagePreviewDialog(self.studio, source, conversion, native_output=True, output_label="EDITED")
