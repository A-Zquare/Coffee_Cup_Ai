# Secrets and Security Engineering Skill

## Purpose

Protect API keys, enforce least privilege, and keep untrusted model output from becoming trusted action. This skill complements `system-architecture` and `ai-provider-engineering` with concrete secret-handling and threat rules.

## Target stack

- Secret Service (GNOME Keyring) via `secretstorage` for API keys.
- Fallback file store only when Secret Service is unavailable, encrypted with a key derived from the user session.
- `httpx` with explicit timeouts and TLS verification on.
- No third-party crypto libraries beyond the Python stdlib and `cryptography` if a file fallback is kept.

## Mandatory practices

1. Read every API key from Secret Service at runtime. Keys are never written to logs, config files, crash dumps, or the database.
2. Store secrets under one collection named `mini-ai-panel`. One item per provider with labels `provider:<name>`.
3. Redact secrets from any log line with a dedicated filter before the handler runs.
4. Validate environment variables for local development only. Production reads Secret Service first.
5. Enforce TLS certificate verification. Never ship `verify=False`.
6. Set explicit timeouts on every HTTP request: connect 10 s, read 60 s.
7. Treat every model response as untrusted input. Never `eval`, `exec`, `subprocess`, or `os.system` on model text.
8. Gate any future command execution behind an explicit user confirmation dialog that shows the exact command.
9. Run the app as the invoking user. No setuid, no polkit helper in the MVP.
10. Ship a `.gitignore` that blocks `.env`, `*.key`, `*.pem`, and any file matching `*secret*`.
11. Add a pre-commit secret scan with `detect-secrets` or `gitleaks` before the first commit of application code.
12. Document the threat model in `docs/decisions/ADR-0005-secret-storage.md`.

## Standards

- Secret access goes through one module: `src/mini_ai_panel/infrastructure/secrets/`.
- The module exposes `get_secret(name) -> str` and `set_secret(name, value) -> None` only.
- All tests mock the Secret Service backend. No test reads a real keyring.
- Error messages to the user never include secret material or provider response bodies that may echo a key.

## Prohibited practices

- Never hardcode an API key, token, or password in source, tests, docs, or CI config.
- Never log `Authorization` headers or request bodies at `INFO` or above.
- Never commit `.env` files or keyring dumps.
- Never disable TLS verification for convenience.
- Never execute model-generated shell commands, file writes, or network calls without a human approval step.
- Never store the user's provider keys in SQLite or in extension settings.

## Completion criteria

- A key stored via `set_secret` is readable only through `get_secret`.
- A grep of the repository finds no literal key material.
- The log redaction test proves a key never appears in log output.
- A malicious-model fixture that returns `rm -rf /` is displayed as text and never executed.
- `pytest` covers the secrets module with a fake backend.
- `gitleaks` or `detect-secrets` scan exits clean.
