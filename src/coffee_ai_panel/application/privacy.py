"""Outbound data interchange controls and secret redaction."""

from __future__ import annotations

import re

from coffee_ai_panel.domain.models import Message

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,})\b"),
    re.compile(r"\b(gsk_[A-Za-z0-9_-]{16,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_-]{20,})\b"),
    re.compile(r"\b(nvapi-[A-Za-z0-9_-]{16,})\b"),
    re.compile(r"\b(ghp_[A-Za-z0-9]{20,})\b"),
    re.compile(r"(?i)(bearer\s+[A-Za-z0-9._-]{16,})"),
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"
    ),
)


def redact_outbound_secrets(text: str) -> tuple[str, int]:
    """Mask accidentally pasted API keys, tokens, and private keys before sending."""
    redacted = text
    count = 0
    for pattern in _SECRET_PATTERNS:
        redacted, n = pattern.subn("[REDACTED_SECRET]", redacted)
        count += n
    return redacted, count


def export_conversation_markdown(
    title: str,
    messages: list[Message],
    redact: bool = True,
) -> str:
    """Export a conversation as clean, optionally secret-redacted Markdown."""
    lines = [f"# {title.strip() or 'Conversation'}", ""]
    for msg in messages:
        role_hdr = "You" if msg.role.value == "user" else "Coffee"
        body = redact_outbound_secrets(msg.content)[0] if redact else msg.content
        lines.append(f"## {role_hdr}")
        lines.append(body.strip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
