"""The people in a script come from names.txt, picked by the app and not by the writer
(2026-12-24: nearly everyone was called Vance), and opposing counsel asks questions the way a
transcript shows it: a BY line, then Q. and A."""

import json
import re
from collections import Counter

import pytest

from steno_dictation.generate import ScriptGenerator, ScriptRequest, script_gen
from steno_dictation.generate.names import LISTS, OTHERS, last_name, load, pick
from steno_dictation.generate.script_gen import (
    build_cast,
    clean_chunk,
    prompt_preview,
    question_lines,
    questions_as_q,
    settle_names,
    system_prompt,
    who_asks,
)
from steno_dictation.llm import ChatResult
from steno_dictation.pipeline.cast import speaker_genders
from steno_dictation.pipeline.script import parse_script
from steno_dictation.wordcount import CountMethod


@pytest.fixture
def real_names(monkeypatch):
    monkeypatch.setattr("steno_dictation.generate.names.pick", pick)  # (conftest turns it off)


# --- the list --------------------------------------------------------------------------------
def test_the_list_has_a_few_hundred_names_the_labels_can_carry():
    lists = load()
    assert set(lists) == set(LISTS)
    assert len(lists["women"]) >= 125 and len(lists["men"]) >= 125
    assert len(lists["well-known"]) >= 50
    assert {"Nicole Greene"} <= set(lists["women"])
    assert {"Karl Marx", "Abraham Lincoln"} <= set(lists["well-known"])
    people = lists["women"] + lists["men"]
    lasts = Counter(last_name(p).lower() for p in people)
    assert [n for n, times in lasts.items() if times > 1] == []
    assert not {"vance", "sterling", "thorne"} & set(lasts)  # the writer's own favorites
    for p in people:
        assert re.fullmatch(r"[A-Z][a-z]+(-[A-Z][a-z]+)? [A-Z][A-Za-z'\-]+", p), p
        label = f"MR. {last_name(p).upper()}"
        assert parse_script(f"BY {label}:\nQ. Yes?\nA. No.\n").speakers == [label, "A"]


def test_names_are_spread_out_repeatable_and_all_different():
    picks = [pick(str(n)) for n in range(400)]
    assert pick("7") == picks[7]
    for n in picks:
        everyone = [n.examiner, n.opposing, n.judge, n.woman, n.man, *n.women, *n.men]
        assert len({last_name(p) for p in everyone}) == len(everyone)
        assert len(n.women) == len(n.men) == OTHERS
    witnesses = Counter(n.woman for n in picks)
    assert len(witnesses) > 90 and max(witnesses.values()) < 15
    assert {n.witness_is for n in picks} == {"female", "male"}
    assert len({n.known for n in picks}) > 50


def test_names_already_used_are_left_out():
    first = pick("7")
    again = pick("7", avoid=f"State v. Doe; people: {first.woman}, Mr. {last_name(first.examiner)}")
    used = {last_name(p) for p in (again.examiner, again.judge, again.man, again.woman,
                                   again.opposing, *again.men, *again.women)}  # fmt: skip
    assert not {last_name(first.woman), last_name(first.examiner)} & used


# --- the plan --------------------------------------------------------------------------------
NAMES = pick("a plan")
PLAN = {
    "caption": "State v. Vance",
    "examiner_last_name": "Sterling",
    "opposing_last_name": "OKAFOR",
    "judge_last_name": "Thorne",
    "witness_name": "Dr. Elena Vance",
    "witness_gender": "female",
    "witness_role": "chemist who worked with Sterling",
    "topic": "lab fire",
    "beats": ["Vance explains the fire", "Sterling asks Elena Vance about vanced things"],
}


