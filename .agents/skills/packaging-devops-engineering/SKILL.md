# Packaging and DevOps Engineering Skill

## Purpose

Package the assistant as a Flatpak, wire CI, and keep builds reproducible. This skill complements `system-architecture` and `performance-and-testing` with release and pipeline rules.

## Target stack

- Flatpak with `org.gnome.Platform` runtime matching the target GNOME version.
- `flatpak-builder` for local builds.
- GitHub Actions (or equivalent) for lint, type check, test, and Flatpak build on every push.
- `meson` or a simple `pyproject.toml` + `hatchling` build backend for the Python package.

## Mandatory practices

1. Ship one Flatpak manifest at `packaging/flatpak/io.github.mini-ai-panel.yml`.
2. Pin the runtime version. Do not track `master`.
3. Bundle Python dependencies with `flatpak-pip-generator` and commit the generated requirements file.
4. The Flatpak manifest declares only the permissions the app needs: `--socket=session-bus`, `--talk-name=org.freedesktop.secrets`, `--own-name=io.github.mini-ai-panel`, and network access for HTTPS providers.
5. The extension is NOT bundled in the Flatpak. It installs separately to `~/.local/share/gnome-shell/extensions/`.
6. CI runs, in order: `ruff check`, `ruff format --check`, `mypy src/`, `pytest --cov`, `gitleaks`, `flatpak-builder --run` smoke test.
7. Coverage threshold is 80% and is enforced with `pytest --cov-fail-under=80`.
8. Every release tags `vMAJOR.MINOR.PATCH` and produces a Flatpak bundle artifact.
9. The README documents one-command local build and install.
10. Keep build time under 10 minutes in CI. Cache the Flatpak SDK.

## Standards

- Python packaging metadata lives in `pyproject.toml`.
- Version comes from one source: `src/mini_ai_panel/__init__.py::__version__`.
- CI workflow lives at `.github/workflows/ci.yml`.
- Release workflow lives at `.github/workflows/release.yml`.
- All shell scripts in `scripts/` use `set -euo pipefail`.

## Prohibited practices

- Never ship Docker or docker-compose for this desktop app.
- Never require root or sudo for install or run.
- Never bundle the GNOME extension inside the Flatpak.
- Never download dependencies at first run. Bundle them.
- Never skip the coverage gate to merge faster.
- Never publish a release that fails the secret scan.

## Completion criteria

- `flatpak-builder` produces a bundle that installs and launches on a clean GNOME 45+ system.
- CI is green on a fresh clone with only the documented toolchain.
- `pytest --cov-fail-under=80` passes locally and in CI.
- The Flatpak permission list matches the documented threat model with no extras.
- Release tag produces a downloadable `.flatpak` artifact.
- README install instructions are verified on a clean machine.
