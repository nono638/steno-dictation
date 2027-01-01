"""Scripts from awkward writers' replies, and what the writer is asked (from the mutation sweep of
2026-12-31). The fake writers come from test_generate.py."""

import json
import re
from dataclasses import replace

import pytest

from steno_dictation.generate import ScriptGenerator, ScriptRequest
from steno_dictation.generate.names import Names
from steno_dictation.generate.script_gen import (
    CHUNK_WORDS,
    _cast_header,
    _drop_repeats,
    build_cast,
    clean_chunk,
    prompt_preview,
    questions_as_q,
    render_text,
    settle_names,
    trim_to_target,
)
from steno_dictation.llm import ChatResult, LLMError
from steno_dictation.vocab import KeywordRule
from steno_dictation.wordcount import CountMethod
from test_generate import (
    CHUNK,
    PLAN,
    PROSE,
    PROSE_PLAN,
    FakeLLM,
    Scripted,
    _excerpt,
    _generate,
    _pairs,
)

ACTUAL = CountMethod.ACTUAL
HALE, OKAFOR = "MR. HALE", "MS. OKAFOR"
LABELS = {HALE, OKAFOR, "A", "THE COURT"}
START = ["BY MR. HALE:", "Q. Where were you?", "A. Home."]
NAMES = Names(examiner="Adam Hale", opposing="Nia Okafor", judge="Paul Ruiz", woman="Ann Bell",
              man="Ian Cole", witness_is="female", women=("Eve Dunn",), men=("Sam Park",),
              known="Karl Marx")  # fmt: skip


# --- who's asking ----------------------------------------------------------------------------
@pytest.mark.parametrize("written, want", [
    pytest.param(  # hers is the question the witness answers, not his before it
        ["MR. HALE: Did you see it?", "MS. OKAFOR: You were asleep, weren't you?", "A. Yes."],
        ["MR. HALE: Did you see it?", "BY MS. OKAFOR:", "Q. You were asleep, weren't you?",
         "A. Yes."], id="the last question before the answer"),
    pytest.param(
        ["MS. OKAFOR: Tell us about the dog.", "A. He barked."],
        ["BY MS. OKAFOR:", "Q. Tell us about the dog.", "A. He barked."],
        id="a request without a question mark"),
    pytest.param(["MR. HALE: Tell us about the dog.", "A. He barked."],
                 ["Q. Tell us about the dog.", "A. He barked."], id="his own request"),
    pytest.param(  # whoever is asking, not whoever spoke last
        ["BY MS. OKAFOR:", "MS. OKAFOR: Where were you then?", "MR. HALE: Can he see the map?",
         "THE COURT: He can. Go ahead.", "A. At home."],
        ["BY MS. OKAFOR:", "Q. Where were you then?", "MR. HALE: Can he see the map?",
         "THE COURT: He can. Go ahead.", "A. At home."], id="two questions before the answer"),
    pytest.param(
        ["Q. No further questions.", "THE COURT: Ms. Okafor?", "Q. Were you tired?", "A. Yes."],
        ["MR. HALE: No further questions.", "THE COURT: Ms. Okafor?", "BY MS. OKAFOR:",
         "Q. Were you tired?", "A. Yes."], id="finished on a Q line"),
    pytest.param(
        ["MS. OKAFOR: May I inquire, Your Honor?", "THE COURT: Ms. Okafor, you may cross-examine.",
         "Q. Were you tired?", "A. Yes."],
        ["MS. OKAFOR: May I inquire, Your Honor?", "THE COURT: Ms. Okafor, you may cross-examine.",
         "BY MS. OKAFOR:", "Q. Were you tired?", "A. Yes."], id="she asks for the floor"),
])  # fmt: skip
def test_the_answered_question_settles_who_asks(written, want):
    out = questions_as_q(START + written, HALE, OKAFOR)
    assert out == START + want
    assert questions_as_q(out, HALE, OKAFOR) == out


CROSS = ["BY MS. OKAFOR:", "Q. Were you alone?", "A. Yes."]


