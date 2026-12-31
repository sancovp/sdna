"""
Context Engineering Library - Bridge SDK and tmux paradigms.

Unified interface for context surgery (inject, weave, dovetail)
that works across both Claude Agent SDK and tmux/Claude Code.
"""

import os
import hashlib
import json
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List, Dict, Any, Literal
from enum import Enum

from .private_files import private_dir, write_private


# =============================================================================
# MODELS
# =============================================================================

class TransportType(str, Enum):
    TMUX = "tmux"
    SDK = "sdk"
    AUTO = "auto"


class InjectMethod(str, Enum):
    PREPEND = "prepend"      # Prepend to prompt
    FILE = "file"            # Write to file, reference in prompt
    RULES = "rules"          # Write to .claude/rules/
    ENV = "env"              # Environment variables


@dataclass
class Session:
    """Unified session model - abstracts tmux vs SDK."""
    id: str
    transport: TransportType
    tmux_session: Optional[str] = None
    conversation_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class WeaveResult:
    """Result of a weave operation."""
    source_session: str
    target_session: str
    start_index: int
    end_index: int
    content: str
    summarized: bool = False
    token_estimate: int = 0


@dataclass
class ParsedMessage:
    """A parsed message from tmux or SDK transcript."""
    index: int
    role: Literal["user", "assistant", "tool", "system"]
    content: str
    line_start: int
    line_end: int


# =============================================================================
# TRANSITION ACTIONS - For chaining context ops with loop transitions
# =============================================================================

class TransitionAction:
    """Base class for transition actions.
    
    Subclasses can be used as AgentInferenceLoop.next to chain
    context_engineering operations with loop activations.
    
    Note: This is NOT a dataclass. Subclasses should be dataclasses
    that define 'then' field after their required fields.
    """
    then: Optional['TransitionAction'] = None
    
    def execute(self, lib: 'ContextEngineeringLib') -> Dict[str, Any]:
        """Execute this action. Override in subclasses."""
        raise NotImplementedError
    
    def execute_chain(self, lib: 'ContextEngineeringLib') -> List[Dict[str, Any]]:
        """Execute this action and all chained actions. Fail-fast on any error."""
        results = []
        current = self
        
        while current is not None:
            result = current.execute(lib)
            results.append({"action": current.__class__.__name__, "result": result})
            
            # Check for failure
            if result.get("error"):
                raise RuntimeError(f"Chain failed at {current.__class__.__name__}: {result['error']}")
            
            current = current.then
        
        return results


@dataclass
class ActivateLoop(TransitionAction):
    """Activate an AgentInferenceLoop by name.
    
    This is handled by the DNA executor, not by context_engineering.
    Included here for type completeness.
    """
    loop_name: str
    then: Optional[TransitionAction] = None
    
    def execute(self, lib: 'ContextEngineeringLib') -> Dict[str, Any]:
        # This is a marker - actual execution happens in DNA
        return {"action": "activate_loop", "loop": self.loop_name}


@dataclass
class WeaveContext(TransitionAction):
    """Weave messages from source to target session.
    
    Args:
        source: Source tmux session name
        target: Target tmux session name
        start: Start message index (default: 0)
        end: End message index (default: -1 = all)
        new_chat: If True, send /new before weaving
        prompt: Custom prompt to send with context
    """
    source: str
    target: str
    start: int = 0
    end: int = -1
    new_chat: bool = False
    prompt: Optional[str] = None
    then: Optional[TransitionAction] = None
    
    def execute(self, lib: 'ContextEngineeringLib') -> Dict[str, Any]:
        # Resolve session names to Session objects
        source_session = Session(
            id=self.source, 
            transport=TransportType.TMUX, 
            tmux_session=self.source
        )
        target_session = Session(
            id=self.target, 
            transport=TransportType.TMUX, 
            tmux_session=self.target
        )
        
        try:
            result = lib.weave(
                source=source_session,
                target=target_session,
                start=self.start,
                end=self.end,
                new_chat=self.new_chat,
                prompt=self.prompt
            )
            return {"action": "weave", "result": result}
        except Exception as e:
            return {"action": "weave", "error": str(e)}


@dataclass
class InjectContext(TransitionAction):
    """Inject context into a session.
    
    Args:
        target: Target tmux session name
        context: Dict of context to inject
        method: Injection method (prepend, file, rules, env)
    """
    target: str
    context: Dict[str, Any] = field(default_factory=dict)
    method: InjectMethod = InjectMethod.PREPEND
    then: Optional[TransitionAction] = None
    
    def execute(self, lib: 'ContextEngineeringLib') -> Dict[str, Any]:
        target_session = Session(
            id=self.target,
            transport=TransportType.TMUX,
            tmux_session=self.target
        )
        
        try:
            success = lib.inject(target_session, self.context, self.method)
            return {"action": "inject", "success": success}
        except Exception as e:
            return {"action": "inject", "error": str(e)}


