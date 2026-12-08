# Tareas habituales de desarrollo. Ejecuta «make help» para verlas.

PYTHON ?= python3
export PYTHONPATH := src

# Herramientas de desarrollo: las del entorno virtual .venv si existe (ver el
# README), si no, las del sistema. «run» y «package» usan siempre PYTHON.
VENV := $(wildcard .venv/bin/python)
DEV_PYTHON ?= $(if $(VENV),.venv/bin/python,$(PYTHON))
RUFF ?= $(if $(VENV),.venv/bin/ruff,ruff)
MYPY ?= $(if $(VENV),.venv/bin/mypy,mypy)

.PHONY: help run doctor test test-all lint format typecheck check package clean

help: ## Muestra esta ayuda
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

run: ## Abre BookForge desde el código fuente
	$(PYTHON) -m bookforge

doctor: ## Comprueba Calibre, Poppler y OCRmyPDF
	$(PYTHON) -m bookforge.cli doctor

test: ## Pruebas unitarias (sin Calibre ni Poppler reales)
	$(DEV_PYTHON) -m pytest -m "not integration"

test-all: ## Todas las pruebas, incluidas las de integración
	$(DEV_PYTHON) -m pytest -rs

lint: ## Estilo con ruff
	$(RUFF) check src tests
	$(RUFF) format --check src tests

format: ## Aplica el formato de ruff
	$(RUFF) format src tests

typecheck: ## Tipos con mypy (incluye la API de GTK)
	$(MYPY)

check: lint typecheck test-all ## Todo lo anterior

package: ## Construye e instala el paquete de Arch/CachyOS
	cd packaging/arch && makepkg -si

clean: ## Borra archivos generados
	rm -rf build dist src/*.egg-info .pytest_cache .mypy_cache .ruff_cache
	rm -rf packaging/arch/src packaging/arch/pkg packaging/arch/*.pkg.tar.*
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