@pytest.mark.parametrize("lines", [
    pytest.param([*START, "THE COURT: Are you finished?", "MR. HALE: No, Your Honor.",
                  "Q. Then what?", "A. I left."], id="no to another question"),
    pytest.param([*START, *CROSS, "MR. HALE: May I be heard?", "THE COURT: Proceed, Mr. Hale.",
                  "Q. Then what?", "A. I left."], id="his objection during her questions"),
    pytest.param([*START, "MR. HALE: That's all, Your Honor.",
                  "THE COURT: Mr. Hale, please continue.", "Q. Then what?", "A. I left."],
                 id="sent back to his questions"),
    pytest.param([*START, "Q. Why?", "MS. OKAFOR: Your Honor?",
                  "THE COURT: Ms. Okafor, you may cross-examine.", "A. Rain.", "Q. Heavy?",
                  "A. Yes."], id="a question still waiting for its answer"),
    pytest.param([*START, "Q. Tell us about the dog.", "THE COURT: Go ahead.", "A. He barked."],
                 id="a request, then the judge"),
    pytest.param([*START, "Q. So you had no further questions.", "A. Right.",
                  "Q. None?", "A. None."], id="a question about questions"),
    pytest.param(["BY MR. HALE:", "THE COURT: Please be seated.", *START[1:]],
                 id="the judge speaks first"),
])  # fmt: skip
def test_the_questioning_doesnt_pass_on_by_mistake(lines):
    assert questions_as_q(lines, HALE, OKAFOR) == lines


def test_a_question_waiting_since_the_first_line_keeps_its_attorney():
    lines = ["Q. Why?", "THE COURT: Ms. Okafor, you may cross-examine.", "A. Rain.", "Q. Heavy?"]
    assert questions_as_q(lines, HALE, OKAFOR) == ["BY MR. HALE:", *lines]


def test_an_attorney_who_has_no_questions_gets_no_by_line():
    """2027-01-01: "BY MS. OKAFOR:" stood before "MS. OKAFOR: No questions, Your Honor."."""
    for by in ([], ["BY MS. OKAFOR:"]):
        lines = [*START, "MR. HALE: Nothing further.", *by, "Q. No questions, Your Honor.",
                 "THE COURT: You may step down."]  # fmt: skip
        assert questions_as_q(lines, HALE, OKAFOR) == [
            *START, "MR. HALE: Nothing further.", "MS. OKAFOR: No questions, Your Honor.",
            "THE COURT: You may step down."]  # fmt: skip


# --- the writer's layout -----------------------------------------------------------------------
@pytest.mark.parametrize("text, lines", [
    ("Q. Did you *see* him?\nA. I _never_ said that, *not once*.",
     ["Q. Did you see him?", "A. I never said that, not once."]),
    ("- Q. Alone?\n- A. Yes.\n* THE COURT: Go on.",
     ["Q. Alone?", "A. Yes.", "THE COURT: Go on."]),
    ("1. Q. Alone?\n2. A. Yes.\n12) Q. Why?", ["Q. Alone?", "A. Yes.", "Q. Why?"]),
    ("*Q.* Alone?\n*A.* Yes.", ["Q. Alone?", "A. Yes."]),
    ("Q. Is 5 * 3 * 2 thirty?\nA. My file is a_b_c.",
     ["Q. Is 5 * 3 * 2 thirty?", "A. My file is a_b_c."]),
])  # fmt: skip
def test_markdown_never_reaches_the_script_or_loses_a_line(text, lines):
    """2027-01-01: "*see*" kept its asterisks in the script and the answer key, and a reply
    written as a list was dropped line by line ("no usable lines")."""
    assert clean_chunk(text, "qa", LABELS) == (lines, 0)


def test_no_as_a_sentence_of_its_own_isnt_an_exhibit_number():
    lines = ["A. I told them. No.", "Q. Why not?"]
    assert clean_chunk(" ".join(lines), "qa", LABELS) == (lines, 0)


def test_prose_loses_list_marks_and_emphasis_but_keeps_its_numbers():
    text = "- The boats came *slowly* in.\n* * *\n10:30 was when the _bell_ rang.\n3 men waited."
    want = ["The boats came slowly in.", "10:30 was when the bell rang.", "3 men waited."]
    for category in ("literary", "jury_charge"):
        assert clean_chunk(text, category, set()) == (want, 1)  # the row of stars


