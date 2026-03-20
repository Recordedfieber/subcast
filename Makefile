.PHONY: install run lint clean

install:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt

run:
	.venv/bin/python bot.py

lint:
	.venv/bin/ruff check bot.py

clean:
	rm -rf .venv __pycache__ .pytest_cache
