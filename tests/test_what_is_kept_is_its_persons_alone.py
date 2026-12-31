"""What a session, a queue, a run or a fold leaves in a file is readable by its person alone, on a machine others use too.

Every folder is the test's own. One of them everybody may write in, as in the machine's temporary folder.
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from sdna import slinky_context, slinky_full, slinky_v2
from sdna.context_engineering import ContextEngineeringLib, InjectMethod, Session, TransportType
from sdna.cron import CronJob, CronScheduler
from sdna.private_files import private_dir, write_private
from sdna.selfbot_extensions.application.runner import SelfbotRunner
from sdna.selfbot_extensions.domain.automation import AutomationRegistry, AutomationSchema
from sdna.selfbot_extensions.domain.models import Execution, ExecutionStatus, Selfbot
from sdna.selfbot_extensions.domain.procedure import Procedure
from sdna.selfbot_extensions.infrastructure.agent_cron import AgentScheduler
from sdna.selfbot_extensions.infrastructure.file_storage import JsonExecutionRepository, JsonSelfbotRepository
from sdna.selfbot_extensions.infrastructure.procedure_storage import JsonProcedureRepository
from sdna.selfbot_extensions.infrastructure.recorder import TraceRecorder
from sdna.selfbot_extensions.infrastructure.task_queue import TaskQueue


@pytest.fixture
def shared(tmp_path):
    """A folder like the machine's temporary one, under the mask most machines have."""
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o1777)
    before = os.umask(0o022)
    yield folder
    os.umask(before)


def _library(shared):
    class Lib(ContextEngineeringLib):
        STATE_DIR = shared / "state"

        def _get_sdk_messages(self, session):
            return []
    lib = Lib(TransportType.SDK)
    session = Session(id="tmux:made-up", transport=TransportType.TMUX, tmux_session="made-up")
    assert lib.inject(session, {"A_KEY": "made up"}, InjectMethod.ENV)
    assert lib.inject(session, {"words": "made up"}, InjectMethod.FILE, "words")


def _weave(shared):
    tmux = shared.parent / "bin" / "tmux"
    tmux.parent.mkdir()
    tmux.write_text("#!/bin/sh\n[ \"$1\" = capture-pane ] && printf '> a long word of a person\\nand more of it\\n'\nexit 0\n")
    tmux.chmod(0o755)
    before = os.environ["PATH"]
    os.environ["PATH"] = f"{tmux.parent}{os.pathsep}{before}"
    try:
        class Lib(ContextEngineeringLib):
            STATE_DIR = shared / "state"
        one = Session(id="tmux:one", transport=TransportType.TMUX, tmux_session="one")
        Lib(TransportType.TMUX).weave(one, one, file_threshold=1, weave_dir=str(shared / "weaves"))
    finally:
        os.environ["PATH"] = before


def _queue(shared):
    queue = TaskQueue(shared / "queue")
    queue.complete_task(queue.add("a prompt").id)


def _bots(shared):
    JsonSelfbotRepository(str(shared / "bots")).save(Selfbot(name="made up", script_path="x.py"))
    JsonExecutionRepository(str(shared / "runs" / "executions")).save(
        Execution(selfbot_id="1", selfbot_name="made up", status=ExecutionStatus.SUCCESS, started_at=datetime.now(), output="words"))


def _procedures(shared):
    JsonProcedureRepository(str(shared / "procedures")).save(Procedure(site="shop", action="list_item"))
    TraceRecorder("shop", "list_item").save_trace(shared / "traces")
    AutomationRegistry(shared / "automations").save_schema(AutomationSchema(name="weekly", prompt_template="words"))


def _clock(shared):
    AgentScheduler(str(shared / "timer")).schedule("daily", "a prompt", "0 9 * * *")
    CronScheduler(str(shared / "jobs")).add(CronJob(name="daily", prompt="a prompt", schedule="0 9 * * *"))


