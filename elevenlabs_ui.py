"""ElevenLabs account setup shared by Preferences and Text to Audio."""
from __future__ import annotations

import os
import threading
import webbrowser

import customtkinter as ctk

from cloud_speech import check_elevenlabs_connection
from design_system import MUTED_DARK, MUTED_LIGHT, style_dialog
from elevenlabs_credentials import get_elevenlabs_key, remove_elevenlabs_key, save_elevenlabs_key, saved_elevenlabs_key
from ui_dispatch import TkEventBridge, set_dialog_owner


class ElevenLabsDialog(ctk.CTkToplevel):
    def __init__(self, parent):
        super().__init__(parent)
        style_dialog(self, parent)
        set_dialog_owner(self, parent)
        self.title("Connect to ElevenLabs")
        self.resizable(False, False)
        self._bridge = TkEventBridge(self)
        self.bind("<Escape>", lambda _event: self.destroy())

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=24, pady=20)
        ctk.CTkLabel(content, text="Connect to ElevenLabs",
                     font=ctk.CTkFont(family="Outfit", size=24, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(content, text="Use your ElevenLabs account for cloud voices in Text to Audio.",
                     text_color=(MUTED_LIGHT, MUTED_DARK)).pack(anchor="w", pady=(2, 14))

        instructions = ctk.CTkFrame(content)
        instructions.pack(fill="x", pady=(0, 16))
        ctk.CTkLabel(instructions, text="Get your API key", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=14, pady=(10, 0))
        ctk.CTkLabel(instructions, text=(
            "1. Sign in to ElevenLabs and open Developers → API Keys.\n"
            "2. Create a key named Shadow. Enable Text to Speech and set User to Read.\n"
            "3. Copy the full key when it appears and paste it below."
        ), justify="left", anchor="w", wraplength=480).pack(fill="x", padx=14, pady=(0, 6))
        ctk.CTkButton(instructions, text="Open ElevenLabs API Keys",
                      command=lambda: webbrowser.open("https://elevenlabs.io/app/settings/api-keys")).pack(anchor="w", padx=14, pady=(0, 12))

        ctk.CTkLabel(content, text="ElevenLabs API key").pack(anchor="w")
        self.key_entry = ctk.CTkEntry(content, show="*", height=34)
        self.key_entry.pack(fill="x")
        self.key_entry.bind("<Return>", lambda _event: self._check())
        ctk.CTkLabel(content, text="Checking uses no credits and saves valid keys in your system credential store.",
                     anchor="w", justify="left", wraplength=500,
                     text_color=(MUTED_LIGHT, MUTED_DARK)).pack(fill="x", pady=(4, 8))

        actions = ctk.CTkFrame(content, fg_color="transparent")
        actions.pack(fill="x")
        self.check_button = ctk.CTkButton(actions, text="Check API Connection", command=self._check)
        self.check_button.pack(side="left")
        self.remove_button = ctk.CTkButton(actions, text="Remove saved key", command=self._remove)
        self.remove_button.pack(side="left", padx=8)
        ctk.CTkButton(actions, text="Close", width=72, command=self.destroy).pack(side="right")
        self.status = ctk.CTkLabel(content, text="", anchor="w", justify="left", wraplength=500)
        self.status.pack(fill="x", pady=(8, 0))
        self._refresh_status()
        self.bind("<Map>", self._focus, add="+")

    def _focus(self, event):
        if event.widget is self:
            self.grab_set()
            self.key_entry.focus_set()

    def _refresh_status(self, message=None):
        try:
            saved = bool(saved_elevenlabs_key())
        except RuntimeError as exc:
            saved = False
            message = message or str(exc)
        self.remove_button.configure(state="normal" if saved else "disabled")
        if message is None:
            if saved:
                message = "A key is saved on this device. Leave the field blank to check it."
            elif os.environ.get("ELEVENLABS_API_KEY", "").strip():
                message = "Using the API key from your environment. Leave the field blank to check it."
            else:
                message = "No ElevenLabs key connected."
        self.status.configure(text=message)

    def _check(self):
        if self.check_button.cget("state") == "disabled":
            return
        entered = self.key_entry.get().strip()
        key = entered or get_elevenlabs_key()
        if not key:
            self.status.configure(text="Paste an ElevenLabs API key first.")
            return
        for widget in (self.check_button, self.remove_button, self.key_entry):
            widget.configure(state="disabled")
        self.status.configure(text="Checking connection to ElevenLabs…")

        def verify():
            try:
                tier = check_elevenlabs_connection(key)
            except (ValueError, RuntimeError) as exc:
                error = str(exc)
                self._bridge.post(lambda: self._finish_check(error=error))
            else:
                self._bridge.post(lambda: self._finish_check(tier=tier, entered=entered))

        threading.Thread(target=verify, daemon=True).start()

    def _finish_check(self, *, tier="", entered="", error=""):
        self.check_button.configure(state="normal")
        self.key_entry.configure(state="normal")
        if error:
            self._refresh_status(error)
            return
        if entered:
            try:
                save_elevenlabs_key(entered)
            except RuntimeError as exc:
                self._refresh_status(f"API key verified. {exc}")
                return
            self.key_entry.delete(0, "end")
        message = "API key verified and saved." if entered else "API key verified."
        if tier.casefold() == "free":
            message += " Shadow’s ElevenLabs presets require a paid ElevenLabs plan."
        self._refresh_status(message)

    def _remove(self):
        try:
            remove_elevenlabs_key()
        except RuntimeError as exc:
            self._refresh_status(str(exc))
            return
        self.key_entry.delete(0, "end")
        self._refresh_status()

    def destroy(self):
        self._bridge.close()
        super().destroy()
