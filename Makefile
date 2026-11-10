.PHONY: setup-python lint-python test-python db-migrate db-backup db-restore

PYTHON ?= python3.12
VENV ?= .venv
PYTHON_BIN := $(VENV)/bin/python

setup-python:
	$(PYTHON) -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 'Python 3.12 is required')"
	$(PYTHON) -m venv $(VENV)
	$(PYTHON_BIN) -m pip install --upgrade pip
	$(PYTHON_BIN) -m pip install -r apps/api/requirements-dev.txt -r apps/worker/requirements-dev.txt

lint-python:
	$(PYTHON_BIN) -m ruff check apps/api apps/worker packages/market-signals packages/notifications packages/portfolio-rules packages/runtime-config

test-python:
	cd apps/api && PYTHONPATH=../../packages/execution-policy:../../packages/market-signals:../../packages/notifications:../../packages/portfolio-rules:../../packages/runtime-config STAKES_AUTH_MODE=local STAKES_ENVIRONMENT=local STAKES_DEMO_MODE=true STAKES_LOCAL_AUTH_TOKEN=local-test-token ../../$(PYTHON_BIN) -m unittest discover -s tests
	cd apps/worker && PYTHONPATH=../../packages/execution-policy:../../packages/market-signals:../../packages/notifications:../../packages/portfolio-rules:../../packages/runtime-config ../../$(PYTHON_BIN) -m unittest discover -s tests
	PYTHONPATH=packages/notifications $(PYTHON_BIN) -m unittest discover -s packages/notifications/tests
	PYTHONPATH=packages/market-signals $(PYTHON_BIN) -m unittest discover -s packages/market-signals/tests
	PYTHONPATH=packages/portfolio-rules $(PYTHON_BIN) -m unittest discover -s packages/portfolio-rules/tests

db-migrate:
	cd apps/api && ../../$(PYTHON_BIN) -m alembic upgrade head

db-backup:
	bash infra/scripts/backup-postgres.sh

db-restore:
	bash infra/scripts/restore-postgres.sh $(BACKUP_FILE)
