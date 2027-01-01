"""Engine pickers and the writer's instructions, used where they matter: the script writer on step
2 (Write script), the voice engine in step 4 (Pick voices & speed). Each is a controller that
owns its widgets (pages lay them out) and keeps them in step with the job and with this
computer's hardware, Ollama models, and API keys (★ = recommended here)."""

from PySide6.QtCore import QObject
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import ComboBox
from steno_dictation.gui.widgets import Banner, button, hbox, label

STAR = "★ "
AUTO = ("ollama", None)
LLM_LABELS = {
    "think": "Let the writer think first (slower, rarely needed)",
    "allow_cloud": "Allow Ollama's online writers (your text leaves this computer)",
    "base_url": "Server address (only if the writer runs on another computer)",
}


class VoicePicker(QObject):
    """The voice engine: a combo box and a note about the chosen engine."""

    src = "picker:voice"

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.combo = ComboBox()
        self.combo.setToolTip(
            rich_tip(
                "The voice engine is the program that reads scripts aloud. Each engine has its "
                "own voices. ★ = recommended for this computer. Greyed-out engines aren't "
                "installed, or are off for commercial use. The app sets the speed with any "
                "of them."
            )
        )
        self.combo.currentIndexChanged.connect(self._picked)
        self.note = label("", "caption")
        self._items: list = []
        state.job_changed.connect(self._job_changed)
        state.system.updated.connect(self._system_updated)
        state.settings_changed.connect(self.fill)
        self._system_updated()

    def _job_changed(self, source: str) -> None:
        if source != self.src:
            self.show()

    def _system_updated(self) -> None:
        sysinfo = self.state.system
        if sysinfo.hw is None:
            self.note.setText("Checking this computer…" if sysinfo.error is None else sysinfo.error)
            return
        self.fill()

    def fill(self) -> None:
        hw = self.state.system.hw
        if hw is None:
            return
        from steno_dictation.service.recommend import engine_choices

        commercial = bool(self.state.settings.get("commercial"))
        self._items = engine_choices(hw, commercial)
        self.combo.blockSignals(True)
        self.combo.clear()
        model: QStandardItemModel = self.combo.model()
        for c in self._items:
            self.combo.addItem((STAR if c.recommended else "") + c.spec.label, c.spec.id)
            if not (c.installed and c.usable):
                model.item(self.combo.count() - 1).setEnabled(False)
        self.combo.blockSignals(False)
        self.show()

    def show(self) -> None:
        if not self._items:
            return
        current = self.state.get("engine") or "qwen3tts"
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(max(self.combo.findData(current), 0))
        self.combo.blockSignals(False)
        c = next((c for c in self._items if c.spec.id == current), None)
        if c is None:
            self.note.setText(f"The voice engine “{current}” isn't available on this computer.")
            return
        extra = "" if c.usable else " Turned off for commercial use."
        about = f"{c.spec.summary} {c.note[:1].upper()}{c.note[1:]}".strip().rstrip(".")
        self.note.setText(f"Voice engine: {c.spec.label}. {about}.{extra}")

    def _picked(self, i: int) -> None:
        if i >= 0:
            self.state.set(("engine",), self.combo.itemData(i), self.src)
            self.show()


