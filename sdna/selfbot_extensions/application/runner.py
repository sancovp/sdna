"""
SelfbotRunner - Executes selfbots in virtual screens.

Application layer: orchestrates domain objects with injected infrastructure.
"""

import logging
import os
import shlex
import subprocess
from datetime import datetime
from typing import Optional

from ...private_files import new_private_file
from ..domain.models import (
    Selfbot, Execution, ExecutionStatus,
    ScreenProvider, ExecutionRepository
)

logger = logging.getLogger(__name__)


class SelfbotRunner:
    """
    Runs selfbots in isolated virtual screens.

    Dependencies injected - doesn't know about Xvfb, filesystem, etc.
    """

    def __init__(
        self,
        screen_provider: ScreenProvider,
        execution_repo: Optional[ExecutionRepository] = None
    ):
        self.screen_provider = screen_provider
        self.execution_repo = execution_repo

    def run(self, selfbot: Selfbot) -> Execution:
        """
        Execute a selfbot and return the execution record.

        1. Create isolated screen
        2. Run the selfbot script
        3. Capture output/screenshot
        4. Clean up
        5. Return execution record
        """
        execution = Execution(
            selfbot_id=selfbot.id,
            selfbot_name=selfbot.name,
            status=ExecutionStatus.RUNNING,
            started_at=datetime.now()
        )

        screen = None
        try:
            # Create isolated virtual screen
            screen = self.screen_provider.create_screen(selfbot.screen_size)
            execution.display_num = getattr(screen, 'display_num', None)

            logger.info(f"Running selfbot '{selfbot.name}' on {screen}")

            # Build command with input/output file injection
            env_vars = []
            if selfbot.input_file:
                env_vars.append(f"SELFBOT_INPUT={selfbot.input_file}")
            if selfbot.output_file:
                env_vars.append(f"SELFBOT_OUTPUT={selfbot.output_file}")

            # Run with timeout. The screen reads a shell line, so each part is quoted into one word of it;
            # `--` keeps a script's name from being read as an option of python3
            result = screen.run_command(shlex.join([
                "timeout", str(selfbot.timeout_seconds), *env_vars,
                "python3", "--", os.path.expanduser(selfbot.script_path),
            ]))

            # Capture final screenshot
            try:
                screenshot_path = f"/tmp/selfbot_{selfbot.id}_{execution.id}.png"
                img = screen.screenshot()
                new_private_file(screenshot_path)
                img.save(screenshot_path)
                execution.screenshot_path = screenshot_path
            except Exception as e:
                logger.warning(f"Failed to capture screenshot: {e}")

            # Determine status
            if result.returncode == 0:
                execution.status = ExecutionStatus.SUCCESS
                execution.output = result.stdout
            elif result.returncode == 124:  # timeout exit code
                execution.status = ExecutionStatus.TIMEOUT
                execution.error = "Execution timed out"
            else:
                execution.status = ExecutionStatus.FAILED
                execution.error = result.stderr or f"Exit code {result.returncode}"

        except Exception as e:
            logger.exception(f"Selfbot '{selfbot.name}' failed")
            execution.status = ExecutionStatus.FAILED
            execution.error = str(e)

        finally:
            # Always clean up
            if screen:
                try:
                    screen.close()
                except Exception as e:
                    logger.warning(f"Failed to close screen: {e}")

            execution.finished_at = datetime.now()

        # Persist execution record if repo provided
        if self.execution_repo:
            self.execution_repo.save(execution)

        logger.info(f"Selfbot '{selfbot.name}' finished: {execution.status.value}")
        return execution

    def run_by_name(self, name: str, selfbot_repo) -> Optional[Execution]:
        """Convenience: look up selfbot by name and run it."""
        selfbot = selfbot_repo.get_by_name(name)
        if not selfbot:
            logger.error(f"Selfbot '{name}' not found")
            return None
        return self.run(selfbot)
