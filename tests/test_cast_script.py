"""Who speaks with which voice (pipeline.cast, pipeline.assign_voices) and how a script splits
into sentences (pipeline.script)."""

import pytest

from steno_dictation.pipeline import assign_voices
from steno_dictation.pipeline.cast import gender_problems, speaker_genders
from steno_dictation.pipeline.script import parse_script, split_sentences


def test_the_witness_gets_the_answers_voice_unless_chosen():
    voices = assign_voices(["Q", "A", "THE WITNESS"])
    assert voices["THE WITNESS"] == voices["A"]
    chosen = assign_voices(["Q", "A", "THE WITNESS"], {"THE WITNESS": "bf_emma"})
    assert chosen["THE WITNESS"] == "bf_emma" and chosen["A"] != "bf_emma"


def test_only_the_speakers_in_the_script_get_voices():
    assert set(assign_voices(["Q", "A"])) == {"Q", "A"}


def test_a_witness_with_no_answer_lines_still_gets_a_voice():
    alone = assign_voices(["THE COURT", "THE WITNESS"])  # colloquy only: no "A." lines
    assert set(alone) == {"THE COURT", "THE WITNESS"} and all(alone.values())


def test_speakers_beyond_the_defaults_get_spare_voices_in_order():
    voices = assign_voices(["Q", "A", "MS. LEE", "MR. ROSS"], defaults={"Q": "q", "A": "a"},
                           spares=("s1", "s2"))  # fmt: skip
    assert voices == {"Q": "q", "A": "a", "MS. LEE": "s1", "MR. ROSS": "s2"}
    crowd = assign_voices(["Q", "A", "X", "Y"], defaults={"Q": "q", "A": "a"}, spares=("s1",))
    assert crowd["X"] == "s1" and crowd["Y"]  # out of spares: a voice is reused


ADDRESSED = parse_script("BY MS. OKAFOR:\nQ. Ms. Vance, where were you?\nA. Home.\n"
                         "THE WITNESS: May I add something?\n")  # fmt: skip


def test_the_witness_is_addressed_as_mr_or_ms():
    """Scripts from before genders were saved: how the attorneys address the witness."""
    cast = [{"designation": "A", "name": "Anna Marie Vance"}]
    assert speaker_genders(ADDRESSED, cast) == {"MS. OKAFOR": "female", "A": "female",
                                                "THE WITNESS": "female"}  # fmt: skip


@pytest.mark.parametrize("name", ["The Witness", "—", "Anna Marie Bell"])
def test_a_witness_without_a_usable_surname_or_never_addressed_has_no_gender(name):
    assert "A" not in speaker_genders(ADDRESSED, [{"designation": "A", "name": name}])


def test_a_witness_addressed_both_ways_has_no_gender():
    both = parse_script("Q. Mr. Vance? Sorry, Ms. Vance.\nA. Yes.\n")
    assert "A" not in speaker_genders(both, [{"designation": "A", "name": "Anna Marie Vance"}])


def test_the_cast_gender_counts_for_the_witness_under_either_label():
    script = parse_script("Q. Your name?\nA. Al Bell.\nTHE WITNESS: Sorry.\n")
    cast = [{"designation": "A", "name": "Al Bell", "gender": "M"}]
    assert speaker_genders(script, cast) == {"A": "male", "THE WITNESS": "male"}


def test_a_mismatched_witness_is_reported_once_per_voice():
    script = parse_script("BY MR. HARRIS:\nQ. Your name?\nA. Al Bell.\nTHE WITNESS: Sorry.\n"
                          "MR. HARRIS: Thank you.\n")  # fmt: skip
    cast = [{"designation": "A", "name": "Al Bell", "gender": "male"}]
    same = {"A": "irish_f", "THE WITNESS": "irish_f", "MR. HARRIS": "prosecutor"}
    assert gender_problems(script, same, "qwen3tts", cast) == [
        "Al Bell (A) is a man, but voice irish_f is a woman's"]  # fmt: skip
    for a, w in (("witness", "irish_f"), ("irish_f", "witness")):  # two voices: both reported
        found = gender_problems(script, {"A": a, "THE WITNESS": w}, "qwen3tts", cast)
        assert [p.split(" (")[1].split(")")[0] for p in found] == ["A", "THE WITNESS"]
    later = {"THE WITNESS": "irish_f", "A": "irish_f", "MR. HARRIS": "defense"}
    assert gender_problems(script, later, "qwen3tts", cast)[-1] == (
        "MR. HARRIS (MR. HARRIS) is a man, but voice defense is a woman's")  # fmt: skip


