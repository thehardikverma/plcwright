"""Pull the PROGRAM out of a model reply."""

from __future__ import annotations

import re

from .errors import InvalidResponseError

_THINK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)
_FENCE = re.compile(r"```[a-zA-Z0-9_+.-]*[ \t]*\r?\n(.*?)```", re.S)
_OPEN_FENCE = re.compile(r"```[a-zA-Z0-9_+.-]*[ \t]*\r?\n(.*)$", re.S)
_PROG = re.compile(r"\bPROGRAM\s+\w+.*?\bEND_PROGRAM\b\s*;?", re.S | re.I)


def extract_code(reply: str) -> str:
    """Return the first complete PROGRAM ... END_PROGRAM (fenced, unfenced or after <think> text)."""
    text = _THINK.sub("", reply or "")
    for block in [*_FENCE.findall(text), *_OPEN_FENCE.findall(text)]:
        m = _PROG.search(block)
        if m:
            return _clean(m.group(0))
    m = _PROG.search(text)
    if m:
        return _clean(m.group(0))
    if re.search(r"\bPROGRAM\s+\w+", text, re.I):
        raise InvalidResponseError("the model's PROGRAM was cut off (no END_PROGRAM). Raise 'Max tokens' and retry.")
    raise InvalidResponseError("the model's reply did not contain a PROGRAM ... END_PROGRAM block")


def _clean(code: str) -> str:
    code = code.strip()
    if code.endswith(";"):  # "END_PROGRAM;" is not valid ST
        code = code[:-1].rstrip()
    return code + "\n"
