import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Commands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root / "repo")], check=True)
        self.env = dict(os.environ, SPECMEM_HOME=str(self.root / "state"))
        self.args = ["--repo", str(self.root / "repo"), "--agent", "agent-a"]

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-m", "specmem", *self.args, *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(result.stdout)

    def test_restart_and_proposal_approval(self):
        source = self.root / "legacy.json"
        source.write_text(json.dumps([{"type": "design", "text": "parseSKU has a short prefix"}]))
        self.assertTrue(self.cli("import", str(source))["dry_run"])
        self.assertEqual(self.cli("status")["count"], 0)
        record_id = self.cli("import", str(source), "--apply")["imported_ids"][0]
        self.assertEqual(self.cli("recall", "parseSKU")["items"], [])
        self.cli("accept", record_id)
        self.assertEqual(self.cli("recall", "parseSKU")["items"][0]["id"], record_id)
        self.assertTrue(self.cli("forget", record_id, "--revision", "1")["forgotten"])
        self.assertEqual(self.cli("import", str(source), "--apply")["skipped_suppressed"], 1)

    def test_mcp_stdio(self):
        rows = [
            {"method": "initialize", "id": 1},
            {"method": "notifications/initialized"},
            {"method": "tools/list", "id": 2},
            {
                "method": "tools/call",
                "id": 3,
                "params": {"name": "propose", "arguments": {"text": "agentDraft"}},
            },
            {
                "method": "tools/call",
                "id": 4,
                "params": {"name": "recall", "arguments": {"query": "agentDraft"}},
            },
        ]
        wire = "".join(json.dumps(dict(row, jsonrpc="2.0")) + "\n" for row in rows)
        result = subprocess.run(
            [sys.executable, "-m", "specmem.mcp", *self.args],
            input=wire,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])
        self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]}, {"recall", "propose"})
        self.assertNotIn("agentDraft", json.dumps(replies[-1]))
