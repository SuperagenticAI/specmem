"""SpecMem • Git-aware memory for coding agents."""

from importlib.metadata import PackageNotFoundError, version

from .core import (
    EvidenceRef,
    RelationLink,
    RepoSnapshot,
    RevisionConflictError,
    ScopePermissionError,
    SpecMemStore,
    evaluate_applicability,
)
from .dream import run_dream
from .events import SessionEventLog
from .freshness import extract_candidate_anchors, git_blob_sha1, symbol_body_hashes
from .graph import build_symbol_graph, related_files
from .guidance import search_guidance
from .hooks import SUPPORTED_HARNESSES, install_hooks, render_hooks
from .repository import RepositoryMemory

try:
    __version__ = version("specmem")
except PackageNotFoundError:
    __version__ = "1.0.0b1"

__all__ = [
    "RepositoryMemory",
    "SessionEventLog",
    "SpecMemStore",
    "EvidenceRef",
    "RelationLink",
    "RepoSnapshot",
    "RevisionConflictError",
    "ScopePermissionError",
    "SUPPORTED_HARNESSES",
    "build_symbol_graph",
    "evaluate_applicability",
    "extract_candidate_anchors",
    "git_blob_sha1",
    "install_hooks",
    "related_files",
    "render_hooks",
    "run_dream",
    "search_guidance",
    "symbol_body_hashes",
    "__version__",
]
