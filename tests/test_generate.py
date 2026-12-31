import itertools
import json
import re

import pytest

from steno_dictation.generate import ScriptGenerator, ScriptRequest, prompts
from steno_dictation.generate.script_gen import (
    _apply_edits,
    _drop_repeats,
    _new_lines,
    _required_now,
    build_cast,
    clean_chunk,
    merge_same_turns,
    prompt_preview,
    questions_as_q,
    render_text,
    script_words,
    system_prompt,
    trim_script_text,
    trim_to_target,
)
from steno_dictation.generate.sources import SourceDoc
from steno_dictation.llm import ChatResult, LLMError, TruncatedOutput
from steno_dictation.pipeline.script import parse_script
from steno_dictation.vocab import KeywordRule
from steno_dictation.wordcount import CountMethod

PLAN = {
    "caption": "People v. Doe",
    "examiner_last_name": "Dan Harris",
    "witness_name": "Ann Lee",
    "witness_role": "neighbor",
    "witness_gender": "female",
    "topic": "boundary dispute",
    "beats": ["background", "the night", "the stairwell"],
}
CHUNK = (
    "Here is the transcript:\n```\nBY MR. HARRIS:\n"
    + "".join(
        f"Q. Where were you at {i}:00 p.m. on the night in question?\n"
        f"A. I was walking home along Main Street with my sister, number {i}.\n"
        for i in range(1, 9)
    )
    + "(The witness pauses.)\n```\n"
)


class FakeLLM:
    name, model, local = "fake", "fake-1", True

    def __init__(self):
        self.calls = []

    def chat(self, messages, *, schema=None, **kw):
        user = messages[-1]["content"]
        self.calls.append(user)
        if schema is not None and "Plan" in user:
            return ChatResult(json.dumps(PLAN), self.model, seconds=0.1)
        if schema is not None:  # revision: add the missing word to line 2
            return ChatResult(
                json.dumps([{"index": 2, "text": "A. I saw blood spatter on the wall."}]),
                self.model,
                seconds=0.1,
            )
        return ChatResult(CHUNK, self.model, seconds=0.1)

    def unload(self):
        pass


def test_clean_chunk_drops_chatter_and_parentheticals():
    lines, dropped = clean_chunk(CHUNK, "qa", {"MR. HARRIS", "A"})
    assert lines[0] == "BY MR. HARRIS:" and all(not line.startswith("(") for line in lines)
    assert dropped == 2  # "Here is the transcript:" and the parenthetical


def test_prose_trims_by_sentence_and_renders_one_narrator_turn():
    para = ["One two three. Four five six.", "Seven eight nine. Ten eleven twelve."]
    kept = trim_to_target(para, "literary", 5, CountMethod.ACTUAL)
    assert kept == ["One two three.", "Four five six."]
    script = parse_script(render_text(kept, "literary"))
    assert len(script.turns) == 1 and script.turns[0].speaker == "NARRATOR"
    jury = parse_script(render_text(kept, "jury_charge"))
    assert jury.speakers == ["THE COURT"] and len(jury.turns) == 1


def test_generate_qa_reaches_length_and_revises_keywords():
    llm = FakeLLM()
    req = ScriptRequest(
        "a stairwell assault", "qa", 150, CountMethod.ACTUAL, 2,
        (KeywordRule("blood spatter"), KeywordRule("murder", exclude=True)),
    )  # fmt: skip
    res = ScriptGenerator(llm, log=lambda s: None).generate(req)
    assert res.words >= 140
    assert res.keywords.ok, res.keywords.summary()
    assert "blood spatter" in res.text and res.text.startswith("BY MR. HARRIS:")
    assert any("Never use" in c and "murder" in c for c in llm.calls)  # forbidden family sent
    assert res.script.speakers == ["MR. HARRIS", "A"]
    assert "part 1: dropped 2 malformed line(s)" in res.notes  # the chatter and the parenthetical


def test_cast_designations_are_built_by_code():
    cast = build_cast(
        {"examiner_last_name": "Sterling", "opposing_last_name": "EXAMINING ATTORNEY",
         "judge_last_name": "", "witness_name": "Arthur Vance", "witness_role": "manager",
         "witness_gender": "male", "topic": "warehouse theft"},
        4,
    )  # fmt: skip
    d = [c["designation"] for c in cast]
    assert d == ["THE COURT", "MR. STERLING", "A", "MS. ATTORNEY"]


def test_revision_rejects_numbered_or_runaway_rewrites():
    class Reviser(FakeLLM):
        def chat(self, messages, *, schema=None, **kw):
            user = messages[-1]["content"]
            if schema is not None and "Rewrite ONLY" in user:
                return ChatResult(
                    json.dumps(
                        [
                            {"index": 2, "text": "2: A. There was blood spatter by the door."},
                            {"index": 4, "text": "A. " + "word " * 80},
                        ]
                    ),
                    self.model,
                )
            return super().chat(messages, schema=schema, **kw)

    req = ScriptRequest(
        "x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("blood spatter"),)
    )
    res = ScriptGenerator(Reviser(), log=lambda s: None).generate(req)
    assert "A. There was blood spatter by the door." in res.text.splitlines()  # prefix stripped
    assert "word word word" not in res.text
    assert any("rejected 1" in n for n in res.notes)


def test_repeated_continuation_lines_are_dropped():
    lines = ["BY MR. X:", "Q. How would you summarize its lasting impact today?", "A. Yes.",
             "THE COURT: Let us take a short recess before the next topic."]  # fmt: skip
    new = [
        "Q. How would you summarize its lasting impact today?",
        "A. It reshaped the identity of the whole nation.",
        "THE COURT: Let us take a short recess before the next topic.",
        "Q. Did you review the newspaper coverage from that week?",
        "A. Yes.",
    ]
    kept, dropped = _drop_repeats(lines, new)
    assert kept == new[3:] and dropped == 3


def test_guidance_is_fenced():
    llm = FakeLLM()
    req = ScriptRequest("x", "qa", 50, CountMethod.ACTUAL, guidance="make it funny")
    ScriptGenerator(llm, log=lambda s: None).generate(req)
    assert "<guidance>make it funny</guidance>" in llm.calls[0]


class Stubborn(FakeLLM):
    """Rewrites never add the word; asked for new lines, it writes ``added``."""

    def __init__(self, added):
        super().__init__()
        self.added = added

    def chat(self, messages, *, schema=None, **kw):
        user = messages[-1]["content"]
        if schema is not None and "Rewrite ONLY" in user:
            self.calls.append(user)
            return ChatResult("[]", self.model)
        if "[GAP]" in user:
            self.calls.append(user)
            return ChatResult(self.added, self.model)
        return super().chat(messages, schema=schema, **kw)


def _cranium_inserted():
    """A script whose rewrites never add "cranium", so a new pair is asked for: (llm, result,
    the script's lines, where the new question went)."""
    llm = Stubborn("Q. Did you see his cranium?\nA. Yes, the doctor showed me the cranium.")
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = ScriptGenerator(llm, log=lambda s: None).generate(req)
    lines = res.text.splitlines()
    return llm, res, lines, lines.index("Q. Did you see his cranium?")


def test_a_word_the_rewrites_missed_gets_a_line_of_its_own():
    llm, res, lines, i = _cranium_inserted()
    assert res.keywords.ok, res.keywords.summary()
    assert lines[i - 1].startswith("A.") and lines[i + 1].startswith("A. Yes, the doctor")
    assert lines[i + 2].startswith("Q.")
    assert 0 < i < len(lines) - 2  # in the middle, where trimming won't cut it
    assert any("added 2 line(s) using 'cranium'" in n for n in res.notes)
    assert sum("[GAP]" in c for c in llm.calls) == 1  # the first good reply is kept


def test_the_writer_sees_the_gap_exactly_where_the_new_lines_go():
    llm, _, lines, i = _cranium_inserted()
    (gap,) = [c for c in llm.calls if "[GAP]" in c]
    assert '"cranium"' in gap and "Case: People v. Doe" in gap
    assert "a passage from the transcript" in gap
    context = gap.split("[GAP]:\n")[1].split("\n\n")[0].splitlines()
    k = context.index("[GAP]")
    # the lines on both sides of the gap are still there: nothing was replaced
    assert k >= 3 and context[k - 1] == lines[i - 1] and context[k + 1] == lines[i + 2]


def test_new_lines_that_miss_the_word_are_not_kept():
    llm = Stubborn("Q. Did you see anything?\nA. No.")
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = ScriptGenerator(llm, log=lambda s: None).generate(req)
    assert not res.keywords.ok and "Did you see anything" not in res.text
    assert sum("[GAP]" in c for c in llm.calls) == 3
    assert any("couldn't fit 'cranium'" in n for n in res.notes)


# --- when the writer misbehaves --------------------------------------------------------------
PROSE_PLAN = {"title": "The Harbor", "topic": "harbor night", "beats": ["fog", "bells", "dawn"]}
PROSE = "".join(  # no paragraph twice: a repeat is dropped
    "The fog rolled over the harbor before the boats came home that evening. "
    "Old sailors waited on the pier and talked about the storms of their youth. "
    f"A bell rang twice from the {church} church on the hill above the water.\n"
    for church in ("old", "stone", "white", "little")
)
SOURCE = (
    "Four score and seven years ago our fathers brought forth on this continent, a new "
    "nation, conceived in Liberty, and dedicated to the proposition that all men are created "
    "equal."
)
COPYING = "".join(
    f"Q. What did the speech say, part {i}?\n"
    f"A. Part {i} said our fathers brought forth on this continent a new nation, conceived in "
    "Liberty, and dedicated to the proposition that all men are created equal.\n"
    for i in range(6)
)
MURDER_CHUNK = CHUNK.replace("with my sister, number 3", "after the murder, number 3").replace(
    "with my sister, number 6", "the night of the murder, number 6"
)