class WriterPicker(QObject):
    """The script writer (language model): a combo box, a note, and a graphics-memory warning.
    The note shows only when something needs attention (it's in the hover text otherwise), so
    the Write page stays short."""

    TIP = ("The writer is the AI that writes the scripts. Automatic uses the best one on this "
           "computer. Writers that run here (through Ollama) are free, and nothing leaves this "
           "computer. Claude and ChatGPT need your own API key and are sent your topic, words, "
           "and sources. ★ = recommended here. Greyed out = not downloaded, or no key "
           "yet.")  # fmt: skip

    src = "picker:writer"

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.combo = ComboBox()
        self.combo.setToolTip(rich_tip(self.TIP))
        self.combo.currentIndexChanged.connect(self._picked)
        self.note = label("", "caption")
        self.note.hide()
        self.vram = Banner("", "warn")
        self.vram.hide()
        self._items: list = []
        state.job_changed.connect(self._job_changed)
        state.system.updated.connect(self.fill)
        self.fill()

    def _job_changed(self, source: str) -> None:
        if source != self.src:
            self.show()

    def fill(self) -> None:
        sysinfo = self.state.system
        if sysinfo.hw is None or sysinfo.ollama is None:
            return
        from steno_dictation.service.recommend import llm_choices

        self._items = llm_choices(sysinfo.hw, sysinfo.ollama, sysinfo.keys)
        self.combo.blockSignals(True)
        self.combo.clear()
        model: QStandardItemModel = self.combo.model()
        if sysinfo.ollama.running:
            self.combo.addItem("Automatic (the best writer on this computer)", AUTO)
        for c in self._items:
            self.combo.addItem((STAR if c.recommended else "") + c.label, (c.provider, c.model))
            if not c.installed:
                model.item(self.combo.count() - 1).setEnabled(False)
        self.combo.blockSignals(False)
        self.show()

    def current(self) -> tuple:
        llm = self.state.get("llm") or {}
        return (llm.get("provider", "ollama"), llm.get("model"))

    def show(self) -> None:
        if self.state.system.ollama is None:
            return
        cur = self.current()
        self.combo.blockSignals(True)
        i = next((k for k in range(self.combo.count()) if tuple(self.combo.itemData(k)) == cur), -1)
        if i < 0:  # e.g. a model typed into the job file: keep it selectable
            self.combo.addItem(f"{cur[1] or 'Automatic'} ({cur[0]}, from the job file)", cur)
            i = self.combo.count() - 1
        self.combo.setCurrentIndex(i)
        self.combo.blockSignals(False)
        c = next((c for c in self._items if (c.provider, c.model) == cur), None)
        if cur == AUTO:
            rec = next((c for c in self._items if c.recommended), None)
            note = "Uses the best writer you've downloaded."
            if rec and rec.provider == "ollama":
                note += f" Recommended here: {rec.model}."
        else:
            note = c.note if c else "This writer isn't set up on this computer. Pick another."
        problem = c is None and cur != AUTO
        if not self.state.system.ollama.running and cur[0] == "ollama":
            note = "Ollama isn't running. Start the Ollama app, or open Set up to get it."
            problem = True
        self.note.setText(f"⚠ {note}" if problem else note)
        self.note.setVisible(problem)
        self.combo.setToolTip(rich_tip(f"{self.TIP}<br><br>{note}"))
        self.vram.set_text(self._vram_warning(cur))

    def _vram_warning(self, cur: tuple) -> str:
        sysinfo = self.state.system
        sample = sysinfo.sample
        if not (sysinfo.ollama and sysinfo.ollama.running and sample and sample.gpus):
            return ""
        have = {m.name for m in sysinfo.ollama.models}
        name = cur[1] or next((n for n in ("gemma4:26b", "gemma4:31b") if n in have), None)
        m = next((m for m in sysinfo.ollama.models if m.name == name), None) if name else None
        g = sample.gpus[0]
        if m is None or g.vram_used_gb is None or cur[0] != "ollama":
            return ""
        free, need = g.vram_total_gb - g.vram_used_gb, m.size_bytes / 1e9
        if need <= free:
            return ""
        return (f"Other programs are using {g.vram_used_gb:.1f} GB of graphics memory right "
                f"now, so {name} ({need:.0f} GB) may not fit and may write more slowly. "
                "Closing other programs that use the graphics card helps.")  # fmt: skip

    def _picked(self, i: int) -> None:
        if i < 0:
            return
        provider, model = self.combo.itemData(i)
        llm = dict(self.state.get("llm") or {})
        llm["provider"] = provider
        if model is None:
            llm.pop("model", None)
        else:
            llm["model"] = model
        self.state.set(("llm",), llm, self.src)
        self.show()