def test_sentences_end_at_question_and_exclamation_marks_after_a_letter():
    assert split_sentences("Was it plan B? Yes.") == ["Was it plan B?", "Yes."]
    assert split_sentences("Go to plan B! Now.") == ["Go to plan B!", "Now."]
    assert split_sentences("It was J. Smith. Then I left.") == ["It was J. Smith.", "Then I left."]


@pytest.mark.parametrize(
    ("label", "speaker"),
    [
        ("MS. VAN DYKE", "MS. VAN DYKE"),
        ("MR. VAN DER BERG", "MR. VAN DER BERG"),
        ("THE COURT REPORTER", "THE COURT REPORTER"),
        ("MR. O’BRIEN", "MR. O'BRIEN"),
        ("MR. McCARTHY", "MR. MCCARTHY"),
        ("MS. GARCÍA", "MS. GARCÍA"),
        ("MR. SMITH, JR.", "MR. SMITH, JR."),
    ],
)
def test_every_usual_label_starts_its_own_turn(label, speaker):
    script = parse_script(f"A. Home.\n{label}: Please repeat that.\n")
    assert script.speakers == ["A", speaker]
    assert [t.text for t in script.turns] == ["Home.", "Please repeat that."]
    assert script.answer_key() == f"A. Home.\n{label}: Please repeat that.\n"  # as written
    if not label.startswith("THE"):
        asked = parse_script(f"BY {label}:\nQ. Where?\n{label}: Withdrawn.\n")
        assert asked.speakers == [speaker]


def test_q_and_a_with_a_colon_are_the_examination():
    script = parse_script("Q: Hi?\nA: Yes: it was.\n")
    assert script.speakers == ["Q", "A"] and script.answer_key() == "Q. Hi?\nA. Yes: it was.\n"


def test_words_with_a_colon_are_not_labels():
    script = parse_script("A. I said this.\nTHE sign read: stop.\nMs. Van Dyke: she left.\n")
    assert script.speakers == ["A"]


def test_the_witness_with_an_accented_name_is_addressed_as_ms():
    script = parse_script("Q. Ms. García, where were you?\nA. Home.\n")
    assert speaker_genders(script, [{"designation": "A", "name": "Ana García"}]) == {"A": "female"}


def test_a_default_voice_picked_by_hand_for_someone_else_is_not_used_twice():
    got = assign_voices(["Q", "A", "THE COURT"], {"A": "bm_george"})
    assert got["A"] == "bm_george" and len(set(got.values())) == 3
    both = assign_voices(["A", "THE WITNESS"], {"THE WITNESS": "af_heart"})
    assert both == {"A": "af_heart", "THE WITNESS": "af_heart"}  # one person


@pytest.mark.parametrize(
    "typed, key",
    [
        ("Q. Where?\nA.\nAt home.\nTHE COURT:\nSit down.\nPlease.\n",
         "Q. Where?\nA. At home.\nTHE COURT: Sit down. Please.\n"),
        ("BY MR. HARRIS: Q. Where?\nA. Home.\n", "BY MR. HARRIS:\nQ. Where?\nA. Home.\n"),
        ("BY MR. HARRIS\nQ. Where?\nA. Home.\n", "BY MR. HARRIS:\nQ. Where?\nA. Home.\n"),
        # nothing said under a label: no turn, and the examiner's line goes to the next one
        ("BY MR. HARRIS:\nQ.\nQ. Where?\nA. Home.\nTHE COURT:\n",
         "BY MR. HARRIS:\nQ. Where?\nA. Home.\n"),
    ],
)  # fmt: skip
def test_a_label_on_a_line_of_its_own_is_not_read_aloud(typed, key):
    """2026-12-24: "A." with its answer on the next line was spoken by whoever spoke before."""
    script = parse_script(typed)
    assert script.answer_key() == key
    assert not [u.text for u in script.utterances if "BY MR" in u.text or "COURT" in u.text]


@pytest.mark.parametrize(
    "text, said",
    [
        ("A. It was signed\nBy Mr. Harris and others.\n",
         "It was signed By Mr. Harris and others."),
        # no question follows
        ("Q. And?\nA. It says\nBY MR. HARRIS\non the cover.\n",
         "It says BY MR. HARRIS on the cover."),
        # a lettered point in a jury charge
        ("THE COURT: Two things.\nA.\nThat he was there.\n",
         "Two things. A. That he was there."),
    ],
)  # fmt: skip
def test_words_that_only_look_like_a_label_stay_speech(text, said):
    assert parse_script(text).turns[-1].text == said
