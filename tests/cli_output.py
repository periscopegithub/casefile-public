import re
from typing import Final

# Typer renders usage errors with Rich and forces colour when GITHUB_ACTIONS, FORCE_COLOR or
# PY_COLORS is set; Rich then styles "--name" as "-" and "-name", so match on the plain text.
STYLE: Final = re.compile(r"\x1b\[[0-9;]*m")


def plain(output: str) -> str:
    return STYLE.sub("", output)
