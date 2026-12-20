"""HTML helpers shared by every message the bot sends."""
from __future__ import annotations

import html


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def minus(text: str) -> str:
    """Typographic minus for signed figures."""
    return text.replace("-", "−")


def refresh_failures(failed: list[tuple[str, str]]) -> str:
    lines = "\n".join(f"• {esc(name)}: {esc(str(error).splitlines()[0][:160])}" for name, error in failed)
    return f"⚠️ <b>Refresh failed</b>\n{lines}"