@dataclass 
class RunSequence(TransitionAction):
    """Run a sequence of actions (not chained via then).
    
    All actions in the sequence run before moving to 'then'.
    """
    actions: List[TransitionAction] = field(default_factory=list)
    then: Optional[TransitionAction] = None
    
    def execute(self, lib: 'ContextEngineeringLib') -> Dict[str, Any]:
        results = []
        for action in self.actions:
            result = action.execute(lib)
            results.append({"action": action.__class__.__name__, "result": result})
            if result.get("error"):
                return {"action": "sequence", "error": f"Failed at {action.__class__.__name__}", "results": results}
        return {"action": "sequence", "results": results}


# =============================================================================
# HEARTBEAT SYSTEM - Scheduled execution of TransitionAction chains
# =============================================================================

import time
import threading
from datetime import datetime

@dataclass
class Heartbeat:
    """A scheduled prompt to a remote agent session.
    
    Heartbeat calls a session on a schedule with a prompt built via Ariadne.
    
    Usage:
        from sdna import heartbeat, ariadne, inject_file, human
        
        # Every 60 seconds, prompt the cave session
        hb = heartbeat(
            name="context_sync",
            session="cave",
            ariadne=ariadne(
                inject_file("/context/notes.md"),
            ),
            prompt="Review these notes and summarize",  # Injected into ariadne
            every=60
        )
        
        # Run with cron expression (requires croniter)
        hb = heartbeat(
            name="daily_summary",
            session="cave",
            ariadne=ariadne(
                inject_file("/logs/daily.md"),
            ),
            cron="0 9 * * *",  # 9 AM daily
        )
    """
    name: str
    session: str                      # Target tmux session
    ariadne: 'AriadneChain'           # Required: Ariadne chain to build prompt
    every: Optional[int] = None       # Interval in seconds
    cron: Optional[str] = None        # Cron expression (requires croniter)
    prompt: Optional[str] = None      # Optional prompt to inject into ariadne
    enabled: bool = True
    
    # Runtime state (not for init)
    last_run: Optional[datetime] = field(default=None, repr=False)
    run_count: int = field(default=0, repr=False)
    
    def __post_init__(self):
        if not self.every and not self.cron:
            raise ValueError("Heartbeat requires either 'every' (seconds) or 'cron' expression")
    
    def is_due(self) -> bool:
        """Check if this heartbeat is due to run."""
        if not self.enabled:
            return False
            
        now = datetime.now()
        
        if self.every:
            if self.last_run is None:
                return True  # Never run, run now
            elapsed = (now - self.last_run).total_seconds()
            return elapsed >= self.every
        
        if self.cron:
            try:
                from croniter import croniter
                cron_iter = croniter(self.cron, self.last_run or now)
                next_run = cron_iter.get_next(datetime)
                return now >= next_run
            except ImportError:
                # croniter not installed, skip cron heartbeats
                return False
        
        return False
    
    def execute(self) -> Dict[str, Any]:
        """Execute the heartbeat - send prompt to session via Ariadne."""
        self.last_run = datetime.now()
        self.run_count += 1
        
        try:
            # Import here to avoid circular imports
            from .ariadne import human
            
            # Build the ariadne chain
            chain = self.ariadne
            
            # If prompt provided, append as human input
            if self.prompt:
                chain = chain + human(self.prompt)
            
            # Execute the ariadne chain targeting our session
            # AriadneChain.execute() returns AriadneResult
            result = chain.execute(session=self.session)
            
            return {
                "heartbeat": self.name,
                "session": self.session,
                "run_count": self.run_count,
                "timestamp": self.last_run.isoformat(),
                "ariadne_result": result
            }
        except Exception as e:
            return {
                "heartbeat": self.name,
                "session": self.session,
                "run_count": self.run_count,
                "error": str(e)
            }


