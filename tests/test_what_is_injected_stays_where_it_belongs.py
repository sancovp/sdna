"""A rule goes into the session's own project, and an exported value is one word of text (CX3).

A `tmux` of the test's own stands first on the path: it names the folder of a session's pane and keeps what is sent.
The home folder and the library's folder are the test's too.
"""
import json
import os
import subprocess
import sys

import pytest

from sdna.context_engineering import ContextEngineeringLib, InjectMethod, Session, TransportType

TMUX = """#!{python}
import json, sys
arguments = sys.argv[1:]
if arguments[0] == "display-message":
    folder = json.load(open({folders!r})).get(arguments[arguments.index("-t") + 1])
    if folder is None:
        sys.exit(1)
    print(folder)
else:
    open({sent!r}, "a").write(json.dumps(arguments) + "\\n")
"""


class Place:
    def __init__(self, root):
        self.home, self.project = root / "home", root / "a project"
        self._sent, self._folders = root / "sent.jsonl", root / "folders.json"
        for folder in (self.home / ".claude" / "rules", self.project, root / "bin"):
            folder.mkdir(parents=True)
        self._folders.write_text(json.dumps({"work": str(self.project), "at home": str(self.home)}))
        tmux = root / "bin" / "tmux"
        tmux.write_text(TMUX.format(python=sys.executable, folders=str(self._folders), sent=str(self._sent)))
        tmux.chmod(0o755)

        class Lib(ContextEngineeringLib):
            STATE_DIR = root / "state"
        self.lib = Lib(TransportType.TMUX)

    def session(self, name="work"):
        return Session(id=f"tmux:{name}", transport=TransportType.TMUX, tmux_session=name)

    def own_rules(self):
        return [p.name for p in (self.home / ".claude" / "rules").iterdir()]

    def sent(self):
        return [json.loads(line)[3] for line in self._sent.read_text().splitlines()]


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), os.environ["PATH"]]))
    return Place(tmp_path)


def test_a_rule_is_written_in_the_project_the_session_works_in(place):
    assert place.lib.inject(place.session(), {"tone": "short"}, InjectMethod.RULES, "how-to-speak") is True
    assert "short" in (place.project / ".claude" / "rules" / "how-to-speak.md").read_text()
    assert place.own_rules() == []


def test_an_sdk_sessions_rule_is_written_where_the_program_works(place, monkeypatch):
    monkeypatch.chdir(place.project)
    session = Session(id="sdk:1", transport=TransportType.SDK, conversation_id="1")
    assert place.lib.inject(session, {"tone": "short"}, InjectMethod.RULES, "how-to-speak") is True
    assert (place.project / ".claude" / "rules" / "how-to-speak.md").exists()
    assert place.own_rules() == []


@pytest.mark.parametrize("session, name", [("at home", "a-rule"), ("not there", "a-rule"), ("work", "../../../home/.claude/rules/a-rule")])
def test_a_persons_own_rules_are_never_written(place, session, name):
    assert place.lib.inject(place.session(session), {"tone": "short"}, InjectMethod.RULES, name) is False
    assert place.own_rules() == []


def test_a_persons_own_rules_are_found_where_their_settings_say(place, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(place.project / ".claude"))
    assert place.lib.inject(place.session(), {"tone": "short"}, InjectMethod.RULES, "a-rule") is False
    assert not (place.project / ".claude" / "rules").exists()


@pytest.mark.parametrize("value", ["plain", "two words", "it's $HOME\nand `more`; \"quoted\"", ""])
def test_an_exported_value_arrives_as_written(place, value):
    assert place.lib.inject(place.session(), {"A_NAME": value}, InjectMethod.ENV) is True
    place.lib.send(place.session(), 'printf %s "$A_NAME"')
    line = place.sent()[0]
    shell = subprocess.run(["/bin/sh", "-c", line], env={"PATH": "/usr/bin:/bin", "HOME": "/a/home"}, capture_output=True, text=True)
    assert shell.stdout == value


def test_no_value_is_typed_into_the_session_and_its_file_is_the_persons_alone_and_goes(place):
    place.lib.inject(place.session(), {"MODE": "a made-up key", "COUNT": 3}, InjectMethod.ENV)
    place.lib.send(place.session(), 'printf "%s %s" "$MODE" "$COUNT"')
    line = place.sent()[0]
    assert "made-up" not in line
    [kept] = (place.lib.STATE_DIR / "env").iterdir()
    assert kept.stat().st_mode & 0o077 == 0
    shell = subprocess.run(["/bin/sh", "-c", line], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert (shell.stdout, kept.exists()) == ("a made-up key 3", False)


def test_a_name_that_is_no_variables_is_refused(place):
    assert place.lib.inject(place.session(), {"TWO WORDS": "x"}, InjectMethod.ENV) is False
    place.lib.send(place.session(), "go")
    assert place.sent()[0] == "go"


def test_a_rule_the_project_has_already_stays_and_the_injection_is_refused(place):
    own = place.project / ".claude" / "rules" / "style.md"
    own.parent.mkdir(parents=True)
    own.write_text("the project's own rule")
    assert place.lib.inject(place.session(), {"tone": "short"}, InjectMethod.RULES, "style") is False
    assert own.read_text() == "the project's own rule"


def test_what_was_injected_is_written_anew_until_somebody_changes_it(place):
    rule = place.project / ".claude" / "rules" / "tone.md"
    for tone in ("short", "long"):
        assert place.lib.inject(place.session(), {"tone": tone}, InjectMethod.RULES, "tone") is True
        assert tone in rule.read_text()
    rule.write_text("changed by its person")
    assert place.lib.inject(place.session(), {"tone": "short"}, InjectMethod.RULES, "tone") is False
    assert rule.read_text() == "changed by its person"


def test_an_injected_file_stays_in_the_librarys_folder(place):
    assert place.lib.inject(place.session(), {"a": "b"}, InjectMethod.FILE, "../elsewhere") is False
    assert not (place.lib.STATE_DIR / "elsewhere.md").exists()
