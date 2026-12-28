PYTHON ?= .venv/bin/python

.PHONY: check format

check:
	$(PYTHON) -m ruff format --check .
	$(PYTHON) -m ruff check .
	$(PYTHON) -m mypy --strict .
	$(PYTHON) tools/format_asm.py --check examples
	$(PYTHON) -m tools.golden
	$(PYTHON) -m pytest

format:
	$(PYTHON) -m ruff format .
	$(PYTHON) tools/format_asm.py examples