def test_a_jury_charge_keeps_its_paragraphs_and_its_colons():
    said = render_text(["THE COURT: One rule is this: agree.", "Two times a day: rest.",
                        "A. Presumption of innocence.", "Three."], "jury_charge")  # fmt: skip
    assert said == ("THE COURT: One rule is this: agree.\nTwo times a day: rest. "
                    "A. Presumption of innocence.\nThree.\n")  # fmt: skip


@pytest.mark.parametrize("line", [
    "[She nods.]", "(Pause.)", "## Part two", "BY MS. OKAFOR:", "CROSS EXAMINATION", "Q. Who?",
])  # fmt: skip
def test_a_label_alone_on_its_line_takes_only_what_was_said(line):
    text = f"Q.\nWhere were you?\nA.\n{line}\nQ. And then?\nA. STOP.\nA.\nNO\n"
    kept, _ = clean_chunk(text, "qa", LABELS)
    said = [line] if line.startswith(("Q.", "BY")) else []
    assert kept == ["Q. Where were you?", *said, "Q. And then?", "A. STOP.", "A. NO"]


def test_trimming_past_an_objection_doesnt_leave_its_question_without_an_answer():
    """2027-01-01: cut at the question after a ruling, the script ended on "Q. Where were you
    then?" "Objection, vague." "Sustained."."""
    lines = ["Q. Did you see the man there?", "A. Yes, I saw him by the door.",
             "Q. Where were you then?", "MS. OKAFOR: Objection, vague.", "THE COURT: Sustained.",
             "Q. Were you in the house at nine?", "A. By the gate."]  # fmt: skip
    for target in range(14, 30):
        assert trim_to_target(lines, "qa", target, ACTUAL) in (lines[:2], lines)
    assert trim_to_target(lines, "qa", 25, ACTUAL) == lines[:2]
    assert trim_to_target(lines[:5], "qa", 90, ACTUAL) == lines[:2]  # all there is
    answered = [*lines[:2], lines[2], *lines[3:5], "THE WITNESS: I was outside.", *lines[5:]]
    assert trim_to_target(answered, "qa", 27, ACTUAL) == answered[:6]


def test_a_repeated_remark_goes_alone_but_an_objection_keeps_its_ruling():
    told = "THE COURT: Please answer only the question you were asked."
    objects = "MR. HARRIS: Objection, that calls for pure speculation."
    before = ["BY MR. HARRIS:", *_pairs(0, 1).splitlines(), told, objects]
    assert _drop_repeats(before, [told, *_pairs(1, 1).splitlines()]) == (
        _pairs(1, 1).splitlines(), 1)  # fmt: skip
    q, a = _pairs(2, 1).splitlines()
    exchange = [q, "MS. OKAFOR: Objection.", a, told, "A. Sorry.", "MR. HARRIS: Thank you."]
    assert _drop_repeats(before, exchange) == ([ln for ln in exchange if ln != told], 1)
    ruled = [q, a, objects, told]
    assert _drop_repeats(before, ruled) == (ruled, 0)


def test_a_six_word_question_repeated_in_one_reply_goes_and_a_shorter_one_stays():
    six, five = ["Q. Did you see the car?", "A. No."], ["Q. Did you see it?", "A. No."]
    assert _drop_repeats([], six + six + five + five) == (six + five + five, 2)


# --- who's in it -------------------------------------------------------------------------------
def _rows(speakers, role="plumber"):
    plan = {**PLAN, "examiner_last_name": "Hale", "witness_role": role}
    return _cast_header("X v. Y", build_cast(plan, speakers)).splitlines()[2:]


def test_the_cast_list_says_who_speaks_to_whom():
    alone, judge, both = _rows(2), _rows(3), _rows(4)
    assert [r.split(" = ")[0].strip() for r in alone] == ["Q.", "A."]
    assert [r.split(" = ")[0].strip() for r in judge] == ["THE COURT:", "Q.", "MR. HALE:", "A."]
    assert len(both) == 5 and both[-1].startswith("  MS. OKAFOR: = Ms. Okafor (opposing counsel)")
    for rows in (alone, judge, both):  # whatever the witness does for a living
        assert "  A. = answers by Ann Lee (plumber, a woman)" in rows


