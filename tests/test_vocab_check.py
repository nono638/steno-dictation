import pytest

from steno_dictation.vocab.check import check_format, check_term, conflicts


@pytest.mark.parametrize(
    "term, problem",
    [
        ("testify", None),
        ("blood spatter", None),
        ("o'clock", None),
        ("well-being", None),
        ("attorney’s fees", None),
        ("Dr. Bell", None),
        ("U.S. attorney", None),
        ("Dr.  .Bell", "letters only"),
        ("", "Type a word"),
        ("123", "Numbers"),
        ("C++", "letters only"),
        ("one two three four five", "at most 4 words"),
        ("x" * 41, "Too long"),
        ("hello!", "letters only"),
    ],
)
def test_check_format(term, problem):
    got = check_format(term)
    assert (got is None) if problem is None else (problem in got)


def test_a_dictionary_word_counts_its_family():
    check = check_term("testify")
    assert "testimony" in check.forms and not check.warning and not check.name


def test_a_made_up_word_is_usable_with_a_warning():
    made_up = check_term("flarbnog")
    assert made_up.warning and "isn't in the dictionary" in made_up.warning
    assert made_up.forms and not made_up.error


def test_a_capitalized_unknown_word_is_a_name_without_a_warning():
    brady = check_term("Brady")
    assert brady.name and not brady.warning


def test_a_term_that_cant_be_a_keyword_says_why_without_a_lookup():
    got = check_term("  42  ")
    assert got.term == "42" and "Numbers" in got.error and got.forms == ()


def test_a_word_that_is_both_required_and_forbidden_is_a_conflict():
    assert conflicts(["testify", "tree"], ["testimony", "dog"]) == [("testify", "testimony")]


def test_conflicts_skip_terms_that_cant_be_keywords():
    assert conflicts(["42", "testify"], ["!!", "testimony"]) == [("testify", "testimony")]


def test_job_files_reject_unusable_keywords_and_unknown_brief_kinds():
    from steno_dictation.jobs import JobError, parse_job

    with pytest.raises(JobError, match="Numbers"):
        parse_job("idea: y\ninclude: ['42']\nvariants: [{}]\n")
    with pytest.raises(JobError, match="briefs"):
        parse_job("idea: y\nbriefs: {poetry: rhyme}\nvariants: [{}]\n")
    job = parse_job("idea: y\nbriefs: {qa: Tense cross-examination.}\nvariants: [{}]\n")
    assert job.briefs == {"qa": "Tense cross-examination."}


def test_custom_brief_reaches_the_prompts():
    from steno_dictation.generate.script_gen import ScriptRequest, prompt_preview, system_prompt

    default = ScriptRequest("a fire", "qa")
    custom = ScriptRequest("a fire", "qa", brief="Tense cross-examination about a bridge.")
    assert "realistic courtroom testimony" in system_prompt(default)
    assert "Tense cross-examination about a bridge." in system_prompt(custom)
    plan = dict(prompt_preview(custom))["Planning request"]
    assert "Tense cross-examination about a bridge." in plan and "a fire" in plan


def test_the_longest_allowed_keyword_is_fine():
    assert check_format("x" * 40) is None
    assert check_format("one two three four") is None


def test_words_names_and_phrases_that_cannot_both_be_satisfied():
    officer = check_term("officer Brady")  # a name after an ordinary word
    assert officer.name and not officer.warning and officer.forms == ("officer brady",)
    # requiring "blood spatter" requires "spatter", so forbidding "spatter" can never work
    assert conflicts(["blood spatter"], ["spatter", "blood", "ink"]) == [
        ("blood spatter", "spatter"), ("blood spatter", "blood")]  # fmt: skip
    assert conflicts(["spatter"], ["blood spatter"]) == []  # "spatter" alone is fine


def test_use_budget_is_one_use_per_40_words_but_never_below_the_most_for_one_word():
    from steno_dictation.vocab.check import MAX_USES, use_budget

    assert use_budget(1000) == 25 and use_budget(450) == 11
    assert use_budget(100) == MAX_USES == 5


def test_conflicts_leave_out_the_forms_the_user_unchecked():
    class Family:
        def __init__(self, forms):
            self.prefix, self.forms = (), forms

        def find(self, text):
            return [f for f in self.forms if f in text.split()]

        def to_avoid(self):
            return self

    class Rule:
        def __init__(self, term, *forms):
            self.term, self._family = term, Family(forms)

        def family(self):
            return self._family

    avoid = [Rule("testimony", "testimony", "testimonies")]
    assert conflicts([Rule("testify", "testify", "testimony")], avoid) == [("testify", "testimony")]
    assert conflicts([Rule("testify", "testify")], avoid) == []  # "testimony" unchecked


@pytest.mark.parametrize("term", ["fiancé", "José", "résumé", "a.m.", "U.S."])
def test_every_word_that_is_accepted_can_be_found(term):
    from steno_dictation.vocab.families import expand

    assert check_format(term) is None
    text = f"He said {term} twice, {term}."
    assert len(expand(term).find(text)) == 2 and check_term(term).warning is None
    assert expand(term).find("He said nothing of the sum or the arm.") == []
