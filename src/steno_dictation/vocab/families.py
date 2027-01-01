"""Word families: expand a keyword to its inflections and derivations.

"confabulated" -> confabulate, confabulates, confabulating, confabulated, confabulation(s), ...
whichever form the user typed. Deterministic, so the same input always gives the same family,
and the UI shows it as checkboxes so users can drop odd relatives.

1. Base lemmas: the word itself if WordNet knows it, else lemminflect lemmas (dictionary,
   then rule-based for unknown words), else suffix stripping; kept only if in WordNet.
2. Derivations: Open English WordNet (CC BY 4.0) derivation/pertainym links followed
   *sense to sense*, so meanings don't drift ("objection" reaches "object" as in
   "to object", never "objectify"). Derived lemmas must also share a stem with a base lemma.
3. Inflections of every lemma: lemminflect (MIT), rule-based fallback for unknown words.
Multi-word terms ("blood spatter") inflect the head (last) word; the rest is fixed.
"""

import queue
import re
import threading
import unicodedata
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

from steno_dictation._paths import CACHE_DIR

WORDNET = "oewn:2024"
WN_DIR = CACHE_DIR / "wn"
MAX_HOPS = 2  # sense-to-sense derivation hops from the base lemmas
_UPOS = {"n": "NOUN", "v": "VERB", "a": "ADJ", "s": "ADJ", "r": "ADV"}
# (suffix, replacement) for base-lemma fallback; tried in order, longest first.
_SUFFIXES = (
    ("ications", "y"), ("ication", "y"), ("ations", "ate"), ("ation", "ate"), ("ions", "e"),
    ("ion", "e"), ("ions", ""), ("ion", ""), ("ments", ""), ("ment", ""), ("ness", ""),
    ("ingly", ""), ("ing", "e"), ("ing", ""), ("ied", "y"), ("ies", "y"), ("ed", "e"),
    ("ed", ""), ("ers", ""), ("er", ""), ("ly", ""), ("es", ""), ("s", ""),
)  # fmt: skip
# any alphabet's letters ("fiancé"), and an abbreviation's inner periods ("a.m."), as
# ``check.check_format`` allows them (2026-12-23: cut up, such a word was never found)
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’.-][^\W\d_]+)*")


@dataclass(frozen=True)
class WordFamily:
    term: str  # as the user typed it
    head: str  # the word that varies (last word of a phrase)
    prefix: tuple[str, ...]  # fixed words before the head: "blood" (spatter), "u.s." (attorney)
    lemmas: tuple[str, ...]  # base words in the family
    forms: tuple[str, ...]  # every accepted surface form of the head, lowercase
    in_dictionary: bool = True  # False: only rule-based inflections were possible
    removed: tuple[str, ...] = field(default=())  # forms the user unchecked
    in_compounds: bool = False  # also found inside a hyphenated word: "knife" in "knife-wielding"

    def without(self, *forms: str) -> "WordFamily":
        """The family minus forms the user unchecked in the UI."""
        drop = {_straight(f).lower() for f in forms}
        return replace(self, forms=tuple(f for f in self.forms if f not in drop),
                       removed=tuple(sorted({*self.removed, *drop})))  # fmt: skip

    def to_avoid(self) -> "WordFamily":
        """The family as a word to avoid (Noah, 2026-12-31): a hyphenated word with one of its
        forms in it counts too, and is found whole."""
        return replace(self, in_compounds=True)

    def find(self, text: str) -> list[str]:
        """Every occurrence in ``text`` (as written), in order."""
        return [text[a:b] for a, b in self.spans(text)]

    def spans(self, text: str) -> list[tuple[int, int]]:
        """(start, end) of every occurrence in ``text``, in order."""
        if not self.forms:
            return []
        heads = "|".join(sorted(map(_pattern, self.forms), key=len, reverse=True))
        lead = "".join(rf"{_pattern(w.rstrip('.'))}{_DOT if w.endswith('.') or _short(w) else ''}"
                       r"[\s-]+" for w in self.prefix)  # fmt: skip
        # not inside a longer word ("non-driver", "driver-side") unless ``in_compounds``, but
        # quotation marks, a dash typed "--", and the plural's apostrophe ("the drivers'
        # statements") aren't part of one
        before, after = (_BEFORE, _AFTER) if self.in_compounds else ("", "")
        pattern = re.compile(rf"(?<!\w)(?<!\w['’-]){before}{lead}(?:{heads})(?:['’]s)?{after}"
                             r"(?!['’-]?\w)", re.I)  # fmt: skip
        return [m.span() for m in pattern.finditer(text)]


_DOT = r"\.?"
# the rest of a hyphenated word, either side ("jack-o'-lantern")
_BEFORE = r"(?:\w+(?:['’]\w*)?-)*"
_AFTER = r"(?:-\w+(?:['’]\w+)?)*"


def _straight(text: str) -> str:
    return text.replace("’", "'")


def _pattern(word: str) -> str:
    """``word`` as a pattern: an apostrophe is found straight or curly ("O'Brien", "O’Brien")."""
    return re.escape(word).replace("'", "['’]")


def _short(word: str) -> bool:
    """An initial or a title, often written with a period: "Ulysses S. Grant", "Dr. Bell"."""
    return len(word) == 1 or word in ("dr", "jr", "mr", "mrs", "ms", "sr", "st")