def test_a_cast_name_is_in_the_letters_its_label_uses():
    cast = build_cast({**PLAN, "examiner_last_name": "García", "judge_last_name": "Núñez"}, 3)
    assert [c["name"] for c in cast[:2]] == ["Judge Nunez", "Mr. Garcia"]
    saint = build_cast({**PLAN, "examiner_last_name": "John Paul St. Clair"}, 2)[0]
    assert (saint["designation"], saint["name"]) == ("MR. ST. CLAIR", "Mr. St. Clair")


@pytest.mark.parametrize("speakers, bench", [
    (1, []), (2, []), (3, ["judge: Judge Ruiz"]),
    (4, ["judge: Judge Ruiz", "opposing counsel: Ms. Okafor"]),
    (9, ["judge: Judge Ruiz", "opposing counsel: Ms. Okafor"]),
])  # fmt: skip
def test_the_writer_is_given_a_name_for_everyone_cast_and_nobody_else(monkeypatch, speakers, bench):
    monkeypatch.setattr("steno_dictation.generate.names.pick", lambda *a, **k: NAMES)
    plan = dict(prompt_preview(ScriptRequest("a fire", "qa", speakers=speakers)))[
        "Planning request"]  # fmt: skip
    given = re.findall(r"^- (.+)", plan.split("never make up a name:")[1], re.M)
    assert given[0] == "examining attorney: Mr. Hale" and given[1:-2] == bench
    assert given[-2] == (
        "the witness: Ann Bell (a woman). If the scenario calls for a man: Ian Cole")  # fmt: skip


def test_a_script_about_a_man_offers_a_mans_name_first(monkeypatch):
    monkeypatch.setattr("steno_dictation.generate.names.pick",
                        lambda *a, **k: replace(NAMES, witness_is="male"))  # fmt: skip
    plan = dict(prompt_preview(ScriptRequest("a fire", "qa")))["Planning request"]
    assert "the witness: Ian Cole (a man). If the scenario calls for a woman: Ann Bell" in plan


def test_a_short_last_name_is_replaced_too():
    plan = {**PLAN, "caption": "State v. Lee", "beats": ["Ann Lee sleeps; Lee wakes"]}
    done = settle_names(plan, NAMES, "a fire")
    assert (done["caption"], done["beats"]) == ("State v. Bell", ["Ann Bell sleeps; Bell wakes"])


@pytest.mark.parametrize("given", ["a fire", "Dr. Smith's lab burned down"])
def test_a_witness_without_a_name_gets_one(given):
    """2027-01-01: with any "Dr." or "Mr." in the scenario, the witness stayed nameless."""
    done = settle_names({**PLAN, "witness_name": " "}, NAMES, given)
    assert (done["witness_name"], done["witness_gender"]) == ("Ann Bell", "female")


# --- what the writer is asked ------------------------------------------------------------------
def _numbered(size=25):
    """A writer whose every part is ``size`` new pairs of 18 words."""
    starts = iter(range(0, 10_000, 100))
    return Scripted(write=lambda u: _pairs(next(starts), size))


@pytest.mark.parametrize("words, parts, middle", [(400, 1, 1), (800, 2, 1), (1300, 3, 2)])
def test_the_historical_figure_is_asked_for_in_the_middle_part_only(
    monkeypatch, words, parts, middle
):
    monkeypatch.setattr("steno_dictation.generate.names.pick", lambda *a, **k: NAMES)
    llm = _numbered()
    _generate(llm, ScriptRequest("a fire", "qa", words, ACTUAL))
    writes = llm.by_kind["write"]
    assert len(writes) == parts
    asked = [i for i, p in enumerate(writes, 1) if "Mention Karl Marx once" in p]
    assert asked == [middle]


def test_every_part_is_a_new_sample_with_room_for_its_words():
    """The same seed for each part would bring the same lines again."""

    class Sampled(Scripted):
        room: list = []

        def chat(self, messages, **kw):
            if kw.get("schema") is None:
                self.room.append(kw["max_tokens"])
            return super().chat(messages, **kw)

    llm = Sampled(write=_numbered().replies["write"])
    _generate(llm, ScriptRequest("x", "qa", 1300, ACTUAL))  # the default seed, 0
    seeds = [s for k, s in llm.seeds if k == "write"]
    assert len(seeds) == len(set(seeds)) == 3
    assert all(n >= 2 * CHUNK_WORDS for n in llm.room)  # English: about 1.3 tokens a word
    planned, written = (next(t for k, t in llm.temperatures if k == kind)
                        for kind in ("plan", "write"))  # fmt: skip
    assert written == 0.9 and planned == pytest.approx(0.72)


