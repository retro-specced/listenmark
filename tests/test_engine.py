"""Runs the engine against a stand-in for whisper-cli that misbehaves on cue."""

import subprocess
import threading
import time

import pytest

from listenmark.transcription import engine

FAKE = """#!/usr/bin/env python3
import json, os, signal, sys, time
args, mode = sys.argv[1:], os.environ.get("FAKE_MODE", "")
files = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
outs = [args[i + 1] for i, a in enumerate(args) if a == "-of"]
say = lambda text: print(text, file=sys.stderr, flush=True)
# Ends by a signal, as a crash does, but without setting off the crash reporter.
die = lambda: os.kill(os.getpid(), signal.SIGKILL)
say("whisper_backend_init_gpu: no GPU found")
for number, (source, out) in enumerate(zip(files, outs)):
    say(f"main: processing '{source}' (9600 samples, 0.6 sec), 4 threads")
    if mode == "midway" and number == 1:
        say("error: ran out of memory")
        die()
    if mode == "slow":
        time.sleep(30)
    say("whisper_print_progress_callback: progress =  50%")
    tokens = [{"text": f" word{number}", "t_dtw": 50, "offsets": {"from": 0, "to": 500}}]
    with open(out + ".json", "w") as f:
        json.dump({"transcription": [{"offsets": {"from": 0, "to": 500}, "text": "", "tokens": tokens}]}, f)
say("whisper_print_timings:    total time = 1 ms")
if mode == "exit":
    say("double free or corruption (!prev)")
    die()
"""


@pytest.fixture
def setup(tmp_path, monkeypatch):
    whisper = tmp_path / "whisper-cli"
    whisper.write_text(FAKE)
    whisper.chmod(0o755)
    audio = tmp_path / "audio.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1300", "-ar", "8000",
                    str(audio)], check=True)
    pieces, progress = [], []

    def make(skip=0, mode="", source=audio):
        monkeypatch.setenv("FAKE_MODE", mode)
        return engine.Transcription(
            str(whisper), "/models/ggml-base.en.bin", "en", str(source), tmp_path / "work", skip,
            lambda fraction, stage: progress.append(fraction),
            lambda index, sentences: pieces.append((index, sentences[0].text, sentences[0].start)))
    make.pieces, make.progress, make.work = pieces, progress, tmp_path / "work"
    return make


def test_pieces_arrive_in_order_with_episode_times(setup):
    device = setup().run()
    assert [(i, t) for i, t, _ in setup.pieces] == [(0, "word0"), (1, "word1"), (2, "word2")]
    assert setup.pieces[0][2] == 0 and 500 < setup.pieces[1][2] < 700 < 1100 < setup.pieces[2][2]
    assert device.gpu is False
    assert setup.progress == sorted(setup.progress)
    assert not setup.work.exists()


def test_resume_skips_finished_pieces(setup):
    setup(skip=2).run()
    assert [i for i, *_ in setup.pieces] == [2]


def test_crash_on_exit_keeps_the_transcript(setup):
    setup(mode="exit").run()
    assert len(setup.pieces) == 3


def test_crash_midway_is_an_error_but_keeps_earlier_pieces(setup):
    with pytest.raises(engine.TranscriptionError, match="ran out of memory"):
        setup(mode="midway").run()
    assert [i for i, *_ in setup.pieces] == [0]
    assert not setup.work.exists()


def test_cancel_stops_promptly(setup):
    run = setup(mode="slow")
    threading.Timer(2.0, run.cancel).start()
    began = time.monotonic()
    with pytest.raises(engine.Cancelled):
        run.run()
    assert time.monotonic() - began < 10
    assert not setup.work.exists()


def test_unreadable_audio(setup, tmp_path):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"nope" * 100)
    with pytest.raises(engine.TranscriptionError, match="could not be read"):
        setup(source=bad).run()
