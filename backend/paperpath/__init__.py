"""PaperPath: local-first learning paths through research papers."""

import os as _os

# pydantic-ai 2.73 prints a Logfire banner on first agent use; keep CLI/server output clean.
_os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

__version__ = "0.0.1"
