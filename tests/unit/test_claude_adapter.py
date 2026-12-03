"""Unit tests for the modernized ClaudeAdapter.

Covers CLAUDE.md (root, nested, .claude/, local), .claude/rules with
``paths`` frontmatter, legacy XML parsing, junk-dir skipping, and the
boundary with the guidelines scanner (skills are not indexed here).
"""

from pathlib import Path

import pytest

from specmem.adapters.claude import ClaudeAdapter
from specmem.core.specir import SpecStatus, SpecType


@pytest.fixture
def adapter() -> ClaudeAdapter:
    return ClaudeAdapter()


def _sources(blocks) -> set[str]:
    return {Path(b.source).name for b in blocks}


class TestClaudeDetection:
    def test_is_stable(self, adapter: ClaudeAdapter) -> None:
        assert adapter.is_experimental() is False

    def test_detect_root_claude_md(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("# Rules\n\nBe careful.")
        assert adapter.detect(str(tmp_path)) is True

    def test_detect_dot_claude_claude_md(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "CLAUDE.md").write_text("# Rules\n\nBe careful.")
        assert adapter.detect(str(tmp_path)) is True

    def test_detect_local(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.local.md").write_text("# Mine\n\nSandbox URL.")
        assert adapter.detect(str(tmp_path)) is True

    def test_detect_nested(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        nested = tmp_path / "packages" / "api"
        nested.mkdir(parents=True)
        (nested / "CLAUDE.md").write_text("# API\n\nUse typed handlers.")
        assert adapter.detect(str(tmp_path)) is True

    def test_detect_rules_only(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        rules = tmp_path / ".claude" / "rules"
        rules.mkdir(parents=True)
        (rules / "testing.md").write_text("Use pytest.")
        assert adapter.detect(str(tmp_path)) is True

    def test_agents_md_alone_is_not_claude(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        """AGENTS.md belongs to the AGENTS.md adapter; indexed independently."""
        (tmp_path / "AGENTS.md").write_text("# Agents\n\nRules.")
        assert adapter.detect(str(tmp_path)) is False

    def test_skills_are_not_indexed(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        skill = tmp_path / ".claude" / "skills" / "deploy"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: deploy\n---\n# Deploy\n\nShip.")
        assert adapter.detect(str(tmp_path)) is False
        assert adapter.load(str(tmp_path)) == []

    def test_missing_path(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        assert adapter.detect(str(tmp_path / "nope")) is False
        assert adapter.load(str(tmp_path / "nope")) == []


class TestClaudeMd:
    def test_sections_and_tags(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("# Build\n\nRun make.\n\n# Style\n\nUse ruff.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 2
        for b in blocks:
            assert b.type == SpecType.KNOWLEDGE
            assert b.status == SpecStatus.ACTIVE
            assert {"claude", "context", "claude-md"} <= set(b.tags)
            assert "nested" not in b.tags

    def test_whole_file_pinned_without_headings(
        self, adapter: ClaudeAdapter, tmp_path: Path
    ) -> None:
        (tmp_path / "CLAUDE.md").write_text("Just do the right thing.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 1
        assert blocks[0].pinned is True

    def test_dot_claude_claude_md_not_nested(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "CLAUDE.md").write_text("# A\n\nBody.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 1
        assert "claude-md" in blocks[0].tags
        assert "nested" not in blocks[0].tags

    def test_local_tagged(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.local.md").write_text("# Mine\n\nSandbox URL.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 1
        assert "local" in blocks[0].tags

    def test_nested_tagged(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("# Root\n\nRoot rules.")
        nested = tmp_path / "apps" / "web"
        nested.mkdir(parents=True)
        (nested / "CLAUDE.md").write_text("# Web\n\nWeb rules.")
        blocks = adapter.load(str(tmp_path))
        by_text = {b.text: b for b in blocks}
        assert "nested" in by_text["Web rules."].tags
        assert "nested" not in by_text["Root rules."].tags

    def test_junk_dirs_skipped(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        for junk in ("node_modules", ".venv", "build"):
            d = tmp_path / junk / "pkg"
            d.mkdir(parents=True)
            (d / "CLAUDE.md").write_text("# Junk\n\nIgnore me.")
        assert adapter.detect(str(tmp_path)) is False
        assert adapter.load(str(tmp_path)) == []

    def test_empty_file_yields_no_blocks(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("")
        blocks = adapter.load(str(tmp_path))
        assert all(b.text.strip() for b in blocks)


class TestClaudeRules:
    def _rule(self, root: Path, rel: str, content: str) -> Path:
        path = root / ".claude" / "rules" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def test_path_scoped_list(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(
            tmp_path,
            "api.md",
            '---\npaths:\n  - "src/api/**/*.ts"\n  - "lib/**/*.ts"\n---\n\n# API\n\nValidate input.',
        )
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 1
        b = blocks[0]
        assert {"claude", "rules", "path-scoped"} <= set(b.tags)
        assert "paths:src/api/**/*.ts,lib/**/*.ts" in b.tags
        assert b.text.startswith("Applies to: src/api/**/*.ts,lib/**/*.ts")
        assert "Validate input." in b.text
        assert "paths:" not in b.text  # frontmatter is not leaked

    def test_path_scoped_comma_string(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(tmp_path, "ts.md", '---\npaths: "**/*.ts, **/*.tsx"\n---\nUse strict mode.')
        b = adapter.load(str(tmp_path))[0]
        assert "paths:**/*.ts,**/*.tsx" in b.tags

    def test_unscoped_rule_always_applies(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(tmp_path, "style.md", "Prefer small functions.")
        b = adapter.load(str(tmp_path))[0]
        assert "always-apply" in b.tags
        assert "path-scoped" not in b.tags
        assert b.pinned is True

    def test_unknown_frontmatter_fields_ignored(
        self, adapter: ClaudeAdapter, tmp_path: Path
    ) -> None:
        self._rule(tmp_path, "x.md", "---\nfoo: bar\n---\nBody text.")
        b = adapter.load(str(tmp_path))[0]
        assert "always-apply" in b.tags
        assert "foo" not in b.text

    def test_invalid_frontmatter_does_not_crash(
        self, adapter: ClaudeAdapter, tmp_path: Path
    ) -> None:
        self._rule(tmp_path, "bad.md", "---\npaths: [unclosed\n---\nStill useful.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 1
        assert "Still useful." in blocks[0].text

    def test_recursive_subdirectories(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(tmp_path, "frontend/react.md", "Use hooks.")
        self._rule(tmp_path, "backend/db.md", "Use migrations.")
        assert _sources(adapter.load(str(tmp_path))) == {"react.md", "db.md"}

    def test_rule_sections_split(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(tmp_path, "r.md", "# One\n\nFirst.\n\n# Two\n\nSecond.")
        blocks = adapter.load(str(tmp_path))
        assert len(blocks) == 2

    def test_symlinked_rules_dir(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        shared = tmp_path / "shared-rules"
        shared.mkdir()
        (shared / "sec.md").write_text("Never log secrets.")
        (tmp_path / "proj" / ".claude").mkdir(parents=True)
        (tmp_path / "proj" / ".claude" / "rules").symlink_to(shared, target_is_directory=True)
        blocks = adapter.load(str(tmp_path / "proj"))
        assert [b.text for b in blocks] == ["Never log secrets."]

    def test_non_markdown_ignored(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        self._rule(tmp_path, "notes.txt", "not a rule")
        assert adapter.load(str(tmp_path)) == []


class TestClaudeLegacy:
    def test_xml_project_still_parsed(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "claude_project.xml").write_text(
            '<project name="P" type="web"><description>A web app</description></project>'
        )
        blocks = adapter.load(str(tmp_path))
        assert blocks[0].pinned is True
        assert {"claude", "project", "web"} <= set(blocks[0].tags)

    def test_dot_claude_xml_still_parsed(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "context.xml").write_text(
            "<project><overview>Hi</overview></project>"
        )
        assert adapter.detect(str(tmp_path)) is True
        assert adapter.load(str(tmp_path))

    def test_project_claude_tagged_legacy(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "project.claude").write_text("# Legacy\n\nOld format.")
        blocks = adapter.load(str(tmp_path))
        assert blocks
        assert "legacy" in blocks[0].tags

    def test_malformed_xml_falls_back_to_text(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "claude_project.xml").write_text("<project><oops>")
        blocks = adapter.load(str(tmp_path))
        assert blocks
        assert "legacy" in blocks[0].tags

    def test_mixed_layout_all_sources_loaded(self, adapter: ClaudeAdapter, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("# A\n\nBody A.")
        (tmp_path / "claude_project.xml").write_text(
            "<project><description>x</description></project>"
        )
        (tmp_path / ".claude" / "rules").mkdir(parents=True)
        (tmp_path / ".claude" / "rules" / "r.md").write_text("Rule body.")
        assert _sources(adapter.load(str(tmp_path))) == {
            "CLAUDE.md",
            "claude_project.xml",
            "r.md",
        }
