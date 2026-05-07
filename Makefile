.PHONY: setup-python lint-python test-python

PYTHON ?= python3.12
VENV ?= .venv
PYTHON_BIN := $(VENV)/bin/python

setup-python:
	$(PYTHON) -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 'Python 3.12 is required')"
	$(PYTHON) -m venv $(VENV)
	$(PYTHON_BIN) -m pip install --upgrade pip
	$(PYTHON_BIN) -m pip install -r apps/api/requirements-dev.txt -r apps/worker/requirements-dev.txt

lint-python:
	$(PYTHON_BIN) -m ruff check apps/api apps/worker

test-python:
	cd apps/api && ../../$(PYTHON_BIN) -m unittest discover -s tests
	cd apps/worker && ../../$(PYTHON_BIN) -m unittest discover -s tests
