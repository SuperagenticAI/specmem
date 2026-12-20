# Contributing to SpecMem

Use Python 3.11 or newer and Git. The active package is in `specmem/`. Keep the storage engine in `specmem/core.py` independent of provider SDKs and of SuperQode. Treat repo and agent IDs as host-controlled input.

Run `make test`, `make replay` and `uv build`. Install the resulting wheel in an empty environment and run `python -I -m unittest discover -s tests`. Add a focused test for every change to approval, ownership, invalidation, correction or forgetting. The evaluation plan describes what constitutes a coding benchmark. Keep credentials, private traces and repository data out of fixtures.

The previous code in `legacy/` is retained for migration. It is excluded from both new distribution artifacts.
