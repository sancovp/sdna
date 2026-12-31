"""
Agent Cron - Schedule prompts to Claude via tmux.

This is for automating the AGENT (cognition), not browser automation.
Much simpler and more powerful for most use cases.

Usage:
    from sdna.selfbot_extensions.infrastructure.agent_cron import AgentScheduler

    scheduler = AgentScheduler()

    # One-shot prompt
    scheduler.prompt("Write today's tweet based on yesterday's work")

    # Scheduled prompt
    scheduler.schedule(
        name="daily-tweet",
        prompt="Write today's tweet based on recent conversations",
        cron="0 9 * * *"  # 9am daily
    )

    # Or from CLI:
    # python -m selfbot.infrastructure.agent_cron prompt "Do something"
    # python -m selfbot.infrastructure.agent_cron schedule daily-tweet "0 9 * * *" "Write tweet"
"""

import subprocess
import json
import os
import logging
import re
import shlex
import sys
from pathlib import Path
from typing import Optional
from datetime import datetime

try:
    from ...private_files import private_dir, write_private
except ImportError:  # run as a file, as a crontab's line does
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    from private_files import private_dir, write_private

logger = logging.getLogger(__name__)

# Session detection - same logic as self_compact
def get_tmux_session() -> str:
    """Detect the Claude tmux session name."""
    import os

    # Env var override
    session = os.environ.get("CLAUDE_TMUX_SESSION")
    if session:
        return session

    # Try common names
    for name in ["cave", "claude"]:
        result = subprocess.run(
            ["tmux", "has-session", "-t", name],
            capture_output=True
        )
        if result.returncode == 0:
            return name

    raise RuntimeError("No tmux session found (tried 'cave', 'claude')")


# A timer's own word such as @daily, or its five fields, in the signs the crons there are read in them
CRON_EXPRESSION = re.compile(r"@[a-z]+|[\w*/,~?#-]+(?:[ \t]+[\w*/,~?#-]+){4}", re.ASCII)


def _crontab_word(text: str) -> str:
    """The text as one word of a crontab's command: quoted for the shell, its `%`, which cron reads as a line's end, escaped."""
    return shlex.quote(text).replace("%", "\\%")


