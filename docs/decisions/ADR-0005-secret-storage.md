# ADR-0005: Secret Storage and Threat Model

## Status
Accepted

## Context
Mini AI in Panel integrates with external LLM providers (NVIDIA NIM, Groq, Google Gemini). API keys must never be persisted in plaintext config files, SQLite tables, GNOME extension GSettings, logs, or crash dumps.

## Decision
1. **Primary Secret Store**: Use the Freedesktop Secret Service (GNOME Keyring) via `secretstorage` under one dedicated collection named `mini-ai-panel`. Each key is stored as an item with label `provider:<name>`.
2. **Isolation**: All secret reads/writes flow exclusively through `src/mini_ai_panel/infrastructure/secrets/` exposing `get_secret(name) -> str` and `set_secret(name, value) -> None`.
3. **Local Development Fallback**: Environment variables (`MINI_AI_PANEL_<PROVIDER>_API_KEY`) are checked only as a fallback when Secret Service is unavailable or explicitly in local dev mode.
4. **Encrypted Session Fallback**: When Secret Service is unavailable on headless/non-keyring sessions, an optional encrypted file store derived from session entropy (`cryptography.fernet`) may be used rather than plaintext.
5. **Log Redaction & Transport Security**:
   - A logging filter redacts registered secret values and `Authorization` / `x-goog-api-key` headers before any handler emits output.
   - All `httpx` requests enforce `verify=True` with explicit connect (10s) and read (60s) timeouts.
6. **Untrusted Model Output**:
   - Retrieved memories and model responses are treated strictly as untrusted data, never passed to `eval`, `exec`, `subprocess`, or `os.system`.
   - Any future tool/command execution requires explicit user confirmation displaying the exact command.
7. **Least Privilege**:
   - App runs as the invoking user (no setuid, no polkit).
   - Flatpak requests only `--socket=session-bus`, `--talk-name=org.freedesktop.secrets`, `--own-name=io.github.mini-ai-panel`, and HTTPS network access.
