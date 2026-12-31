"""A prompt sent later reaches the session named, both exactly as written (CX10).

A `tmux` of the test's own stands first on the path and keeps the arguments it was given; no terminal is touched.
"""
import json
import os
import sys
import time

import pytest

from sdna.selfbot import SelfBot

TMUX = """#!{python}
import json, os, sys
part = {kept!r} + ".part"
with open(part, "w") as f:
    json.dump(sys.argv[1:], f)
os.replace(part, {kept!r})
"""


@pytest.fixture
def sent(tmp_path, monkeypatch):
    kept = tmp_path / "kept.json"
    tmux = tmp_path / "tmux"
    tmux.write_text(TMUX.format(python=sys.executable, kept=str(kept)))
    tmux.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path), os.environ["PATH"]]))

    def read():
        until = time.time() + 10
        while not kept.exists() and time.time() < until:
            time.sleep(0.05)
        return json.loads(kept.read_text()) if kept.exists() else None
    return read


@pytest.mark.parametrize("session, text", [
    ("worker-1", "Check the inbox"),
    ("two words", "it's a \"quoted\" $HOME `word`\nand a second line"),
    ("a $HOME name", "plain"),
])
def test_the_session_and_the_text_arrive_as_written(sent, session, text):
    pid = SelfBot().prompt_in(text, seconds=0, session=session)
    assert pid > 0
    assert sent() == ["send-keys", "-t", session, text, "Enter"]


def test_a_semicolon_at_an_end_is_part_of_the_text(sent):
    SelfBot().prompt_in("one; two;", seconds=0, session="worker;")
    assert sent() == ["send-keys", "-t", "worker\\;", "one; two\\;", "Enter"]