def test_a_writers_own_names_are_replaced_everywhere():
    plan = settle_names(PLAN, NAMES, "a fire in a lab")
    surname = last_name(NAMES.woman)
    assert plan["witness_name"] == NAMES.woman and plan["witness_gender"] == "female"
    assert plan["caption"] == f"State v. {surname}"
    assert plan["examiner_last_name"] == last_name(NAMES.examiner)
    assert plan["witness_role"] == f"chemist who worked with {last_name(NAMES.examiner)}"
    assert plan["beats"][0] == f"{surname} explains the fire"
    assert "vanced things" in plan["beats"][1] and "Vance " not in plan["beats"][1]
    assert PLAN["caption"] == "State v. Vance"  # a copy
    man = settle_names({**PLAN, "witness_gender": "male"}, NAMES, "x")
    assert man["witness_name"] == NAMES.man


def test_names_the_scenario_gives_are_kept():
    given = "Jim Sterling questions Elena Vance; mr. okafor objects; a thorne in her side"
    plan = settle_names(PLAN, NAMES, given)
    assert plan["witness_name"] == "Dr. Elena Vance"
    assert plan["examiner_last_name"] == "Sterling" and plan["opposing_last_name"] == "OKAFOR"
    assert plan["judge_last_name"] == last_name(NAMES.judge)  # "a thorne" isn't somebody


def test_the_chosen_names_come_back_with_titles_and_the_right_gender():
    own = {**PLAN, "witness_name": f"Dr. {NAMES.man}", "witness_gender": "female"}
    plan = settle_names(own, NAMES, "x")
    assert plan["witness_name"] == f"Dr. {NAMES.man}" and plan["witness_gender"] == "male"
    assert settle_names(PLAN, None, "x") is PLAN


@pytest.mark.parametrize("name", ["Harris Jr.", "Robert Harris III", "HARRIS, JR.", "Harris, Esq."])
def test_jr_isnt_a_last_name(name):
    plan = settle_names({**PLAN, "examiner_last_name": name}, NAMES, "Attorney Robert Harris Jr.")
    examiner = build_cast(plan, 2)[0]
    assert (examiner["designation"], examiner["name"]) == ("MR. HARRIS", "Mr. Harris")
    assert clean_chunk("MR. HARRIS, JR.: Yes.", "qa", {"MR. HARRIS"}) == (["MR. HARRIS: Yes."], 0)


@pytest.mark.parametrize("name", ["García", "O’Brien"])
def test_a_replaced_name_goes_however_its_written(name):
    plan = {**PLAN, "witness_name": f"Ana {name}", "judge_last_name": f"{name}-Ruiz",
            "caption": f"State v. {name}", "beats": [f"{name}'s fire; {name}-Ruiz rules"]}
    done = settle_names(plan, NAMES, "a fire")
    witness, judge = last_name(NAMES.woman), last_name(NAMES.judge)
    assert done["caption"] == f"State v. {witness}"
    assert done["beats"] == [f"{witness}'s fire; {judge} rules"]


def test_a_name_with_capitals_inside_is_shown_as_written():
    plan = {**PLAN, "examiner_last_name": "McGrath", "opposing_last_name": "O'Malley"}
    cast = build_cast(plan, 4)
    assert [c["name"] for c in cast] == ["Judge Thorne", "Mr. McGrath", "Dr. Elena Vance",
                                         "Ms. O'Malley"]  # fmt: skip
    assert [c["designation"] for c in cast][1::2] == ["MR. MCGRATH", "MS. O'MALLEY"]


class Writer:
    """Plans with its own names, and writes a cross-examination in the second part."""

    name, model, local = "fake", "fake-1", True
    forgets = False

    def __init__(self):
        self.system, self.asked = "", []

    def chat(self, messages, *, schema=None, **kw):
        self.system, user = messages[0]["content"], messages[-1]["content"]
        self.asked.append(user)
        if schema is not None:
            return ChatResult(json.dumps(PLAN), self.model)
        ex, opp = (re.search(rf'"BY ({title}\. \S+?):"', user)[1] for title in ("MR", "MS"))
        n = len(self.asked)
        qa = "".join(f"Q. Question {n} {i} about the lamp and the door?\n"
                     f"A. Answer {n} {i} about the lamp and the door.\n"
                     for i in range(20))  # fmt: skip
        if n == 3:
            qa = f"{ex}: No further questions.\nBY {opp}:\n{qa}"
        if (known := re.search(r"Mention (.+?) once", user)) and not self.forgets:
            qa = f"Q. Is it on {known[1]} Street?\nA. It is.\n{qa}"
        return ChatResult(qa, self.model)