class Scripted(FakeLLM):
    """FakeLLM with replies by kind (``plan``, ``revise``, ``insert``, ``digest``, ``write``):
    each a function of the prompt returning text, or an exception to raise."""

    def __init__(self, **replies):
        super().__init__()
        self.replies = replies
        self.by_kind: dict[str, list[str]] = {}
        self.seeds: list = []
        self.temperatures: list = []

    def chat(self, messages, *, schema=None, **kw):
        user = messages[-1]["content"]
        kind = (
            "plan"
            if schema is not None and "Plan " in user
            else "revise"
            if schema is not None
            else "insert"
            if "[GAP]" in user
            else "digest"
            if "Take notes on this part" in user
            else "write"
        )
        self.by_kind.setdefault(kind, []).append(user)
        self.seeds.append((kind, kw.get("seed")))
        self.temperatures.append((kind, kw.get("temperature")))
        reply = self.replies.get(kind)
        if reply is None:
            return super().chat(messages, schema=schema, **kw)
        self.calls.append(user)
        out = reply(user)
        if isinstance(out, Exception):
            raise out
        return ChatResult(out, self.model, seconds=0.1)


def _generate(llm, req, log=None):
    return ScriptGenerator(llm, log=log or (lambda s: None)).generate(req)


def _offered(prompt: str) -> dict[int, str]:
    """The numbered lines a revision prompt offers."""
    body = prompt.split("Lines:\n")[1].split("\nReply as JSON")[0]
    pairs = (ln.split(": ", 1) for ln in body.splitlines() if ln[:1].isdigit())
    return {int(i): t for i, t in pairs}


def test_a_truncated_reply_is_retried_once_with_twice_the_budget():
    budgets = []

    class Truncating(FakeLLM):
        def chat(self, messages, *, schema=None, **kw):
            if schema is None:
                budgets.append(kw["max_tokens"])
                if len(budgets) == 1:
                    raise TruncatedOutput("the model ran out of room")
            return super().chat(messages, schema=schema, **kw)

    logs = []
    res = _generate(Truncating(), ScriptRequest("x", "qa", 100, CountMethod.ACTUAL), logs.append)
    assert budgets[:2] == [budgets[0], 2 * budgets[0]]
    assert res.words >= 90 and any("retrying" in s for s in logs)


def test_a_reply_truncated_twice_is_an_error():
    class AlwaysTruncated(FakeLLM):
        def chat(self, messages, *, schema=None, **kw):
            raise TruncatedOutput("the model ran out of room")

    with pytest.raises(TruncatedOutput):
        _generate(AlwaysTruncated(), ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))


def test_garbled_plan_json_is_retried_with_the_error_fed_back():
    replies = iter(
        [
            "Sure! Here is the plan: {caption: People v. Doe",
            "```json\n" + json.dumps(PLAN) + "\n```",
        ]
    )
    llm = Scripted(plan=lambda u: next(replies))
    res = _generate(llm, ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))
    assert res.caption == "People v. Doe" and res.topic
    first, second = llm.by_kind["plan"]
    assert "previous reply was invalid" not in first
    assert "previous reply was invalid" in second and "Reply with valid JSON only" in second
    assert [s for k, s in llm.seeds if k == "plan"] == [0, 1]  # the retry is a new sample


@pytest.mark.parametrize(
    "bad, reason",
    [
        ("I can't help with that.", "Expecting value"),
        (json.dumps([PLAN]), "expected object, got list"),
        (json.dumps({k: v for k, v in PLAN.items() if k != "beats"}), "missing field 'beats'"),
        (json.dumps({**PLAN, "witness_gender": "robot"}), "expected one of"),
        (json.dumps({**PLAN, "beats": "background"}), "expected array"),
    ],
)
def test_a_plan_that_stays_invalid_is_an_error_saying_why(bad, reason):
    llm = Scripted(plan=lambda u: bad)
    with pytest.raises(LLMError, match="didn't come back in the form the app needs") as e:
        _generate(llm, ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))
    assert reason in e.value.reason and reason not in str(e.value)  # the why: for logs only
    assert len(llm.by_kind["plan"]) == 3 and "write" not in llm.by_kind  # no writing after


@pytest.mark.parametrize(
    ("kw", "match"),
    [({"category": "poetry"}, "category"), ({"source_mode": "copy"}, "source_mode")],
)
def test_unknown_category_or_source_mode_is_refused(kw, match):
    llm = FakeLLM()
    with pytest.raises(ValueError, match=match):
        _generate(llm, ScriptRequest("x", target_words=100, **kw))
    assert llm.calls == []  # refused before anything is asked of the writer


def test_a_writer_that_repeats_itself_gives_a_short_script_without_duplicates():
    llm = Scripted()  # every part returns the same chunk
    res = _generate(llm, ScriptRequest("x", "qa", 400, CountMethod.ACTUAL))
    lines = res.text.splitlines()
    assert len(lines) == len(set(lines))  # the repeats never made it in
    assert len(llm.by_kind["write"]) == 6  # one part and two extra tries; then all of it again
    assert any("dropped 16 repeated line(s)" in n for n in res.notes)
    assert any("no usable lines" in n for n in res.notes)
    assert any(n.startswith("script is short") for n in res.notes)


def test_four_speaker_cast_header_and_silent_speakers_are_reported():
    plan = {**PLAN, "opposing_last_name": "harris", "judge_last_name": "Judge Ito"}
    llm = Scripted(plan=lambda u: json.dumps(plan))
    res = _generate(llm, ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, speakers=4))
    designations = [c["designation"] for c in res.cast]
    assert designations == ["THE COURT", "MR. HARRIS", "A", "MS. OKAFOR"]  # not two Harrises
    part1 = llm.by_kind["write"][0]
    assert "THE COURT: = Judge Ito (judge)" in part1
    assert "MS. OKAFOR: = Ms. Okafor (opposing counsel)" in part1
    assert "objection by MS. OKAFOR" in part1
    # the writer gave only questions and answers: the user is told who never spoke
    assert "THE COURT never speaks; regenerate or edit the script" in res.notes
    assert "MS. OKAFOR never speaks; regenerate or edit the script" in res.notes


@pytest.mark.parametrize(
    ("examiner", "opposing", "want"),
    [("Okafor", "Okafor", "MS. LINDQVIST"),  # the usual stand-in is taken: the next one
     ("Young", "Young", "MS. OKAFOR"),
     ("Baker", "Zimmer", "MS. ZIMMER")],  # different names are kept
)  # fmt: skip
def test_opposing_counsel_never_shares_the_examiners_name(examiner, opposing, want):
    plan = {**PLAN, "examiner_last_name": examiner, "opposing_last_name": opposing}
    designations = [c["designation"] for c in build_cast(plan, 4)]
    assert designations[1:] == [f"MR. {examiner.upper()}", "A", want]


def test_the_cast_grows_with_the_number_of_speakers_and_keeps_genders():
    def cast(n, **plan):
        return [(c["designation"], c.get("gender")) for c in build_cast({**PLAN, **plan}, n)]

    assert cast(2) == [("MR. HARRIS", "male"), ("A", "female")]
    assert cast(3) == [("THE COURT", "male"), ("MR. HARRIS", "male"), ("A", "female")]
    assert cast(4)[-1] == ("MS. OKAFOR", "female")
    assert cast(2, witness_gender="Male")[1] == ("A", "male")
    assert cast(2, witness_gender="unknown")[1] == ("A", None)  # voices fall back to the name


def test_clean_chunk_keeps_only_the_cast():
    text = (
        "Q. Did you see him?\n   \n\nMR. SMITH: Objection.\nBY MR. SMITH:\n"
        "MS. OKAFOR: Objection, leading.\nTHE WITNESS: May I explain?\nA. Yes.\n"
    )
    lines, dropped = clean_chunk(text, "qa", {"MR. HARRIS", "A", "MS. OKAFOR"})
    assert lines == [
        "Q. Did you see him?",
        "MS. OKAFOR: Objection, leading.",
        "THE WITNESS: May I explain?",
        "A. Yes.",
    ]
    assert dropped == 2  # the stranger's objection and his BY line; blank lines aren't counted


def test_two_turns_on_one_line_are_split_and_q_gets_its_space():
    """2026-11-11 review: "Q. Did you see him? A. Yes, I did." was one question (the examiner's
    voice read the answer), and "Q.Where?" was read as the previous speaker's words."""
    text = ("BY MR. HARRIS: Q. Where were you?\nA. At home. Q. And then? A. I slept.\n"
            "Q. Did you see him? A. Yes, I did.\nQ.Where?\nA.\"Outside.\"\n"
            "Q. Was it 5 p.m.? A. -- \nA. I left at 6 p.m. Q. Why?\n"
            "A. Because of J. A. Smith and Mr. Q. Lee. A. Jones agreed.\n"
            "Q. Was it plan A? A. Yes, plan A.\nQ. Exhibit Q. A. No.\n"
            "MS. OKAFOR: Objection. Q. Go on.\nA. It was 8 a.m. on the dot.\n")  # fmt: skip
    lines, dropped = clean_chunk(text, "qa", {"MR. HARRIS", "A", "MS. OKAFOR"})
    assert dropped == 0
    assert lines == [
        "BY MR. HARRIS:", "Q. Where were you?", "A. At home.", "Q. And then?", "A. I slept.",
        "Q. Did you see him?", "A. Yes, I did.", "Q. Where?", 'A. "Outside."',
        "Q. Was it 5 p.m.?", "A. --", "A. I left at 6 p.m.", "Q. Why?",
        # initials, a title, and an answer inside an answer: one line
        "A. Because of J. A. Smith and Mr. Q. Lee. A. Jones agreed.",
        "Q. Was it plan A?", "A. Yes, plan A.", "Q. Exhibit Q. A. No.",  # a letter: not sure
        "MS. OKAFOR: Objection.", "Q. Go on.", "A. It was 8 a.m. on the dot.",
    ]  # fmt: skip
    script = parse_script("\n".join(lines))
    assert [t.speaker for t in script.turns[:4]] == ["MR. HARRIS", "A", "MR. HARRIS", "A"]