def test_a_later_part_is_told_who_was_asking_where_its_excerpt_starts():
    first = _pairs(0, 20) + "MR. HARRIS: No further questions.\nBY MS. OKAFOR:\n" + _pairs(50, 5)
    parts = iter([first, _pairs(100, 25), _pairs(200, 25)])
    llm = Scripted(write=lambda u: next(parts))
    _generate(llm, ScriptRequest("x", "qa", 800, ACTUAL, speakers=4))
    excerpt = _excerpt(llm.by_kind["write"][1])
    assert excerpt[0] == "BY MR. HARRIS:" and excerpt[1][:2] in ("Q.", "A.")
    assert excerpt.count("BY MS. OKAFOR:") == 1


def test_only_a_draft_with_siblings_is_told_to_differ():
    def plan(**kw):
        llm = _numbered()
        _generate(llm, ScriptRequest("x", "qa", 300, ACTUAL, **kw))
        return llm.by_kind["plan"][0]

    assert "Other drafts" not in plan()
    assert "already exist:\n- State v. Doe\n- Poe v. Roe\n" in plan(
        others=("State v. Doe", "Poe v. Roe"))  # fmt: skip


def test_joined_turns_are_noted_only_when_there_were_some():
    res = _generate(_numbered(), ScriptRequest("x", "qa", 300, ACTUAL))
    assert not [n for n in res.notes if "joined" in n]
    twice = _pairs(0, 25).replace("Q. Question number 3,", "Q. Thank you.\nQ. Question number 3,")
    res = _generate(Scripted(write=lambda u: twice), ScriptRequest("x", "qa", 300, ACTUAL))
    assert "part 1: joined 1 back-to-back Q. or A. line(s)" in res.notes


# --- second tries ------------------------------------------------------------------------------
@pytest.mark.parametrize("sizes", [(8, 4), (4, 8)])
def test_of_two_scripts_too_short_the_longer_is_kept(sizes):
    class Stalls(Scripted):
        """Each script is one good part; every later part is empty."""

        def chat(self, messages, *, schema=None, **kw):
            if schema is not None:
                self.left = [_pairs(0, sizes[len(self.by_kind.get("plan", []))])]
            return super().chat(messages, schema=schema, **kw)

    llm = Stalls()
    llm.replies["write"] = lambda u: llm.left.pop() if llm.left else ""
    res = _generate(llm, ScriptRequest("x", "qa", 400, ACTUAL))
    assert len(llm.by_kind["plan"]) == 2 and res.words == 8 * 18
    assert any("script is short: 144 of 400 words" in n for n in res.notes)


GOOD_PAIR = "Q. Did you see his cranium?\nA. Yes, the doctor showed me the cranium."