def test_a_whole_script_uses_the_names_and_lets_both_sides_ask(real_names):
    llm = Writer()
    req = ScriptRequest("a fire in a lab", "qa", 600, CountMethod.ACTUAL, speakers=4)
    res = ScriptGenerator(llm, log=lambda s: None).generate(req)
    names = script_gen.script_names(req)
    ex, opp = (last_name(n).upper() for n in (names.examiner, names.opposing))
    plan, first, second, *_ = llm.asked
    for n in (names.woman, names.man, *names.men, *names.women):
        assert n in plan
    assert plan == dict(prompt_preview(req))["Planning request"] + plan[plan.index("\n\nJSON"):]
    assert all(p in first for p in (*names.men, *names.women))
    assert sum(f"Mention {names.known} once" in p for p in llm.asked) == 1
    assert "Vance" not in "".join(llm.asked) + res.text + res.caption
    # who is asking, mid-script
    assert re.search(rf"ends with:\nBY MR\. {re.escape(ex)}:\n[QA]\.", second)
    lines = res.text.splitlines()
    assert [ln for ln in lines if ln.startswith("BY ")] == [f"BY MR. {ex}:", f"BY MS. {opp}:"]
    at = lines.index(f"BY MS. {opp}:")
    assert lines[at - 1] == f"MR. {ex}: No further questions." and lines[at + 1].startswith("Q.")
    asked = [t.speaker for t in res.script.turns if t.role == "Q"]
    assert set(asked) == {f"MR. {ex}", f"MS. {opp}"}
    assert speaker_genders(res.script, res.cast)[f"MS. {opp}"] == "female"
    assert f"BY MS. {opp}:\nQ." in res.script.answer_key()


def test_somebody_from_history_is_mentioned_even_if_the_writer_forgets(real_names):
    class Forgets(Writer):
        forgets = True

        def chat(self, messages, *, schema=None, **kw):
            user = messages[-1]["content"]
            if "[GAP]" in user:
                term = re.search(r'use the word "(.+?)"', user)[1]
                self.gap = user
                return ChatResult(f"Q. Is that by the {term} school?\nA. Across from it.", "m")
            return super().chat(messages, schema=schema, **kw)

    def write(words):
        llm = Forgets()
        req = ScriptRequest("a fire in a lab", "qa", words, CountMethod.ACTUAL, speakers=4)
        res = ScriptGenerator(llm, log=lambda s: None).generate(req)
        return llm, res, script_gen.script_names(req).known

    llm, res, known = write(600)
    assert res.text.count(f"Q. Is that by the {known} school?\nA. Across from it.\n") == 1
    assert f"Mention {known} once" in llm.gap
    assert res.keywords.ok and known not in res.keywords.counts  # not one of the user's words
    llm, res, known = write(200)
    assert not hasattr(llm, "gap") and known not in "".join(llm.asked)


def test_only_a_script_with_opposing_counsel_is_told_about_by_lines():
    def rules(n):
        return system_prompt(ScriptRequest("x", "qa", speakers=n))

    assert 'no "BY" lines' in rules(3) and "BY MS. LASTNAME:" not in rules(3)
    assert 'no "BY" lines' not in rules(4) and "BY MS. LASTNAME:" in rules(4)


def test_prose_gets_names_too_and_no_well_known_figure(real_names):
    req = ScriptRequest("a village fair", "literary", 300)
    names = script_gen.script_names(req)
    plan = dict(prompt_preview(req))["Planning request"]
    assert names.men[0] in plan and names.known not in plan