def test_a_m_at_the_start_of_a_line_is_not_split_into_an_answer():
    lines, _ = clean_chunk("A.M. was when it happened, sir.\n", "qa", {"A"})
    assert lines == ["A.M. was when it happened, sir."]  # not "A. M."


CHARGE_PARAS = [
    "Members of the jury, you will now hear the law. It applies to this case.",
    "A. Presumption of innocence. The law presumes the defendant innocent.",
    "Q. Burden of proof. The State must prove each element.",
    "THE COURT: I will now read the elements.",
]


def test_a_lettered_element_in_a_jury_charge_is_never_a_witness():
    """2026-11-11 review: a jury charge paragraph "A. Presumption of innocence." went on a line
    of its own after "THE COURT:", so the witness's voice read it and the key got an "A."."""
    script = parse_script(render_text(CHARGE_PARAS, "jury_charge"))
    assert script.speakers == ["THE COURT"] and len(script.turns) == 1
    # every word kept as written; a speaker's label goes, as the writer's cleaner drops it
    assert script.turns[0].text == " ".join([*CHARGE_PARAS[:3], "I will now read the elements."])


def test_a_trimmed_jury_charge_with_lettered_elements_is_still_the_courts():
    charge = render_text(CHARGE_PARAS, "jury_charge")
    cut = trim_script_text(charge * 4, "jury_charge", 40, CountMethod.ACTUAL)  # one line each
    assert parse_script(cut).speakers == ["THE COURT"]


@pytest.mark.parametrize("first", [0, 1, 3])
def test_prose_with_lettered_elements_or_labels_is_one_narrator_turn(first):
    prose = parse_script(render_text(CHARGE_PARAS[first:], "literary"))
    assert prose.speakers == ["NARRATOR"] and len(prose.turns) == 1


def test_prose_that_starts_with_a_lettered_element_keeps_the_letter():
    prose = parse_script(render_text(CHARGE_PARAS[1:], "literary"))
    assert prose.turns[0].text.startswith("(A) Presumption of innocence.")


def test_prose_chunks_lose_speaker_labels_and_fragments():
    text = "NARRATOR: The fog rolled in over the harbor.\n\nChapter One\nThe bells rang twice.\n"
    lines, dropped = clean_chunk(text, "literary", set())
    assert lines == ["The fog rolled in over the harbor.", "The bells rang twice."]
    assert dropped == 1


def test_each_part_asks_for_the_uses_still_missing_front_loaded():
    rules = [
        KeywordRule("cranium"),
        KeywordRule("ballistics", 4),
        KeywordRule("murder", exclude=True),
        KeywordRule("autopsy", 2),
        KeywordRule("ligature", 3),
    ]
    assert _required_now(rules, "", 3) == [
        ("cranium", 1), ("ballistics", 2), ("autopsy", 1), ("ligature", 1)]  # fmt: skip
    so_far = "The cranium, the ballistics, the ballistics report, and the autopsy."
    assert _required_now(rules, so_far, 2) == [("ballistics", 1), ("autopsy", 1), ("ligature", 2)]
    assert _required_now(rules, so_far, 0) == [  # the last part (or past it): all of it
        ("ballistics", 2), ("autopsy", 1), ("ligature", 3)]  # fmt: skip


def test_trim_runs_a_little_long_to_keep_a_required_word():
    def trim(lines, target, *rules):
        return trim_to_target(lines, "qa", target, CountMethod.ACTUAL, rules)

    filler = ["Q. Where were you?", "A. At home with my sister all evening."] * 3  # 30 words
    lines = [*filler, "Q. What did you find?", "A. Cranium.", *filler]
    assert trim(lines, 32) == filler  # the cut lands on the question: it goes, so 30 words
    assert trim(lines, 32, KeywordRule("cranium")) == lines[:8]  # 35 words: within 10%
    in_question = [*filler, "Q. Was it the cranium?", "A. Yes.", *filler]
    assert trim(in_question, 32, KeywordRule("cranium")) == in_question[:8]  # with its answer
    assert trim(lines, 25, KeywordRule("cranium")) == trim(lines, 25)  # not past 10%
    have_it = [KeywordRule("sister"), KeywordRule("cranium", exclude=True)]
    assert trim(lines, 32, *have_it) == filler  # only for a word still missing


def test_a_rewrite_that_loses_a_required_word_or_adds_a_banned_one_is_rejected():
    rules = [KeywordRule("cranium"), KeywordRule("trajectory"), KeywordRule("murder", exclude=True)]
    lines = ["Q. Was the cranium cracked?", "A. Yes, along the trajectory.", "Q. And then?"]
    targets = dict(enumerate(lines))
    edits = [{"index": 0, "text": "Q. Was the skull cracked along its trajectory?"},  # lost one
             {"index": 1, "text": "A. Yes, along the trajectory of the murder weapon."},
             {"index": 2, "text": "Q. And then, what about the cranium?"}]  # fmt: skip
    assert _apply_edits(lines, targets, edits, "qa", rules) == (1, 2)
    assert lines == ["Q. Was the cranium cracked?", "A. Yes, along the trajectory.",
                     "Q. And then, what about the cranium?"]  # fmt: skip
    assert _apply_edits(lines, targets, edits[:1], "qa") == (1, 0)  # no rules: as before


def test_prompt_preview_for_prose_shows_the_word_rules():
    req = ScriptRequest(
        "the harbor",
        "literary",
        300,
        keywords=(KeywordRule("fog", 2), KeywordRule("murder", exclude=True)),
    )
    preview = dict(prompt_preview(req))
    assert "It is not a transcript" in preview["Planning request"]
    rules = preview["Word rules (added to the writing requests)"]
    assert "fog (2x)" in rules and rules.endswith("\nNever use (any form): murder")


def test_prompt_preview_shows_a_word_rules_section_only_for_the_rules_there_are():
    banned = ScriptRequest("x", "qa", 300, keywords=(KeywordRule("murder", exclude=True),))
    assert dict(prompt_preview(banned))["Word rules (added to the writing requests)"] == (
        "Never use (any form): murder"
    )
    assert len(prompt_preview(ScriptRequest("x", "qa", 300))) == 2  # no rules, no rules section


def test_forbidden_words_are_rewritten_out_of_only_the_lines_that_use_them():
    def revise(user):
        return json.dumps(
            [
                {"index": i, "text": t.replace("murder", "incident")}
                for i, t in _offered(user).items()
            ]
        )

    llm = Scripted(write=lambda u: MURDER_CHUNK, revise=revise)
    req = ScriptRequest(
        "x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("murder", exclude=True),)
    )
    res = _generate(llm, req)
    assert res.keywords.ok and "murder" not in res.text.lower()
    offered = _offered(llm.by_kind["revise"][0])
    assert len(offered) == 2 and all("murder" in t for t in offered.values())
    assert "none of the forbidden words appear" in llm.by_kind["revise"][0]
    assert "after the incident, number 3" in res.text


def test_a_forbidden_word_that_survives_is_reported_and_nothing_is_added():
    llm = Scripted(
        write=lambda u: MURDER_CHUNK,
        revise=lambda u: "[]",
        insert=lambda u: "Q. The cranium?\nA. Yes, the cranium.",
    )
    req = ScriptRequest(
        "x",
        "qa",
        150,
        CountMethod.ACTUAL,
        keywords=(KeywordRule("cranium"), KeywordRule("murder", exclude=True)),
    )
    res = _generate(llm, req)
    assert not res.keywords.ok and "murder" in res.keywords.forbidden
    assert len(llm.by_kind["revise"]) == 2  # both rounds tried
    assert "insert" not in llm.by_kind  # the script is refused anyway until the word is gone


def test_a_keyword_revision_that_returns_garbage_falls_back_to_a_new_line():
    llm = Scripted(
        revise=lambda u: "Sorry, I can only reply in prose.",
        insert=lambda u: "Q. Did you see his cranium?\nA. Yes, the doctor showed me the cranium.",
    )
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.keywords.ok, res.keywords.summary()
    assert any(n.startswith("keyword revision 1 failed") for n in res.notes)
    assert len(llm.by_kind["revise"]) == 2  # one call and its retry, then it gives up
    assert "Q. Did you see his cranium?" in res.text.splitlines()


