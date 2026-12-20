import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    """Load a JSON fixture captured from the live services (see tests/fixtures)."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