class AgentScheduler:
    """Schedule prompts to Claude via tmux."""

    def __init__(self, storage_dir: str = "/tmp/agent_cron"):
        self.storage_dir = private_dir(storage_dir)
        self.schedules_file = self.storage_dir / "schedules.json"
        self._load_schedules()

    def _load_schedules(self):
        if self.schedules_file.exists():
            self.schedules = json.loads(self.schedules_file.read_text())
        else:
            self.schedules = {}

    def _save_schedules(self):
        write_private(self.schedules_file, json.dumps(self.schedules, indent=2))

    def prompt(self, text: str, wait: bool = False) -> bool:
        """
        Send a prompt to Claude immediately.

        Args:
            text: The prompt to send
            wait: If True, wait for response (blocking)

        Returns:
            True if sent successfully
        """
        try:
            session = get_tmux_session()

            # Send the prompt text
            subprocess.run(
                ["tmux", "send-keys", "-t", session, text],
                check=True
            )

            # Press Enter to submit
            subprocess.run(
                ["tmux", "send-keys", "-t", session, "Enter"],
                check=True
            )

            logger.info(f"Sent prompt to {session}: {text[:50]}...")
            return True

        except Exception as e:
            logger.error(f"Failed to send prompt: {e}")
            return False

    def prompt_from_file(self, filepath: str) -> bool:
        """Send prompt from a file."""
        text = Path(filepath).read_text().strip()
        return self.prompt(text)

    def prompt_in(self, text: str, seconds: int) -> int:
        """
        Schedule a one-shot prompt N seconds from now.

        Args:
            text: The prompt to send
            seconds: Delay in seconds

        Returns:
            PID of the background process
        """
        # The shell is given a fixed line and gets every value as an argument, so it reads none of them as code
        result = subprocess.Popen(
            ["/bin/sh", "-c", '(sleep "$1" && python3 "$2" prompt "$3") &', "sh",
             str(seconds), str(Path(__file__).resolve()), text],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        logger.info(f"Scheduled prompt in {seconds}s (PID: {result.pid})")
        return result.pid

    def schedule(
        self,
        name: str,
        prompt: str,
        cron: str,
        enabled: bool = True
    ) -> dict:
        """
        Add a scheduled prompt.

        This writes to schedules.json - use install_cron() to
        actually install to system crontab.

        Args:
            name: Unique name for this schedule
            prompt: The prompt text (or path to file with @/path/to/file)
            cron: Cron expression (e.g., "0 9 * * *" for 9am daily)
            enabled: Whether this schedule is active
        """
        self.schedules[name] = {
            "prompt": prompt,
            "cron": cron,
            "enabled": enabled,
            "created": datetime.now().isoformat(),
        }
        self._save_schedules()
        logger.info(f"Scheduled '{name}': {cron}")
        return self.schedules[name]

    def unschedule(self, name: str) -> bool:
        """Remove a scheduled prompt."""
        if name in self.schedules:
            del self.schedules[name]
            self._save_schedules()
            return True
        return False

    def list_schedules(self) -> dict:
        """List all scheduled prompts."""
        return self.schedules.copy()

    def install_cron(self) -> str:
        """
        Generate crontab entries for all enabled schedules.

        Returns the crontab lines to add. User should review and install. Each schedule is one line that runs
        this very file; one that cannot be a line of its own is an error naming it.
        """
        lines = ["# Agent Cron - Claude prompt scheduler"]
        script = _crontab_word(str(Path(__file__).resolve()))

        for name, config in self.schedules.items():
            if not config.get("enabled", True):
                continue

            cron_expr = config["cron"].strip()
            prompt = config["prompt"]
            if not CRON_EXPRESSION.fullmatch(cron_expr):
                raise ValueError(f"Schedule {name!r}: not a cron expression: {cron_expr!r}")
            if any(end in name + prompt for end in ("\n", "\r", "\0", "\\%")):
                raise ValueError(f"Schedule {name!r}: its name and its prompt are one line of a crontab, which cannot hold "
                                 "a line's end, nor a backslash before a `%`")

            line = f"{cron_expr} python3 {script} prompt {_crontab_word(prompt)}"
            lines.append(f"# {name}")
            lines.append(line)

        return "\n".join(lines)


# CLI interface
def main():
    import sys

    logging.basicConfig(level=logging.INFO)
    scheduler = AgentScheduler()

    if len(sys.argv) < 2:
        print("Usage:")
        print("  agent_cron.py prompt 'Your prompt here'")
        print("  agent_cron.py in SECONDS 'Your prompt here'")
        print("  agent_cron.py prompt-file /path/to/prompt.txt")
        print("  agent_cron.py schedule NAME 'CRON' 'PROMPT'")
        print("  agent_cron.py list")
        print("  agent_cron.py install")
        print("  agent_cron.py remove NAME")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "prompt" and len(sys.argv) >= 3:
        text = " ".join(sys.argv[2:])
        scheduler.prompt(text)

    elif cmd == "in" and len(sys.argv) >= 4:
        seconds = int(sys.argv[2])
        text = " ".join(sys.argv[3:])
        pid = scheduler.prompt_in(text, seconds)
        print(f"Scheduled in {seconds}s (PID: {pid})")

    elif cmd == "prompt-file" and len(sys.argv) >= 3:
        scheduler.prompt_from_file(sys.argv[2])

    elif cmd == "schedule" and len(sys.argv) >= 5:
        name, cron, prompt = sys.argv[2], sys.argv[3], " ".join(sys.argv[4:])
        scheduler.schedule(name, prompt, cron)
        print(f"Scheduled '{name}'")

    elif cmd == "list":
        for name, config in scheduler.list_schedules().items():
            status = "enabled" if config.get("enabled", True) else "disabled"
            print(f"[{name}] ({status})")
            print(f"  Cron: {config['cron']}")
            print(f"  Prompt: {config['prompt'][:60]}...")
            print()

    elif cmd == "install":
        print(scheduler.install_cron())
        print("\n# Add these lines to crontab with: crontab -e")

    elif cmd == "remove" and len(sys.argv) >= 3:
        if scheduler.unschedule(sys.argv[2]):
            print(f"Removed '{sys.argv[2]}'")
        else:
            print(f"Not found: '{sys.argv[2]}'")

    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)


if __name__ == "__main__":
    main()