def test_rewrites_of_lines_that_were_not_offered_are_ignored():
    def revise(user):
        i = next(iter(_offered(user)))
        return json.dumps(
            [
                {"index": 0, "text": "BY MR. SMITH:"},
                {"index": 999, "text": "A. The cranium was cracked."},
                {"index": i, "text": "   "},
            ]
        )

    llm = Scripted(revise=revise, insert=lambda u: "Q. Fine?\nA. Fine.")
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.text.startswith("BY MR. HARRIS:") and "MR. SMITH" not in res.text
    assert "cranium" not in res.text and not res.keywords.ok
    rounds = [n for n in res.notes if n.startswith("keyword revision")]
    assert rounds == [
        "keyword revision 1: rewrote 0 line(s)",
        "keyword revision 2: rewrote 0 line(s)",
    ]


def test_prose_keyword_revision_rewrites_a_sentence():
    def revise(user):
        i, text = next(iter(_offered(user).items()))
        return json.dumps(
            [{"index": i, "text": "Near the lighthouse, " + text[0].lower() + text[1:]}]
        )

    llm = Scripted(plan=lambda u: json.dumps(PROSE_PLAN), write=lambda u: PROSE, revise=revise)
    req = ScriptRequest(
        "x", "literary", 60, CountMethod.ACTUAL, keywords=(KeywordRule("lighthouse"),)
    )
    res = _generate(llm, req)
    assert res.keywords.ok, res.keywords.summary()
    assert "Near the lighthouse, old sailors waited" in res.text
    assert res.script.speakers == ["NARRATOR"] and "insert" not in llm.by_kind


def test_prose_gets_a_new_sentence_for_a_missing_word():
    llm = Scripted(
        plan=lambda u: json.dumps(PROSE_PLAN),
        write=lambda u: PROSE,
        revise=lambda u: "[]",
        insert=lambda u: "The lighthouse keeper lit his lamp. Its beam swept the bay.",
    )
    req = ScriptRequest(
        "x", "literary", 80, CountMethod.ACTUAL, keywords=(KeywordRule("lighthouse"),)
    )
    res = _generate(llm, req)
    assert res.keywords.ok, res.keywords.summary()
    assert "The lighthouse keeper lit his lamp. Its beam swept the bay." in res.text
    assert any("added 2 line(s) using 'lighthouse'" in n for n in res.notes)
    assert "one or two sentences" in llm.by_kind["insert"][0]


@pytest.mark.parametrize(
    ("reply", "category"),
    [("A. The cranium.\nQ. Really?", "qa"),  # answer before question
     ("Q. The cranium?", "qa"),  # no answer
     ("Q. The cranium?\nA. " + "yes " * 70, "qa"),  # a speech
     ("Q. The cranium?\nQ. Really?", "qa"),  # two questions
     (" ".join(["The cranium was cracked badly"] * 15) + ".", "literary")],  # a run-on sentence
)  # fmt: skip
def test_insertion_replies_of_the_wrong_shape_are_refused(reply, category):
    assert _new_lines(reply, category, {"MR. HARRIS", "A"} if category == "qa" else set()) is None


def test_an_insertion_keeps_one_pair_or_the_first_two_sentences():
    extra = "Q. The cranium?\nA. Yes.\nQ. And then?\nA. Nothing."
    assert _new_lines(extra, "qa", {"MR. HARRIS", "A"}) == ["Q. The cranium?", "A. Yes."]
    long_prose = "The cranium was cracked. " + "It was bad. " * 30
    assert _new_lines(long_prose, "literary", set()) == ["The cranium was cracked.", "It was bad."]


def _gettysburg_req(**kw):
    return ScriptRequest(
        "testimony",
        "qa",
        100,
        CountMethod.ACTUAL,
        sources=(SourceDoc("Gettysburg", SOURCE, "pasted text"),),
        **kw,
    )


def test_a_failed_originality_revision_leaves_the_copy_reported():
    llm = Scripted(write=lambda u: COPYING, revise=lambda u: "no")
    res = _generate(llm, _gettysburg_req())
    assert res.verbatim and "our fathers brought forth" in res.verbatim[0]
    assert any(n.startswith("originality revision 1 failed") for n in res.notes)
    assert any("still copy 12+ words from the source" in n for n in res.notes)
    assert len(llm.by_kind["revise"]) == 2  # one call and its retry, then it gives up


def test_an_originality_revision_that_keeps_copying_stops_after_two_rounds():
    def revise(user):  # "rewrites" every line back into the same words
        return json.dumps([{"index": i, "text": t} for i, t in _offered(user).items()])

    llm = Scripted(write=lambda u: COPYING, revise=revise)
    res = _generate(llm, _gettysburg_req())
    assert len(llm.by_kind["revise"]) == 2
    rounds = [n for n in res.notes if n.startswith("originality revision")]
    assert [n.split(":")[0] for n in rounds] == ["originality revision 1", "originality revision 2"]
    assert all(n.endswith("copied from source") for n in rounds)  # nothing was rejected
    assert res.verbatim and any("still copy" in n for n in res.notes)


def test_a_copy_spread_over_short_lines_is_still_reported():
    filler = "".join(
        f"Q. And question {i}, what did you do next?\n"
        "A. I walked home along Main Street with my sister.\n"
        for i in range(6)
    )
    chunk = (
        "Q. Did he begin with four score and seven years?\n"
        "A. Ago our fathers brought forth.\n"
        "Q. On this continent, a new?\n"
        "A. Nation, I believe, and he went on to talk about the soldiers who fought there.\n"
    ) + filler
    llm = Scripted(write=lambda u: chunk, revise=lambda u: "[]")
    res = _generate(llm, _gettysburg_req())
    assert "revise" not in llm.by_kind  # no single line holds enough of it to rewrite
    assert res.verbatim == [
        "four score and seven years ago our fathers brought forth on this continent a new nation"
    ]
    assert any("still copy" in n for n in res.notes)


def test_drafts_from_the_same_long_source_share_one_digest():
    llm = Scripted(digest=lambda u: "- notes about the book")
    gen = ScriptGenerator(llm, log=lambda s: None)
    book = SourceDoc("book", " ".join(["word"] * 6000), "pasted text")
    req = ScriptRequest("testimony", "qa", 60, CountMethod.ACTUAL, sources=(book,))
    first, second = gen.generate(req), gen.generate(req)
    assert len(llm.by_kind["digest"]) == 3  # digested for the first draft only
    for res in (first, second):
        assert any(n.startswith("source digested: 6000 words") for n in res.notes)


def test_notes_too_long_for_a_prompt_are_digested_again():
    llm = Scripted(digest=lambda u: "note " * 1500)
    book = SourceDoc("book", " ".join(["word"] * 6000), "pasted text")
    res = _generate(llm, ScriptRequest("testimony", "qa", 60, CountMethod.ACTUAL, sources=(book,)))
    digests = llm.by_kind["digest"]
    assert len(digests) == 5  # 3 parts of the book, then 2 parts of the 4500 words of notes
    assert sum('<source title="notes">' in d for d in digests) == 2
    assert "source digested: 6000 words -> 3000 words of notes" in res.notes


@pytest.mark.parametrize("where", ["first", "last"])
def test_a_long_revision_is_trimmed_again_only_if_the_keyword_survives(where):
    long_a = "A. " + " ".join(["seventeen"] * 20)  # the two longest lines get the rewrite
    chunk = "".join(
        f"Q. Where did you go on day {i}?\nA. I went home right after {i}.\n" for i in range(5)
    )
    chunk += f"Q. What happened at the door?\n{long_a}\n"
    chunk += f"Q. What happened in the hall?\n{long_a.replace('seventeen', 'nineteen', 1)}\n"

    def revise(user):
        first, last = sorted(_offered(user))
        grown = "A. " + " ".join(["eighteen"] * 32)
        with_word = "A. " + " ".join(["eighteen"] * 30) + " the cranium"
        pick = (
            {first: with_word, last: grown} if where == "first" else {first: grown, last: with_word}
        )
        return json.dumps([{"index": i, "text": t} for i, t in pick.items()])

    llm = Scripted(write=lambda u: chunk, revise=revise)
    req = ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.keywords.ok, res.keywords.summary()  # never trimmed away
    assert res.text.splitlines()[-1].startswith("A.")
    if where == "first":  # safe to cut the tail: back near the target
        assert 100 <= res.words <= 110
    else:  # cutting would drop the keyword: the longer script is kept
        assert res.words > 110
    assert "insert" not in llm.by_kind


def _where_were_you(pairs: int) -> str:
    return "BY MR. HARRIS:\n" + "".join(
        f"Q. Where were you at {i}:00 on that night?\nA. I was at home with my sister.\n"
        for i in range(1, pairs + 1)
    )


SHORT_TURNS = "BY MR. HARRIS:\n" + "Q. Yes?\nA. No.\n" * 50  # 100 words


def test_trim_script_text_shortens_long_scripts_at_an_answer():
    text = _where_were_you(10)
    out = trim_script_text(text, "qa", 40, CountMethod.ACTUAL)
    assert 40 <= script_words(out, CountMethod.ACTUAL) < 60
    assert out.splitlines()[-1].startswith("A.") and text.startswith(out)


def test_trim_script_text_leaves_scripts_short_enough_or_near_the_target_alone():
    text = _where_were_you(10)
    assert trim_script_text(text, "qa", 1000, CountMethod.ACTUAL) == text
    assert trim_script_text(SHORT_TURNS, "qa", 96, CountMethod.ACTUAL) == SHORT_TURNS  # within 5%


def test_trim_script_text_cuts_short_turns_to_the_word():
    cut = trim_script_text(SHORT_TURNS, "qa", 90, CountMethod.ACTUAL)
    assert script_words(cut, CountMethod.ACTUAL) == 90


