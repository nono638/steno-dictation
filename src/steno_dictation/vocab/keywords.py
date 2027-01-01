"""Include/exclude keyword constraints on a script (spec §11), checked after generation.

Any member of a word family counts: requiring "confabulate" is satisfied by "confabulation".
Excluding a word bans its whole family, also inside a hyphenated word ("knife-wielding").
"""

from dataclasses import dataclass, field

from steno_dictation.vocab.families import WordFamily, expand


@dataclass(frozen=True)
class KeywordRule:
    term: str
    min_count: int = 1  # includes: occurrences required (any family member)
    exclude: bool = False
    removed_forms: tuple[str, ...] = ()  # forms the user unchecked

    def family(self) -> WordFamily:
        fam = expand(self.term)
        if self.removed_forms:
            fam = fam.without(*self.removed_forms)
        return fam.to_avoid() if self.exclude else fam


@dataclass
class KeywordReport:
    counts: dict[str, int] = field(default_factory=dict)  # term -> occurrences found
    missing: list[tuple[str, int, int]] = field(default_factory=list)  # (term, have, need)
    forbidden: dict[str, list[str]] = field(default_factory=dict)  # term -> forms found

    @property
    def ok(self) -> bool:
        return not self.missing and not self.forbidden

    def summary(self) -> str:
        if self.ok and not self.counts and not self.forbidden:
            return "no keyword rules"
        if self.ok:
            return "keywords OK: " + ", ".join(f"{t} x{n}" for t, n in self.counts.items())
        parts = [f"missing {t!r} ({have}/{need})" for t, have, need in self.missing]
        parts += [f"excluded {t!r} found: {', '.join(f)}" for t, f in self.forbidden.items()]
        return "; ".join(parts)


def check_keywords(text: str, rules: list[KeywordRule]) -> KeywordReport:
    report = KeywordReport()
    for rule in rules:
        hits = rule.family().find(text)
        report.counts[rule.term] = len(hits)
        if rule.exclude:
            if hits:
                report.forbidden[rule.term] = sorted({h.lower() for h in hits})
        elif len(hits) < rule.min_count:
            report.missing.append((rule.term, len(hits), rule.min_count))
    return report
