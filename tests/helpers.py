"""Shared test helpers."""

HEADER = """PROGRAM T
VAR_INPUT
    START_PB : BOOL; STOP_PB : BOOL; E_STOP : BOOL; BOX_SENSOR : BOOL;
END_VAR
VAR_OUTPUT
    MOTOR : BOOL; RUN_LAMP : BOOL;
END_VAR
"""


def conveyor(body: str, extra_vars: str = "") -> str:
    """Build a conveyor-station program from a body (and optional VAR block)."""
    v = f"VAR\n{extra_vars}\nEND_VAR\n" if extra_vars else ""
    return HEADER + v + body + "\nEND_PROGRAM\n"
