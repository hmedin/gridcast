"""Print a .env file as a systemd EnvironmentFile (quoted values, no inline comments).

    uv run python deploy/env_to_systemd.py .env > /etc/gridcast.env

Never prints anything else, so the output can be piped straight to the server.
Empty values are skipped.
"""

from __future__ import annotations

import sys

from dotenv import dotenv_values


def to_systemd(values: dict[str, str | None]) -> str:
    lines = []
    for key, value in values.items():
        if not value:
            continue
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{escaped}"')
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(to_systemd(dotenv_values(sys.argv[1] if len(sys.argv) > 1 else ".env")))
