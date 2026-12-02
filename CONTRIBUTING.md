# Contributing to Coffee AI

Thank you for helping make **Coffee AI** faster, cleaner, and available on more platforms!

## How You Can Help

- **Report bugs & suggest features:** Open a GitHub Issue with your OS/desktop (`Ubuntu 24.04 GNOME`, `Windows 11`, etc.) and steps to reproduce.
- **Submit Pull Requests:**
  1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
  2. Follow the Clean Architecture boundaries (`domain` → `application` → `infrastructure` / `ui`).
  3. Run checks locally:
     ```bash
     PYTHONPATH=src python3 -m pytest -o addopts="" -q
     ```
  4. Open a PR describing your changes.
- **Share & Star:** Star the repository so more Linux & Windows users discover Coffee AI!