# --- both attorneys ask ----------------------------------------------------------------------
BOTH = ("MR. HALE", "MS. OKAFOR")
START = ["BY MR. HALE:", "Q. Where were you?", "A. Home."]


@pytest.mark.parametrize(
    ("written", "want"),
    [
        (  # her questions under her name
            ["MR. HALE: Nothing further.", "THE COURT: Ms. Okafor?", "MS. OKAFOR: Were you alone?",
             "A. Yes.", "MS. OKAFOR: All night?", "A. Yes."],
            ["MR. HALE: Nothing further.", "THE COURT: Ms. Okafor?", "BY MS. OKAFOR:",
             "Q. Were you alone?", "A. Yes.", "Q. All night?", "A. Yes."],
        ),
        (  # her BY line, written before the judge spoke, and back to the first attorney
            ["Q. Thank you. No further questions.", "BY MS. OKAFOR:", "THE COURT: Go ahead.",
             "Q. Were you alone?", "A. Yes.", "MS. OKAFOR: Nothing else.",
             "THE COURT: Any redirect?", "Q. Was the dog there?", "A. He was."],
            ["MR. HALE: Thank you. No further questions.", "THE COURT: Go ahead.",
             "BY MS. OKAFOR:", "Q. Were you alone?", "A. Yes.", "MS. OKAFOR: Nothing else.",
             "THE COURT: Any redirect?", "BY MR. HALE:", "Q. Was the dog there?", "A. He was."],
        ),
        (  # no BY line and no name: one is finished, the other says something, then a Q.
            ["MR. HALE: I pass the witness.", "MS. OKAFOR: Thank you, Your Honor.",
             "Q. Were you alone?", "A. Yes."],
            ["MR. HALE: I pass the witness.", "MS. OKAFOR: Thank you, Your Honor.",
             "BY MS. OKAFOR:", "Q. Were you alone?", "A. Yes."],
        ),
        (  # nothing at all between them
            ["BY MS. OKAFOR:", "Q. Alone?", "A. Yes.", "MS. OKAFOR: No further questions.",
             "Q. Was the dog there?", "A. He was."],
            ["BY MS. OKAFOR:", "Q. Alone?", "A. Yes.", "MS. OKAFOR: No further questions.",
             "BY MR. HALE:", "Q. Was the dog there?", "A. He was."],
        ),
        (  # objections, on either side, aren't questions
            ["Q. Were you alone?", "MS. OKAFOR: Objection, leading.", "A. Yes.",
             "BY MS. OKAFOR:", "Q. Why?", "MR. HALE: Same objection.", "THE COURT: Overruled.",
             "A. I like it."],
            ["Q. Were you alone?", "MS. OKAFOR: Objection, leading.", "A. Yes.",
             "BY MS. OKAFOR:", "Q. Why?", "MR. HALE: Same objection.", "THE COURT: Overruled.",
             "A. I like it."],
        ),
        (  # her question, his objection, then the answer
            ["MS. OKAFOR: Why not?", "MR. HALE: Objection.", "THE COURT: Overruled.", "A. Rain."],
            ["BY MS. OKAFOR:", "Q. Why not?", "MR. HALE: Objection.", "THE COURT: Overruled.",
             "A. Rain."],
        ),
        (  # she has none: the first attorney goes on; and his own BY line again says nothing new
            ["MR. HALE: No further questions.", "MS. OKAFOR: No questions, Your Honor.",
             "BY MR. HALE:", "Q. One more thing. Why?", "A. Rain."],
            ["MR. HALE: No further questions.", "MS. OKAFOR: No questions, Your Honor.",
             "Q. One more thing. Why?", "A. Rain."],
        ),
    ],
)  # fmt: skip
def test_the_by_line_follows_whoever_is_asking(written, want):
    out = questions_as_q(START + written, *BOTH)
    assert out == START + want
    assert questions_as_q(out, *BOTH) == out  # what's settled stays


