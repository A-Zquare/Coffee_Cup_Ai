UUID := coffe-cup-ai@io.github.coffe-cup-ai
EXT_DIR := $(HOME)/.local/share/gnome-shell/extensions/$(UUID)
APP_DIR := $(HOME)/.local/share/applications
AUTOSTART_DIR := $(HOME)/.config/autostart
ICON_DIR := $(HOME)/.local/share/icons/hicolor/scalable/apps
BIN_DIR := $(HOME)/.local/bin
VENV_BIN := $(abspath .venv/bin/coffe-cup-ai)
PYTHON ?= .venv/bin/python

.PHONY: install install-extension uninstall-extension run run-hidden test lint typecheck check

install:
	./scripts/install.sh --skip-deps

install-extension:
	mkdir -p "$(EXT_DIR)" "$(APP_DIR)" "$(AUTOSTART_DIR)" "$(ICON_DIR)" "$(BIN_DIR)"
	@if [ -x "$(VENV_BIN)" ]; then ln -sf "$(VENV_BIN)" "$(BIN_DIR)/coffe-cup-ai"; fi
	cp extension/metadata.json "$(EXT_DIR)/metadata.json"
	@SHELL_MAJOR=$$(gnome-shell --version 2>/dev/null | sed -n 's/.* \([0-9][0-9]*\)\..*/\1/p'); \
	if [ -n "$$SHELL_MAJOR" ] && [ "$$SHELL_MAJOR" -lt 45 ]; then \
		cp extension/extension-legacy.js "$(EXT_DIR)/extension.js"; \
	else \
		cp extension/extension.js "$(EXT_DIR)/extension.js"; \
	fi
	cp packaging/io.github.coffe-cup-ai.svg "$(ICON_DIR)/io.github.coffe-cup-ai.svg"
	sed "s|^Exec=coffe-cup-ai$$|Exec=$(BIN_DIR)/coffe-cup-ai|" packaging/io.github.coffe-cup-ai.desktop > "$(APP_DIR)/io.github.coffe-cup-ai.desktop"
	sed "s|^Exec=coffe-cup-ai$$|Exec=$(BIN_DIR)/coffe-cup-ai --hidden|" packaging/io.github.coffe-cup-ai.desktop > "$(AUTOSTART_DIR)/io.github.coffe-cup-ai.desktop"
	-gtk-update-icon-cache -f -t "$(HOME)/.local/share/icons/hicolor"
	-update-desktop-database "$(APP_DIR)"
	-gsettings set org.gnome.shell disable-user-extensions false
	-gnome-extensions enable "$(UUID)"

uninstall-extension:
	-gnome-extensions disable "$(UUID)"
	rm -rf "$(EXT_DIR)"
	rm -f "$(APP_DIR)/io.github.coffe-cup-ai.desktop" "$(AUTOSTART_DIR)/io.github.coffe-cup-ai.desktop" "$(ICON_DIR)/io.github.coffe-cup-ai.svg" "$(BIN_DIR)/coffe-cup-ai"
	-gtk-update-icon-cache -f -t "$(HOME)/.local/share/icons/hicolor"
	-update-desktop-database "$(APP_DIR)"

run:
	$(PYTHON) -m coffee_ai_panel.main

run-hidden:
	$(PYTHON) -m coffee_ai_panel.main --hidden

test:
	$(PYTHON) -m pytest --cov=coffee_ai_panel --cov-fail-under=80

lint:
	.venv/bin/ruff check .
	.venv/bin/ruff format --check .
	eslint extension/

typecheck:
	.venv/bin/mypy src/

check: lint typecheck test
