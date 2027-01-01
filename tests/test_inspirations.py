"""The ready-made topics (generate/inspirations.yaml) and their loader."""

import random
import re
from collections import Counter

import pytest

from steno_dictation.generate import inspirations
from steno_dictation.generate.script_gen import CATEGORIES


def words(text: str) -> int:
    return len(text.split())


def test_about_200_ideas_mostly_zany():
    items = inspirations.load()
    assert len(items) >= 190
    tones = Counter(i.tone for i in items)
    assert set(tones) == set(inspirations.TONES)
    assert 0.04 <= tones["classic"] / len(items) <= 0.08  # about 5% classic, on purpose


def test_ids_titles_and_ideas_are_unique():
    items = inspirations.load()
    for key in ("id", "title", "idea"):
        values = [getattr(i, key).lower() for i in items]
        dupes = [v for v, n in Counter(values).items() if n > 1]
        assert not dupes, f"repeated {key}: {dupes}"
    assert all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", i.id) for i in items)


def test_no_near_duplicates():
    """No two ideas share most of their words (a copy with a few words changed)."""
    stop = {
        "the",
        "a",
        "an",
        "of",
        "and",
        "to",
        "in",
        "on",
        "about",
        "testifies",
        "over",
        "after",
        "her",
        "his",
        "their",
        "its",
        "for",
        "with",
        "from",
        "is",
        "by",
        "at",
    }
    sets = [(i.id, {w for w in re.findall(r"[a-z']+", i.idea.lower()) if w not in stop})
            for i in inspirations.load()]  # fmt: skip
    for n, (a, wa) in enumerate(sets):
        for b, wb in sets[n + 1 :]:
            assert len(wa & wb) / min(len(wa), len(wb)) < 0.5, (a, b)


def test_lengths_and_categories():
    items = inspirations.load()
    for i in items:
        assert 2 <= words(i.title) <= 6, i.id
        assert 25 <= words(i.idea) <= 70, (i.id, words(i.idea))
        assert i.category in CATEGORIES, i.id
        assert i.tags, i.id
        assert i.idea[-1] in '.?!"', i.id  # whole sentences
    cats = Counter(i.category for i in items)
    assert set(cats) == set(CATEGORIES)  # every kind of script has ideas
    assert all(n >= 20 for n in cats.values()), cats
    assert len({t for i in items for t in i.tags}) >= 15  # many legal settings


def test_random_pick_respects_filters():
    rng = random.Random(4)
    for _ in range(50):
        assert inspirations.random_pick(categories="jury_charge", rng=rng).category == (
            "jury_charge"
        )
        assert inspirations.random_pick(tone="classic", rng=rng).tone == "classic"
    pick = inspirations.random_pick(categories=["literary", "qa"], rng=rng)
    assert pick.category in ("literary", "qa")


def test_random_pick_avoids_the_current_idea():
    rng = random.Random(4)
    two = inspirations.choose("classic", "jury_charge")
    assert len(two) == 2
    for _ in range(10):
        assert inspirations.random_pick("classic", "jury_charge", rng, two[0].idea) == two[1]


def test_random_pick_gives_the_current_idea_when_it_is_the_only_one():
    classics = inspirations.choose("classic", "literary")
    assert len(classics) == 1  # avoiding it would leave none, so it's given
    assert inspirations.random_pick("classic", "literary", avoid=classics[0].idea) == classics[0]


def test_random_pick_of_an_unknown_kind_falls_back_to_all_ideas():
    rng = random.Random(4)
    picks = [inspirations.random_pick(categories="sonnet", rng=rng) for _ in range(30)]
    assert all(p in inspirations.load() for p in picks)
    assert len({p.category for p in picks}) > 1  # from every kind, not one


def test_search_matches_every_word_in_titles_ideas_and_tags():
    found = inspirations.choose(text="LLAMA wedding")
    assert [i.id for i in found] == ["llama-wedding-crash"]
    assert inspirations.choose(text="maritime")  # tags count
    assert inspirations.choose(text="no such zebra xylophone") == []


def test_an_idea_is_found_again_whatever_its_spacing():
    one = inspirations.load()[7]
    assert inspirations.by_idea("  " + one.idea.replace(" ", "\n ", 3)) == one
    assert inspirations.by_idea("a warehouse fire") is None


@pytest.mark.parametrize(
    ("entries", "said"),
    [({"id": "x"}, "expected a list"),
     (["just an idea"], "entry 1 isn't a mapping"),
     ([{"id": "x", "title": "A b", "category": "qa", "tone": "zany"}], "entry 1 has no 'idea'"),
     ([{"id": "x", "title": "A b", "category": "poem", "tone": "zany", "idea": "x"}],
      "unknown")],
)  # fmt: skip
def test_bad_entries_are_reported(entries, said):
    with pytest.raises(ValueError, match=said):
        inspirations._parse(entries)


def test_a_tone_gives_only_ideas_of_that_tone():
    for tone in inspirations.TONES:
        assert {i.tone for i in inspirations.choose(tone)} == {tone}
    rng = random.Random(4)  # of a kind there isn't any of: still the tone asked for
    assert {inspirations.random_pick("classic", "sonnet", rng).tone for _ in range(40)} == {
        "classic"
    }


def test_any_other_idea_can_come_after_this_one():
    """Whatever its text sorts next to."""
    ordered = sorted(inspirations.load(), key=lambda i: i.idea)
    rng = random.Random(4)
    for current in (ordered[0], ordered[-1]):
        picks = {inspirations.random_pick(rng=rng, avoid=current.idea) for _ in range(300)}
        assert current not in picks and len(picks) > 100