def test_a_one_line_jury_charge_is_trimmed_by_sentence_under_its_label():
    charge = "THE COURT: " + " ".join(
        f"Members of the jury, rule {i} applies here." for i in range(9)
    )
    cut = trim_script_text(charge + "\n", "jury_charge", 20, CountMethod.ACTUAL)
    assert cut.startswith("THE COURT: Members of the jury") and cut.count("THE COURT:") == 1
    assert 20 <= script_words(cut, CountMethod.ACTUAL) < 30


def test_a_jury_charge_of_many_lines_keeps_its_one_label_when_trimmed():
    charge = "THE COURT: Members of the jury, listen closely to me now.\n" + "".join(
        f"Rule number {i} applies to every witness you heard today.\n" for i in range(8)
    )
    cut = trim_script_text(charge, "jury_charge", 30, CountMethod.ACTUAL)
    assert cut.startswith("THE COURT: Members of the jury") and cut.count("THE COURT:") == 1


def test_trim_script_text_keeps_the_courts_opening_line():
    court_first = "THE COURT: Please be seated, everyone.\n" + _where_were_you(5).replace(
        "BY MR. HARRIS:\n", ""
    )
    cut = trim_script_text(court_first, "qa", 20, CountMethod.ACTUAL)
    assert cut.startswith("THE COURT: Please be seated, everyone.\nQ. Where")


def test_trim_keeps_everything_when_the_target_is_not_reached():
    lines = ["BY MR. HARRIS:", "Q. Were you there?", "A. Yes, I was there."]
    assert trim_to_target(lines, "qa", 500, CountMethod.ACTUAL) == lines


QA_BASE = ["BY MR. HARRIS:", "Q. One two three?", "A. Four five six."]


def test_trim_cuts_qa_at_whole_lines():
    long_answer = "A. I was home. Then I slept. Then I woke up."
    lines = ["BY MR. HARRIS:", "Q. One two three?", long_answer, "Q. Four?", "A. Five."]
    assert trim_to_target(lines, "qa", 6, CountMethod.ACTUAL)[-1] == long_answer


@pytest.mark.parametrize("last", ["Q. Tell us more about that.", "Q. Eight nine?",
                                  "MR. HARRIS: Could you repeat the answer?"])  # fmt: skip
def test_trimmed_qa_never_ends_on_a_question_or_a_remark(last):
    assert trim_to_target([*QA_BASE, last], "qa", 7, CountMethod.ACTUAL) == QA_BASE


def test_trim_stops_at_the_first_line_that_reaches_the_target_exactly():
    exact = [*QA_BASE, "THE WITNESS: Seven eight nine."]
    assert trim_to_target(exact, "qa", 6, CountMethod.ACTUAL) == QA_BASE


def test_trimmed_prose_may_end_on_a_question():
    prose = ["Was it late? It was. Who knew?"]
    assert trim_to_target(prose, "literary", 6, CountMethod.ACTUAL)[-1] == "Who knew?"


def test_prose_chunks_keep_colons_in_the_text_and_short_sentences():
    text = "NARRATOR: At 10:30 the bells rang twice.\nIt was late.\nOh no.\n"
    lines, dropped = clean_chunk(text, "literary", set())
    assert lines == ["At 10:30 the bells rang twice.", "It was late."] and dropped == 1


def test_repeats_only_drop_substantial_lines_and_their_answers():
    lines = ["BY MR. X:", "Q. Did you see the car?", "A. No."]
    new = ["A. Yes, it was red.", "Q. Did you see the car?", "A. No.", "Q. Why not?"]
    kept, dropped = _drop_repeats(lines, new)
    assert kept == ["A. Yes, it was red.", "Q. Why not?"] and dropped == 2


def test_system_prompt_keeps_real_names_only_from_sources_when_asked():
    src = (SourceDoc("Gettysburg", SOURCE, "pasted text"),)
    assert prompts.PEOPLE_FICTIONAL in system_prompt(ScriptRequest("x", keep_names=True))
    assert prompts.PEOPLE_FICTIONAL in system_prompt(ScriptRequest("x", sources=src))
    kept = system_prompt(ScriptRequest("x", sources=src, keep_names=True))
    assert prompts.PEOPLE_KEEP in kept and "run of 12 or more words" in kept


def test_prompt_preview_plans_in_actual_words_with_the_right_people():
    def plan(**kw):
        return dict(prompt_preview(ScriptRequest("a theft", "qa", **kw)))["Planning request"]

    syllabic = plan(target_words=990, method=CountMethod.SYLLABIC, speakers=1, guidance="funny")
    assert "about 900 words long; plan 4 beats" in syllabic  # syllabic runs ~10% above actual
    assert prompts.PEOPLE[2] in syllabic and "<guidance>funny</guidance>" in syllabic
    assert "<guidance>" not in plan(target_words=300)
    assert "about 300 words long; plan 3 beats" in plan(target_words=300, method=CountMethod.ACTUAL)
    long = plan(target_words=2000, method=CountMethod.ACTUAL, speakers=9)
    assert "about 2000 words long; plan 10 beats" in long and prompts.PEOPLE[4] in long


@pytest.mark.parametrize(
    ("req", "planned", "people", "parts", "plan_temp"),
    [(ScriptRequest("x", "qa", 1100, CountMethod.SYLLABIC, speakers=1, temperature=1.5),
      "about 1000 words long; plan 6 beats", 2, "Write part 1 of 3,", 1.0),
     (ScriptRequest("x", "qa", 300, CountMethod.ACTUAL, speakers=9, temperature=0.1),
      "about 300 words long; plan 3 beats", 4, "Write part 1 of 1,", 0.4)],
)  # fmt: skip
def test_generate_plans_in_actual_words_and_keeps_the_plan_temperature_in_range(
    req, planned, people, parts, plan_temp
):
    llm = Scripted(write=lambda u: LLMError("stop here"))
    with pytest.raises(LLMError, match="stop here"):
        _generate(llm, req)
    plan = llm.by_kind["plan"][0]
    assert planned in plan and prompts.PEOPLE[people] in plan
    assert parts in llm.by_kind["write"][0]
    assert next(t for k, t in llm.temperatures if k == "plan") == plan_temp


def _pairs(start: int, n: int) -> str:
    """``n`` distinct Q/A pairs of 18 words each."""
    return "".join(
        f"Q. Question number {k}, where did you go next?\n"
        f"A. I went to the store on Elm Street, number {k}.\n"
        for k in range(start, start + n)
    )


def _excerpt(prompt: str) -> list[str]:
    body = prompt.split("The text so far ends with:\n")[1]
    return body.split("\nContinue from there.")[0].split("\n")


def _three_parts():
    """A plan of 7 beats for 1008 words, with "store" wanted 3 times, and a writer whose parts
    are 10, then 25 pairs (18 words each, every one using "store"): (llm, result, progress)."""
    sizes = iter([10, 25, 25, 25, 25])
    start = iter(range(0, 1000, 25))
    plan = {**PLAN, "beats": [f"beat {i}" for i in range(1, 8)]}
    llm = Scripted(
        plan=lambda u: json.dumps(plan), write=lambda u: _pairs(next(start), next(sizes))
    )
    seen = []
    req = ScriptRequest(
        "x", "qa", 1008, CountMethod.ACTUAL, keywords=(KeywordRule("store", 3),), seed=5
    )
    res = ScriptGenerator(llm, log=lambda s: None, progress=seen.append).generate(req)
    return llm, res, seen


def test_parts_cover_the_beats_in_turn_and_writing_stops_at_the_length():
    llm, res, _ = _three_parts()
    writes = llm.by_kind["write"]
    assert len(writes) == 3  # 180 + 450 + 450 words reach 1008: no extra part
    for k, beats in enumerate(["1, 2", "3, 4", "5, 6, 7"]):  # every beat, once
        assert f"Write part {k + 1} of 3, covering beat(s): {beats}." in writes[k]
        assert "Length: about 450 words" in writes[k]
        assert "Output only the transcript lines." in writes[k]
    assert "1. beat 1\n2. beat 2\n3. beat 3" in writes[0]
    assert res.words == 1008 and len(res.text.splitlines()) == 1 + 112
    assert not [n for n in res.notes if "short" in n or "never speaks" in n]


def test_a_required_word_is_asked_for_only_until_the_script_has_it():
    writes = _three_parts()[0].by_kind["write"]
    assert "(any form of the word counts): store (1x)." in writes[0]
    assert "store (" not in writes[1] + writes[2]  # part 1 already said it 10 times


def test_each_part_continues_from_the_spoken_lines_so_far_as_a_new_sample():
    llm = _three_parts()[0]
    writes = llm.by_kind["write"]
    assert "The text so far" not in writes[0]
    part1 = _pairs(0, 10).splitlines()
    assert _excerpt(writes[1]) == part1  # the spoken lines so far, not the BY line
    assert _excerpt(writes[2]) == (part1 + _pairs(25, 25).splitlines())[-25:]
    assert len({s for k, s in llm.seeds if k == "write"}) == 3


def test_progress_rises_step_by_step_from_planning_to_done():
    seen = _three_parts()[2]
    assert seen == sorted(seen) and len(set(seen)) == len(seen) == 6
    assert 0 < seen[0] and seen[-1] == 1.0