class HeartbeatScheduler:
    """Scheduler for running multiple Heartbeats.
    
    Usage:
        from sdna import HeartbeatScheduler, heartbeat, ariadne, inject_file
        
        scheduler = HeartbeatScheduler()
        
        scheduler.add(heartbeat(
            name="sync_notes",
            session="cave",
            ariadne=ariadne(inject_file("/notes.md")),
            prompt="Review and summarize",
            every=300  # Every 5 minutes
        ))
        
        # Start in background
        scheduler.start()
        
        # Or run blocking
        scheduler.run_blocking()
    """
    
    def __init__(self):
        self.heartbeats: Dict[str, Heartbeat] = {}
        self._running = False
        self._thread: Optional[threading.Thread] = None
    
    def add(self, hb: Heartbeat) -> None:
        """Add a heartbeat to the scheduler."""
        self.heartbeats[hb.name] = hb
    
    def remove(self, name: str) -> bool:
        """Remove a heartbeat by name."""
        if name in self.heartbeats:
            del self.heartbeats[name]
            return True
        return False
    
    def enable(self, name: str) -> bool:
        """Enable a heartbeat."""
        if name in self.heartbeats:
            self.heartbeats[name].enabled = True
            return True
        return False
    
    def disable(self, name: str) -> bool:
        """Disable a heartbeat without removing it."""
        if name in self.heartbeats:
            self.heartbeats[name].enabled = False
            return True
        return False
    
    def _tick(self) -> List[Dict[str, Any]]:
        """Check all heartbeats and run any that are due."""
        results = []
        
        for hb in self.heartbeats.values():
            if hb.is_due():
                result = hb.execute()
                results.append(result)
        
        return results
    
    def start(self, check_interval: float = 1.0) -> None:
        """Start the scheduler in a background thread."""
        if self._running:
            return
        
        self._running = True
        
        def run_loop():
            while self._running:
                self._tick()
                time.sleep(check_interval)
        
        self._thread = threading.Thread(target=run_loop, daemon=True)
        self._thread.start()
    
    def stop(self) -> None:
        """Stop the scheduler."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
    
    def run_blocking(self, check_interval: float = 1.0) -> None:
        """Run the scheduler in the main thread (blocking)."""
        self._running = True
        try:
            while self._running:
                self._tick()
                time.sleep(check_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self._running = False
    
    def status(self) -> Dict[str, Any]:
        """Get status of all heartbeats."""
        return {
            "running": self._running,
            "heartbeats": {
                name: {
                    "session": hb.session,
                    "enabled": hb.enabled,
                    "every": hb.every,
                    "cron": hb.cron,
                    "last_run": hb.last_run.isoformat() if hb.last_run else None,
                    "run_count": hb.run_count
                }
                for name, hb in self.heartbeats.items()
            }
        }


# Convenience function
def heartbeat(
    name: str,
    session: str,
    ariadne: 'AriadneChain',
    every: Optional[int] = None,
    cron: Optional[str] = None,
    prompt: Optional[str] = None
) -> Heartbeat:
    """Create a Heartbeat.
    
    Args:
        name: Unique identifier for this heartbeat
        session: Target tmux session name
        ariadne: AriadneChain to build the prompt
        every: Interval in seconds (e.g., 60 = every minute)
        cron: Cron expression (e.g., "*/5 * * * *" = every 5 minutes)
        prompt: Optional prompt string to inject into ariadne
    
    Examples:
        from sdna import heartbeat, ariadne, inject_file
        
        # Every 60 seconds
        heartbeat(
            name="sync", 
            session="cave",
            ariadne=ariadne(inject_file("/notes.md")),
            prompt="Summarize these notes",
            every=60
        )
        
        # Every 5 minutes via cron
        heartbeat(
            name="daily",
            session="cave", 
            ariadne=ariadne(inject_file("/logs.md")),
            cron="*/5 * * * *"
        )
    """
    return Heartbeat(
        name=name, 
        session=session, 
        ariadne=ariadne, 
        every=every, 
        cron=cron,
        prompt=prompt
    )


# Type alias for AgentInferenceLoop.next
NextTarget = Optional[TransitionAction | str]


# =============================================================================
# TMUX MESSAGE PARSING
# =============================================================================

# Weave cache: hash(raw_output) -> List[ParsedMessage]
_WEAVE_CACHE: Dict[str, List[ParsedMessage]] = {}


def parse_tmux_messages(raw_output: str) -> List[ParsedMessage]:
    """
    Parse raw tmux capture into indexed messages.

    Identifies:
    - User prompts (lines starting with '>' or after prompt markers)
    - Claude responses (text blocks between user inputs)
    - Tool outputs (between <tool> markers or similar patterns)
    """
    # Check cache first
    cache_key = hashlib.md5(raw_output.encode()).hexdigest()
    if cache_key in _WEAVE_CACHE:
        return _WEAVE_CACHE[cache_key]

    messages = []
    lines = raw_output.split("\n")

    # Patterns for identifying message boundaries
    user_prompt_pattern = re.compile(r"^>\s*(.+)$")  # Lines starting with >
    tool_start_pattern = re.compile(r"^<tool|^\[Tool:|^⚙️")
    tool_end_pattern = re.compile(r"^</tool|^\]$|^✓|^✗")
    claude_marker = re.compile(r"^(Claude|Assistant|🤖):")

    current_role = "assistant"
    current_content = []
    current_start = 0
    msg_index = 0

    def flush_message():
        nonlocal msg_index, current_content, current_start
        if current_content:
            content = "\n".join(current_content).strip()
            if content:
                messages.append(ParsedMessage(
                    index=msg_index,
                    role=current_role,
                    content=content,
                    line_start=current_start,
                    line_end=len(messages)
                ))
                msg_index += 1
        current_content = []

    for i, line in enumerate(lines):
        # Skip empty lines at message boundaries
        stripped = line.strip()

        # Check for user input
        user_match = user_prompt_pattern.match(line)
        if user_match:
            flush_message()
            current_role = "user"
            current_start = i
            current_content = [user_match.group(1)]
            continue

        # Check for tool output markers
        if tool_start_pattern.match(stripped):
            flush_message()
            current_role = "tool"
            current_start = i
            current_content = [line]
            continue

        if current_role == "tool" and tool_end_pattern.match(stripped):
            current_content.append(line)
            flush_message()
            current_role = "assistant"
            current_start = i + 1
            continue

        # Check for Claude response marker
        if claude_marker.match(stripped):
            flush_message()
            current_role = "assistant"
            current_start = i
            current_content = [stripped]
            continue

        # Default: append to current message
        current_content.append(line)

    # Flush final message
    flush_message()

    # Cache result
    _WEAVE_CACHE[cache_key] = messages

    return messages


def clear_weave_cache():
    """Clear the weave parsing cache."""
    global _WEAVE_CACHE
    _WEAVE_CACHE = {}


# =============================================================================
# TRANSPORTS
# =============================================================================

class TmuxTransport:
    """Transport layer for tmux-based Claude Code interaction."""
    
    def __init__(self, default_session: str = "cave"):
        self.default_session = default_session
    
    def session_exists(self, name: str) -> bool:
        """Check if tmux session exists."""
        result = subprocess.run(
            ["tmux", "has-session", "-t", name],
            capture_output=True
        )
        return result.returncode == 0
    
    def list_sessions(self) -> List[str]:
        """List all tmux sessions."""
        result = subprocess.run(
            ["tmux", "list-sessions", "-F", "#{session_name}"],
            capture_output=True, text=True
        )
        if result.returncode == 0:
            return result.stdout.strip().split("\n")
        return []
    
    def send_keys(self, session: str, text: str, enter: bool = True):
        """Send keystrokes to tmux session."""
        subprocess.run(["tmux", "send-keys", "-t", session, text])
        if enter:
            subprocess.run(["tmux", "send-keys", "-t", session, "Enter"])
    
    def capture_pane(self, session: str, lines: int = 1000) -> str:
        """Capture tmux pane content."""
        result = subprocess.run(
            ["tmux", "capture-pane", "-t", session, "-p", "-S", f"-{lines}"],
            capture_output=True, text=True
        )
        return result.stdout if result.returncode == 0 else ""
    
    def working_folder(self, session: str) -> Optional[Path]:
        """The folder the session's pane works in, or None when tmux does not say."""
        result = subprocess.run(
            ["tmux", "display-message", "-p", "-t", session, "#{pane_current_path}"],
            capture_output=True, text=True
        )
        folder = result.stdout.rstrip("\n")
        return Path(folder) if result.returncode == 0 and folder else None

    def get_active_session(self) -> Optional[str]:
        """Get currently active tmux session."""
        for name in ["cave", "claude"]:
            if self.session_exists(name):
                return name
        sessions = self.list_sessions()
        return sessions[0] if sessions else None


