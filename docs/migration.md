# Moving from SpecMem 0.2

This alpha replaces the specification indexing client and its command surface. It does not include the old dashboard, coverage tools, SpecMemClient or the old plugin API. [Optional indexes](retrieval.md) are rebuilt from approved records. Keep existing deployments pinned to 0.2.2 in a separate environment until you have checked the new workflow. The repository retains the previous implementation under legacy/0.2.2.

1. Back up the old workspace and export the records you intend to keep using the original environment. A single SpecBlock JSON object, a list of SpecBlocks, a list of objects with a text or memory field, and a SpecMem version 1 portable bundle are supported. Raw LanceDB files and embeddings are not read.
2. Use an isolated development environment. Build the package with `uv build` and install the wheel with `uv tool install dist/*.whl` (or `uv pip install dist/*.whl`). Set `SPECMEM_HOME` to a new local directory outside your worktree.
3. Run `specmem --agent billing import candidates.json`. Check the counts and original text. Re-run with `--apply` to stage proposals. Only active records and proposals are eligible. Scope, pinned status, links, foreign verification and checkout anchors are not trusted across imports. Importing is incremental. Inspect results before retrying after an interruption.
4. Review each proposal with `specmem --agent billing list`. Use `accept ID` to activate it, or `forget ID --revision 1` to decline it. To bind a decision to local evidence, save a reviewed version using `remember --file`. Verify your new checkout and test stale-file handling before retiring the original workspace.
5. To roll back, reactivate the original environment and use the untouched old data. Portable exports contain plaintext and are not a full database backup.

The new client requires an explicit agent name. A shared Git common directory identifies the repository on this machine. Moving the clone can change the identity. An agent integration using several users must enforce its own authorization boundary and should partition storage by user.
