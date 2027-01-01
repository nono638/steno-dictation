"""Rented cloud GPUs (RunPod): the pieces of the Rent a GPU page (``gui/pages/rent_gpu.py``).

``RentedGpuCard`` is the numbered setup (make an account, make a key, connect, test, choose)
plus ``glance``, a separate card with the status at a glance that the page puts at the top.
``ConnectDialog`` is the walkthrough behind step 3. ``confirm_rental`` asks before a run that
rents a GPU. People meet RunPod here for the first time, so everything says in plain words
what it is, and Help → Rented cloud GPUs explains the rest.

Choices live in ``state.settings["runpod"]`` (``service.runpod.choices`` fills in defaults);
the key lives only in Windows Credential Manager (``credentials``), never in settings or jobs."""

import logging

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from steno_dictation.gui.background import run_in_background
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import ComboBox, SpinBox
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.widgets import Card, MoreOptions, button, hbox, label
from steno_dictation.service import runpod

log = logging.getLogger("steno.runpod")
HELP = "runpod"
CONFIRM_SETTING = "runpod_confirm"  # False: don't ask before a run that rents a GPU


def _open(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


def link_button(text: str, url: str, tip: str):
    """A ghost button that opens one of RunPod's pages in the browser."""
    b = button(text, "ghost", "ph.arrow-square-out", tip)
    b.clicked.connect(lambda: _open(url))
    return b


def _numbered(steps: QFormLayout, n: int, text: str, *extras) -> QVBoxLayout:
    box = QVBoxLayout()
    box.setSpacing(6)
    text_label = label(text)
    text_label.setTextFormat(Qt.TextFormat.RichText)
    box.addWidget(text_label)
    for extra in extras:
        if isinstance(extra, QLabel):  # wrapped text: an aligned one gets too little height
            box.addWidget(extra)
        elif isinstance(extra, QWidget):
            box.addWidget(extra, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            box.addLayout(extra)
    num = label(f"{n}.", "h2")
    num.setAlignment(Qt.AlignmentFlag.AlignTop)
    steps.addRow(num, box)
    return box


class ConnectDialog(QDialog):
    """The step-by-step walkthrough: make an account, make a key, paste it, check it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect your RunPod account")
        self.setMinimumWidth(560)
        self.saved = False
        self._checking = None  # the key RunPod is being asked about; None once closed
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.addWidget(label(
            "RunPod is a company that rents out powerful graphics cards (GPUs) over the "
            "internet, by the second. This app can rent one for you when your own computer "
            "can't make recordings. You pay RunPod directly, from credit you add first.",
        ))  # fmt: skip
        lay.addWidget(label(
            "To rent for you, the app needs a RunPod API key: a long password that lets one "
            "app use your account. It takes about five minutes.", "caption",
        ))  # fmt: skip

        steps = QFormLayout()
        steps.setHorizontalSpacing(12)
        steps.setVerticalSpacing(10)
        sign_up = link_button("Open runpod.io", runpod.SIGN_UP,
                              "Opens RunPod's website in your browser.")  # fmt: skip
        keys_page = link_button("Open RunPod's API Keys page", runpod.KEYS_PAGE,
                                "Opens RunPod's Credentials page, where API keys are made. "
                                "Sign in first if it asks.")  # fmt: skip
        self.entry = QLineEdit()
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("rpa_…")
        self.entry.setToolTip(rich_tip(
            "Paste the whole key. It's saved in Windows Credential Manager, encrypted for "
            "your Windows sign-in, and sent only to RunPod. It's never put in a job file or "
            "shown again in full."
        ))  # fmt: skip
        _numbered(steps, 1, "Make a RunPod account and add credit. $10 is plenty to start.",
                  sign_up)  # fmt: skip
        _numbered(steps, 2, "On RunPod's Credentials page, under API Keys, press Create API "
                  "Key. Name it Steno Dictation.", keys_page)  # fmt: skip
        _numbered(steps, 3, "Turn on these permissions for the key:<br>• <b>Serverless "
                  "endpoints</b>: read and write<br>• <b>REST API</b>: read and write<br>• "
                  "<b>GraphQL API</b>: read (lets the app show your credit)")  # fmt: skip
        box = _numbered(steps, 4, "Press Create, copy the key, and paste it here. RunPod shows "
                        "it only once.")  # fmt: skip
        box.addWidget(self.entry)
        lay.addLayout(steps)

        self.note = label("", "caption")
        lay.addWidget(self.note)
        self.check = button("Check and save", "primary", "ph.check",
                            "Tries the key with RunPod (nothing is rented or charged), then "
                            "saves it.")  # fmt: skip
        self.check.clicked.connect(self._check)
        cancel = button("Cancel", "ghost")
        cancel.clicked.connect(self.reject)
        # Enter in the key's field checks it: by itself Qt picks the first button, and each
        # press (or repeat) opened RunPod's website
        for b in (sign_up, keys_page, cancel):
            b.setAutoDefault(False)
        self.check.setDefault(True)
        self.entry.setFocus()
        lay.addLayout(hbox(None, cancel, self.check))

    def _check(self) -> None:
        value = self.entry.text().strip()
        if not value:
            self._say("Paste the key first.", "danger")
            return
        if (not value.startswith("rpa_") or not value.isascii()
                or any(c.isspace() for c in value)):  # fmt: skip
            self._say("That doesn't look like a RunPod API key (it starts with rpa_). Copy it "
                      "again, whole.", "danger")  # fmt: skip
            return
        self.check.setEnabled(False)
        self._checking = value
        self._say("Checking the key with RunPod…", None)
        run_in_background(lambda: runpod.check_account(value), self._checked)

    def done(self, result: int) -> None:
        self._checking = None  # Cancel, Esc, or the X: an answer still to come saves nothing
        super().done(result)

    def _checked(self, account, error) -> None:
        value = self._checking
        if value is None:
            return
        self.check.setEnabled(True)
        if error is not None:
            self._say(str(error) if isinstance(error, runpod.RunPodError) else
                      "The key couldn't be checked. Try again in a minute.", "danger")  # fmt: skip
            return
        try:
            from steno_dictation.credentials import store_key

            store_key("runpod", value)
        except (OSError, ValueError):
            self._say("The key works, but it couldn't be saved on this computer.", "danger")
            return
        self.entry.clear()
        self.account = account
        self.saved = True
        self.accept()

    def _say(self, text: str, tone: str | None) -> None:
        self.note.setText(text)
        self.note.setProperty("tone", tone)
        self.note.style().unpolish(self.note)
        self.note.style().polish(self.note)


COMPUTE_WORDS = {  # service.compute: what Setup was told about where the work runs
    "local": "on this computer only",
    "runpod": "on RunPod only (this copy has no graphics card libraries)",
    "both": "on this computer and on RunPod",
}


class RentedGpuCard(Card):
    """Set it up, step by step. ``glance`` (status at a glance) is a card of its own, for the
    top of the page."""

    def __init__(self, state, parent=None):
        super().__init__(
            "Set it up, step by step",
            "About five minutes, once. Steps 1 and 2 happen on RunPod's website; the buttons "
            "open the right pages.",
            parent=parent,
        )
        self.state = state
        self.account = None
        self._error = None
        self._checked_once = False
        self._ask = 0  # the newest question to RunPod: an older one's answer is ignored
        self._asking = False  # waiting for its answer

        # status at a glance
        self.glance = Card("At a glance")
        self.status = label("", selectable=True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.console = link_button(
            "Open RunPod's console", runpod.CONSOLE,
            "Opens RunPod's console in your browser. Its Pods and Serverless pages show "
            "everything that's running on your account, and stop it.",
        )  # fmt: skip
        self.console.hide()
        self.glance.body.addWidget(self.status)
        self.glance.body.addWidget(self.console, 0, Qt.AlignmentFlag.AlignLeft)
        self.spent = label("", "caption")
        self.glance.body.addWidget(self.spent)
        self.glance.body.addWidget(label(
            "To use it: step 5, Generate audio/video → Where: On a rented GPU (RunPod). "
            "Recordings and their pace check run there. Scripts don't: they're written by "
            "Claude or ChatGPT, or by Gemma on this computer." if runpod.available() else
            "Not yet: this version of the app can't rent a GPU. The program it would run on "
            "RunPod hasn't been published. You can connect your account now, so it's ready; "
            "nothing is rented and nothing is charged until then.", "caption",
        ))  # fmt: skip

        steps = QFormLayout()
        steps.setHorizontalSpacing(12)
        steps.setVerticalSpacing(14)
        _numbered(steps, 1, "<b>Make a RunPod account and add credit.</b> RunPod is prepaid, "
                  "like a gift card: you add credit first ($10 is plenty to start), and "
                  "renting stops when it runs out.",
                  link_button("Open runpod.io", runpod.SIGN_UP,
                              "Opens RunPod's website in your browser."))  # fmt: skip
        _numbered(steps, 2, "<b>Make an API key.</b> On RunPod's Credentials page, under API "
                  "Keys, press Create API Key. Name it Steno Dictation. Step 3 lists the "
                  "permissions to turn on. RunPod shows the key only once: copy it.",
                  link_button("Open RunPod's API Keys page", runpod.KEYS_PAGE,
                              "Opens RunPod's Credentials page, where API keys are made. "
                              "Sign in first if it asks."))  # fmt: skip
        self.connect_btn = button("Connect my RunPod account…", "primary", "ph.cloud-check",
                                  "A short walkthrough: the key's permissions, then paste the "
                                  "key here.")  # fmt: skip
        self.connect_btn.clicked.connect(self.connect_account)
        _numbered(steps, 3, "<b>Paste the key here.</b> The app checks it with RunPod "
                  "(nothing is rented or charged) and keeps it in Windows Credential Manager, "
                  "never in a job file.", self.connect_btn)  # fmt: skip
        self.recheck = button("Test the connection", "ghost", "ph.arrow-clockwise",
                              "Ask RunPod whether the key still works and how much credit is "
                              "left. Nothing is rented or charged.")  # fmt: skip
        self.recheck.clicked.connect(self.refresh)
        _numbered(steps, 4, "<b>Test the connection.</b> Asks RunPod whether the key works and "
                  "how much credit is left. The answer shows under At a glance.",
                  self.recheck)  # fmt: skip

        # step 5: the choices, plain ones first, the rest behind More options
        self.choices_box = QWidget()
        box = QVBoxLayout(self.choices_box)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        self.gpu = ComboBox()
        for key, g in runpod.GPU_CHOICES.items():
            self.gpu.addItem(g["label"], key)
            self.gpu.setItemData(self.gpu.count() - 1, g["tip"], Qt.ItemDataRole.ToolTipRole)
        self.gpu.setToolTip(rich_tip(
            "Which kind of rented GPU to use. All of them make the same recordings; faster ones "
            "finish sooner and cost more per hour. If none of the chosen kind is free, the app "
            f"uses the next kind up. Prices are RunPod's in {runpod.PRICES_AS_OF}; they change."
        ))  # fmt: skip
        self.limit = ComboBox()
        for d in runpod.MONTHLY_LIMITS:
            self.limit.addItem(f"${d} a month" if d else "No limit", d)
        self.limit.setToolTip(rich_tip(
            "The app stops renting once this much has been spent in a calendar month, and says "
            "so. It counts what this copy of the app spends, not anything else on your RunPod "
            "account. RunPod also stops when your credit runs out (unless its auto-pay is on)."
        ))  # fmt: skip
        form.addRow("GPU", self.gpu)
        form.addRow("Monthly limit", self.limit)
        box.addLayout(form)

        self.more = MoreOptions(
            state,
            "runpod",
            "Expert settings for renting: how soon the "
            "GPU turns off, how many at once, and the time limit per job.",
        )
        self.expert = QWidget()
        ex = QFormLayout(self.expert)
        ex.setContentsMargins(0, 0, 0, 0)
        ex.setHorizontalSpacing(12)
        self.idle = SpinBox(minimum=runpod.LIMITS["idle_s"][0],
                             maximum=runpod.LIMITS["idle_s"][1], suffix=" seconds")  # fmt: skip
        self.idle.setToolTip(rich_tip(
            "How long the rented GPU waits for more work before it turns itself off. It's "
            "billed while it waits. Short is cheaper; longer saves a slow start when you make "
            "recordings one after another."
        ))  # fmt: skip
        self.max_gpus = SpinBox(minimum=runpod.LIMITS["max_gpus"][0],
                                 maximum=runpod.LIMITS["max_gpus"][1])  # fmt: skip
        self.max_gpus.setToolTip(rich_tip(
            "The most rented GPUs working at once. One is plenty: the app makes one recording "
            "at a time. More can only cost more."
        ))  # fmt: skip
        self.job_minutes = SpinBox(minimum=runpod.LIMITS["job_minutes"][0],
                                    maximum=runpod.LIMITS["job_minutes"][1],
                                    suffix=" minutes")  # fmt: skip
        self.job_minutes.setToolTip(rich_tip(
            "RunPod stops any single job that runs longer than this, so a stuck GPU can't keep "
            "billing. A job is a small piece of a recording, so the default is generous."
        ))  # fmt: skip
        for w in (self.idle, self.max_gpus, self.job_minutes):
            w.setMaximumWidth(180)
        ex.addRow("Turn off when idle for", self.idle)
        ex.addRow("Most GPUs at once", self.max_gpus)
        ex.addRow("Longest one job may run", self.job_minutes)
        # the button most people press: first, and prominent until the choices are the defaults
        self.defaults = button("Use sensible defaults", "primary", "ph.sparkle",
                               "Set every choice here to what the app recommends: the "
                               "cheapest GPU that works, a $10 monthly limit, and the GPU "
                               "turned off 30 seconds after its last job.")  # fmt: skip
        self.defaults.clicked.connect(self.use_defaults)
        self.defaults_note = label("", "caption", wrap=False)
        self.summary = label("", "caption")
        box.insertLayout(0, hbox(self.defaults, self.defaults_note, None))
        box.addWidget(self.summary)
        box.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        box.addWidget(self.expert)
        self.choose_first = label("Connect your account first (step 3); then the choices "
                                  "appear here.", "caption")  # fmt: skip
        self.where = label("", "caption")
        _numbered(steps, 5, "<b>Choose how to use it.</b> Which kind of GPU, and the most the "
                  "app may spend in a month. <b>Use sensible defaults</b> is right for almost "
                  "everyone.", self.choose_first, self.choices_box, self.where)  # fmt: skip
        self.body.addLayout(steps)

        self.remove = button("Remove everything this app made on RunPod", "ghost", "ph.trash",
                             "Deletes the setup this app made on your RunPod account. Nothing "
                             "else on the account is touched. Do this if you stop using "
                             "RunPod.")  # fmt: skip
        self.remove.clicked.connect(self.remove_ours)
        self.body.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignLeft)
        self.body.addWidget(LearnMore(state, HELP, "What is RunPod, and what does it cost?",
                                      "Opens Help: what's rented, what it costs, what's sent, "
                                      "and how it turns itself off."),
                            0, Qt.AlignmentFlag.AlignLeft)  # fmt: skip

        for w in (self.gpu, self.limit):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.idle, self.max_gpus, self.job_minutes):
            w.valueChanged.connect(self._changed)
        self.more.toggled.connect(self.expert.setVisible)
        self._loading = False
        self.load()

    # choices
    def load(self) -> None:
        self._loading = True
        c = runpod.choices(self.state.settings.get("runpod"))
        self.gpu.setCurrentIndex(self.gpu.findData(c["gpu"]))
        self.limit.setCurrentIndex(self.limit.findData(c["monthly_limit"]))
        self.idle.setValue(c["idle_s"])
        self.max_gpus.setValue(c["max_gpus"])
        self.job_minutes.setValue(c["job_minutes"])
        self._loading = False
        self._keep()
        self.expert.setVisible(self.more.isChecked())
        self._show()

    def current(self) -> dict:
        return {"gpu": self.gpu.currentData(), "monthly_limit": self.limit.currentData(),
                "idle_s": self.idle.value(), "max_gpus": self.max_gpus.value(),
                "job_minutes": self.job_minutes.value()}  # fmt: skip

    def _changed(self, *_) -> None:
        if not self._loading:
            self.state.settings["runpod"] = runpod.choices(self.current())
            self._keep()
            self._show()

    def _keep(self) -> None:
        """``steno batch`` reads the choices from a file of their own (``spend.save_choices``):
        a limit set here must hold there too, before any run from the window."""
        if self.state.settings.get("runpod") is None:
            return  # nothing chosen: the defaults, there too
        try:
            self.state.save_rental_choices()
        except OSError as e:  # the next run from the window writes it again
            log.warning("couldn't save the RunPod choices: %s", type(e).__name__)

    def use_defaults(self) -> None:
        self.state.settings["runpod"] = dict(runpod.DEFAULTS)
        self.load()

    # the account
    def connected(self) -> bool:
        return bool(self.state.system.keys.get("runpod"))

    def connect_account(self) -> bool:
        dlg = ConnectDialog(self)
        dlg.exec()
        if dlg.saved:
            self._ask += 1  # an answer still to come is about the key before this one
            self._asking = False
            self.account, self._error, self._checked_once = dlg.account, None, True
            self.state.system.keys["runpod"] = True
            self.state.system.refresh()
            self._show()
        return dlg.saved

    def check_once(self) -> None:
        """The page was opened: ask RunPod for the credit, once a session (only if connected)."""
        if self.connected() and not self._checked_once:
            self.refresh()

    def refresh(self) -> None:
        if not self.connected():
            self._show()
            return
        self._checked_once = self._asking = True
        self._ask += 1
        ask = self._ask
        self._show()
        run_in_background(runpod.check_account, lambda a, e: self._answered(ask, a, e))

    def _answered(self, ask: int, account, error) -> None:
        if ask == self._ask:
            self._checked(account, error)

    def _checked(self, account, error) -> None:
        self._asking = False
        self.account = account
        self._error = error
        self._show()

    def remove_ours(self) -> None:
        if self.state.run.active:
            self.summary.setText("Wait until the run is finished (or stop it), then remove it.")
            return
        ok = QMessageBox.question(
            self, "Remove from RunPod",
            "Remove everything this app made on your RunPod account? Nothing else on the "
            "account is touched, and the app makes it again the next time it rents a GPU.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )  # fmt: skip
        if ok != QMessageBox.StandardButton.Yes:
            return
        self.remove.setEnabled(False)
        run_in_background(runpod.remove_ours, self._removed)

    def _removed(self, count, error) -> None:
        self.remove.setEnabled(True)
        if error is not None:
            self.summary.setText(str(error) if isinstance(error, runpod.RunPodError)
                                 else "Couldn't remove it. Try again in a minute.")  # fmt: skip
            return
        self.summary.setText("Removed. Nothing this app made is left on RunPod."
                             if count else "Nothing this app made was on RunPod.")  # fmt: skip
        if self.account is not None:
            self.account.ours = 0

    def glance_text(self) -> str:
        """The status at a glance, as rich text."""
        error = self._error
        if not self.connected():
            return ("<b>Not connected: no RunPod key yet.</b> Nothing is rented and nothing is "
                    "charged. Follow the steps below to connect.")  # fmt: skip
        if isinstance(error, runpod.RunPodError) and error.kind == "key":
            return f"<b>Key not accepted.</b> {error}"
        if isinstance(error, runpod.RunPodError):
            return f"<b>Connected</b>, but: {error}"
        if error is not None:
            return "<b>Connected.</b> RunPod couldn't be checked just now."
        if self.account is not None:
            running = self.account.spend_per_hour
            now = (" RunPod didn't tell the app whether anything is running on your account (the "
                   "key needs the GraphQL API permission, read, for that). RunPod's console "
                   "shows it, under Pods and Serverless." if running is None else
                   f"<br><b>Something on your RunPod account is running now</b>, costing about "
                   f"${running:.2f} an hour. If you didn't start it on purpose, stop it in "
                   "RunPod's console (Pods and Serverless)." if running > 0
                   else " Nothing is rented right now.")  # fmt: skip
            if self.account.credit is None:
                return f"<b>Connected.</b> RunPod didn't say how much credit is left.{now}"
            return f"<b>Connected.</b> ${self.account.credit:.2f} of credit left on RunPod.{now}"
        return "<b>Connected.</b> Press Test the connection (step 4) to see your credit."

    def _show(self) -> None:
        on = self.connected()
        self.connect_btn.setText("Change the key…" if on else "Connect my RunPod account…")
        self.connect_btn.setProperty("variant", "ghost" if on else "primary")
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        self.recheck.setEnabled(on and not self._asking)
        self.recheck.setToolTip(
            "Ask RunPod whether the key still works and how much credit is left. Nothing is "
            "rented or charged."
            if on
            else "Connect your account first (step 3)."
        )
        self.choices_box.setVisible(on)
        self.choose_first.setVisible(not on)
        self.remove.setVisible(on)
        self.status.setText("Checking with RunPod…" if on and self._asking else self.glance_text())
        self.spent.setText(spent_text(self.state))
        self.spent.setVisible(bool(self.spent.text()))
        # also when RunPod didn't say (None): then the console is the only place that shows it
        look = self.account is not None and self.account.spend_per_hour != 0
        self.console.setVisible(on and look)
        c = runpod.choices(self.state.settings.get("runpod"))
        custom = c != runpod.DEFAULTS
        self.defaults.setEnabled(custom)
        self.defaults.setProperty("variant", "primary" if custom else "ghost")
        self.defaults.style().unpolish(self.defaults)
        self.defaults.style().polish(self.defaults)
        self.defaults_note.setText("" if custom else "In use: the recommended choices.")
        self.summary.setText(runpod.describe(c))
        from steno_dictation.service.compute import compute

        self.where.setText(f"Set up was told the work runs {COMPUTE_WORDS[compute()]}.")


def spent_text(state, short: bool = False) -> str:
    """What this app spent this month and in the last run ("" before the first one)."""
    from steno_dictation.service import spend

    try:
        last = spend.last_run()
        if last is None:
            return ""
        month, limit = spend.month_spent(), runpod.choices(state.settings.get("runpod"))
    except spend.LedgerUnreadable as e:
        return str(e)
    of = f" of your ${limit['monthly_limit']} limit" if limit["monthly_limit"] else ""
    spent = f"Spent by this app this month: about ${month:.2f}{of}."
    if short:
        return spent
    return (f"{spent} Last run: about ${last['dollars']:.2f}. These are the app's own "
            "estimates, on the high side; RunPod's billing page has the figures you're "
            "billed by.")  # fmt: skip


def rental_note(state, minutes: float) -> str:
    """Under step 5's "On a rented GPU": what's missing, or roughly what it takes."""
    if not state.system.keys.get("runpod"):
        return ("No RunPod account is connected yet. Open Rent a GPU, at the top of the sidebar; "
                "it takes about five minutes.")  # fmt: skip
    if not minutes:
        return "Paid from your RunPod credit, by the second, while the GPU works."
    gpu_minutes, dollars = runpod.estimate(
        minutes, runpod.choices(state.settings.get("runpod")))  # fmt: skip
    note = (f"Roughly {max(5, round(gpu_minutes / 5) * 5)} minutes of GPU time, about "
            f"${max(0.05, dollars):.2f} of your RunPod credit. It's a guess: the first start "
            "can take longer, and prices change.")  # fmt: skip
    return f"{note} {spent_text(state, short=True)}".strip()


def _recording_minutes(state) -> float:
    from steno_dictation.jobs import JobError, recording_minutes

    try:
        job = state.parsed()
        return sum(recording_minutes(job, v) for v in job.variants)
    except (JobError, ValueError):
        return 0.0


def confirm_rental(parent, state) -> bool:
    """Before a run that rents a GPU: say it rents one, roughly what it costs, and what is sent.
    Asked every time unless the person ticks "Don't ask again"
    (``state.settings[CONFIRM_SETTING] = False``)."""
    if state.settings.get(CONFIRM_SETTING, True) is False:
        return True
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Rent a GPU for this run?")
    choices = runpod.choices(state.settings.get("runpod"))
    _, dollars = runpod.estimate(_recording_minutes(state), choices)
    limit = (f"The app stops at your monthly limit (${choices['monthly_limit']})."
             if choices["monthly_limit"] else "You've set no monthly limit.")  # fmt: skip
    box.setText(
        "This run rents a graphics card from RunPod. It's paid from the credit on your RunPod "
        f"account, by the second, while the card works: very roughly ${max(0.05, dollars):.2f} "
        f"for this job. The card turns itself off after its last job. {limit}"
    )
    box.setInformativeText(
        "The script's text is sent to RunPod, and so is the finished sound, to check its pace. "
        "You're responsible for what RunPod charges your account; prices change, and RunPod's "
        "pricing page has today's. Start the run?"
    )
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    # it spends money: a second Enter or Space, meant for the button before, mustn't agree to it
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    again = QCheckBox("Don't ask again")
    box.setCheckBox(again)
    box.exec()
    ok = box.clickedButton() is box.button(QMessageBox.StandardButton.Yes)
    if ok and again.isChecked():
        state.settings[CONFIRM_SETTING] = False
    return ok
