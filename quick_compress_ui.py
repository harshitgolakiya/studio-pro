"""Compact image conversion controls sharing the full studio's settings."""
import customtkinter as ctk


class QuickCompressionPanel(ctk.CTkFrame):
    def __init__(self, parent, app, refresh):
        super().__init__(parent, corner_radius=12, fg_color=('#FFFFFF', '#1C1C23'),
                         border_width=1, border_color=('#E4E1EC', '#38323F'))
        self.app = app
        self.refresh_workspace = refresh
        self.advanced = False
        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self, text='Compress images', font=ctk.CTkFont(size=20, weight='bold')).grid(
            row=0, column=0, sticky='w', padx=18, pady=(14, 6))
        self.toggle = ctk.CTkButton(self, text='More settings', width=130, command=self.toggle_advanced,
                                   fg_color='#7561D4', hover_color='#8975E4', text_color='#FFFFFF')
        self.toggle.grid(row=0, column=1, padx=18, pady=(14, 6))
        self.controls = ctk.CTkFrame(self, fg_color='transparent')
        self.controls.grid(row=1, column=0, columnspan=2, sticky='w', padx=18, pady=8)
        ctk.CTkLabel(self.controls, text='Format').pack(side='left', padx=(0, 8))
        self.format = ctk.CTkOptionMenu(self.controls, variable=app.target_format,
            values=['WEBP', 'AVIF', 'JPEG', 'PNG'], command=app._select_format_from_browser, width=110,
            fg_color='#7561D4', button_color='#6652C2', button_hover_color='#8975E4')
        self.format.pack(side='left', padx=(0, 20))
        ctk.CTkLabel(self.controls, text='Quality (1–100)').pack(side='left', padx=(0, 8))
        self.quality = ctk.CTkEntry(self.controls, textvariable=app.quality_text, width=55)
        self.quality.pack(side='left', padx=(0, 16))
        self.quality.bind('<KeyRelease>', lambda _e: app._on_quality_key_release())
        self.lossless = ctk.CTkCheckBox(self.controls, text='Lossless', variable=app.lossless,
                                      command=app._lossless_changed)
        self.lossless.pack(side='left')
        self.summary = ctk.CTkLabel(self, text='', anchor='w', justify='left', wraplength=650)
        self.summary.grid(row=2, column=0, columnspan=2, sticky='ew', padx=18, pady=(0, 14))
        for variable in (app.overwrite, app.replace_source_files):
            variable.trace_add('write', lambda *_: self.sync())

    def toggle_advanced(self):
        self.advanced = not self.advanced
        self.refresh_workspace()

    def sync(self):
        app = self.app
        self.toggle.configure(text='Fewer settings' if self.advanced else 'More settings')
        if self.advanced:
            self.controls.grid_remove()
        else:
            self.controls.grid()
        fmt = app.target_format.get().upper()
        lossy = fmt in {'WEBP', 'AVIF', 'JPEG', 'HEIC', 'JXL'}
        idle = not app.conversion_running
        self.format.configure(state='normal' if idle else 'disabled')
        self.quality.configure(state='normal' if idle and lossy and not app.lossless.get() else 'disabled')
        self.lossless.configure(state='normal' if idle and fmt in {'WEBP', 'JXL'} else 'disabled')
        details = [f'Resize: max {app.max_dimension_text.get() or "none"} px, scale {app.scale_percent_text.get() or "100"}%'
                   if app.enable_resize.get() else 'Original dimensions']
        for name, label in (
            ('enable_watermark', 'Watermark'), ('grayscale', 'Grayscale'),
            ('flip_h', 'Horizontal flip'), ('flip_v', 'Vertical flip'),
            ('enable_rounded', 'Rounded corners'), ('enable_target_size', 'Target size'),
            ('protect_quality', 'Quality protection'), ('enable_quality_target', 'Quality target'),
            ('strip_metadata', 'Strip metadata'), ('preserve_metadata', 'Preserve metadata'),
            ('overwrite', 'Overwrite enabled'), ('replace_source_files', 'Delete originals enabled'),
        ):
            if getattr(app, name).get():
                details.append(label)
        for name, default, label in (
            ('rotate_angle', '0°', 'Rotation'), ('aspect_ratio', 'Original', 'Crop'),
            ('color_profile_mode', 'Preserve (Source)', 'Color profile'),
            ('bit_depth', 'Auto (Match Codec)', 'Bit depth'),
            ('hdr_tone_mapping', 'None / Direct', 'Tone mapping'),
            ('raw_white_balance', 'Camera As Shot', 'RAW white balance'),
            ('raw_exposure', '0.0', 'RAW exposure'),
            ('raw_demosaic', 'Auto (High Quality)', 'RAW demosaic'),
            ('svg_scale', '1.0x (Default)', 'SVG scale'),
            ('svg_background', 'Transparent', 'SVG background'),
            ('psd_composite_mode', 'merged', 'PSD mode'),
            ('filename_prefix', '', 'Filename prefix'),
            ('filename_suffix', '', 'Filename suffix'),
        ):
            value = getattr(app, name).get()
            if value != default:
                details.append(f'{label}: {value}')
        if app.file_overrides:
            details.append('Per-file settings active')
        self.summary.configure(text=' · '.join(details) + '\nProcessed locally on your device.')
