import pytest

from steno_dictation.textnorm import align, edit_distance, normalize_words, word_errors


def test_numbers_ordinals_times_are_spelled_out():
    assert normalize_words("March 4th, 1985 at 10:30 a.m.") == normalize_words(
        "march fourth nineteen eighty-five at ten thirty AM"
    )


def test_large_numbers_and_oh_minutes():
    assert normalize_words("1,000") == ["one", "thousand"]
    assert normalize_words("9:05") == ["nine", "oh", "five"]


def test_punctuation_and_case_ignored():
    assert normalize_words("Objection, Your Honor!") == ["objection", "your", "honor"]


def test_edit_distance():
    assert edit_distance(list("abc"), list("abc")) == 0
    assert edit_distance(list("abc"), list("axc")) == 1
    assert edit_distance([], list("ab")) == 2


def test_align_matches_substitutions_and_deletions():
    ref = "the quick brown fox jumps".split()
    assert align(ref, "the quick fox jumps high".split()) == [0, 1, None, 2, 3]
    assert align(ref, "a quick brown fox jumps".split()) == [0, 1, 2, 3, 4]
    assert align([], ["a"]) == []
    assert align(["a"], []) == [None]


def test_word_errors():
    assert word_errors("I was at home.", "I was home") == (1, 4)


def test_four_digit_years_read_as_years_and_other_numbers_as_numbers():
    assert normalize_words("1100 1985 2099") == normalize_words(
        "eleven hundred nineteen eighty-five twenty ninety-nine"
    )
    assert normalize_words("1099 2100") == normalize_words(
        "one thousand and ninety-nine two thousand one hundred"
    )
    assert normalize_words("10985 450") == normalize_words(
        "ten thousand nine hundred and eighty-five four hundred and fifty"
    )
    assert normalize_words("1,985") == normalize_words("one thousand nine hundred and eighty-five")


def test_clock_minutes_read_as_said():
    assert normalize_words("3:00") == ["three", "o'clock"]
    assert normalize_words("3:01 3:09 3:10 3:11") == (
        "three oh one three oh nine three ten three eleven".split()
    )


def test_edit_distance_counts_insertions_deletions_and_substitutions():
    assert edit_distance(list("abc"), list("xabcy")) == 2  # two insertions
    assert edit_distance(list("abcd"), list("bd")) == 2  # two deletions
    assert edit_distance(list("kitten"), list("sitting")) == 3
    assert edit_distance(list("ab"), list("ba")) == 2
    assert word_errors("the cat sat on the mat", "a cat sat on mat today") == (3, 6)


def test_align_with_insertions_keeps_each_word_on_its_match():
    ref = "he went home".split()
    assert align(ref, "and then he went straight home".split()) == [2, 3, 5]
    assert align(ref, "he went home now".split()) == [0, 1, 2]
    assert align(ref, "well he went home".split()) == [1, 2, 3]
    assert align("a b c d".split(), "x b y d".split()) == [0, 1, 2, 3]  # substitutions


# --- long takes (2026-11-11): exact for short inputs, anchored for long ones -----------------


def _old_edit_distance(ref, hyp):  # the pure-Python version this replaced, for comparison
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1]


