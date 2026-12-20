# SpecMem changelog

## 1.0.0a3 · local development preview

Added selective Markdown guidance passage search (`AGENTS.md`, `CLAUDE.md`, `docs/*.md`), `SKILL.md` frontmatter description discovery (bounded, read-only, never auto-executed or auto-promoted), and a zero-dependency symbol & local import graph (`build_symbol_graph`, `related_files`, `recall(..., expand_graph=True)`) for dependency-aware coding memory retrieval.

## 1.0.0a2 · local development preview

Added live tracked source search, opt-in MCP source access and disposable disk indexes for optional embeddings. The default installation keeps zero third-party runtime requirements.

## 1.0.0a1 · local development preview

The primary distribution now provides Git-aware coding memory through Python, JSON commands and a scoped MCP server. Runtime dependencies are Python, SQLite and Git. The 0.2.x Python API, CLI and vector store are incompatible. See the [migration guide](docs/migration.md) and the preserved 0.2.2 history in the source repository.
