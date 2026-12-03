"""Claude adapter for SpecMem.

Claude Code reads project instructions from markdown files. This adapter
handles the current layout (primary):
- CLAUDE.md at the repo root or nested in subdirectories
- .claude/CLAUDE.md
- CLAUDE.local.md (personal, usually gitignored)
- .claude/rules/**/*.md (topic rules, optionally path-scoped with a
  ``paths:`` frontmatter field)

and the legacy formats (secondary, kept for backward compatibility):
- claude_project.xml files
- .claude/**/*.xml files
- project.claude files

Agent Skills under .claude/skills are owned by the guidelines scanner and are
intentionally not indexed here.

Claude Code 2.1.277+ reads AGENTS.md when no CLAUDE.md exists (configurable
with /config "Project instructions"). SpecMem indexes AGENTS.md through its
own adapter, so the two adapters stay independent.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

from specmem.adapters.base import SpecAdapter
from specmem.core.specir import SpecBlock, SpecStatus, SpecType


logger = logging.getLogger(__name__)

# YAML frontmatter at the start of .claude/rules files
FRONTMATTER_PATTERN = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", re.DOTALL)

_MAX_PATHS_IN_TAG = 80
_MAX_PATHS_IN_TEXT = 200

_MD_NAMES = frozenset({"CLAUDE.md", "Claude.md", "claude.md"})
_LOCAL_NAMES = frozenset({"CLAUDE.local.md", "Claude.local.md", "claude.local.md"})
_LEGACY_ROOT_NAMES = frozenset({"claude_project.xml", "project.claude"})


class ClaudeAdapter(SpecAdapter):
    """Stable adapter for Claude Code project instruction files.

    Primary: CLAUDE.md (root and nested), .claude/CLAUDE.md, CLAUDE.local.md,
    .claude/rules/**/*.md. Legacy secondary: claude_project.xml,
    .claude/**/*.xml, project.claude.
    """

    FILE_PATTERNS = [
        "**/CLAUDE.md",
        "**/CLAUDE.local.md",
        "**/.claude/CLAUDE.md",
        "**/.claude/rules/**/*.md",
        "**/claude_project.xml",
        "**/.claude/**/*.xml",
        "**/project.claude",
    ]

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
        }
    )

    @property
    def name(self) -> str:
        return "Claude"

    def is_experimental(self) -> bool:
        """CLAUDE.md and .claude/rules are documented, stable Claude Code formats."""
        return False

    def detect(self, repo_path: str) -> bool:
        """Check if Claude project files exist in the repository."""
        path = Path(repo_path)
        if not path.exists():
            return False
        return bool(self._find_files(path))

    def load(self, repo_path: str) -> list[SpecBlock]:
        """Load and parse all Claude project files."""
        blocks: list[SpecBlock] = []
        path = Path(repo_path)

        if not path.exists():
            return blocks

        for file_path in self._find_files(path):
            try:
                blocks.extend(self._parse_file(file_path, path))
            except Exception as e:
                logger.warning(f"Failed to parse Claude file {file_path}: {e}")
                # Continue processing other files (graceful degradation)

        logger.info(f"Loaded {len(blocks)} SpecBlocks from Claude project files")
        return blocks

    def _find_files(self, repo_path: Path) -> list[Path]:
        """Find Claude files, skipping junk directories and duplicates."""
        seen: set[Path] = set()
        found: list[Path] = []

        def add(candidate: Path) -> None:
            try:
                if not candidate.is_file():
                    return
                key = candidate.resolve()
                if key in seen:
                    return
                seen.add(key)
                found.append(candidate)
            except OSError as e:
                logger.warning(f"Failed to inspect {candidate}: {e}")

        def walk(top: Path, follow: bool) -> None:
            for root, dirs, files in os.walk(top, followlinks=follow):
                dirs[:] = sorted(d for d in dirs if d not in self.SKIP_DIRS)
                root_path = Path(root)
                if root_path.name == ".claude" and root_path != top:
                    # Handled explicitly below; do not recurse (skills are not ours).
                    dirs[:] = []
                    self._collect_dot_claude(root_path, add)
                    continue
                for filename in sorted(files):
                    if filename in _MD_NAMES | _LOCAL_NAMES | _LEGACY_ROOT_NAMES:
                        add(root_path / filename)

        try:
            walk(repo_path, follow=False)
            if repo_path.name == ".claude":
                self._collect_dot_claude(repo_path, add)
        except OSError as e:
            logger.warning(f"Failed to scan {repo_path}: {e}")

        return found

    def _collect_dot_claude(self, dot_claude: Path, add: Any) -> None:
        """Collect CLAUDE.md, rules, and legacy XML from one .claude directory."""
        try:
            for name in sorted(_MD_NAMES):
                add(dot_claude / name)
            rules = dot_claude / "rules"
            if rules.is_dir():
                # Rules directories may be symlinked; Claude Code supports that.
                for root, dirs, files in os.walk(rules, followlinks=True):
                    dirs[:] = sorted(d for d in dirs if d not in self.SKIP_DIRS)
                    for filename in sorted(files):
                        if filename.lower().endswith(".md"):
                            add(Path(root) / filename)
            # Legacy XML project files anywhere under .claude, except skills.
            for root, dirs, files in os.walk(dot_claude):
                dirs[:] = sorted(d for d in dirs if d not in self.SKIP_DIRS and d != "skills")
                for filename in sorted(files):
                    if filename.lower().endswith(".xml"):
                        add(Path(root) / filename)
        except OSError as e:
            logger.warning(f"Failed to scan {dot_claude}: {e}")

    def _parse_file(self, file_path: Path, repo_path: Path | None = None) -> list[SpecBlock]:
        """Parse a Claude file based on its type."""
        suffix = file_path.suffix.lower()
        name = file_path.name

        if suffix == ".xml":
            return self._parse_xml_project(file_path)
        if self._is_rule_file(file_path):
            return self._parse_rule_file(file_path)
        if name in _LOCAL_NAMES:
            return self._parse_claude_file(file_path, extra_tags=["local"])
        if name in _MD_NAMES:
            extra = ["claude-md"]
            if repo_path is not None and self._is_nested(file_path, repo_path):
                extra.append("nested")
            return self._parse_claude_file(file_path, extra_tags=extra)
        if suffix == ".claude":
            return self._parse_claude_file(file_path, extra_tags=["legacy"])
        logger.debug(f"Unknown Claude file type: {file_path}")
        return []

    @staticmethod
    def _is_rule_file(file_path: Path) -> bool:
        """True for markdown files under a .claude/rules directory."""
        if file_path.suffix.lower() != ".md":
            return False
        parts = file_path.parts
        return any(parts[i] == ".claude" and parts[i + 1] == "rules" for i in range(len(parts) - 1))

    @staticmethod
    def _is_nested(file_path: Path, repo_path: Path) -> bool:
        """True when a CLAUDE.md lives below the repo root (not root/.claude)."""
        try:
            parent = file_path.parent.relative_to(repo_path)
        except ValueError:
            return False
        return parent.parts not in ((), (".claude",))

    def _parse_rule_file(self, file_path: Path) -> list[SpecBlock]:
        """Parse a .claude/rules markdown file, mapping ``paths`` into tags/text."""
        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to read {file_path}: {e}")
            return []

        frontmatter = self._parse_frontmatter(content)
        body = self._strip_frontmatter(content)
        if not body.strip():
            return []

        paths = self._normalize_paths(frontmatter.get("paths"))
        tags = ["claude", "rules"]
        prefix = ""
        if paths:
            tag_paths = (
                paths if len(paths) <= _MAX_PATHS_IN_TAG else paths[: _MAX_PATHS_IN_TAG - 3] + "..."
            )
            text_paths = (
                paths
                if len(paths) <= _MAX_PATHS_IN_TEXT
                else paths[: _MAX_PATHS_IN_TEXT - 3] + "..."
            )
            tags.extend(["path-scoped", f"paths:{tag_paths}"])
            prefix = f"Applies to: {text_paths}"
        else:
            tags.append("always-apply")

        source = str(file_path)
        sections = self._extract_markdown_sections(body)
        blocks: list[SpecBlock] = []

        def make(text: str, key: str, extra: list[str], pinned: bool) -> None:
            if prefix:
                text = f"{prefix}\n\n{text}".strip()
            blocks.append(
                SpecBlock(
                    id=SpecBlock.generate_id(source, key),
                    type=SpecType.KNOWLEDGE,
                    text=text,
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=[*tags, *extra],
                    links=[],
                    pinned=pinned,
                )
            )

        if sections:
            for i, section in enumerate(sections):
                extra = []
                if section.get("title"):
                    extra.append(section["title"].lower().replace(" ", "_")[:30])
                make(section["content"], f"claude_rule_section_{i}", extra, False)
        else:
            make(body.strip(), f"claude_rule_{file_path.stem}", [], True)

        return blocks

    def _parse_frontmatter(self, content: str) -> dict[str, Any]:
        match = FRONTMATTER_PATTERN.match(content)
        if not match:
            return {}
        try:
            parsed = yaml.safe_load(match.group(1))
            return parsed if isinstance(parsed, dict) else {}
        except yaml.YAMLError as e:
            logger.warning(f"Failed to parse Claude rule frontmatter: {e}")
            return {}

    @staticmethod
    def _strip_frontmatter(content: str) -> str:
        match = FRONTMATTER_PATTERN.match(content)
        return content[match.end() :].strip() if match else content.strip()

    @staticmethod
    def _normalize_paths(value: Any) -> str | None:
        """Normalize ``paths`` (YAML list or comma-separated string) to one string."""
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            parts = [str(v).strip() for v in value]
        else:
            parts = [p.strip() for p in str(value).split(",")]
        parts = [p for p in parts if p]
        return ",".join(parts) if parts else None

    def _parse_xml_project(self, file_path: Path) -> list[SpecBlock]:
        """Parse XML project file."""
        blocks: list[SpecBlock] = []
        source = str(file_path)

        try:
            content = file_path.read_text(encoding="utf-8")
            root = ET.fromstring(content)

            # Extract project context
            context = self._extract_xml_context(root)

            # Create main project block
            block_id = SpecBlock.generate_id(source, f"claude_project_{file_path.stem}")
            tags = ["claude", "project"]

            # Add tags from XML attributes
            if root.attrib:
                for key, value in root.attrib.items():
                    if key in ("type", "category", "domain"):
                        tags.append(value.lower())

            text = self._format_context_as_text(context)

            blocks.append(
                SpecBlock(
                    id=block_id,
                    type=SpecType.KNOWLEDGE,
                    text=text,
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=tags,
                    links=context.get("references", []),
                    pinned=True,  # Project files are important context
                )
            )

            # Extract individual sections as separate blocks
            section_blocks = self._extract_xml_sections(root, source, file_path.stem)
            blocks.extend(section_blocks)

        except ET.ParseError as e:
            logger.warning(f"Failed to parse XML {file_path}: {e}")
            # Try to parse as plain text
            blocks.extend(self._parse_claude_file(file_path, extra_tags=["legacy"]))
        except Exception as e:
            logger.warning(f"Failed to process Claude XML {file_path}: {e}")

        return blocks

    def _parse_claude_file(
        self, file_path: Path, extra_tags: list[str] | None = None
    ) -> list[SpecBlock]:
        """Parse plain text Claude file (CLAUDE.md, CLAUDE.local.md or project.claude)."""
        extra_tags = extra_tags or []
        blocks: list[SpecBlock] = []
        source = str(file_path)

        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"Failed to read {file_path}: {e}")
            return blocks

        # Extract sections from markdown-like content
        sections = self._extract_markdown_sections(content)

        if sections:
            for i, section in enumerate(sections):
                block_id = SpecBlock.generate_id(source, f"claude_section_{i}")
                tags = ["claude", "context", *extra_tags]
                if section.get("title"):
                    tags.append(section["title"].lower().replace(" ", "_")[:30])

                blocks.append(
                    SpecBlock(
                        id=block_id,
                        type=SpecType.KNOWLEDGE,
                        text=section["content"],
                        source=source,
                        status=SpecStatus.ACTIVE,
                        tags=tags,
                        links=[],
                        pinned=False,
                    )
                )
        else:
            # No sections, create single block
            block_id = SpecBlock.generate_id(source, f"claude_{file_path.stem}")
            blocks.append(
                SpecBlock(
                    id=block_id,
                    type=SpecType.KNOWLEDGE,
                    text=content,
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=["claude", "context", *extra_tags],
                    links=[],
                    pinned=True,
                )
            )

        return blocks

    def _extract_xml_context(self, root: ET.Element) -> dict[str, Any]:
        """Extract context information from XML element."""
        context: dict[str, Any] = {
            "name": root.attrib.get("name", root.tag),
            "description": "",
            "requirements": [],
            "references": [],
        }

        # Extract text content from common elements
        for elem in root:
            tag = elem.tag.lower()
            text = elem.text.strip() if elem.text else ""

            if tag in ("description", "summary", "overview"):
                context["description"] = text
            elif tag in ("requirements", "specs", "specifications"):
                # Extract child requirements
                for child in elem:
                    if child.text:
                        context["requirements"].append(child.text.strip())
            elif tag in ("references", "links", "dependencies"):
                for child in elem:
                    if child.text:
                        context["references"].append(child.text.strip())
                    elif child.attrib.get("href"):
                        context["references"].append(child.attrib["href"])
            elif text:
                # Store other elements as additional context
                if "additional" not in context:
                    context["additional"] = {}
                context["additional"][tag] = text

        return context

    def _extract_xml_sections(
        self, root: ET.Element, source: str, file_stem: str
    ) -> list[SpecBlock]:
        """Extract individual sections from XML as separate blocks."""
        blocks: list[SpecBlock] = []

        for i, elem in enumerate(root):
            tag = elem.tag.lower()
            text = self._element_to_text(elem)

            if not text.strip():
                continue

            # Skip elements already processed in main context
            if tag in ("description", "summary", "overview"):
                continue

            block_id = SpecBlock.generate_id(source, f"claude_{file_stem}_{tag}_{i}")
            blocks.append(
                SpecBlock(
                    id=block_id,
                    type=SpecType.KNOWLEDGE,
                    text=f"[{tag.title()}]\n{text}",
                    source=source,
                    status=SpecStatus.ACTIVE,
                    tags=["claude", tag],
                    links=[],
                    pinned=False,
                )
            )

        return blocks

    def _element_to_text(self, elem: ET.Element) -> str:
        """Convert XML element to readable text."""
        parts: list[str] = []

        if elem.text:
            parts.append(elem.text.strip())

        for child in elem:
            child_text = self._element_to_text(child)
            if child_text:
                parts.append(f"- {child_text}")

        return "\n".join(parts)

    def _extract_markdown_sections(self, content: str) -> list[dict[str, str]]:
        """Extract sections from markdown content."""
        sections: list[dict[str, str]] = []

        # Split by markdown headers
        header_pattern = r"^(#{1,3})\s+(.+)$"
        lines = content.split("\n")

        current_section: dict[str, str] | None = None
        current_content: list[str] = []

        for line in lines:
            header_match = re.match(header_pattern, line)
            if header_match:
                # Save previous section
                if current_section is not None:
                    current_section["content"] = "\n".join(current_content).strip()
                    if current_section["content"]:
                        sections.append(current_section)

                # Start new section
                current_section = {
                    "title": header_match.group(2).strip(),
                    "content": "",
                }
                current_content = []
            else:
                current_content.append(line)

        # Save last section
        if current_section is not None:
            current_section["content"] = "\n".join(current_content).strip()
            if current_section["content"]:
                sections.append(current_section)

        return sections

    def _format_context_as_text(self, context: dict[str, Any]) -> str:
        """Format context dictionary as readable text."""
        lines: list[str] = []

        if context.get("name"):
            lines.append(f"# {context['name']}")

        if context.get("description"):
            lines.append(f"\n{context['description']}")

        if context.get("requirements"):
            lines.append("\n## Requirements")
            for req in context["requirements"]:
                lines.append(f"- {req}")

        if context.get("references"):
            lines.append("\n## References")
            for ref in context["references"]:
                lines.append(f"- {ref}")

        if context.get("additional"):
            for key, value in context["additional"].items():
                lines.append(f"\n## {key.title()}")
                lines.append(value)

        return "\n".join(lines)