def _old_align(ref, hyp):
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1,
                          d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]))  # fmt: skip
    out = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        if d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            out[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif d[i][j] == d[i - 1][j] + 1:
            i -= 1
        else:
            j -= 1
    return out


def _speech(n, seed, vocab=3000):
    """``n`` words of fake testimony (common words repeat, rare ones don't), and what a speech
    recognizer might hear: about 3% of the words dropped, changed, or with one added."""
    import random

    rng = random.Random(seed)
    words = [f"w{int(rng.paretovariate(1.0)) % vocab}" for _ in range(n)]
    heard = []
    for w in words:
        roll = rng.random()
        if roll < 0.01:
            continue  # dropped
        if roll < 0.02:
            heard.append("zz")  # misheard
        elif roll < 0.03:
            heard += [w, "uh"]  # one added
        else:
            heard.append(w)
    return words, heard


def test_short_alignments_and_distances_are_the_same_as_before():
    import random

    rng = random.Random(7)
    for _ in range(300):
        ref = rng.choices("abcde", k=rng.randint(0, 12))
        hyp = rng.choices("abcdef", k=rng.randint(0, 12))
        assert align(ref, hyp) == _old_align(ref, hyp), (ref, hyp)
        assert edit_distance(ref, hyp) == _old_edit_distance(ref, hyp), (ref, hyp)
    ref, hyp = _speech(400, seed=1)
    assert align(ref, hyp) == _old_align(ref, hyp)
    assert edit_distance(ref, hyp) == _old_edit_distance(ref, hyp)


def test_errors_counted_from_an_alignment_are_the_edit_distance():
    import random

    from steno_dictation.textnorm import alignment_errors

    rng = random.Random(3)
    for _ in range(200):
        ref = rng.choices("abcd", k=rng.randint(0, 10))
        hyp = rng.choices("abcde", k=rng.randint(0, 10))
        assert alignment_errors(ref, hyp, align(ref, hyp)) == _old_edit_distance(ref, hyp)


def test_long_takes_aligned_in_pieces_count_the_same_errors(monkeypatch):
    """Anchored on words both sides have once, exact between them: the same WER as aligning
    the whole take at once."""
    from steno_dictation import textnorm

    for seed in range(3):
        ref, hyp = _speech(1500, seed=seed)
        whole = textnorm.align(ref, hyp)
        monkeypatch.setattr(textnorm, "EXACT_CELLS", 2_000)  # force the pieces
        pieces = textnorm.align(ref, hyp)
        monkeypatch.undo()
        assert textnorm.alignment_errors(ref, hyp, pieces) == edit_distance(ref, hyp)
        same = sum(a == b for a, b in zip(whole, pieces, strict=True))
        assert same / len(ref) > 0.99


def test_an_hour_long_take_aligns_in_seconds_and_little_memory():
    """60 minutes at 350 WPM is about 21,000 words; the whole table took ~1.8 GB and minutes.
    Under a second here (with tracemalloc on); the time limit leaves room for a busy machine."""
    import time
    import tracemalloc

    from steno_dictation.textnorm import alignment_errors

    ref, hyp = _speech(25_000, seed=11)
    tracemalloc.start()
    try:
        started = time.perf_counter()
        mapping = align(ref, hyp)
        took = time.perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert took < 20.0 and peak < 150_000_000, (took, peak)
    errors = alignment_errors(ref, hyp, mapping)
    assert errors <= 0.035 * len(ref)  # about the 3% the recognizer got wrong, not more
    heard = sum(j is not None and ref[i] == hyp[j] for i, j in enumerate(mapping))
    assert heard / len(ref) > 0.97


def test_a_long_stretch_with_nothing_in_common_still_aligns(monkeypatch):
    from steno_dictation import textnorm

    monkeypatch.setattr(textnorm, "EXACT_CELLS", 100)
    ref, hyp = ["a"] * 50, ["b"] * 30  # no word in common to anchor on
    mapping = textnorm.align(ref, hyp)
    assert len(mapping) == 50 and textnorm.alignment_errors(ref, hyp, mapping) == 50
    assert [j for j in mapping if j is not None] == sorted({j for j in mapping if j is not None})
    assert textnorm.align(["a"] * 20, []) == [None] * 20


def test_a_long_stretch_of_a_few_words_said_over_and_over_aligns_a_window_at_a_time(monkeypatch):
    """No word occurs just once, so there's nothing to anchor on: windows, still exact."""
    from steno_dictation import textnorm

    ref, hyp = _speech(3000, seed=4, vocab=20)
    monkeypatch.setattr(textnorm, "EXACT_CELLS", 40_000)
    monkeypatch.setattr(textnorm, "WINDOW", 150)
    mapping = textnorm.align(ref, hyp)
    assert textnorm.alignment_errors(ref, hyp, mapping) == edit_distance(ref, hyp)
    used = [j for j in mapping if j is not None]
    assert used == sorted(set(used))  # in order, each heard word once


# --- mutation sweep, 2026-12-31: long takes with the trouble recordings really have ------------
def _in_pieces(monkeypatch, cells=2_000, window=60):
    from steno_dictation import textnorm

    monkeypatch.setattr(textnorm, "EXACT_CELLS", cells)
    monkeypatch.setattr(textnorm, "WINDOW", window)
    return textnorm


def test_a_long_stretch_the_voice_skipped_is_one_gap_and_the_rest_lines_up(monkeypatch):
    textnorm = _in_pieces(monkeypatch)
    ref = [f"w{i}" for i in range(900)]
    hyp = ref[:300] + ref[650:]  # 350 words never said
    assert textnorm.align(ref, hyp) == (
        list(range(300)) + [None] * 350 + list(range(300, 550))
    )  # fmt: skip
    extra = ref[:300] + [f"x{i}" for i in range(350)] + ref[300:]  # said twice, garbled, say
    assert textnorm.align(ref, extra) == list(range(300)) + list(range(650, 1250))


@pytest.mark.parametrize("source, place", [(880, 15), (15, 880), (400, 500)])
def test_a_rare_word_heard_in_the_wrong_place_doesnt_drag_the_rest_along(
    monkeypatch, source, place
):
    textnorm = _in_pieces(monkeypatch)
    ref = [f"w{i}" for i in range(900)]
    hyp = [w for i, w in enumerate(ref) if i != source]
    hyp.insert(place, ref[source])
    mapping = textnorm.align(ref, hyp)
    right = sum(j is not None and ref[i] == hyp[j] for i, j in enumerate(mapping))
    assert right == 899 and textnorm.alignment_errors(ref, hyp, mapping) == 2


@pytest.mark.parametrize("before, after", [
    ([], ["c"]), (["c"], []), ([], ["a", "zz"]), (["zz"], ["zz"]), (["a", "b"], ["b", "a"]),
])  # fmt: skip
def test_words_added_at_either_end_of_a_long_take_are_only_that(monkeypatch, before, after):
    """Whisper hears a word in the silence before or after the dictation."""
    textnorm = _in_pieces(monkeypatch)
    ref = ["a", "b"] + [f"w{i % 400}" for i in range(500)] + ["a", "b"]
    hyp = before + ref + after
    mapping = textnorm.align(ref, hyp)
    assert textnorm.alignment_errors(ref, hyp, mapping) == len(before) + len(after)
    ends = [ref[i] == hyp[j] for i, j in enumerate(mapping) if j is not None]
    assert len(ends) == len(ref) and all(ends)
    # the same the other way around: the voice left those words out
    back = textnorm.align(hyp, ref)
    assert textnorm.alignment_errors(hyp, ref, back) == len(before) + len(after)


def test_a_repetitive_stretch_inside_an_ordinary_take_leaves_the_rest_aligned(monkeypatch):
    """ "Yes, sir." two hundred times: no anchors there, and the testimony around it has them."""
    textnorm = _in_pieces(monkeypatch)
    start, end = ([f"{k}{i}" for i in range(150)] for k in "se")
    start[20:20] = ["no", "no", "no"]  # said again, so nothing to anchor on either
    ref = start + ["yes", "sir"] * 100 + end
    hyp = ["um"] + start[:70] + start[71:] + ["yes", "sir"] * 97 + end[:-1]
    mapping = textnorm.align(ref, hyp)
    assert textnorm.alignment_errors(ref, hyp, mapping) == edit_distance(ref, hyp)
    used = [j for j in mapping if j is not None]
    assert used == sorted(set(used))
    assert mapping[:70] == list(range(1, 71)) and mapping[70] is None


def test_repeated_answers_never_share_a_heard_word(monkeypatch):
    textnorm = _in_pieces(monkeypatch, cells=400, window=12)
    ref = ["so"] + ["no"] * 90 + ["right"]
    hyp = ["oh"] + ["no"] * 84 + ["bye"]
    mapping = textnorm.align(ref, hyp)
    used = [j for j in mapping if j is not None]
    assert used == sorted(set(used))


def test_an_hour_of_a_few_words_takes_little_memory_too():
    """Nothing to anchor on: the whole table would be ~580 MB."""
    import tracemalloc

    from steno_dictation.textnorm import alignment_errors

    ref, hyp = _speech(12_000, seed=5, vocab=12)
    tracemalloc.start()
    try:
        mapping = align(ref, hyp)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 100_000_000, peak
    assert alignment_errors(ref, hyp, mapping) <= 0.035 * len(ref)


@pytest.mark.parametrize("written, heard", [
    ("It was 50 percent.", "It was 50%."),  # the key as a reporter writes it, and Whisper
    ("about 8 a.m.", "about 8am"), ("at 8:15 a.m. sharp", "at 8:15AM sharp"),
    ("a 3.5 inch gash", "a three point five inch gash"), ("0.08", "zero point zero eight"),
    ("It cost $5,000.00.", "It cost $5,000."), ("the 1,000th case", "the one thousandth case"),
    ("José García", "Jose Garcia"), ("don’t", "don't"),
])  # fmt: skip
def test_the_same_thing_written_two_ways_is_heard_right(written, heard):
    """2026-12-31: each counted as misheard, and a decimal as one word, "threefive"."""
    assert word_errors(written, heard)[0] == 0


def test_numbers_with_points_in_them_are_told_apart():
    assert normalize_words("$5.50") == ["five", "fifty"]
    assert word_errors("3.5", "35")[0] > 0 and word_errors("3.5", "3.6")[0] == 1
    assert normalize_words("In 1985. Then 7.") == "in nineteen eighty five then seven".split()
    assert normalize_words("at 10.") == ["at", "ten"]
