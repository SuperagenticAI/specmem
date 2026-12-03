"""OpenSpec adapter for SpecMem.

Fission-AI OpenSpec (https://github.com/Fission-AI/OpenSpec) keeps
specifications and change proposals under an ``openspec/`` directory.
This adapter handles the official on-disk layout (verified against OpenSpec
docs around v1.12.x):

- ``openspec/specs/**`` — source-of-truth specs (often ``spec.md`` per domain)
- ``openspec/changes/**`` — change folders with proposal/design/tasks/delta specs
- ``openspec/config.yaml`` — optional project planning context (indexed lightly)

Parser behavior mirrors upstream OpenSpec parser fixes (1.16.x / 2.x):
fenced code blocks are tracked per line (inline triple backticks do not open a
fence), ``###Requirement:`` headers without a space and headings with closing
``#`` marks (``## Purpose ##``) are recognized, leading YAML frontmatter is
parsed into tags instead of leaking into text, and symlinked spec files or
directories are followed (with cycle protection).

Marked stable: the directory layout and artifact filenames are documented and
stable enough for first-class support (same bar as Kiro / AGENTS.md).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from specmem.adapters.base import SpecAdapter
from specmem.core.specir import SpecBlock, SpecStatus, SpecType


logger = logging.getLogger(__name__)

# ATX heading: 1-3 hashes followed by whitespace, or (as upstream accepts)
# directly by a ``Requirement:`` / ``Scenario:`` label (``###Requirement: X``).
_HEADING_RE = re.compile(r"^(#{1,3})(?:[ \t]+|(?=(?:Requirement|Scenario):))(.*?)\s*$")
_CLOSING_HASHES_RE = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
# First entry of a frontmatter block must look like a YAML mapping key.
_FM_KEY_RE = re.compile(r'^(?:"[^"]+"|\'[^\']+\'|[\w.-]+)\s*:(?:\s|$)')
_MAX_FM_TAGS = 12
_MAX_FM_TAG_LEN = 80


class OpenSpecAdapter(SpecAdapter):
    """Stable adapter for Fission-AI OpenSpec on-disk layout.

    Detects ``openspec/`` when it contains ``specs/``, ``changes/``, and/or
    ``config.yaml``. Parses markdown into SpecBlocks with heading splits,
    maps clear filenames to SpecTypes, and lightly indexes ``config.yaml``.
    """

    ROOT_DIR = "openspec"
    CONFIG_NAME = "config.yaml"
    MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
    SKIP_DIRS = frozenset(
        {
            ".git",
            ".venv",
            "venv",
            "node_modules",
            "__pycache__",
            ".tox",
            ".mypy_cache",
            ".pytest_cache",
            ".ruff_cache",
            ".specmem",
            "dist",
            "build",
            "schemas",  # custom workflow schemas; not spec content
        }
    )

    @property
    def name(self) -> str:
        return "OpenSpec"

    def is_experimental(self) -> bool:
        """OpenSpec layout is documented and stable; not experimental."""
        return False

    def detect(self, repo_path: str) -> bool:
        """Return True if openspec/ has specs, changes, and/or config.yaml."""
        root = Path(repo_path) / self.ROOT_DIR
        if not root.is_dir():
            return False

        if (root / self.CONFIG_NAME).is_file():
            return True

        specs = root / "specs"
        if specs.is_dir() and self._dir_has_markdown(specs):
            return True

        changes = root / "changes"
        if changes.is_dir() and self._dir_has_markdown(changes):
            return True

        # Empty specs/ or changes/ dirs still signal an OpenSpec project
        return specs.is_dir() or changes.is_dir()

    def load(self, repo_path: str) -> list[SpecBlock]:
        """Load OpenSpec markdown and optional config into SpecBlocks."""
        blocks: list[SpecBlock] = []
        path = Path(repo_path)
        root = path / self.ROOT_DIR

        if not root.is_dir():
            return blocks

        for md_file in self._find_markdown(root):
            try:
                blocks.extend(self._parse_markdown_file(md_file, root))
            except Exception as e:
                logger.warning(f"Failed to parse OpenSpec file {md_file}: {e}")

        config_file = root / self.CONFIG_NAME
        if config_file.is_file():
            try:
                blocks.extend(self._parse_config(config_file))
            except Exception as e:
                logger.warning(f"Failed to parse OpenSpec config {config_file}: {e}")

        logger.info(f"Loaded {len(blocks)} SpecBlocks from OpenSpec")
        return blocks

    def _dir_has_markdown(self, directory: Path) -> bool:
        """Return True if any markdown file exists under directory."""
        try:
            for entry in directory.rglob("*"):
                if not entry.is_file():
                    continue
                if entry.suffix.lower() not in self.MARKDOWN_SUFFIXES:
                    continue
                if self._is_under_skip_dir(directory, entry):
                    continue
                return True
        except OSError as e:
            logger.warning(f"Failed to scan {directory}: {e}")
        return False

    def _find_markdown(self, openspec_root: Path) -> list[Path]:
        """Find markdown under specs/ and changes/, skipping junk dirs."""
        found: list[Path] = []
        seen: set[Path] = set()

        for sub in ("specs", "changes"):
            base = openspec_root / sub
            if not base.is_dir():
                continue
            self._walk_markdown(openspec_root, base, seen, found)

        return found

    def _walk_markdown(
        self,
        openspec_root: Path,
        directory: Path,
        seen: set[Path],
        found: list[Path],
        ancestors: frozenset[Path] = frozenset(),
    ) -> None:
        try:
            real = directory.resolve()
            if real in ancestors:
                return  # symlink cycle
            ancestors = ancestors | {real}
            entries = sorted(directory.iterdir())
        except OSError as e:
            logger.warning(f"Failed to read directory {directory}: {e}")
            return

        for entry in entries:
            try:
                # is_dir / is_file follow symlinks, so symlinked spec.md files
                # and symlinked directories are indexed under their link path.
                if entry.is_dir():
                    if entry.name in self.SKIP_DIRS:
                        continue
                    self._walk_markdown(openspec_root, entry, seen, found, ancestors)
                elif entry.is_file() and entry.suffix.lower() in self.MARKDOWN_SUFFIXES:
                    if entry in seen:
                        continue
                    seen.add(entry)
                    found.append(entry)
            except OSError as e:
                logger.warning(f"Failed to inspect {entry}: {e}")

    def _is_under_skip_dir(self, root: Path, file_path: Path) -> bool:
        try:
            relative = file_path.relative_to(root)
        except ValueError:
            return False
        return any(part in self.SKIP_DIRS for part in relative.parts)

    def _parse_markdown_file(self, file_path: Path, openspec_root: Path) -> list[SpecBlock]:
        """Parse one markdown file into SpecBlocks."""
        blocks: list[SpecBlock] = []
        source = str(file_path)

        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to read {file_path}: {e}")
            return blocks

        if not content.strip():
            return blocks

        frontmatter, body = self._split_frontmatter(content)
        if frontmatter is not None:
            content = body
            if not content.strip():
                return blocks

        spec_type = self._infer_type(file_path, openspec_root)
        status = self._infer_status(file_path, openspec_root)
        base_tags = self._path_tags(file_path, openspec_root)
        if frontmatter:
            base_tags.extend(t for t in self._frontmatter_tags(frontmatter) if t not in base_tags)

        sections = self._extract_sections(content)

        if sections:
            for section in sections:
                tags = list(base_tags)
                if section["title"]:
                    tags.append(self._slug(section["title"]))

                blocks.append(
                    SpecBlock(
                        id=SpecBlock.generate_id(source, section["content"]),
                        type=spec_type,
                        text=section["content"],
                        source=source,
                        status=status,
                        tags=tags,
                        links=[],
                        pinned=False,
                    )
                )
        elif any(self._match_heading(line) for line in content.split("\n")):
            # Headings exist but no usable body text
            return blocks
        else:
            blocks.append(
                SpecBlock(
                    id=SpecBlock.generate_id(source, content),
                    type=spec_type,
                    text=content,
                    source=source,
                    status=status,
                    tags=list(base_tags),
                    links=[],
                    pinned=True,
                )
            )

        return blocks

    def _infer_type(self, file_path: Path, openspec_root: Path) -> SpecType:
        """Map filename / path to SpecType when the role is clear."""
        name = file_path.name.lower()

        if name == "tasks.md":
            return SpecType.TASK
        if name == "design.md":
            return SpecType.DESIGN
        if name in {"spec.md", "specs.md"}:
            return SpecType.REQUIREMENT
        if name == "proposal.md":
            return SpecType.KNOWLEDGE

        # Domain specs live under openspec/specs/<domain>/
        try:
            relative = file_path.relative_to(openspec_root)
        except ValueError:
            return SpecType.MD

        parts = [p.lower() for p in relative.parts]
        if parts and parts[0] == "specs":
            return SpecType.REQUIREMENT
        if "specs" in parts and name.endswith(".md"):
            # Delta specs under changes/<name>/specs/
            return SpecType.REQUIREMENT

        return SpecType.KNOWLEDGE

    def _infer_status(self, file_path: Path, openspec_root: Path) -> SpecStatus:
        """Archived changes are legacy; everything else is active."""
        try:
            relative = file_path.relative_to(openspec_root)
        except ValueError:
            return SpecStatus.ACTIVE

        parts = [p.lower() for p in relative.parts]
        if "archive" in parts:
            return SpecStatus.LEGACY
        return SpecStatus.ACTIVE

    def _path_tags(self, file_path: Path, openspec_root: Path) -> list[str]:
        """Build tags from openspec + path segments."""
        tags = ["openspec"]
        try:
            relative = file_path.relative_to(openspec_root)
        except ValueError:
            tags.append(self._slug(file_path.stem))
            return tags

        parts = list(relative.parts)
        # Drop the filename; keep directory context
        for part in parts[:-1]:
            slug = self._slug(part)
            if slug and slug not in tags:
                tags.append(slug)

        stem_slug = self._slug(file_path.stem)
        if stem_slug and stem_slug not in tags:
            tags.append(stem_slug)

        # Helpful role tags
        name = file_path.name.lower()
        if name == "proposal.md" and "proposal" not in tags:
            tags.append("proposal")
        if name == "tasks.md" and "tasks" not in tags:
            tags.append("tasks")
        if name == "design.md" and "design" not in tags:
            tags.append("design")
        if "archive" in (p.lower() for p in parts) and "archive" not in tags:
            tags.append("archive")

        return tags

    def _parse_config(self, config_path: Path) -> list[SpecBlock]:
        """Index light config.yaml content as knowledge blocks.

        Reads ``context`` and stringifies ``rules`` / ``operations`` when
        present. Does not deeply validate the OpenSpec config schema.
        """
        blocks: list[SpecBlock] = []
        source = str(config_path)

        try:
            raw = config_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to read {config_path}: {e}")
            return blocks

        if not raw.strip():
            return blocks

        try:
            parsed = yaml.safe_load(raw)
        except yaml.YAMLError as e:
            logger.warning(f"Failed to parse OpenSpec config.yaml: {e}")
            # Fall back to raw text as a single knowledge block
            return [
                SpecBlock(
                    id=SpecBlock.generate_id(source, raw),
                    type=SpecType.KNOWLEDGE,
                    text=raw.strip(),
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=["openspec", "config"],
                    links=[],
                    pinned=False,
                )
            ]

        if not isinstance(parsed, dict):
            return blocks

        context = parsed.get("context")
        if isinstance(context, str) and context.strip():
            text = context.strip()
            blocks.append(
                SpecBlock(
                    id=SpecBlock.generate_id(source, f"context:{text}"),
                    type=SpecType.KNOWLEDGE,
                    text=text,
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=["openspec", "config", "context"],
                    links=[],
                    pinned=True,
                )
            )

        rules = parsed.get("rules")
        if isinstance(rules, dict) and rules:
            rules_text = self._format_mapping("Planning rules", rules)
            if rules_text:
                blocks.append(
                    SpecBlock(
                        id=SpecBlock.generate_id(source, f"rules:{rules_text}"),
                        type=SpecType.KNOWLEDGE,
                        text=rules_text,
                        source=source,
                        status=SpecStatus.ACTIVE,
                        tags=["openspec", "config", "rules"],
                        links=[],
                        pinned=False,
                    )
                )

        operations = parsed.get("operations")
        if isinstance(operations, dict) and operations:
            ops_text = self._format_mapping("Operations guidance", operations)
            if ops_text:
                blocks.append(
                    SpecBlock(
                        id=SpecBlock.generate_id(source, f"operations:{ops_text}"),
                        type=SpecType.KNOWLEDGE,
                        text=ops_text,
                        source=source,
                        status=SpecStatus.ACTIVE,
                        tags=["openspec", "config", "operations"],
                        links=[],
                        pinned=False,
                    )
                )

        # If nothing useful was extracted but schema is set, note it lightly
        if not blocks:
            schema = parsed.get("schema")
            if schema:
                text = f"OpenSpec schema: {schema}"
                blocks.append(
                    SpecBlock(
                        id=SpecBlock.generate_id(source, text),
                        type=SpecType.KNOWLEDGE,
                        text=text,
                        source=source,
                        status=SpecStatus.ACTIVE,
                        tags=["openspec", "config", "schema"],
                        links=[],
                        pinned=False,
                    )
                )

        return blocks

    @staticmethod
    def _format_mapping(title: str, mapping: dict[str, Any]) -> str:
        """Render a shallow dict of lists/strings into readable markdown."""
        lines = [title, ""]
        for key, value in mapping.items():
            lines.append(f"## {key}")
            if isinstance(value, list):
                for item in value:
                    lines.append(f"- {item}")
            elif isinstance(value, str):
                lines.append(value.strip())
            else:
                lines.append(str(value))
            lines.append("")
        text = "\n".join(lines).strip()
        return text if text != title else ""

    def _extract_sections(self, content: str) -> list[dict[str, str]]:
        """Split content on markdown # / ## / ### headings.

        Headings inside fenced code blocks are ignored. A fence only opens on a
        line that starts with three or more backticks or tildes, so inline
        triple backticks in prose never toggle fence state.
        """
        sections: list[dict[str, str]] = []

        current_section: dict[str, str] | None = None
        current_content: list[str] = []
        fence: tuple[str, int] | None = None

        for line in content.split("\n"):
            fence = self._update_fence(line, fence)
            heading = None if fence is not None else self._match_heading(line)
            if heading is not None and not self._is_fence_line(line):
                if current_section is not None:
                    current_section["content"] = "\n".join(current_content).strip()
                    if current_section["content"]:
                        sections.append(current_section)

                current_section = {"title": heading, "content": ""}
                current_content = []
            else:
                current_content.append(line)

        if current_section is not None:
            current_section["content"] = "\n".join(current_content).strip()
            if current_section["content"]:
                sections.append(current_section)

        return sections

    @staticmethod
    def _match_heading(line: str) -> str | None:
        """Return the heading title for an ATX heading line, else None."""
        match = _HEADING_RE.match(line)
        if not match:
            return None
        title = _CLOSING_HASHES_RE.sub("", match.group(2)).strip()
        return title or None

    @staticmethod
    def _is_fence_line(line: str) -> bool:
        return _FENCE_OPEN_RE.match(line) is not None

    @staticmethod
    def _update_fence(line: str, fence: tuple[str, int] | None) -> tuple[str, int] | None:
        """Advance fenced-code state for one line (CommonMark rules, simplified)."""
        match = _FENCE_OPEN_RE.match(line)
        if fence is None:
            if not match:
                return None
            marker, rest = match.group(1), match.group(2)
            if marker[0] == "`" and "`" in rest:
                return None  # inline code span such as ```x```, not a fence
            return (marker[0], len(marker))
        # Inside a fence: only a bare closing run of the same char closes it.
        if match and match.group(1)[0] == fence[0] and not match.group(2).strip():
            if len(match.group(1)) >= fence[1]:
                return None
        return fence

    @staticmethod
    def _split_frontmatter(content: str) -> tuple[dict[str, Any] | None, str]:
        """Split leading YAML frontmatter from markdown.

        Mirrors upstream OpenSpec detection: ``---`` on the first line, a closing
        ``---``, a first entry that looks like a mapping key, and no heading
        before the closing delimiter. Returns (parsed dict or None, body).
        """
        text = content.lstrip("\ufeff").replace("\r\n", "\n")
        lines = text.split("\n")
        if not lines or lines[0].rstrip() != "---":
            return None, content

        saw_key = False
        saw_comment = False
        end = 0
        for i in range(1, len(lines)):
            line = lines[i]
            if re.match(r"^#{2,6}(?:\s|$)", line) or re.match(r"^###\s*Requirement:", line):
                return None, content
            if line.rstrip() == "---":
                end = i + 1 if (saw_key or not saw_comment) else 0
                break
            if saw_key or not line.strip():
                continue
            if line.lstrip().startswith("#"):
                saw_comment = True
                continue
            if not _FM_KEY_RE.match(line):
                return None, content
            saw_key = True
        if not end:
            return None, content

        block = "\n".join(lines[1 : end - 1])
        body = "\n".join(lines[end:])
        try:
            parsed = yaml.safe_load(block)
        except yaml.YAMLError as e:
            logger.warning(f"Failed to parse OpenSpec frontmatter: {e}")
            parsed = None
        return (parsed if isinstance(parsed, dict) else {}), body

    @staticmethod
    def _frontmatter_tags(frontmatter: dict[str, Any]) -> list[str]:
        """Map scalar / list frontmatter values to ``key:value`` tags."""
        tags: list[str] = []
        for key, value in frontmatter.items():
            items = value if isinstance(value, (list, tuple)) else [value]
            for item in items:
                if item is None or isinstance(item, (dict, list, tuple)):
                    continue
                text = str(item).strip()
                if not text:
                    continue
                tag = f"{str(key).strip()}:{text}"
                if len(tag) > _MAX_FM_TAG_LEN:
                    tag = tag[: _MAX_FM_TAG_LEN - 3] + "..."
                if tag not in tags:
                    tags.append(tag)
                if len(tags) >= _MAX_FM_TAGS:
                    return tags
        return tags

    @staticmethod
    def _slug(title: str) -> str:
        """Turn a path segment or heading into a short tag slug."""
        slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
        return slug[:40]
