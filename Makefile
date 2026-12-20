.PHONY: test build replay
test:
	python -m unittest discover -s tests -v
build:
	uv build
replay:
	PYTHONPATH=. python benchmarks/replay.py
