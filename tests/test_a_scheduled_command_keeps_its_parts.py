"""A script's path, its files and a timer's prompt reach their program as written (SB2, SB3).

The screen is the test's own and runs a line as the virtual one does; `timeout` and `python3` are stood in for where
the arguments are what is looked at. No crontab is read or written.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sdna.selfbot_extensions.application.runner import SelfbotRunner
from sdna.selfbot_extensions.domain.models import ExecutionStatus, Selfbot
from sdna.selfbot_extensions.infrastructure import agent_cron

KEEPER = """#!{python}
import json, subprocess, sys
json.dump(sys.argv[1:], open({kept!r}, "w"))
if {go_on}:
    sys.exit(subprocess.run([{python!r}, *sys.argv[3:]]).returncode)
"""


def _stand_in(folder, name, kept, go_on=False):
    folder.mkdir(exist_ok=True)
    program = folder / name
    program.write_text(KEEPER.format(python=sys.executable, kept=str(kept), go_on=go_on))
    program.chmod(0o755)


class Picture:
    def save(self, path):
        pass


class Screen:
    def __init__(self, env):
        self.env = env

    def run_command(self, command):
        return subprocess.run(command, shell=True, env=self.env, capture_output=True, text=True)

    def screenshot(self):
        return Picture()

    def close(self):
        pass


class Screens:
    def __init__(self, env):
        self.env = env

    def create_screen(self, size):
        return Screen(self.env)


def _run(tmp_path, **bot):
    kept = tmp_path / "kept.json"
    _stand_in(tmp_path / "bin", "timeout", kept, go_on=True)
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return SelfbotRunner(Screens(env)).run(Selfbot(name="made up", **bot)), json.loads(kept.read_text())


@pytest.mark.parametrize("name", ["plain.py", "two words.py", "a $HOME; name.py", "-c.py"])
def test_a_script_runs_whatever_its_name(tmp_path, monkeypatch, name):
    (tmp_path / name).write_text("print('it ran')")
    monkeypatch.chdir(tmp_path)
    execution, arguments = _run(tmp_path, script_path=name, timeout_seconds=7)
    assert (arguments[:2], arguments[-1]) == (["7", "python3"], name)
    assert (execution.status, execution.output) == (ExecutionStatus.SUCCESS, "it ran\n")


def test_a_script_in_the_home_folder_is_found_by_its_short_name(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "mine.py").write_text("print('it ran')")
    execution, _ = _run(tmp_path, script_path="~/mine.py")
    assert execution.output == "it ran\n"


def test_the_files_are_one_word_each(tmp_path):
    _, arguments = _run(tmp_path, script_path="x.py", input_file="in; two $HOME", output_file="out `three`")
    assert arguments[1:3] == ["SELFBOT_INPUT=in; two $HOME", "SELFBOT_OUTPUT=out `three`"]


def _as_cron_runs_it(line, tmp_path):
    """The command of a crontab's line, its `%` read as cron reads it, given to the shell with a python3 that keeps its arguments."""
    command = line.split(None, 5)[5]
    assert "%" not in command.replace("\\%", "")
    kept = tmp_path / "kept.json"
    _stand_in(tmp_path / "bin", "python3", kept)
    subprocess.run(["/bin/sh", "-c", command.replace("\\%", "%")],
                   env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": "/a/home"}, capture_output=True, timeout=30)
    return json.loads(kept.read_text())


@pytest.mark.parametrize("prompt", ["Write today's post", 'say "hello" to $HOME, `softly`; 100% of it', "a back\\slash"])
def test_a_timers_prompt_arrives_as_written_and_runs_this_file(tmp_path, monkeypatch, prompt):
    monkeypatch.setenv("HEAVEN_DATA_DIR", str(tmp_path / "elsewhere"))
    scheduler = agent_cron.AgentScheduler(str(tmp_path / "kept"))
    scheduler.schedule("daily", prompt, "0 9 * * 1-5")
    _, comment, line = scheduler.install_cron().splitlines()
    assert comment == "# daily" and line.startswith("0 9 * * 1-5 python3 ")
    assert _as_cron_runs_it(line, tmp_path) == [os.path.realpath(agent_cron.__file__), "prompt", prompt]


@pytest.mark.parametrize("name, prompt, cron", [
    ("daily", "one line\nand a second", "0 9 * * *"),
    ("daily\nand more", "a prompt", "0 9 * * *"),
    ("daily", "a prompt", "0 9 * * *\n# a second line"),
    ("daily", "a prompt", "0 9 * * * and more"),
    ("daily", "a prompt", "every morning"),
    ("daily", "a \\% sign", "0 9 * * *"),
])
def test_what_is_no_line_of_a_crontab_is_refused_by_its_name(tmp_path, name, prompt, cron):
    scheduler = agent_cron.AgentScheduler(str(tmp_path / "kept"))
    scheduler.schedule(name, prompt, cron)
    with pytest.raises(ValueError, match="Schedule 'daily"):
        scheduler.install_cron()


@pytest.mark.parametrize("cron", ["@daily", "*/5 0-6 1,15 JAN *", "0~59 9 ? * 5#2", "0 9 L * 5L", " 0 9 * * * "])
def test_every_form_a_crontab_knows_is_taken(tmp_path, cron):
    scheduler = agent_cron.AgentScheduler(str(tmp_path / "kept"))
    scheduler.schedule("daily", "a prompt", cron)
    assert scheduler.install_cron().splitlines()[2].startswith(cron.strip() + " python3 ")


@pytest.mark.parametrize("prompt", ["a plain prompt", 'say "hello" to $HOME, `softly`; it\'s one'])
def test_a_timers_delayed_prompt_arrives_whole_from_a_folder_of_any_name(tmp_path, prompt):
    package = Path(agent_cron.__file__).resolve().parents[2]
    there = tmp_path / "a $HOME folder" / "sdna"
    shutil.copytree(package, there, ignore=shutil.ignore_patterns("__pycache__"))
    kept = tmp_path / "kept.json"
    _stand_in(tmp_path / "bin", "python3", kept)
    code = ("import sys; from sdna.selfbot_extensions.infrastructure.agent_cron import AgentScheduler; "
            "AgentScheduler(sys.argv[1]).prompt_in(sys.argv[2], 0)")
    subprocess.run([sys.executable, "-c", code, str(tmp_path / "schedules"), prompt], cwd=there.parent, check=True, timeout=60,
                   env={**os.environ, "PYTHONPATH": os.pathsep.join([str(there.parent), os.environ.get("PYTHONPATH", "")]),
                        "PATH": os.pathsep.join([str(tmp_path / "bin"), os.environ["PATH"]])})
    until = time.time() + 10
    while time.time() < until and not (kept.exists() and kept.read_text()):
        time.sleep(0.05)
    file = there / "selfbot_extensions" / "infrastructure" / "agent_cron.py"
    assert json.loads(kept.read_text()) == [os.path.realpath(file), "prompt", prompt]


def test_the_timers_file_runs_by_itself_as_a_crontabs_line_runs_it(tmp_path):
    done = subprocess.run([sys.executable, agent_cron.__file__, "install"], capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)}, cwd=tmp_path)
    assert done.stdout.startswith("# Agent Cron"), done.stderr
