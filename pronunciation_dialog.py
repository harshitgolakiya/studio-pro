"""Edit the pronunciation dictionary used by Text to Audio."""
import customtkinter as ctk

from design_system import style_dialog
from speech_pronunciation import parse_pronunciations
from ui_dispatch import set_dialog_owner


class PronunciationDialog(ctk.CTkToplevel):
    def __init__(self, parent, rules, save):
        super().__init__(parent)
        self.title("Pronunciation dictionary")
        self.geometry("580x380")
        self.minsize(420, 300)
        style_dialog(self, parent)
        set_dialog_owner(self, parent)
        self._save = save
        self.bind("<Escape>", lambda _event: self.destroy())

        ctk.CTkLabel(self, text="Add one entry per line, such as AcmeID => Acme eye dee.\n"
                                "Entries match whole terms with the same capitalization.",
                     anchor="w", justify="left", wraplength=380).pack(fill="x", padx=18, pady=(16, 8))
        self.editor = ctk.CTkTextbox(self, wrap="word")
        self.editor.pack(fill="both", expand=True, padx=18)
        self.editor.insert("1.0", "\n".join(f"{term} => {spoken}" for term, spoken in rules.items()))
        self.status = ctk.CTkLabel(self, text="", anchor="w", wraplength=380)
        self.status.pack(fill="x", padx=18, pady=(4, 0))
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=(0, 16))
        self.save_button = ctk.CTkButton(actions, text="Save dictionary", command=self._save_rules)
        self.save_button.pack(side="right")
        ctk.CTkButton(actions, text="Cancel", width=80, command=self.destroy).pack(side="right", padx=(0, 8))
        self.bind("<Map>", self._focus, add="+")

    def _focus(self, event):
        if event.widget is self:
            self.grab_set()
            self.editor.focus_set()

    def _save_rules(self):
        try:
            rules = parse_pronunciations(self.editor.get("1.0", "end-1c"))
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        if self._save(rules):
            self.destroy()
        else:
            self.status.configure(text="Shadow could not save the dictionary. Your edits are still here.")