def test_question_lines_keep_their_places():
    groups = question_lines([*START, "MS. OKAFOR: Why?", "A. Rain.", "BY MR. HALE:"], list(BOTH))
    assert groups[3:] == [["BY MS. OKAFOR:", "Q. Why?"], ["A. Rain."], []]
    assert who_asks([ln for g in groups for ln in g]) == "MS. OKAFOR"


def test_without_opposing_counsel_there_is_one_by_line():
    lines = [*START, "BY MR. HALE:", "Q. No further questions.", "THE COURT: Step down."]
    assert questions_as_q(lines, "MR. HALE") == [
        *START, "MR. HALE: No further questions.", "THE COURT: Step down."]  # fmt: skip


def test_a_by_line_keeps_a_misspelled_name_and_the_question_on_it():
    text = "BY MS. OKAFFOR: Good morning, sir. How are you?\nA. Fine.\nBY MS. OKAFOR:\n"
    lines, dropped = clean_chunk(text, "qa", {*BOTH, "A"})
    assert dropped == 0
    assert lines == ["BY MS. OKAFOR:", "Q. Good morning, sir. How are you?", "A. Fine.",
                     "BY MS. OKAFOR:"]  # fmt: skip


# --- found in the sweep before 0.16.0 --------------------------------------------------------
HALE, OKAFOR = "MR. HALE", "MS. OKAFOR"


@pytest.mark.parametrize("remark", [
    "Your Honor, I have nothing further on this exhibit.",
    "I have no more questions about the exhibit, but one about the car.",
    "Your Honor, please ask counsel to stop signaling to your witness.",
    "That's all right, Your Honor.", "That's all I have on the exhibit, Your Honor.",
    "I'm done with this exhibit, Your Honor.",
])  # fmt: skip
def test_a_remark_about_one_subject_doesnt_end_the_questioning(remark):
    lines = ["BY MR. HALE:", "Q. Yes?", "A. Yes.", f"MR. HALE: {remark}", "THE COURT: Go on.",
             "Q. Now, the night of May 3rd?", "A. Yes."]  # fmt: skip
    assert questions_as_q(lines, HALE, OKAFOR) == lines


@pytest.mark.parametrize("remark", [
    "No further questions.", "No further questions, Your Honor.", "Nothing further.",
    "I have nothing further at this time, Your Honor.", "The State has no more questions.",
    "No further questions for this witness.", "Thank you. No other questions for Dr. Ellis.",
    "I pass the witness.", "Your witness.", "That's all I have, Your Honor.", "That is all.",
    "Thank you. That’s all, Your Honor.", "I'm done, Your Honor.",
    "I'm finished with this witness.", "That concludes my direct examination. Thank you.",
])  # fmt: skip
def test_an_attorney_who_is_done_hands_over(remark):
    lines = ["BY MR. HALE:", "Q. Yes?", "A. Yes.", f"MR. HALE: {remark}",
             "THE COURT: Ms. Okafor?", "Q. You were tired?", "A. Yes."]  # fmt: skip
    assert questions_as_q(lines, HALE, OKAFOR) == [*lines[:5], "BY MS. OKAFOR:", *lines[5:]]


@pytest.mark.parametrize("ruling", [
    "Ms. Okafor, you may cross-examine.", "Cross-examination, Ms. Okafor?",
    "Any cross, Ms. Okafor?", "All right. Ms. Okafor, you may proceed.",
    "Ms. Okafor, please continue with your examination.",
    "You may cross-examine the witness, Ms. Okafor.",
])  # fmt: skip
def test_the_judge_can_give_the_other_attorney_the_floor(ruling):
    lines = [*START, f"THE COURT: {ruling}", "MS. OKAFOR: Thank you, Your Honor.",
             "Q. You were tired?", "A. Yes."]  # fmt: skip
    out = questions_as_q(lines, HALE, OKAFOR)
    assert out == [*lines[:5], "BY MS. OKAFOR:", *lines[5:]]
    assert questions_as_q(out, HALE, OKAFOR) == out