class SDKTransport:
    """Transport layer for Claude Agent SDK interaction."""
    
    def __init__(self):
        self._sdk_available = None
    
    @property
    def sdk_available(self) -> bool:
        if self._sdk_available is None:
            try:
                from claude_agent_sdk import query
                self._sdk_available = True
            except ImportError:
                self._sdk_available = False
        return self._sdk_available
    
    def send(self, prompt: str, config: Dict[str, Any] = None) -> Dict:
        """Send prompt via SDK."""
        if not self.sdk_available:
            raise RuntimeError("Claude Agent SDK not available")
        
        from claude_agent_sdk import query, ClaudeAgentOptions
        
        options = ClaudeAgentOptions(**(config or {}))
        result = query(prompt, options)
        return {"response": result}
    
    def get_conversation_id(self) -> Optional[str]:
        """Get current conversation ID from session file."""
        session_file = Path("/tmp/current_claude_session_id")
        if session_file.exists():
            return session_file.read_text().strip()
        return None


# =============================================================================
# MAIN LIBRARY
# =============================================================================

class ContextEngineeringLib:
    """
    Bridge SDK and tmux - callers don't care which transport.
    
    Usage:
        lib = ContextEngineeringLib()  # auto-detect
        session = lib.get_active_session()
        lib.inject(session, {"key": "value"})
        lib.send(session, "Do the thing")
    """
    
    STATE_DIR = Path("/tmp/context_engineering")
    
    def __init__(self, transport: TransportType = TransportType.AUTO):
        self.requested_transport = transport
        self._transport_type = None
        self._tmux = TmuxTransport()
        self._sdk = SDKTransport()
        
        # Ensure state directory exists
        private_dir(self.STATE_DIR)
    
    @property
    def transport_type(self) -> TransportType:
        """Get resolved transport type."""
        if self._transport_type is None:
            self._transport_type = self._detect_transport()
        return self._transport_type
    
    def _detect_transport(self) -> TransportType:
        """Auto-detect best available transport."""
        if self.requested_transport != TransportType.AUTO:
            return self.requested_transport
        
        # Prefer tmux if available (most common for Claude Code)
        if self._tmux.get_active_session():
            return TransportType.TMUX
        
        # Fall back to SDK
        if self._sdk.sdk_available:
            return TransportType.SDK
        
        # Default to tmux
        return TransportType.TMUX
    
    # =========================================================================
    # SESSION MANAGEMENT
    # =========================================================================
    
    def list_sessions(self) -> List[Session]:
        """List all available sessions."""
        sessions = []
        
        # Tmux sessions
        for name in self._tmux.list_sessions():
            sessions.append(Session(
                id=f"tmux:{name}",
                transport=TransportType.TMUX,
                tmux_session=name
            ))
        
        # SDK session (if available)
        conv_id = self._sdk.get_conversation_id()
        if conv_id:
            sessions.append(Session(
                id=f"sdk:{conv_id}",
                transport=TransportType.SDK,
                conversation_id=conv_id
            ))
        
        return sessions
    
    def get_active_session(self) -> Optional[Session]:
        """Get the currently active session."""
        if self.transport_type == TransportType.TMUX:
            name = self._tmux.get_active_session()
            if name:
                return Session(
                    id=f"tmux:{name}",
                    transport=TransportType.TMUX,
                    tmux_session=name
                )
        else:
            conv_id = self._sdk.get_conversation_id()
            if conv_id:
                return Session(
                    id=f"sdk:{conv_id}",
                    transport=TransportType.SDK,
                    conversation_id=conv_id
                )
        return None
    
    def get_session(self, session_id: str) -> Optional[Session]:
        """Get session by ID."""
        for session in self.list_sessions():
            if session.id == session_id:
                return session
        return None
    
    # =========================================================================
    # CONTEXT SURGERY
    # =========================================================================
    
    def inject(
        self,
        session: Session,
        context: Dict[str, Any],
        method: InjectMethod = InjectMethod.PREPEND,
        inject_as: Optional[str] = None
    ) -> bool:
        """
        Inject context into a session.

        Args:
            session: Target session
            context: Context dict to inject
            method: How to inject (prepend, file, rules, env)
            inject_as: Name for the injection (used for file/rules naming)

        Returns:
            True if successful
        """
        try:
            if method == InjectMethod.PREPEND:
                return self._inject_prepend(session, context)
            elif method == InjectMethod.FILE:
                return self._inject_file(session, context, inject_as)
            elif method == InjectMethod.RULES:
                return self._inject_rules(session, context, inject_as)
            elif method == InjectMethod.ENV:
                return self._inject_env(session, context)
            else:
                raise ValueError(f"Unknown inject method: {method}")
        except Exception as e:
            import logging
            logging.getLogger(__name__).exception(f"Injection failed: {e}")
            return False

    def _format_context(self, context: Dict[str, Any]) -> str:
        """Format context dict as readable text for injection."""
        lines = ["<injected-context>"]
        for key, value in context.items():
            if isinstance(value, dict):
                lines.append(f"## {key}")
                for k, v in value.items():
                    lines.append(f"- {k}: {v}")
            elif isinstance(value, list):
                lines.append(f"## {key}")
                for item in value:
                    lines.append(f"- {item}")
            else:
                lines.append(f"## {key}")
                lines.append(str(value))
        lines.append("</injected-context>")
        return "\n".join(lines)

    def _inject_prepend(self, session: Session, context: Dict[str, Any]) -> bool:
        """
        PREPEND method: Store context in session state for next send().

        The context will be prepended to the next prompt automatically.
        """
        state = self.get_session_state(session)

        # Store pending injection
        pending = state.get("pending_injections", [])
        pending.append({
            "context": context,
            "formatted": self._format_context(context),
            "timestamp": datetime.now().isoformat()
        })
        state["pending_injections"] = pending

        self.save_session_state(session, state)
        return True

    def _inject_file(
        self,
        session: Session,
        context: Dict[str, Any],
        inject_as: Optional[str] = None
    ) -> bool:
        """
        FILE method: Write context to temp file, store path for reference.

        Returns the file path that can be referenced in prompts.
        """
        injected_dir = private_dir(self.STATE_DIR / "injected")

        # Generate filename
        name = self._one_files_name(inject_as or f"context_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        file_path = injected_dir / f"{name}.md"

        # Write formatted context
        content = self._format_context(context)
        write_private(file_path, content)

        # Store reference in session state
        state = self.get_session_state(session)
        injected_files = state.get("injected_files", {})
        injected_files[name] = {
            "path": str(file_path),
            "timestamp": datetime.now().isoformat()
        }
        state["injected_files"] = injected_files
        self.save_session_state(session, state)

        return True

    def get_injected_file_path(self, session: Session, name: str) -> Optional[str]:
        """Get path to an injected file by name."""
        state = self.get_session_state(session)
        injected_files = state.get("injected_files", {})
        if name in injected_files:
            return injected_files[name]["path"]
        return None

    def _inject_rules(
        self,
        session: Session,
        context: Dict[str, Any],
        inject_as: Optional[str] = None
    ) -> bool:
        """
        RULES method: Write context to the .claude/rules/ of the project the session works in.

        Claude Code automatically injects rules based on file operations. A person's own rules reach every
        session they have, so nothing is written there, and a name that leads to another folder is refused.
        A rule that stands under the name already is left as it is, and the injection refused: only one this
        session injected itself, and nobody has changed since, is written anew.
        """
        name = self._one_files_name(inject_as or f"injected_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        rules_dir = self._project_rules_dir(session)
        rules_dir.mkdir(parents=True, exist_ok=True)
        rule_file = rules_dir / f"{name}.md"

        # Format as rule with optional path scoping
        lines = []

        # Check if context specifies path patterns
        paths = context.pop("_paths", None)
        if paths:
            lines.append("---")
            lines.append("paths:")
            for p in paths:
                lines.append(f'  - "{p}"')
            lines.append("---")
            lines.append("")

        lines.append(f"# {name}")
        lines.append("")
        lines.append(self._format_context(context))

        # Track in session state
        state = self.get_session_state(session)
        injected_rules = state.get("injected_rules", {})
        rule = "\n".join(lines).encode("utf-8")
        ours = injected_rules.get(name, {})
        if (ours.get("path") == str(rule_file) and rule_file.is_file() and not rule_file.is_symlink()
                and hashlib.sha256(rule_file.read_bytes()).hexdigest() == ours.get("sha256")):
            rule_file.write_bytes(rule)
        else:
            try:
                with open(rule_file, "xb") as file:
                    file.write(rule)
            except FileExistsError:
                raise FileExistsError(f"The project has a rule of its own called {name!r}, and it stays: {rule_file}") from None
        injected_rules[name] = {
            "path": str(rule_file),
            "sha256": hashlib.sha256(rule).hexdigest(),
            "timestamp": datetime.now().isoformat()
        }
        state["injected_rules"] = injected_rules
        self.save_session_state(session, state)

        return True

    def _one_files_name(self, name: str) -> str:
        """The name, when it is that of one file and leads to no other folder."""
        if Path(name).name != name:
            raise ValueError(f"An injection's name is the name of one file: {name!r}")
        return name

    def _project_rules_dir(self, session: Session) -> Path:
        """The .claude/rules of the folder the session works in; an error where that is the person's own."""
        if session.transport == TransportType.TMUX:
            project = self._tmux.working_folder(session.tmux_session)
        else:
            project = Path.cwd()
        if project is None:
            raise ValueError(f"The folder session {session.id} works in is not known, so its rules have no place")
        rules_dir = project / ".claude" / "rules"
        own = [Path.home() / ".claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")]
        if rules_dir.resolve() in [(folder / "rules").resolve() for folder in own]:
            raise ValueError(f"Session {session.id} works in {project}, whose rules are the person's own")
        return rules_dir

    def _exports(self, exports: Dict[str, Any]) -> str:
        """The exports as shell text, a line each: each name a variable's, each value one quoted word."""
        for name in exports:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(name), re.ASCII):
                raise ValueError(f"Not the name of an environment variable: {name!r}")
        return "".join(f"export {name}={shlex.quote(str(value))}\n" for name, value in exports.items())

    def _read_exports(self, exports: Dict[str, Any]) -> str:
        """The shell text that reads the exports from a file only its person may read, and takes the file away.

        What is typed into a session stays in its conversation, so the line names the file and holds no value.
        """
        handle, path = tempfile.mkstemp(prefix="env_", dir=private_dir(self.STATE_DIR / "env"))
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(self._exports(exports))
        return f". {shlex.quote(path)} && rm -f {shlex.quote(path)}"

    def _inject_env(self, session: Session, context: Dict[str, Any]) -> bool:
        """
        ENV method: Set environment variables.

        For SDK: Sets os.environ directly.
        For tmux: Keeps them for the next send, whose line reads them from a file and holds no value.
        """
        if session.transport == TransportType.SDK:
            # Direct env var setting for SDK
            for key, value in context.items():
                os.environ[key] = str(value)
        else:
            # For tmux, keep them for the next send; what is no variable is refused now
            self._exports(context)
            state = self.get_session_state(session)
            env_exports = state.get("pending_env_exports", {})
            env_exports.update(context)
            state["pending_env_exports"] = env_exports
            self.save_session_state(session, state)

        return True

    def get_pending_injections(self, session: Session) -> List[Dict[str, Any]]:
        """Get and clear pending injections for a session."""
        state = self.get_session_state(session)
        pending = state.pop("pending_injections", [])
        self.save_session_state(session, state)
        return pending

    def get_pending_env_exports(self, session: Session) -> Dict[str, Any]:
        """Get and clear pending env exports for a session."""
        state = self.get_session_state(session)
        exports = state.pop("pending_env_exports", {})
        self.save_session_state(session, state)
        return exports
    
    def weave(
        self,
        source: Session,
        target: Session,
        start: int = 0,
        end: int = -1,
        summarize: bool = False,
        new_chat: bool = False,
        prompt: Optional[str] = None,
        file_threshold: int = 4000,
        weave_dir: str = "/tmp/weaves"
    ) -> WeaveResult:
        """
        Weave message range from source to target session.
        
        Captures messages from source, optionally starts /new in target,
        and sends the context immediately.

        Args:
            source: Source session to pull from
            target: Target session to inject into
            start: Start message index (0-based, negative = from end, default: 0)
            end: End message index (0-based, negative = from end, default: -1 = all)
            summarize: Whether to summarize content first
            new_chat: If True, send /new to target before sending
            prompt: Optional prompt to send with context (default: generic review prompt)
            file_threshold: If content > this many chars, write to file instead of inline
            weave_dir: Directory to store weave files

        Returns:
            WeaveResult with extracted content
        """
        # Get messages from source
        if source.transport == TransportType.TMUX:
            raw = self._tmux.capture_pane(source.tmux_session)
            messages = parse_tmux_messages(raw)
        else:
            # SDK: read from conversation transcript
            messages = self._get_sdk_messages(source)

        # Handle negative indices
        if start < 0:
            start = max(0, len(messages) + start)
        if end < 0:
            end = len(messages) + end + 1  # +1 so -1 means "through the end"

        # Extract message range
        selected = messages[start:end]
        content = "\n\n---\n\n".join(m.content for m in selected)

        # Optionally summarize
        if summarize:
            content = self._summarize_content(content)

        # Estimate tokens (rough: ~4 chars per token)
        token_estimate = len(content) // 4

        # Determine if we need to use file-based injection
        use_file = len(content) > file_threshold
        file_path = None
        
        if use_file:
            # Write content to file
            import time
            private_dir(weave_dir)
            timestamp = int(time.time())
            source_name = source.tmux_session if source.transport == TransportType.TMUX else source.id
            file_path = f"{weave_dir}/weave_{source_name}_{timestamp}.md"
            
            write_private(file_path, f"# Woven Context from {source.id}\n\nMessages {start} to {end}\n\n---\n\n{content}")

        result = WeaveResult(
            source_session=source.id,
            target_session=target.id,
            start_index=start,
            end_index=end,
            content=content,
            summarized=summarize,
            token_estimate=token_estimate
        )

        # Start new chat if requested
        if new_chat and target.transport == TransportType.TMUX:
            self._tmux.send_keys(target.tmux_session, "/new")
            import time
            time.sleep(1)  # Give Claude Code time to process /new

        # Build and send the message
        final_prompt = prompt or "Here is context from another session. Please review and continue."
        
        if use_file:
            full_message = f"Here is a conversation from another session:\n\n{file_path}\n\n{final_prompt}"
        else:
            full_message = f"<woven_context>\n{content}\n</woven_context>\n\n{final_prompt}"
        
        if target.transport == TransportType.TMUX:
            self._tmux.send_keys(target.tmux_session, full_message)
        else:
            self._sdk.send(full_message)

        return result

    def _get_sdk_messages(self, session: Session) -> List['ParsedMessage']:
        """Get messages from SDK session transcript."""
        # Try to read from SDNA transcript files
        transcript_dir = Path("/tmp/sdna_transcripts")
        if session.conversation_id and transcript_dir.exists():
            transcript_file = transcript_dir / f"{session.conversation_id}.json"
            if transcript_file.exists():
                data = json.loads(transcript_file.read_text())
                messages = []
                for i, msg in enumerate(data.get("messages", [])):
                    messages.append(ParsedMessage(
                        index=i,
                        role=msg.get("role", "unknown"),
                        content=msg.get("content", ""),
                        line_start=0,
                        line_end=0
                    ))
                return messages

        # Fallback: empty list
        return []

    def _summarize_content(self, content: str) -> str:
        """Summarize content using a lightweight approach."""
        # For now, just truncate intelligently
        # In production, could use Haiku for actual summarization
        max_chars = 4000
        if len(content) <= max_chars:
            return content

        # Take first and last portions
        first_part = content[:max_chars // 2]
        last_part = content[-(max_chars // 2):]
        return f"{first_part}\n\n[... content truncated ...]\n\n{last_part}"
    
    def dovetail(
        self,
        sessions: List[Session],
        strategy: str = "merge"
    ) -> Dict[str, Any]:
        """
        Dovetail multiple sessions together.

        Args:
            sessions: Sessions to dovetail
            strategy: How to combine:
                - "merge": Combine all state into one dict (later overwrites earlier)
                - "chain": Sequential context from each session
                - "parallel": Separate namespaced contexts per session

        Returns:
            Combined context dict
        """
        if strategy == "merge":
            combined = {}
            for session in sessions:
                state = self.get_session_state(session)
                combined.update(state)
            return combined

        elif strategy == "chain":
            # Sequential: each session's context in order
            chain = []
            for session in sessions:
                state = self.get_session_state(session)
                if state:
                    chain.append({
                        "session_id": session.id,
                        "state": state
                    })
            return {"chained_contexts": chain}

        elif strategy == "parallel":
            # Namespaced: each session gets its own namespace
            parallel = {}
            for session in sessions:
                # Create safe namespace key from session ID
                namespace = session.id.replace(":", "_").replace("/", "_")
                parallel[namespace] = self.get_session_state(session)
            return {"namespaced_contexts": parallel}

        else:
            raise ValueError(f"Unknown dovetail strategy: {strategy}")
    
    # =========================================================================
    # PROMPT EXECUTION
    # =========================================================================
    
    def send(
        self,
        session: Session,
        prompt: str,
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Send prompt to session with optional context injection.

        Args:
            session: Target session
            prompt: Prompt text
            context: Optional context to inject first

        Returns:
            Result dict (transport-specific)
        """
        # Inject context if provided (adds to pending)
        if context:
            self.inject(session, context, method=InjectMethod.PREPEND)

        # Build final prompt with pending injections
        final_prompt = self._build_prompt_with_injections(session, prompt)

        # Send via appropriate transport
        if session.transport == TransportType.TMUX:
            # Handle pending env exports for tmux
            env_exports = self.get_pending_env_exports(session)
            if env_exports:
                final_prompt = f"{self._read_exports(env_exports)} && {final_prompt}"

            self._tmux.send_keys(session.tmux_session, final_prompt)
            return {"sent": True, "transport": "tmux", "prompt_length": len(final_prompt)}
        else:
            return self._sdk.send(final_prompt)

    def _build_prompt_with_injections(self, session: Session, prompt: str) -> str:
        """Build prompt with any pending prepend injections."""
        pending = self.get_pending_injections(session)
        if not pending:
            return prompt

        # Prepend all pending context
        parts = []
        for injection in pending:
            parts.append(injection["formatted"])
        parts.append("")
        parts.append(prompt)

        return "\n".join(parts)
    
    def send_chain(self, session: Session, chain: Any) -> Dict[str, Any]:
        """
        Execute an Ariadne chain in a session.
        
        Args:
            session: Target session
            chain: Ariadne chain to execute
        
        Returns:
            Chain execution result
        """
        # TODO: Integrate with Ariadne
        raise NotImplementedError("send_chain() not yet implemented")
    
    # =========================================================================
    # STATE MANAGEMENT
    # =========================================================================
    
    def get_session_state(self, session: Session) -> Dict[str, Any]:
        """Get persisted state for a session."""
        state_file = self.STATE_DIR / "state" / f"{session.id.replace(':', '_')}.json"
        if state_file.exists():
            return json.loads(state_file.read_text())
        return {}
    
    def save_session_state(self, session: Session, state: Dict[str, Any]):
        """Save state for a session."""
        state_dir = private_dir(self.STATE_DIR / "state")
        state_file = state_dir / f"{session.id.replace(':', '_')}.json"
        write_private(state_file, json.dumps(state, indent=2))


# =============================================================================
# CONVENIENCE FUNCTIONS (for Ariadne integration)
# =============================================================================

_lib: Optional[ContextEngineeringLib] = None

def get_lib() -> ContextEngineeringLib:
    """Get singleton lib instance."""
    global _lib
    if _lib is None:
        _lib = ContextEngineeringLib()
    return _lib


def inject_context(context: Dict[str, Any], method: str = "prepend") -> bool:
    """Inject context into active session."""
    lib = get_lib()
    session = lib.get_active_session()
    if session:
        return lib.inject(session, context, InjectMethod(method))
    return False


def weave_context(source_id: str, start: int, end: int) -> Optional[str]:
    """Weave content from another session."""
    lib = get_lib()
    source = lib.get_session(source_id)
    target = lib.get_active_session()
    if source and target:
        result = lib.weave(source, target, start, end)
        return result.content
    return None
