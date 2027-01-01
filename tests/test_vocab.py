import pytest

from steno_dictation.errors import UserError
from steno_dictation.vocab import KeywordRule, check_keywords, expand, families
from steno_dictation.vocab.check import conflicts


def test_any_form_expands_to_the_same_family():
    fam = expand("confabulated")
    assert {"confabulate", "confabulates", "confabulating", "confabulation"} <= set(fam.forms)
    assert set(expand("confabulation").forms) == set(fam.forms)


def test_derivations_follow_senses_not_words():
    forms = set(expand("objection").forms)
    assert {"object", "objected", "objector", "objections"} <= forms
    assert "objectify" not in forms  # "object" the noun (a thing) is a different sense


def test_inflected_input_uses_dictionary_lemma():
    assert {"run", "runs", "running"} <= set(expand("ran").forms)
    assert "ranned" not in expand("ran").forms
    assert "childrens" not in expand("children").forms


def test_names_are_not_inflected():
    assert expand("Brady").forms == ("brady",)


def test_phrase_inflects_head_only():
    fam = expand("blood spatter")
    hits = fam.find("Blood spatters on the wall, the blood-spattered coat, and spatter alone.")
    assert hits == ["Blood spatters", "blood-spattered"]


def test_find_respects_word_boundaries_and_possessives():
    fam = expand("perjury")
    assert fam.find("Perjury's cost; perjured testimony; superjury") == ["Perjury's", "perjured"]


def test_unchecked_forms_are_removed():
    fam = expand("testify").without("testimonial", "testimonials")
    assert "testimonial" not in fam.forms and "testimonial" in fam.removed
    assert fam.find("a testimonial") == []


def test_check_keywords_include_exclude():
    text = "He confabulated twice. The confabulation was obvious. No objection."
    report = check_keywords(
        text,
        [
            KeywordRule("confabulate", min_count=2),
            KeywordRule("perjury"),
            KeywordRule("objects", exclude=True),
        ],
    )
    assert report.counts["confabulate"] == 2
    assert report.missing == [("perjury", 0, 1)]
    assert report.forbidden == {"objects": ["objection"]}
    assert not report.ok


def test_derived_words_must_share_the_stem():
    assert "dying" in expand("die").forms and "death" not in expand("die").forms
    from steno_dictation.vocab.families import _shares_stem

    for a, b, same in [("testify", "testimony", True), ("bat", "batter", True),
                       ("batter", "batman", True), ("ab", "abc", False),
                       ("conference", "conflagration", False),  # 4 letters of 10: too few
                       ("persecute", "prosecute", False),
                       ("prosecute", "persecute", False), ("cot", "cat", False)]:  # fmt: skip
        assert _shares_stem(a, b) is same, (a, b)


def test_an_unknown_inflected_word_falls_back_to_its_dictionary_base():
    fam = expand("testifications")
    assert fam.in_dictionary and "testify" in fam.lemmas and "testimony" in fam.forms


def test_a_name_after_an_ordinary_word_is_matched_exactly():
    fam = expand("officer Brady")
    assert fam.prefix == ("officer",) and fam.forms == ("brady",) and not fam.in_dictionary


def test_unchecked_forms_of_a_rule_do_not_count():
    rule = KeywordRule("testify", removed_forms=("testimonial",))
    assert check_keywords("a testimonial", [rule]).counts == {"testify": 0}
    assert check_keywords("she testified", [rule]).summary() == "keywords OK: testify x1"


def test_a_report_with_no_rules_says_so():
    report = check_keywords("anything", [])
    assert report.ok and report.summary() == "no keyword rules"


def test_a_keyword_without_a_word_is_refused():
    with pytest.raises(ValueError, match="no word in keyword"):
        expand("42 -- !")


def test_a_family_with_every_form_unchecked_finds_nothing():
    fam = expand("testify")
    assert fam.without(*fam.forms).find("She testified about her testimony.") == []


@pytest.fixture
def no_word_list(monkeypatch):
    """The word list isn't on this computer yet: opening it fails until it's downloaded."""
    import wn

    opened, downloads = [], []

    def open_list(name):
        opened.append(name)
        if not downloads:
            raise wn.Error("no such lexicon")
        return "the word list"

    monkeypatch.setattr(wn, "Wordnet", open_list)
    monkeypatch.setattr(wn, "download", lambda name, **kw: downloads.append(name))
    return opened, downloads


def test_the_word_list_is_downloaded_once_when_it_is_missing(no_word_list):
    opened, downloads = no_word_list
    assert families._wordnet() == "the word list"
    assert downloads == [families.WORDNET] and opened == [families.WORDNET] * 2


