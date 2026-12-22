.PHONY: setup test lint dev build demo
setup:
	python -m pip install -r requirements.txt
test:
	python -m unittest discover -s tests -v
lint:
	python -m compileall -q platform_app tests scripts
dev:
	uvicorn platform_app.main:app --host 127.0.0.1 --port 8000
build:
	docker compose build
demo:
	python scripts/demo.py
