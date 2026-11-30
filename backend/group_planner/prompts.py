"""Prompts live in /prompts/*.md (not in code). `render` fills {{placeholders}}."""
from __future__ import annotations

import re
from functools import lru_cache

import config

PROMPTS_DIR = config.ROOT_DIR / "prompts"


@lru_cache(maxsize=32)
def load(name: str) -> str:
    path = PROMPTS_DIR / f"{name}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt '{name}' not found in {PROMPTS_DIR}")
    return path.read_text(encoding="utf-8")


def render(name: str, **values) -> str:
    text = load(name)

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"Prompt '{name}' needs a value for {{{{{key}}}}}")
        return str(values[key])

    return re.sub(r"\{\{(\w+)\}\}", sub, text)
