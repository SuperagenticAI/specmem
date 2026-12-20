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
from .graph import build_symbol_graph, related_files
from .guidance import search_guidance
from .repository import RepositoryMemory

try:
    __version__ = version("specmem")
except PackageNotFoundError:
    __version__ = "1.0.0a3"

__all__ = [
    "RepositoryMemory",
    "SpecMemStore",
    "EvidenceRef",
    "RelationLink",
    "RepoSnapshot",
    "RevisionConflictError",
    "ScopePermissionError",
    "build_symbol_graph",
    "evaluate_applicability",
    "related_files",
    "search_guidance",
    "__version__",
]