def test_a_word_list_that_cant_be_downloaded_is_a_plain_message(no_word_list, monkeypatch):
    import wn

    def offline(name, **kw):
        raise OSError("getaddrinfo failed")

    monkeypatch.setattr(wn, "download", offline)
    with pytest.raises(UserError, match="couldn't be downloaded. Check the internet") as e:
        families._wordnet()
    assert "getaddrinfo" not in str(e.value)


@pytest.mark.parametrize("term, text, found", [
    ("driver's license", "His driver’s license and driver's licenses.",
     ["driver’s license", "driver's licenses"]),
    ("attorney’s fees", "The attorney's fees.", ["attorney's fees"]),
    ("O'Brien", "Mr. O’Brien’s car.", ["O’Brien’s"]),
    ("U.S. attorney", "The U.S. Attorney called.", ["U.S. Attorney"]),
    ("Lt. Moore", "Lt. Moore, then Lt Moore.", ["Lt. Moore", "Lt Moore"]),
    ("J.R. Ewing", "J.R. Ewing left.", ["J.R. Ewing"]),
    ("Dr. Bell", "Dr. Bell and Dr Bell.", ["Dr. Bell", "Dr Bell"]),
    ("Dr Bell", "Dr. Bell and Dr Bell.", ["Dr. Bell", "Dr Bell"]),
    ("Ulysses S Grant", "Ulysses S. Grant won.", ["Ulysses S. Grant"]),
    ("no Bell", "He said no. Bell left.", []),  # not an initial or a title
    ("blood spatter", "There was blood. Spatter covered the wall.", []),  # two sentences
])  # fmt: skip
def test_apostrophes_and_abbreviations_are_found_as_written(term, text, found):
    family = expand(term)
    assert family.find(text) == found
    assert [text[a:b] for a, b in family.spans(text)] == found  # places in the text itself


@pytest.mark.parametrize("word, text, found", [
    ("driver", "The drivers' statements", ["drivers"]),
    ("driver", "the drivers’ statements", ["drivers"]),
    ("James", "in James' car", ["James"]),
    ("knife", "the knife--I saw it", ["knife"]),
    ("knife", "I saw it--knife and all", ["knife"]),
    ("guilty", "the word 'guilty' was", ["guilty"]),
    ("driver", "the driver's car", ["driver's"]),
    ("driver", "a non-driver, or the driver-side door", []),
])  # fmt: skip
def test_marks_around_a_word_dont_hide_it(word, text, found):
    """2026-12-30: a forbidden word before "--" was recorded; a required "drivers'" refused."""
    assert expand(word).find(text) == found


@pytest.mark.parametrize("word, text, found", [
    ("knife", "The knife-wielding man had a knife.", ["knife-wielding", "knife"]),
    ("knife", "A Pocket-Knife, and two jack-knives.", ["Pocket-Knife", "jack-knives"]),
    ("lantern", "the jack-o'-lantern's light", ["jack-o'-lantern's"]),
    ("side", "a driver's-side-door dent", ["driver's-side-door"]),
    ("knife", "it--knife and all--was gone", ["knife"]),  # a dash isn't a hyphen
    ("blood spatter", "a blood-spatter-covered wall", ["blood-spatter-covered"]),
    ("clock", "at nine o'clock", []),
    ("knife", "the penknife-shaped key", []),  # only a whole part of the word counts
])  # fmt: skip
def test_a_word_to_avoid_counts_inside_a_hyphenated_word(word, text, found):
    """Noah, 2026-12-31: avoiding "knife" also disallows "knife-wielding"."""
    assert KeywordRule(word, exclude=True).family().find(text) == found


def test_a_required_word_must_still_appear_by_itself():
    text = "The knife-wielding man."
    required, avoided = KeywordRule("knife"), KeywordRule("knife", exclude=True)
    assert check_keywords(text, [required]).missing == [("knife", 0, 1)]
    assert check_keywords(text, [avoided]).forbidden == {"knife": ["knife-wielding"]}


def test_an_unchecked_form_is_allowed_in_a_hyphenated_word_too():
    rule = KeywordRule("knife", exclude=True, removed_forms=("knives",))
    assert rule.family().find("jack-knives and a jack-knife") == ["jack-knife"]


def test_requiring_a_hyphenated_word_with_an_avoided_one_in_it_is_a_conflict():
    assert conflicts(["knife-wielding"], ["knife"]) == [("knife-wielding", "knife")]
    assert conflicts(["knife"], ["knife-wielding"]) == []


def test_word_families_can_be_asked_for_from_any_thread():
    """The word list works only on the thread that opened it."""
    from concurrent.futures import ThreadPoolExecutor

    words = ["harvest", "lantern", "whisper"]
    first = expand(words[0]).forms
    with ThreadPoolExecutor(1) as pool:
        others = list(pool.map(lambda w: expand(w).forms, words[1:]))
    assert all(f"{w}s" in forms for w, forms in zip(words, [first, *others], strict=True))
