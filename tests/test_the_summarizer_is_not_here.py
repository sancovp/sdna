"""SDNA carries no copy of the summarizer's server: its one home is another project's (SM1)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_program_here_is_the_summarizers_or_reaches_for_it():
    assert not (ROOT / "mcps").exists()
    programs = [p for folder in ("sdna", "vendor", "examples", "skills") for p in (ROOT / folder).rglob("*") if p.suffix in (".py", ".ts", ".js", ".sh")]
    assert len(programs) > 50
    assert [p.name for p in programs if "summarizer" in p.name or "summarizer_mcp" in p.read_text()] == []