def test_extra_parts_ask_for_what_is_still_missing():
    start = iter(range(0, 100, 2))
    llm = Scripted(write=lambda u: _pairs(next(start), 2))  # 36 words a part: too short
    res = _generate(llm, ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))
    first, *extra = llm.by_kind["write"]
    assert "Write part 1 of 1, covering beat(s): 1, 2, 3." in first
    assert "Length: about 450 words" in first
    assert len(extra) == 2
    for prompt, missing in zip(extra, (100 - 36, 100 - 72), strict=True):
        assert "Write part 1 of 1, covering beat(s): the ending." in prompt
        asked = int(prompt.split("Length: about ")[1].split()[0])
        assert abs(asked - missing) <= 0.1 * missing
    assert res.words == 108


def _cast_run(speakers, chunk=CHUNK, **plan):
    llm = Scripted(plan=lambda u: json.dumps({**PLAN, **plan}), write=lambda u: chunk)
    req = ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, speakers=speakers)
    return llm, _generate(llm, req)


def test_the_cast_header_tells_the_writer_who_asks_and_who_answers():
    llm, res = _cast_run(2, witness_role="doctor")
    part1 = llm.by_kind["write"][0]
    assert '  Q. = every question Mr. Harris asks the witness (never "MR. HARRIS:")' in part1
    assert "MR. HARRIS: =" not in part1  # he has nobody else to speak to
    assert "  A. = answers by Ann Lee (doctor, a woman)" in part1
    assert not [n for n in res.notes if "never speaks" in n]  # nobody else was cast


def test_a_silent_judge_is_reported_and_the_examiner_still_owns_the_by_line():
    llm, res = _cast_run(3)
    assert [c["designation"] for c in res.cast] == ["THE COURT", "MR. HARRIS", "A"]
    assert "THE COURT: = Judge Moreno (judge)" in llm.by_kind["write"][0]
    assert res.text.startswith("BY MR. HARRIS:")
    assert res.notes.count("THE COURT never speaks; regenerate or edit the script") == 1


def test_a_four_person_cast_that_all_speak_gets_no_warning():
    chunk = CHUNK.replace(
        "Q. Where were you at 2:00",
        "MS. OKAFOR: Objection, leading.\nTHE COURT: Overruled.\nQ. Where were you at 2:00",
    )
    llm, res = _cast_run(4, chunk=chunk, witness_role="surgeon")
    assert "objection by MS. OKAFOR" in llm.by_kind["write"][0]
    assert {"THE COURT", "MS. OKAFOR"} <= set(res.script.speakers)
    assert not [n for n in res.notes if "never speaks" in n]


def test_a_prose_plan_without_a_topic_takes_its_title():
    llm = Scripted(plan=lambda u: json.dumps({**PROSE_PLAN, "topic": ""}), write=lambda u: PROSE)
    res = _generate(llm, ScriptRequest("x", "literary", 60, CountMethod.ACTUAL))
    assert res.topic == "The Harbor"


def test_a_transcript_plan_without_a_topic_has_none():
    llm = Scripted(plan=lambda u: json.dumps({**PLAN, "topic": ""}))
    assert _generate(llm, ScriptRequest("x", "qa", 60, CountMethod.ACTUAL)).topic == ""


def test_the_writer_log_records_each_call_and_the_total_time():
    class Timed(Scripted):
        def chat(self, messages, *, schema=None, **kw):
            res = super().chat(messages, schema=schema, **kw)
            res.seconds = None if "Plan " in messages[-1]["content"] else 1.234
            return res

    res = _generate(Timed(), ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))
    assert {"json", "part 1"} <= {c["kind"] for c in res.calls}
    timed = [c for c in res.calls if c["kind"] != "json"]
    assert timed and all(c["seconds"] == 1.2 for c in timed)
    assert [c["seconds"] for c in res.calls if c["kind"] == "json"] == [0.0]  # no time given
    assert res.llm_seconds == pytest.approx(1.234 * len(timed))


def _with_cranium_once(text=CHUNK):
    return text.replace("with my sister, number 2", "near the cranium exhibit, number 2")


def _fine(user):
    return "Q. Fine?\nA. Fine."


def _first_revision_prompt(uses: int) -> str:
    llm = Scripted(write=lambda u: _with_cranium_once(), revise=lambda u: "[]", insert=_fine)
    keywords = (KeywordRule("cranium", uses),)
    _generate(llm, ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=keywords))
    return llm.by_kind["revise"][0]


def test_keyword_revision_offers_two_lines_for_each_missing_use():
    prompt = _first_revision_prompt(4)
    assert "cranium (3 more)" in prompt
    assert len(_offered(prompt)) == 6


def test_keyword_revision_never_offers_the_by_line():
    offered = _offered(_first_revision_prompt(20))
    assert offered and 0 not in offered  # even when every other line is wanted


def test_each_missing_word_gets_its_own_insertion_and_a_failure_does_not_stop_the_next():
    def insert(user):
        if '"ballistics"' in user:
            return "Q. Did you study ballistics?\nA. Yes, ballistics is my field."
        return "Q. Anything else?\nA. No."

    llm = Scripted(write=lambda u: _with_cranium_once(), revise=lambda u: "[]", insert=insert)
    rules = (KeywordRule("cranium", 2), KeywordRule("ballistics"))
    res = _generate(llm, ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=rules))
    assert len(llm.by_kind["insert"]) == 3 + 1  # one cranium short: three tries; ballistics: one
    assert res.notes.count("couldn't fit 'cranium' in after 3 tries") == 1
    assert "Q. Did you study ballistics?" in res.text.splitlines()


def test_insertions_spread_over_the_middle_of_the_script():
    def insert(user):
        term = user.split('use the word "')[1].split('"')[0]
        return f"Q. Did you see the {term}?\nA. Yes, I saw the {term} myself."

    terms = ("cranium", "ballistics", "ligature")
    start = iter(range(0, 100, 25))
    llm = Scripted(write=lambda u: _pairs(next(start), 25), revise=lambda u: "[]", insert=insert)
    rules = tuple(KeywordRule(t) for t in terms)
    res = _generate(llm, ScriptRequest("x", "qa", 800, CountMethod.ACTUAL, keywords=rules))
    lines = res.text.splitlines()
    where = [lines.index(f"Q. Did you see the {t}?") for t in terms]
    assert where == sorted(where) and min(b - a for a, b in itertools.pairwise(where)) > 4
    assert all(0.25 * len(lines) <= i <= 0.75 * len(lines) for i in where)


def _swap_label(line: str) -> str:
    return ("A. " if line.startswith("Q.") else "Q. ") + line[3:] + " The cranium."


def test_rewrites_that_change_a_lines_speaker_are_rejected():
    def revise(user):
        return json.dumps([{"index": i, "text": _swap_label(t)} for i, t in _offered(user).items()])

    chunk = "".join(
        f"Q. Where exactly were you standing at nine o'clock on the night of fire {i}?\nA. Home.\n"
        f"Q. And then?\nA. I walked over to the corner store on Main Street, number {i}.\n"
        for i in range(5)
    )  # long questions and long answers
    llm = Scripted(write=lambda u: chunk, revise=revise, insert=_fine)
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium", 3),))
    res = _generate(llm, req)
    offered = _offered(llm.by_kind["revise"][0])
    assert {t[:2] for t in offered.values()} == {"Q.", "A."}  # both kinds were offered
    assert "cranium" not in res.text
    note = f"keyword revision 1: rewrote 0 line(s), rejected {len(offered)} bad rewrite(s)"
    assert note in res.notes


def test_a_good_rewrite_is_kept_after_ignored_ones_and_only_its_first_line_counts():
    def revise(user):
        i, text = next((i, t) for i, t in _offered(user).items() if t.startswith("A."))
        return json.dumps([
            {"index": 999, "text": "A. Not offered."},
            {"index": i, "text": text.rstrip(".") + " near the cranium.\nQ. And then?"},
        ])  # fmt: skip

    llm = Scripted(revise=revise)
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.keywords.ok and "Q. And then?" not in res.text
    lines = res.text.splitlines()
    assert any(ln.startswith("A. ") and ln.endswith("near the cranium.") for ln in lines)
    assert "keyword revision 1: rewrote 1 line(s)" in res.notes


def test_rewrites_far_shorter_or_longer_than_the_line_are_rejected():
    def revise(user):
        (i, a), (j, b) = list(_offered(user).items())[:2]
        return json.dumps([
            {"index": i, "text": a[:3] + "The cranium."},
            {"index": j, "text": b + " " + " ".join(["and the cranium"] * 6)},
        ])  # fmt: skip

    llm = Scripted(revise=revise, insert=_fine)
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert "keyword revision 1: rewrote 0 line(s), rejected 2 bad rewrite(s)" in res.notes


def test_a_rewrite_of_an_attorneys_remark_keeps_its_label():
    remark = "MR. HARRIS: Your Honor, may I show the murder weapon to the witness now?"
    chunk = CHUNK.replace("Q. Where were you at 2:00", remark + "\nQ. Where were you at 2:00")

    def revise(user):
        return json.dumps([{"index": i, "text": t.replace("murder weapon", "exhibit")}
                           for i, t in _offered(user).items()])  # fmt: skip

    llm = Scripted(write=lambda u: chunk, revise=revise)
    req = ScriptRequest(
        "x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("murder", exclude=True),)
    )
    res = _generate(llm, req)
    assert res.keywords.ok
    assert "MR. HARRIS: Your Honor, may I show the exhibit to the witness now?" in res.text