def test_a_failed_try_at_adding_a_word_is_followed_by_another():
    replies = iter([LLMError("the server hiccuped"), GOOD_PAIR])
    llm = Scripted(insert=lambda u: next(replies), revise=lambda u: "[]")
    req = ScriptRequest("x", "qa", 150, ACTUAL, keywords=(KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.keywords.ok and GOOD_PAIR in res.text
    assert "adding 'cranium' failed: the server hiccuped" in res.notes


def test_a_word_added_during_cross_may_be_asked_under_her_name():
    chunk = _pairs(0, 2) + "BY MS. OKAFOR:\n" + _pairs(50, 8)
    llm = Scripted(write=lambda u: chunk, revise=lambda u: "[]",
                   insert=lambda u: GOOD_PAIR.replace("Q. ", "MS. OKAFOR: "))  # fmt: skip
    req = ScriptRequest("x", "qa", 150, ACTUAL, 4, (KeywordRule("cranium"),))
    res = _generate(llm, req)
    assert res.keywords.ok and GOOD_PAIR in res.text
    assert [ln for ln in res.text.splitlines() if ln.startswith("BY")] == [
        "BY MR. HARRIS:", "BY MS. OKAFOR:"]  # fmt: skip


# --- awkward replies, whole scripts --------------------------------------------------------------
@pytest.mark.parametrize("mangle", [
    pytest.param(lambda s: s.replace("Q. ", "**Q.** ").replace("A. ", "**A.** "), id="bold"),
    pytest.param(lambda s: s.replace("Q. ", "Q: ").replace("A. ", "A: "), id="colons"),
    pytest.param(lambda s: s.replace("Q. ", "Q.\n").replace("A. ", "A.\n"), id="label-lines"),
    pytest.param(lambda s: s.replace("\n", "\n\n"), id="blank-lines"),
    pytest.param(lambda s: s.replace("\nA. ", " A. "), id="pairs-on-a-line"),
    pytest.param(lambda s: re.sub("^", "- ", s, flags=re.M), id="bullets"),
    pytest.param(lambda s: s.replace("walking", "*walking*"), id="emphasis"),
    pytest.param(lambda s: s.replace("Q. ", "MR. HARIS: "), id="misspelled-name"),
])  # fmt: skip
def test_the_same_script_comes_out_however_the_writer_lays_it_out(mangle):
    def write(chunk):
        llm = Scripted(write=lambda u: chunk, revise=lambda u: "[]")
        return _generate(llm, ScriptRequest("x", "qa", 150, ACTUAL)).text

    body = CHUNK.split("BY MR. HARRIS:\n")[1].split("(The witness")[0]
    plain = write(body)
    assert plain.count("\nQ. ") == plain.count("\nA. ") == 7  # the eighth is trimmed
    assert write(mangle(body)) == plain


def test_prose_from_an_awkward_writer_is_one_clean_narration():
    prose = "# Part One\n\n" + "\n\n".join(f"- {p}" for p in PROSE.splitlines())
    llm = Scripted(plan=lambda u: json.dumps(PROSE_PLAN), write=lambda u: prose)
    res = _generate(llm, ScriptRequest("x", "literary", 150, ACTUAL))
    assert res.script.speakers == ["NARRATOR"] and not re.search(r"[#*]|- ", res.text)
    assert (
        res.text
        == _generate(
            Scripted(plan=lambda u: json.dumps(PROSE_PLAN), write=lambda u: PROSE),
            ScriptRequest("x", "literary", 150, ACTUAL),
        ).text
    )


def test_with_retries_off_a_bad_structured_reply_isnt_asked_for_again():
    class Garbled(FakeLLM):
        def chat(self, messages, **kw):
            self.calls.append(kw)
            return ChatResult("not json", self.model)

    llm = Garbled()
    gen = ScriptGenerator(llm, log=lambda s: None)
    gen.auto_retry = False
    with pytest.raises(LLMError):
        gen.generate(ScriptRequest("x", "qa", 100, ACTUAL))
    assert len(llm.calls) == 1


# --- from the sweep before 0.19.0 --------------------------------------------------------------
def test_an_rtf_source_is_read_as_a_transcript_is(tmp_path):
    """An emoji or a Mac's code page stopped the run, and plain text named .rtf lost its line
    breaks."""
    from steno_dictation.generate.sources import SourceError, read_file

    def read(raw: bytes) -> str:
        (tmp_path / "s.rtf").write_bytes(raw)
        return read_file(tmp_path / "s.rtf").text

    emoji = read(rb"{\rtf1\ansi Fire \u-10179\'3f\u-8704\'3f out.\par}")
    assert emoji.encode("utf-8") and emoji.startswith("Fire") and emoji.endswith("out.")
    assert read(rb"{\rtf1\mac\ansicpg10000 Caf\'8e.\par}") == "Café."
    assert read(b"{\\rtf1\\ansi\\ansicpg1252 Caf\xe9.\\par}") == "Café."
    assert read(b"Line one.\nLine two.\n\nPara two.").split() == [
        "Line", "one.", "Line", "two.", "Para", "two."]  # fmt: skip
    with pytest.raises(SourceError, match="no text in it"):
        read(rb"{\rtf1\ansi }")


def test_a_web_address_is_one_however_its_typed():
    from steno_dictation.jobs import parse_job

    (source,) = parse_job(
        "name: s\nidea: x\nsources: ['Https://example.com/news/fire-story']\nvariants: [{wpm: 180}]"
    ).sources
    assert source.url == "Https://example.com/news/fire-story" and source.text is None