def _conversation(shared):
    session = shared.parent / "session.jsonl"
    session.write_text(json.dumps({"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"role": "user", "content": "words " * 200}}) + "\n")
    return session


def _folds(shared):
    session = _conversation(shared)
    slinky_v2.slinky_compress(str(session), str(shared / "two.jsonl"))
    slinky_full.slinky_compress(str(session), str(shared / "full.jsonl"))
    slinky_context.compress_session(str(session), str(shared / "size.jsonl"), use_carton=False)


@pytest.mark.parametrize("leave", [_library, _weave, _queue, _bots, _procedures, _clock, _folds], ids=lambda f: f.__name__[1:])
def test_nobody_else_reads_what_is_left(shared, leave):
    leave(shared)
    files = [p for p in shared.rglob("*") if p.is_file()]
    assert files
    assert [str(p.relative_to(shared)) for p in files if p.stat().st_mode & 0o077] == []
    assert [p.name for p in shared.iterdir() if p.is_dir() and p.stat().st_mode & 0o077] == []


def test_a_report_and_a_text_for_carton_are_the_persons_alone(shared):
    code = ("from sdna.tools import BlockedReport; BlockedReport(goal='words').save('made up'); "
            "from sdna.slinky_context import CartonStore; CartonStore('made-up')._call_carton_add('A_Name', 'words')")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "HOME": str(shared), "HEAVEN_DATA_DIR": str(shared / "data")})
    assert done.returncode == 0, done.stderr
    [report] = (shared / ".hermes" / "block_reports").iterdir()
    [queued] = (shared / "data" / "carton_queue").iterdir()
    assert (report.stat().st_mode & 0o777, queued.stat().st_mode & 0o777) == (0o600, 0o600)


def test_a_runs_picture_is_the_persons_alone():
    class Picture:
        def save(self, path):
            Path(path).write_bytes(b"a picture")

    class Screen:
        def run_command(self, command):
            return subprocess.CompletedProcess(command, 0, "", "")

        def screenshot(self):
            return Picture()

        def close(self):
            pass

    class Screens:
        def create_screen(self, size):
            return Screen()
    picture = Path(SelfbotRunner(Screens()).run(Selfbot(name="made up", script_path="x.py")).screenshot_path)
    try:
        assert (picture.read_bytes(), picture.stat().st_mode & 0o777) == (b"a picture", 0o600)
    finally:
        picture.unlink()


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_the_helpers_picture_is_the_persons_alone(shared):
    import sdna
    taker = shared.parent / "bin" / "import"
    taker.parent.mkdir()
    taker.write_text('#!/bin/sh\nprintf picture > "$3"\n')
    taker.chmod(0o755)
    there = shared / "screen.png"
    there.write_text("an older one, open to all")
    script = Path(sdna.__file__).parent / "selfbot_extensions" / "scripts" / "computer.sh"
    subprocess.run(["bash", str(script), "screenshot", str(there)], check=True, capture_output=True, timeout=60,
                   env={"PATH": f"{taker.parent}:/usr/bin:/bin", "HOME": str(shared.parent), "TMPDIR": str(shared)})
    assert (there.read_text(), there.stat().st_mode & 0o777) == ("picture", 0o600)
    assert [p.name for p in shared.iterdir()] == ["screen.png"]


def test_what_an_older_version_left_open_is_closed_and_still_read(shared):
    (shared / "queue").mkdir()
    (shared / "queue" / "queue.json").write_text(json.dumps([{"id": "1", "prompt": "waiting"}]))
    assert [task.prompt for task in TaskQueue(shared / "queue").tasks] == ["waiting"]
    assert (shared / "queue").stat().st_mode & 0o777 == 0o700


def test_a_folder_somebody_else_made_among_everybodys_is_refused(shared, monkeypatch):
    (shared / "taken").mkdir()
    me = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: me + 1)
    with pytest.raises(PermissionError, match="another user"):
        private_dir(shared / "taken")


def test_a_folder_of_the_persons_own_keeps_its_mode_and_its_files(tmp_path):
    (tmp_path / "mine").mkdir(mode=0o755)
    (tmp_path / "mine").chmod(0o755)
    (tmp_path / "mine" / "letter").write_text("dear")
    write_private(private_dir(tmp_path / "mine") / "kept", "words")
    assert (tmp_path / "mine").stat().st_mode & 0o777 == 0o755
    assert sorted(p.name for p in (tmp_path / "mine").iterdir()) == ["kept", "letter"]