@pytest.mark.parametrize(
    "items, why", [([{"index": "2", "text": "A. The cranium."}], "expected integer"),
                   (["A. The cranium."], "expected object")],
)  # fmt: skip
def test_revision_items_of_the_wrong_shape_are_refused_with_the_reason(items, why):
    llm = Scripted(revise=lambda u: json.dumps(items), insert=_fine)
    req = ScriptRequest("x", "qa", 150, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    failed = [n for n in res.notes if n.startswith("keyword revision 1 failed")]
    assert failed and why in failed[0]
    assert "previous reply was invalid" in llm.by_kind["revise"][1]


def test_a_long_source_is_digested_in_order_in_numbered_parts():
    words = [f"w{i}" for i in range(6000)]
    llm = Scripted(digest=lambda u: "- notes")
    book = SourceDoc("book", " ".join(words), "pasted text")
    _generate(llm, ScriptRequest("testimony", "qa", 60, CountMethod.ACTUAL, sources=(book,)))
    digests = llm.by_kind["digest"]
    assert [f"({k} of 3)" in d for k, d in enumerate(digests, 1)] == [True] * 3
    fenced = [d.split('<source title="book">\n')[1].split("\n</source>")[0] for d in digests]
    assert " ".join(fenced).split() == words  # every word, once, in order
    assert fenced[0].split()[-1] == "w2499"


def test_a_source_up_to_the_limit_goes_in_whole():
    llm = Scripted()
    book = SourceDoc("book", " ".join(["word"] * 4000), "pasted text")
    _generate(llm, ScriptRequest("testimony", "qa", 60, CountMethod.ACTUAL, sources=(book,)))
    assert "digest" not in llm.by_kind and '<source title="book">' in llm.by_kind["plan"][0]


def test_notes_up_to_the_limit_are_not_digested_again():
    sizes = iter([1333, 1333, 1334])
    llm = Scripted(digest=lambda u: "note " * next(sizes))
    book = SourceDoc("book", " ".join(["word"] * 6000), "pasted text")
    res = _generate(llm, ScriptRequest("testimony", "qa", 60, CountMethod.ACTUAL, sources=(book,)))
    assert len(llm.by_kind["digest"]) == 3  # 4000 words of notes fit a prompt
    assert "source digested: 6000 words -> 4000 words of notes" in res.notes


def test_a_revision_that_stays_near_the_target_is_not_trimmed_again():
    chunk = "Q. Then what?\nA. I went home then.\n" * 40  # 6 words a pair: trimmed to 102

    def revise(user):
        i = next(i for i, t in _offered(user).items() if t.startswith("A."))
        return json.dumps([{"index": i, "text": "A. I went home then, past the old cranium."}])

    llm = Scripted(write=lambda u: chunk, revise=revise)
    req = ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    # 4 words longer is still within 10%, so the last pair stays (16 pairs + 4 would reach 100)
    assert res.keywords.ok and res.words == 106 and len(res.text.splitlines()) == 1 + 2 * 17


def test_a_plan_without_beats_writes_from_the_idea():
    llm = Scripted(plan=lambda u: json.dumps({**PLAN, "beats": ["", "  "]}))
    _generate(llm, ScriptRequest("a stairwell assault", "qa", 100, CountMethod.ACTUAL))
    assert "Story beats:\n1. a stairwell assault\n" in llm.by_kind["write"][0]


def test_every_part_gets_a_beat_even_when_there_are_fewer_beats_than_parts():
    start = iter(range(0, 1000, 25))
    plan = {**PLAN, "beats": ["the night", "the stairwell"]}
    llm = Scripted(plan=lambda u: json.dumps(plan), write=lambda u: _pairs(next(start), 25))
    _generate(llm, ScriptRequest("x", "qa", 1100, CountMethod.ACTUAL))
    focus = [w.split("covering beat(s): ")[1].split(".")[0] for w in llm.by_kind["write"]]
    assert len(focus) == 3 and all(focus) and focus[-1].endswith("2")


def test_a_writer_that_runs_long_is_asked_for_the_rest_sooner():
    sizes, start = iter([34, 34, 34]), iter(range(0, 1000, 34))
    llm = Scripted(plan=lambda u: json.dumps(PLAN),
                   write=lambda u: _pairs(next(start), next(sizes)))  # fmt: skip
    req = ScriptRequest("x", "qa", 900, CountMethod.ACTUAL, keywords=(KeywordRule("cranium", 4),))
    ScriptGenerator(llm, log=lambda s: None).generate(req)
    first, second = llm.by_kind["write"][:2]
    assert "cranium (2x)" in first  # 2 parts planned
    assert "cranium (4x)" in second  # part 1 ran to 612 of 900 words: this part is the last


def test_required_words_are_spread_over_the_parts_the_writer_will_really_need():
    """A writer who runs short needs more parts than planned, so each gets fewer of the words; as
    the end nears, what's still missing comes due. 3 parts planned, about 300 words written per
    part, and it never uses them: 4 and 3 uses spread over 3, 4, 3, 2, then 1 part left."""

    count = itertools.count()

    def part_of_300(_prompt):
        return "\n".join(f"Q. x{i}a x{i}b x{i}c x{i}d x{i}e?\nA. x{i}f x{i}g x{i}h x{i}i x{i}j."
                         for i in (next(count) for _ in range(30)))  # fmt: skip

    llm = Scripted(write=part_of_300)
    rules = (KeywordRule("cranium", 4), KeywordRule("ballistics", 3))
    _generate(llm, ScriptRequest("x", "qa", 1350, CountMethod.ACTUAL, keywords=rules))
    asked = [
        re.search(r"cranium \((\d)x\), ballistics \((\d)x\)", p).groups()
        for p in llm.by_kind["write"]
    ]
    assert asked == [("2", "1"), ("1", "1"), ("2", "1"), ("2", "2"), ("4", "3")]


def _pair(word):
    return ["Q. And?", f"A. {word}."]


def test_trim_keeps_only_as_far_as_a_use_still_missing():
    """A word that can't be found (ligature) keeps the search going, but a use of a word that's
    already there (the later Cranium answers) is no reason to keep more."""
    filler = ["Q. Where were you?", "A. At home with my sister all evening."] * 10  # 100 words
    lines = [*filler, *_pair("Cranium"), *_pair("Cranium"), *_pair("Cranium"), *filler]
    rules = (KeywordRule("cranium"), KeywordRule("ligature"))
    kept = trim_to_target(lines, "qa", 100, CountMethod.ACTUAL, rules)
    assert kept == [*filler, *_pair("Cranium")]


def test_trim_can_keep_the_very_last_line():
    filler = ["Q. Where were you?", "A. At home with my sister all evening."] * 10
    lines = [*filler, *_pair("Cranium")]
    assert trim_to_target(lines, "qa", 100, CountMethod.ACTUAL, (KeywordRule("cranium"),)) == lines


def test_trim_keeps_an_answer_for_a_question_not_whatever_comes_next():
    filler = ["Q. Where were you?", "A. At home with my sister all evening."] * 10
    lines = [*filler, *_pair("Cranium"), "THE COURT: Sustained.", *filler]
    kept = trim_to_target(lines, "qa", 100, CountMethod.ACTUAL, (KeywordRule("cranium"),))
    assert kept == [*filler, *_pair("Cranium")]


def test_back_to_back_questions_or_answers_become_one_turn():
    lines = ["BY MR. HARRIS:", "Q. Where were you?", "A. At home.", "Q. Thank you.",
             "Q. Can you detail the transfer?", "A. Yes.", "A. It was $1.2 million.",
             "THE COURT: Go on.", "Q. And then?"]  # fmt: skip
    out, joined = merge_same_turns(lines)
    assert joined == 2
    assert out == ["BY MR. HARRIS:", "Q. Where were you?", "A. At home.",
                   "Q. Thank you. Can you detail the transfer?", "A. Yes. It was $1.2 million.",
                   "THE COURT: Go on.", "Q. And then?"]  # fmt: skip


def test_a_q_label_stuck_before_another_speaker_is_removed():
    text = "Q. THE COURT: Please be clear, Mr. Vance.\nQ. MR. HARRIS: No further questions.\n"
    lines, dropped = clean_chunk(text, "qa", {"MR. HARRIS", "A"})
    assert lines == ["THE COURT: Please be clear, Mr. Vance.", "MR. HARRIS: No further questions."]
    assert dropped == 0


# --- 2026-12-23: repeats, cut-off replies, and labels ----------------------------------------
def _where(n: int, answer: str = "") -> list[str]:
    return [f"Q. Where did the witness go on day number {n}?",
            answer or f"A. She went to the harbor office on day {n}."]  # fmt: skip


def test_a_repeated_question_or_answer_takes_its_whole_exchange_along():
    talk = ["MS. OKAFOR: Objection.", "THE COURT: Overruled."]
    lines = ["BY MR. HARRIS:", *_where(1), *_where(2)]
    again = [_where(1)[0], *talk, "A. I already told you that."]  # the question is a repeat
    reworded = ["Q. And on the first day, where was she?", *talk, _where(1)[1]]  # the answer is
    new = _where(3)
    kept, dropped = _drop_repeats(lines, again + reworded + [new[0], *talk, new[1]])
    assert kept == [new[0], *talk, new[1]] and dropped == 8


def test_repeats_inside_one_reply_are_caught_but_repeated_rulings_stay():
    ruling = ["MS. OKAFOR: Objection, that calls for pure speculation.",
              "THE COURT: Overruled. The witness may answer the question."]  # fmt: skip
    one = [_where(1)[0], *ruling, _where(1)[1]]
    two = [_where(2)[0], *ruling, _where(2)[1]]
    kept, dropped = _drop_repeats([], one + two + one)
    assert kept == one + two and dropped == 4


def test_a_writer_that_repeats_some_exchanges_gets_more_parts_to_reach_the_length():
    parts = itertools.count(0)

    def write(_):  # 6 exchanges a part, 2 of them already in the script
        k = next(parts)
        return _pairs(4 * k, 6)

    llm = Scripted(write=write)
    res = _generate(llm, ScriptRequest("x", "qa", 420, CountMethod.ACTUAL))
    lines = res.text.splitlines()[1:]
    assert res.words >= 0.9 * 420 and len(lines) == len(set(lines))
    assert len(llm.by_kind["write"]) == 6  # the planned part and all five extra ones
    assert [ln[0] for ln in lines] == ["Q", "A"] * (len(lines) // 2)


class CutOff(Scripted):
    """Replies of ``kind`` are cut off at the limit, with ``partial`` written by then."""

    def __init__(self, kind, partial, after=0, **replies):
        super().__init__(**replies)
        self.kind, self.partial, self.after = kind, partial, after

    def chat(self, messages, *, schema=None, **kw):
        res = super().chat(messages, schema=schema, **kw)
        if self.seeds[-1][0] == self.kind and len(self.by_kind[self.kind]) > self.after:
            raise TruncatedOutput("the model hit its limit", partial=self.partial)
        return res


def test_a_part_cut_off_twice_keeps_its_whole_lines_and_the_retry_has_another_seed():
    llm = CutOff("write", _pairs(0, 6) + "Q. And then the wri")
    res = _generate(llm, ScriptRequest("x", "qa", 100, CountMethod.ACTUAL))
    assert res.words == 108 and "And then the wri" not in res.text
    seeds = [s for k, s in llm.seeds if k == "write"]
    assert len(seeds) == 2 and seeds[0] != seeds[1]


def test_a_later_part_cut_off_with_nothing_written_does_not_lose_the_earlier_ones():
    llm = CutOff("write", "", after=1)
    res = _generate(llm, ScriptRequest("x", "qa", 200, CountMethod.ACTUAL))
    assert res.words >= 100 and any("cut off twice" in n for n in res.notes)


def test_a_cut_off_word_insertion_does_not_lose_the_script():
    llm = CutOff("insert", "", revise=lambda u: "[]")
    req = ScriptRequest("x", "qa", 100, CountMethod.ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.words >= 90 and not res.keywords.ok
    assert any("couldn't fit 'cranium'" in n for n in res.notes)


@pytest.mark.parametrize(
    ("name", "label"),
    [("García", "GARCIA"), ("Luis Muñoz", "MUNOZ"), ("Núñez", "NUNEZ"), ("O’Brien", "O'BRIEN")],
)
def test_surnames_with_accents_stay_whole(name, label):
    cast = build_cast({**PLAN, "opposing_last_name": name}, 4)
    assert cast[-1]["designation"] == f"MS. {label}"
    given = f"MS. {name.split()[-1].upper()}: Objection.\nMS. DE LA {label}: Same objection.\n"
    lines, dropped = clean_chunk(given, "qa", {f"MS. {label}"})
    assert lines == [f"MS. {label}: Objection.", f"MS. {label}: Same objection."] and not dropped


def test_q_and_a_with_colons_are_turns_too():
    lines, dropped = clean_chunk("Q: Where were you?\nA: At home.\n", "qa", {"A"})
    assert lines == ["Q. Where were you?", "A. At home."] and not dropped
    prose = parse_script(render_text(["A: That the act was his."], "literary"))
    assert prose.speakers == ["NARRATOR"]


# --- 2026-12-24: questions under the attorney's name -----------------------------------------
def test_questions_labeled_with_the_examiners_name_become_q():
    lines = ["BY MR. HARRIS:", "MR. HARRIS: Where were you?", "A. At home.",
             "MR. HARRIS: Alone?", "MS. OKAFOR: Objection.", "THE COURT: Overruled.", "A. Yes.",
             "MR. HARRIS: Your Honor, may I approach?", "THE COURT: You may.",
             "Q. Is this yours?", "MS. OKAFOR: Objection. Leading.",
             "MR. HARRIS: Is it?", "THE COURT: Overruled.", "A. It is.",
             "MR. HARRIS: No further questions."]  # fmt: skip
    assert questions_as_q(lines, "MR. HARRIS") == [
        "BY MR. HARRIS:", "Q. Where were you?", "A. At home.",
        "Q. Alone?", "MS. OKAFOR: Objection.", "THE COURT: Overruled.", "A. Yes.",
        "MR. HARRIS: Your Honor, may I approach?", "THE COURT: You may.",
        "Q. Is this yours?", "MS. OKAFOR: Objection. Leading.",
        "MR. HARRIS: Is it?", "THE COURT: Overruled.", "A. It is.",
        "MR. HARRIS: No further questions."]  # fmt: skip


def test_a_misspelled_name_is_the_cast_member_it_resembles():
    text = "MR. STRELING: How does it work?\nMS. STERLING: Hello.\nMR. SMITH: Objection.\n"
    lines, dropped = clean_chunk(text, "qa", {"MR. STERLING", "A", "MS. OKAFOR"})
    assert lines == ["MR. STERLING: How does it work?"] and dropped == 2


def test_a_writer_that_never_uses_q_still_makes_a_q_and_a_script():
    class NamesOnly(FakeLLM):
        def chat(self, messages, **kw):
            reply = super().chat(messages, **kw)
            return ChatResult(reply.text.replace("Q. ", "MR. HARRIS: "), self.model, seconds=0.1)

    req = ScriptRequest("a stairwell assault", "qa", 150, CountMethod.ACTUAL, 2)
    text = ScriptGenerator(NamesOnly(), log=lambda s: None).generate(req).text
    assert text.count("\nQ. ") >= 5 and "\nMR. HARRIS: " not in text


@pytest.mark.parametrize("line, turns", [
    ("Q. Did you see him? A. No. Q. Why not? A. It was dark.",
     ["Q. Did you see him?", "A. No.", "Q. Why not?", "A. It was dark."]),
    ("A. I said no. Q. Why?", ["A. I said no.", "Q. Why?"]),
    ("Q. Is that Exhibit No. A. Thing?", ["Q. Is that Exhibit No. A. Thing?"]),
    ("Q. What did you see? MS. OKAFOR: Objection. THE COURT: Overruled. A. A dog.",
     ["Q. What did you see?", "MS. OKAFOR: Objection.", "THE COURT: Overruled.", "A. A dog."]),
    ("THE COURT: Sustained. THE WITNESS: Sorry.",
     ["THE COURT: Sustained.", "THE WITNESS: Sorry."]),
    ("A. Yes. BY MS. OKAFOR: Q. Hello?", ["A. Yes.", "BY MS. OKAFOR:", "Q. Hello?"]),
    # labels on lines of their own
    ("Q.\nWhere were you?\n\nA.\nAt home.\nTHE COURT:\nMS. OKAFOR:\nObjection.",
     ["Q. Where were you?", "A. At home.", "MS. OKAFOR: Objection."]),
    ("A.\nHome. I was\nsleeping all day.\nQ. Alone?",
     ["A. Home. I was sleeping all day.", "Q. Alone?"]),
    ("**THE COURT:**\nOverruled.\nYou may answer.", ["THE COURT: Overruled. You may answer."]),
])  # fmt: skip
def test_every_speaker_gets_a_line_however_the_writer_lays_it_out(line, turns):
    """2026-12-30: "A. No. Q. Why not?" was one turn, read by the witness, labels and all."""
    assert clean_chunk(line, "qa", {"MR. HARRIS", "MS. OKAFOR", "A", "THE COURT"}) == (turns, 0)


def test_a_writers_heading_isnt_part_of_the_script():
    """2026-12-30: "# The Harbor at Dawn" was read aloud, or took the whole script with it."""
    prose = "The boats came in slowly that day."
    assert clean_chunk(f"# The Harbor at Dawn\n{prose}", "literary", set()) == ([prose], 1)


def test_a_saint_keeps_the_whole_last_name():
    from steno_dictation.generate.script_gen import _cast_label

    counsel = build_cast({"opposing_last_name": "St. Clair"}, 4)[-1]
    assert (counsel["designation"], counsel["name"]) == ("MS. ST. CLAIR", "Ms. St. Clair")
    for label in ("MS. ST. CLAIR", "MS. CLAIR", "MS. SAINT CLAIR"):
        assert _cast_label(label, {"MS. ST. CLAIR", "MR. HARRIS"}) == "MS. ST. CLAIR"
    script = parse_script("BY MS. ST. JOHN:\nQ. Ready?\nA. Yes.\nMR. ST. CLAIR: Objection.")
    assert script.speakers == ["MS. ST. JOHN", "A", "MR. ST. CLAIR"]


@pytest.mark.parametrize("category, text, end", [
    ("qa", "Q. Where were you\nthat night?\nA. I was at home, and my\nsister was there too.\n",
     "sister was there too."),
    ("literary", "The boats came in slowly, and the\nmen were very tired by then.\n",
     "tired by then."),
])  # fmt: skip
def test_a_shortened_script_never_stops_inside_a_wrapped_line(category, text, end):
    for target in (20, 25, 30, 40):
        cut = trim_script_text(text * 10, category, target, CountMethod.ACTUAL)
        assert len(cut) < len(text * 9) and cut.strip().endswith(end)


@pytest.mark.parametrize("line", ["the slow boats come,", "the slow boats come…"])
def test_verse_without_full_stops_is_still_shortened(line):
    cut = trim_script_text(f"{line}\n" * 250, "literary", 300, CountMethod.ACTUAL)
    assert 280 <= len(cut.split()) <= 380
