import json
from array import array
from pathlib import Path

import pytest

from marginalia.transcription import engine
from marginalia.transcription.loudness import RATE, Loudness
from marginalia.transcription.parser import parse_piece

FIXTURES = Path(__file__).parent / "fixtures"


def curve(*parts):
    """Build a loudness curve from (seconds, loud?) pairs."""
    samples = array("h")
    for seconds, loud in parts:
        samples.extend([3000 if loud else 5] * int(seconds * RATE))
    return Loudness(samples)


def piece(tokens, segments=None):
    def token(text, dtw, start=0, end=0):
        return {"text": text, "t_dtw": dtw, "offsets": {"from": start, "to": end}}
    groups = segments or [tokens]
    return json.dumps({"transcription": [
        {"offsets": {"from": 0, "to": 1000}, "text": "", "tokens": [token(*t) for t in g]}
        for g in groups]}).encode()


@pytest.fixture
def jfk():
    loudness = Loudness.from_bytes((FIXTURES / "jfk-loudness.raw").read_bytes())
    return parse_piece((FIXTURES / "jfk.json").read_bytes(), loudness, 0.0)


def test_real_output_becomes_words(jfk):
    words = [w for s in jfk for w in s.words]
    assert " ".join(w.text for w in words) == (
        "And so, my fellow Americans, ask not what your country can do for you, "
        "ask what you can do for your country.")
    assert all(w.end > w.start for w in words)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(words, words[1:]))


def test_words_after_pauses_start_with_the_speech(jfk):
    # Onsets measured from the audio itself, independent of this code.
    words = [w for s in jfk for w in s.words]
    measured = {0: 0.32, 5: 3.28, 6: 4.00, 7: 5.42, 14: 8.18}
    for index, onset in measured.items():
        assert words[index].start == pytest.approx(onset, abs=0.12), words[index]


def test_offset_moves_words_to_episode_time():
    loud = curve((20, True))
    words = parse_piece(piece([(" Hello", 50), (" there", 90), (".", 95)]), loud, 10.0)[0].words
    assert [(w.text, round(w.start, 2), round(w.end, 2)) for w in words] == [
        ("Hello", 10.0, 10.5), ("there.", 10.5, 10.9)]


def test_subword_tokens_and_special_tokens():
    result = parse_piece(piece([("[_BEG_]", -1), (" Tail", 30), ("scale", 60), ("'s", 70),
                                (" 3", 90), (".", 95), ("5", 120), ("[_TT_50]", -1)]),
                         curve((5, True)), 0)
    assert result[0].text == "Tailscale's 3.5"
    assert result[0].words[0].end == pytest.approx(0.7)


def test_times_never_run_backwards():
    result = parse_piece(piece([(" a", 100), (" b", 40), (" c", 40), (" d", 200)]),
                         curve((5, True)), 0)
    words = [w for s in result for w in s.words]
    assert all(x.end <= y.start + 1e-9 and y.end > y.start for x, y in zip(words, words[1:]))


def test_words_stay_inside_their_piece():
    tokens = [(" We'll", 180), (" be", 190), (" right", 205), (" back", 208)]
    sentences = parse_piece(piece(tokens), curve((20, True)), 10.0, 12.0)
    words = [w for s in sentences for w in s.words]
    assert words[-1].end == 12.0
    assert all(w.start < w.end for w in words)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(words, words[1:]))


def test_missing_dtw_falls_back_to_default_times():
    result = parse_piece(piece([(" one", -1, 100, 400), (" two", -1, 400, 900)]),
                         curve((5, True)), 0)
    assert [(w.start, w.end) for w in result[0].words] == [(0.1, 0.4), (0.4, 0.9)]


def test_broken_utf8_does_not_crash():
    raw = piece([(" café", 50)]).decode("unicode_escape").encode("latin-1", "replace")
    assert parse_piece(raw, curve((2, True)), 0)


def test_empty_piece():
    assert parse_piece(b'{"transcription": []}', curve((2, False)), 0) == []


def test_sentences_ignore_abbreviations():
    tokens = [(" Dr.", 20), (" Smith", 40), (" left.", 60), (" Really?", 80)]
    texts = [s.text for s in parse_piece(piece(tokens), curve((3, True)), 0)]
    assert texts == ["Dr. Smith left.", "Really?"]


def test_natural_repeats_survive_but_loops_fold():
    def repeated(n):
        return parse_piece(piece([(" Yeah.", 50 * (i + 1)) for i in range(n)]),
                           curve((30, True)), 0)
    assert [s.repeats for s in repeated(2)] == [1, 1]
    assert [s.repeats for s in repeated(12)] == [12]


def test_cuts_land_in_silence():
    loudness = curve((95, True), (1, False), (104, True), (1, False), (60, True))
    cuts = loudness.cuts(length=100, search=20)
    assert len(cuts) == 2
    assert 95 <= cuts[0] <= 96 and 200 <= cuts[1] <= 201
    assert cuts == loudness.cuts(length=100, search=20)


def test_short_audio_is_not_cut():
    assert curve((30, True)).cuts() == []


def test_model_names(tmp_path):
    assert engine.model_name("/x/ggml-large-v3-turbo.bin") == "large-v3-turbo"
    assert engine.model_name("/x/ggml-large-v3-turbo-q5_0.bin") == "large-v3-turbo"
    assert engine.model_name("/x/ggml-base.en-q8_0.bin") == "base.en"
    assert engine.model_name("/x/whisper.bin") == ""


def test_best_model_comes_first(tmp_path):
    for name in ("ggml-base.en.bin", "ggml-large-v3-turbo.bin", "ggml-silero-v6.bin"):
        with open(tmp_path / name, "wb") as f:
            f.truncate(20_000_000)
    (tmp_path / "ggml-tiny.bin").write_bytes(b"placeholder")
    names = [Path(p).name for p in engine.find_models("", tmp_path)]
    assert names == ["ggml-large-v3-turbo.bin", "ggml-base.en.bin"]


@pytest.mark.parametrize("setting,feed,model,expected", [
    ("feed", "en-US", "ggml-large-v3-turbo.bin", "en"),
    ("feed", "fil", "ggml-large-v3-turbo.bin", "tl"),
    ("feed", "", "ggml-large-v3-turbo.bin", "auto"),
    ("de", "en", "ggml-large-v3-turbo.bin", "de"),
    ("de", "de", "ggml-base.en.bin", "en"),
])
def test_language_choice(setting, feed, model, expected):
    assert engine.resolve_language(setting, feed, model) == expected


def test_device_report():
    gpu = ("ggml_vulkan: 0 = NVIDIA GeForce RTX 3060 (NVIDIA) | uma: 0\n"
           "whisper_backend_init_gpu: using Vulkan0 backend\n")
    assert engine.parse_device(gpu) == engine.Device(True, "NVIDIA GeForce RTX 3060")
    assert engine.parse_device("whisper_backend_init_gpu: no GPU found").gpu is False