def _wordnet():
    import wn

    wn.config.data_directory = str(WN_DIR)
    try:
        return wn.Wordnet(WORDNET)
    except wn.Error:
        Path(WN_DIR).mkdir(parents=True, exist_ok=True)
        try:  # once, the first time word families are needed (about 30 MB)
            wn.download(WORDNET, progress_handler=None)
        except Exception as e:  # noqa: BLE001 - offline, blocked, or a broken download
            from steno_dictation.errors import UserError

            raise UserError("The word list for word families (Open English WordNet, about 30 "
                            "MB) couldn't be downloaded. Check the internet connection, then "
                            "try again; it's downloaded only once.") from e  # fmt: skip
        return wn.Wordnet(WORDNET)


@cache
def _en():
    return _wordnet()


# ``wn`` keeps one SQLite connection per process, usable only on the thread that opened it, so
# every lookup runs on this one thread, whoever asks (the GUI asks from background threads).
class _OneThread:
    """Runs one call at a time on a thread of its own, a daemon: Python waits at exit for a
    ``ThreadPoolExecutor``'s threads, so closing the app during a lookup (or the word list's
    download) left it running unseen, and the next start handed itself to that dying copy."""

    def __init__(self, name: str):
        self._name, self._calls = name, queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._starting = threading.Lock()

    def submit(self, fn, *args) -> Future:
        with self._starting:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                self._thread.start()
        answer = Future()
        self._calls.put((answer, fn, args))
        return answer

    def _run(self) -> None:
        while True:
            answer, fn, args = self._calls.get()
            try:
                answer.set_result(fn(*args))
            except BaseException as e:  # noqa: BLE001 - raised where the answer is read
                answer.set_exception(e)


_WORDNET_THREAD = _OneThread("wordnet")


def _known(word: str) -> bool:
    return bool(_en().words(word))


def _base_lemmas(word: str) -> set[str]:
    from lemminflect import getAllLemmas, getAllLemmasOOV

    # Dictionary lemmas first, so "ran" -> run and "children" -> child (both are also WordNet
    # entries on their own, which would otherwise yield junk like "ranned").
    found = {lemma for lemmas in getAllLemmas(word).values() for lemma in lemmas if _known(lemma)}
    if not found and _known(word):
        found = {word}
    if not found:
        for upos in ("VERB", "NOUN", "ADJ"):
            found.update(lemma for lemma in getAllLemmasOOV(word, upos)[upos] if _known(lemma))
    if not found:
        for suffix, repl in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                cand = word[: -len(suffix)] + repl
                if _known(cand):
                    found.add(cand)
                    break
    return found


def _shares_stem(a: str, b: str) -> bool:
    n = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        n += 1
    return n >= 3 and n >= 0.5 * min(len(a), len(b))


def _derived_lemmas(bases: set[str]) -> set[str]:
    en = _en()
    seen_senses = set()
    frontier = [s for b in bases for w in en.words(b) for s in w.senses()]
    lemmas = set(bases)
    for _ in range(MAX_HOPS):
        nxt = []
        for sense in frontier:
            if sense.id in seen_senses:
                continue
            seen_senses.add(sense.id)
            for rel in ("derivation", "pertainym"):
                for d in sense.get_related(rel):
                    lemma = d.word().lemma().lower()
                    if " " not in lemma and any(_shares_stem(lemma, b) for b in bases):
                        lemmas.add(lemma)
                        nxt.append(d)
        frontier = nxt
    return lemmas


def _inflections(lemma: str, upos_list: set[str]) -> set[str]:
    from lemminflect import getAllInflections, getAllInflectionsOOV

    forms = {lemma}
    known = getAllInflections(lemma)
    for infl in known.values():
        forms.update(infl)
    if not known:  # rule-based: nouns and verbs only ("hemorrhagicer" is not a word)
        for upos in (upos_list or {"NOUN", "VERB"}) & {"NOUN", "VERB"}:
            for infl in getAllInflectionsOOV(lemma, upos).values():
                forms.update(infl)
    return {f.lower() for f in forms}


def _pos(lemma: str) -> set[str]:
    return {_UPOS[w.pos] for w in _en().words(lemma) if w.pos in _UPOS}


def expand(term: str) -> WordFamily:
    """The word family of ``term`` (cached)."""
    if threading.current_thread().name.startswith("wordnet"):
        return _expand(term)
    return _WORDNET_THREAD.submit(_expand, term).result()


@cache
def _expand(term: str) -> WordFamily:
    typed = _straight(unicodedata.normalize("NFC", term))
    raw = _WORD_RE.findall(typed)
    if not raw:
        raise ValueError(f"no word in keyword {term!r}")
    head = raw[-1].lower()
    # a period typed after a word stays with it: it may be written in the script ("U.S. attorney")
    prefix = tuple(typed[m.start() : m.end() + (typed[m.end()] == ".")].lower()
                   for m in list(_WORD_RE.finditer(typed))[:-1])  # fmt: skip
    if "." in head:  # an abbreviation ("a.m.") has no other forms
        return WordFamily(term, head, prefix, (head,), (head,))
    # Typed capitalized and unknown or only a proper noun in WordNet = a name ("Brady"):
    # match it exactly (plus possessive), never inflect it.
    if raw[-1][0].isupper() and all(w.lemma()[0].isupper() for w in _en().words(head)):
        return WordFamily(term, head, prefix, (head,), (head,), in_dictionary=False)
    bases = _base_lemmas(head)
    if not bases:  # not in the dictionary: rule-based inflections of the word itself
        forms = _inflections(head, {"NOUN", "VERB"})
        return WordFamily(term, head, prefix, (head,), tuple(sorted(forms)), in_dictionary=False)
    lemmas = _derived_lemmas(bases)
    forms = set()
    for lemma in lemmas:
        forms |= _inflections(lemma, _pos(lemma))
    forms.add(head)
    return WordFamily(term, head, prefix, tuple(sorted(lemmas)), tuple(sorted(forms)))