@pytest.mark.parametrize("between", [
    ["THE COURT: Ms. Okafor, please sit down."],
    ["THE COURT: Ms. Okafor, you'll have your chance on cross-examination."],
    ["THE COURT: Ms. Okafor, you may cross-examine when he is finished."],
    ["THE COURT: Overruled, Ms. Okafor. You may continue."],
    ["THE COURT: Ms. Okafor, Mr. Hale, please continue."],  # two of them: who?
    ["THE COURT: You may proceed."],
    ["THE COURT: Any redirect, Mr. Hale?"],  # he's asking already
    ["MS. OKAFOR: May I be heard?", "THE COURT: Proceed, Ms. Okafor."],  # on her objection
    ["THE COURT: Cross-examination, Ms. Okafor?", "MS. OKAFOR: No, Your Honor."],
])  # fmt: skip
def test_other_words_from_the_judge_change_nothing(between):
    lines = [*START, *between, "Q. Then what?", "A. I left."]
    assert questions_as_q(lines, HALE, OKAFOR) == lines


def test_a_judges_line_during_a_question_changes_nothing():
    lines = [*START, "Q. Why?", "THE COURT: Ms. Okafor, proceed.", "A. Rain.", "Q. Heavy?"]
    assert questions_as_q(lines, HALE, OKAFOR) == lines


@pytest.mark.parametrize("before", ["THE COURT: Cross, Ms. Okafor?", "MR. HALE: Nothing further."])
def test_a_by_line_that_settles_who_asks_is_kept(before):
    lines = [*START, before, "BY MR. HALE:", "Q. Why?", "A. Rain."]
    assert questions_as_q(lines, HALE, OKAFOR) == lines  # (without it, she'd be asking)
    by_name = [*START, before, "MR. HALE: Why?", "A. Rain."]
    assert questions_as_q(by_name, HALE, OKAFOR) == lines


@pytest.mark.parametrize("line,want", [
    ("BY MS. OKAFOR", ["BY MS. OKAFOR:"]),
    ("CROSS-EXAMINATION BY MS. OKAFOR:", ["BY MS. OKAFOR:"]),
    ("REDIRECT EXAMINATION BY MR. HALE", ["BY MR. HALE:"]),
    ("MR. HALE: Q. Where were you?", ["BY MR. HALE:", "Q. Where were you?"]),
    ("MS. OKAFOR: Q: Why? A. Rain.", ["BY MS. OKAFOR:", "Q. Why?", "A. Rain."]),
])  # fmt: skip
def test_other_ways_to_write_who_asks(line, want):
    assert clean_chunk(line, "qa", {*BOTH, "A"}) == (want, 0)


def test_a_question_that_says_nothing_else_stays_a_question():
    lines = ["BY MR. HALE:", "Q. You saw nothing else.", "MS. OKAFOR: Objection.",
             "THE COURT: Sustained.", "Q. Then what?", "A. I left."]  # fmt: skip
    assert questions_as_q(lines, HALE, OKAFOR) == lines


def test_a_short_objection_during_cross_isnt_the_other_sides_question():
    lines = ["BY MR. HALE:", "Q. Yes?", "A. Yes.", "MR. HALE: No further questions.",
             "THE COURT: Ms. Okafor?", "Q. You were tired?", "MR. HALE: Leading.", "A. Yes.",
             "Q. Very?", "A. Yes."]  # fmt: skip
    assert questions_as_q(lines, HALE, OKAFOR) == [*lines[:5], "BY MS. OKAFOR:", *lines[5:]]


