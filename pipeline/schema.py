"""Fail loudly when a source changes shape.

Parsers used to skip a column they couldn't find, which stored NULLs (or nothing)
without an error: a renamed column only showed up later as a model quietly
falling back. ``require`` turns that into an exception, which the job records as
a gap on the status page the same day.
"""

from __future__ import annotations

from collections.abc import Iterable


class SchemaError(KeyError):
    """A source no longer has a column (or field) the parser depends on."""

    def __str__(self) -> str:  # KeyError would quote the whole message
        return str(self.args[0]) if self.args else ""


def require(present: Iterable, needed: Iterable[str], what: str) -> None:
    """Raise SchemaError naming every ``needed`` column missing from ``present``."""
    have = {str(c) for c in present}
    missing = [c for c in needed if c not in have]
    if missing:
        shown = ", ".join(sorted(have)[:40])
        raise SchemaError(f"{what}: missing {missing}; the source has: {shown}")
