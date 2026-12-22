"""Rent a GPU (RunPod), at the top of the sidebar (2026-12-16): RunPod in one place, in plain
words: what it is, how long it takes and what it costs, whether it stops by itself, then the
numbered setup (``gui/runpod_card.RentedGpuCard``) with the status at a glance on top.
Settings keeps only a short pointer here. Timing and cost come from the plan's tests
(``docs/runpod-plan.md``); per-hour prices are RunPod's list prices, labeled with their date,
and the page sends people to RunPod's pricing page for today's."""

from PySide6.QtCore import Qt

from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.runpod_card import RentedGpuCard, link_button
from steno_dictation.gui.widgets import Card, label
from steno_dictation.service import runpod


def _text(text: str):
    w = label(text)
    w.setTextFormat(Qt.TextFormat.RichText)
    return w


@register
class RentGpuPage(Page):
    page_id = "runpod"
    title = "Rent a GPU"
    subtitle = ("No graphics card, or a slow one? Rent a powerful one over the internet from "
                "RunPod, paid from your own RunPod credit.")  # fmt: skip
    icon = "ph.cloud"
    placement, order = "top", 3
    tips = """**Rent a GPU** lets a computer without a strong NVIDIA graphics card use one over
the internet, from RunPod, a cloud company.

- **You pay RunPod**, from credit you add to your own RunPod account first. The app never
  sees your payment details.
- **What it does**: records the voices and checks their pace. Scripts are written as usual
  (by Claude, ChatGPT, or Gemma on this computer), not on the rented GPU.
- **Time**: usually about 20 to 30 minutes to record one dictation, much of it the rented GPU
  starting up.
- **Cost**: up to a few dollars of credit per dictation, often less. Prices change: press
  *Open RunPod's pricing page* for today's.
- **It turns itself off** after its last job. Anything you start yourself on RunPod's website
  keeps costing until you stop it there.

Work down the five numbered steps. *At a glance* says whether you're connected and how much
credit is left."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.rented = RentedGpuCard(state)

        what = Card("What it is")
        what.body.addWidget(_text(
            "RunPod is a company that rents out powerful graphics cards (GPUs) over the "
            "internet, by the second. Making recordings needs a strong NVIDIA card; if this "
            "computer doesn't have one, the app can rent one for the time a dictation takes. "
            "Only the voices and their pace check run there. <b>Scripts aren't written on the "
            "rented GPU</b>: Claude or ChatGPT writes them (with your own key), or Gemma on this "
            "computer. Your jobs, recordings, grades, and transcripts stay on this computer."
        ))  # fmt: skip

        cost = Card("How long it takes, and what it costs")
        cost.body.addWidget(_text(
            "<b>Time:</b> recording one dictation usually keeps the rented GPU busy "
            "for about 20 to 30 minutes. Much of that is the GPU starting up and loading its "
            "programs; a second dictation right after is quicker."
        ))  # fmt: skip
        cost.body.addWidget(_text(
            "<b>Cost:</b> it's paid from credit you add to your own RunPod account, by the "
            "second while the GPU works. One dictation may cost up to a few dollars of credit, "
            "often less. When the credit runs out, renting stops (unless you turned on "
            "RunPod's auto-pay, which adds more from your card). The app also stops at "
            "your monthly limit (step 5)."
        ))  # fmt: skip
        cost.body.addWidget(_text(
            f"<b>Prices change.</b> The prices shown in step 5 are RunPod's from "
            f"{runpod.PRICES_AS_OF}; check RunPod's pricing page for today's before you start."
        ))  # fmt: skip
        self.pricing = link_button("Open RunPod's pricing page", runpod.PRICING_PAGE,
                                   "Opens runpod.io/pricing in your browser: today's prices "
                                   "per hour for each kind of GPU (Serverless).")  # fmt: skip
        cost.body.addWidget(self.pricing, 0, Qt.AlignmentFlag.AlignLeft)

        stops = Card("Does it stop by itself?")
        stops.body.addWidget(_text(
            "<b>Yes.</b> The app rents only RunPod's <i>Serverless</i> GPUs, set up so RunPod "
            "turns the GPU off by itself 30 seconds after its last job (step 5 → More options "
            "changes this), even if this app or your computer is closed. It never rents more "
            "than one at a time, and every job has a time limit, so a stuck GPU is stopped."
        ))  # fmt: skip
        stops.body.addWidget(_text(
            "<b>But:</b> anything you start yourself on RunPod's website, such as a "
            "<i>Pod</i>, keeps costing until you stop it there. To check, open RunPod's "
            "console and look at <b>Pods</b> and <b>Serverless</b>. At a glance also warns "
            "when something on your account is running."
        ))  # fmt: skip
        stops.body.addWidget(
            link_button(
                "Open RunPod's console",
                runpod.CONSOLE,
                "Opens RunPod's console in your browser: Pods and Serverless show "
                "what's running on your account.",
            ),  # fmt: skip
            0,
            Qt.AlignmentFlag.AlignLeft,
        )

        for w in (self.rented.glance, what, cost, stops, self.rented):
            self.content.addWidget(w)
        state.system.updated.connect(self.rented._show)

    def shown(self) -> None:
        self.rented.check_once()