@pytest.mark.parametrize("idea", [
    "Elena Vance's lab burned down", "testimony about Vance's fire", "elena vance tells of a fire",
])  # fmt: skip
def test_a_name_in_the_topic_stays_however_its_typed(idea):
    plan = {"caption": "State v. Vance", "witness_name": "Elena Vance", "beats": ["Vance talks"]}
    done = settle_names(plan, pick("1"), idea)
    assert (done["witness_name"], done["caption"]) == ("Elena Vance", "State v. Vance")


def test_a_name_in_the_topic_with_an_s_isnt_picked_again():
    for n in range(300):
        assert last_name(pick(str(n), avoid="Louise Tetreault's lab").woman) != "Tetreault"


def test_a_forbidden_word_isnt_picked_as_a_name():
    from steno_dictation.vocab.keywords import KeywordRule

    def names(seed, *rules):
        n = script_gen.script_names(ScriptRequest("a trip", "qa", 400, CountMethod.ACTUAL,
                                                  seed=seed, keywords=rules))  # fmt: skip
        return " ".join((n.examiner, n.opposing, n.judge, n.woman, n.man, *n.women, *n.men))

    script_gen_pick, script_gen.people.pick = script_gen.people.pick, pick
    try:
        banned = KeywordRule("marsh", exclude=True)
        assert any("Marsh" in names(s) for s in range(150))
        assert not any("Marsh" in names(s, banned) for s in range(150))
    finally:
        script_gen.people.pick = script_gen_pick


def test_every_well_known_name_is_found_in_a_script():
    from steno_dictation.vocab.keywords import KeywordRule

    for name in load()["well-known"]:
        assert KeywordRule(name).family().find(f"I read about {name}'s life."), name


def test_odd_plans_arent_garbled():
    names = pick("1")
    plan = {"caption": "Superior Court: X v. Y", "judge_last_name": "The Court",
            "opposing_last_name": "None", "witness_name": "Robert Vance Jr.",
            "witness_gender": "male", "beats": ["The Court rules", "Vance answers, None object"]}
    done = settle_names(plan, names, "a fire")
    assert done["caption"] == "Superior Court: X v. Y"
    assert done["beats"] == ["The Court rules", f"{last_name(names.man)} answers, None object"]


def test_swapped_roles_stay_two_people():
    names = pick("1")
    a, b = last_name(names.examiner), last_name(names.judge)
    plan = {"caption": "X v. Y", "examiner_last_name": b, "judge_last_name": a,
            "witness_name": names.woman, "beats": [f"{b} asks; {a} rules"]}  # fmt: skip
    assert settle_names(plan, names, "")["beats"] == [f"{a} asks; {b} rules"]


def test_a_heading_in_a_jury_charge_doesnt_stop_the_run():
    assert clean_chunk("A. PRESUMPTION OF INNOCENCE\nYou must presume it.", "jury_charge",
                       set()) == (["You must presume it."], 1)  # fmt: skip


@pytest.mark.parametrize("said,kept", [
    ("10:45 p.m. was the time the bell sounded.", None),
    ("12-year-old Maria heard the bell that night.", None),
    ("2.5 miles away the bell could be heard.", None),
    ("0: The bell was heard for miles around.", "The bell was heard for miles around."),
])  # fmt: skip
def test_a_rewritten_sentence_keeps_a_number_of_its_own(said, kept):
    old = "The old bell sounded late at night."
    lines = [old]
    script_gen._apply_edits(lines, {0: old}, [{"index": 0, "text": said}], "literary")
    assert lines == [kept or said]


def test_a_script_doesnt_end_on_an_objection_with_no_answer():
    lines = ["Q. Did you see the man there?", "A. Yes, I saw him by the door.",
             "Q. Where were you then?", "MS. OKAFOR: Objection, vague.",
             "THE COURT: Overruled.", "A. By the gate."]  # fmt: skip
    assert script_gen.trim_to_target(lines, "qa", 17, CountMethod.ACTUAL) == lines[:2]