class WriterInstructions(QWidget):
    """The base prompt for each kind of script, editable per job, with a preview of the whole
    prompt the writer receives."""

    KINDS = (("qa", "Q&A testimony"), ("jury_charge", "Jury charge"), ("literary", "Literary"))
    src = "picker:instructions"

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.kind = ComboBox()
        for key, text in self.KINDS:
            self.kind.addItem(text, key)
        self.kind.setToolTip(rich_tip("Each type of script has its own instructions."))
        self.kind.currentIndexChanged.connect(lambda _: self.show_brief())
        self.brief = QPlainTextEdit()
        self.brief.setMinimumHeight(160)
        self.brief.setToolTip(
            rich_tip(
                "What the writer is told to write for this type of script: its style and "
                "content. Edit it to change every script of this type in this job. Your topic, "
                "guidance, and words are added to it. The transcript format rules are fixed, "
                "because the app depends on them to read the script."
            )
        )
        self.brief.textChanged.connect(self._edited)
        self.brief_state = label("", "caption", wrap=False)
        self.restore = button(
            "Restore default",
            "ghost",
            "ph.arrow-counter-clockwise",
            "Go back to the built-in instructions for this type of script.",
        )
        self.restore.clicked.connect(self._restore)
        preview = button(
            "See everything the writer is sent",
            "ghost",
            "ph.eye",
            rich_tip(
                "The full text the writer receives for this type of script: the fixed "
                "rules, these instructions, and your topic, guidance, and words."
            ),
        )
        preview.clicked.connect(self.preview_prompt)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(label("What the writer is told for each type of script. Your topic, "
                            "guidance, and words (step 1, Pick a topic) are added to it. Most "
                            "people never need to change this.", "caption"))  # fmt: skip
        lay.addLayout(hbox(label("Type", "label", wrap=False), self.kind, None, self.brief_state))
        lay.addWidget(self.brief, 1)
        lay.addLayout(hbox(self.restore, preview, None))
        state.job_changed.connect(self._job_changed)
        self.show_brief()

    def _job_changed(self, source: str) -> None:
        if source != self.src:
            self.show_brief()

    def customized(self) -> bool:
        return bool(self.state.get("briefs"))

    def _kind_key(self) -> str:
        return self.kind.currentData() or "qa"

    def show_brief(self) -> None:
        from steno_dictation.generate.prompts import CATEGORY_BRIEF

        key = self._kind_key()
        custom = (self.state.get("briefs") or {}).get(key, "")
        text = custom or CATEGORY_BRIEF[key]
        self.brief.blockSignals(True)
        if self.brief.toPlainText() != text:
            self.brief.setPlainText(text)
        self.brief.blockSignals(False)
        self.brief_state.setText("Customized" if custom else "Default")
        self.restore.setEnabled(bool(custom) and not self.state.locked)

    def _edited(self) -> None:
        from steno_dictation.generate.prompts import CATEGORY_BRIEF

        key, text = self._kind_key(), self.brief.toPlainText().strip()
        briefs = dict(self.state.get("briefs") or {})
        if not text or text == CATEGORY_BRIEF[key].strip():
            briefs.pop(key, None)
        else:
            briefs[key] = text
        self.state.set(("briefs",), briefs or None, self.src)
        custom = key in briefs
        self.brief_state.setText("Customized" if custom else "Default")
        self.restore.setEnabled(custom)

    def _restore(self) -> None:
        briefs = dict(self.state.get("briefs") or {})
        briefs.pop(self._kind_key(), None)
        self.state.set(("briefs",), briefs or None, self.src)
        self.show_brief()

    def preview_prompt(self) -> None:
        from PySide6.QtWidgets import QDialog

        from steno_dictation.generate.script_gen import ScriptRequest, prompt_preview
        from steno_dictation.gui.forms import number
        from steno_dictation.gui.script_viewer import job_rules

        key = self._kind_key()
        sets = [d for d in self.state.get("drafts") or []
                if isinstance(d, dict) and d.get("category", "qa") == key]  # fmt: skip
        d = sets[0] if sets else {}
        words = number(d.get("minutes"), 5.0) * number(d.get("wpm"), 225.0)
        req = ScriptRequest(self.state.get("idea") or "", key, words,
                            speakers=number(d.get("speakers"), 3, int),
                            keywords=job_rules(self.state),
                            guidance=self.state.get("guidance") or "",
                            brief=(self.state.get("briefs") or {}).get(key, ""))  # fmt: skip
        text = "\n\n".join(f"===== {title} =====\n{body}" for title, body in prompt_preview(req))
        dlg = QDialog(self)
        dlg.setWindowTitle(f"What the writer is sent: {self.kind.currentText()}")
        dlg.resize(820, 720)
        view = QPlainTextEdit(readOnly=True)
        view.setObjectName("script")
        view.setPlainText(text)
        lay = QVBoxLayout(dlg)
        lay.addWidget(label("This is what the writer receives, with your topic, guidance, and "
                            "words filled in. While it writes, its plan for the story and the "
                            "text so far are added too.", "caption"))  # fmt: skip
        lay.addWidget(view, 1)
        dlg.exec()
        dlg.deleteLater()  # it would stay with the page: one more at every click
