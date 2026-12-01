UUID := mini-ai-panel@io.github.mini-ai-panel
EXT_DIR := $(HOME)/.local/share/gnome-shell/extensions/$(UUID)
APP_DIR := $(HOME)/.local/share/applications
AUTOSTART_DIR := $(HOME)/.config/autostart
ICON_DIR := $(HOME)/.local/share/icons/hicolor/scalable/apps
BIN_DIR := $(HOME)/.local/bin
VENV_BIN := $(abspath .venv/bin/mini-ai-panel)
PYTHON ?= .venv/bin/python

.PHONY: install install-extension uninstall-extension run run-hidden test lint typecheck check

install:
	./scripts/install.sh --skip-deps

install-extension:
	mkdir -p "$(EXT_DIR)" "$(APP_DIR)" "$(AUTOSTART_DIR)" "$(ICON_DIR)" "$(BIN_DIR)"
	@if [ -x "$(VENV_BIN)" ]; then ln -sf "$(VENV_BIN)" "$(BIN_DIR)/mini-ai-panel"; fi
	cp extension/metadata.json "$(EXT_DIR)/metadata.json"
	@SHELL_MAJOR=$$(gnome-shell --version 2>/dev/null | sed -n 's/.* \([0-9][0-9]*\)\..*/\1/p'); \
	if [ -n "$$SHELL_MAJOR" ] && [ "$$SHELL_MAJOR" -lt 45 ]; then \
		cp extension/extension-legacy.js "$(EXT_DIR)/extension.js"; \
	else \
		cp extension/extension.js "$(EXT_DIR)/extension.js"; \
	fi
	cp packaging/io.github.mini-ai-panel.svg "$(ICON_DIR)/io.github.mini-ai-panel.svg"
	sed "s|^Exec=mini-ai-panel$$|Exec=$(BIN_DIR)/mini-ai-panel|" packaging/io.github.mini-ai-panel.desktop > "$(APP_DIR)/io.github.mini-ai-panel.desktop"
	sed "s|^Exec=mini-ai-panel$$|Exec=$(BIN_DIR)/mini-ai-panel --hidden|" packaging/io.github.mini-ai-panel.desktop > "$(AUTOSTART_DIR)/io.github.mini-ai-panel.desktop"
	-gtk-update-icon-cache -f -t "$(HOME)/.local/share/icons/hicolor"
	-update-desktop-database "$(APP_DIR)"
	-gsettings set org.gnome.shell disable-user-extensions false
	-gnome-extensions enable "$(UUID)"

uninstall-extension:
	-gnome-extensions disable "$(UUID)"
	rm -rf "$(EXT_DIR)"
	rm -f "$(APP_DIR)/io.github.mini-ai-panel.desktop" "$(AUTOSTART_DIR)/io.github.mini-ai-panel.desktop" "$(ICON_DIR)/io.github.mini-ai-panel.svg" "$(BIN_DIR)/mini-ai-panel"
	-gtk-update-icon-cache -f -t "$(HOME)/.local/share/icons/hicolor"
	-update-desktop-database "$(APP_DIR)"

run:
	$(PYTHON) -m mini_ai_panel.main

run-hidden:
	$(PYTHON) -m mini_ai_panel.main --hidden

test:
	$(PYTHON) -m pytest --cov=mini_ai_panel --cov-fail-under=80

lint:
	.venv/bin/ruff check .
	.venv/bin/ruff format --check .
	eslint extension/

typecheck:
	.venv/bin/mypy src/

check: lint typecheck test
