#!/usr/bin/env bash
set -euo pipefail

.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy src/
eslint extension/
.venv/bin/pytest --cov=coffee_ai_panel --cov-fail-under=80
