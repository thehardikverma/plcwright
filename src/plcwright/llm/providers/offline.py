from __future__ import annotations

from ..types import ProviderInfo
from . import register

register(
    ProviderInfo(
        "offline",
        "Offline examples (no key)",
        "offline",
        needs_key=False,
        local=True,
        help="Matches your task to a built-in, tested example program. No network, no key.",
    )
)
