"""Pages register themselves on import (see ``base``); ``order`` sets the sidebar order."""

from steno_dictation.gui.pages import (  # noqa: F401
    audio,
    grade,
    help,
    idea,
    make,
    progress,
    quick,
    rent_gpu,
    results,
    review,
    scripts,
    settings,
    setup,
)
from steno_dictation.gui.pages.base import PAGES, Page, register


def ordered() -> list[type[Page]]:
    return sorted(PAGES.values(), key=lambda c: c.order)


__all__ = ["PAGES", "Page", "ordered", "register"]
