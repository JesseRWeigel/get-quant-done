"""The pre-commit gate must validate the exact bytes in the Git index."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from gqd.core.constants import ProjectLayout
from gqd.core.git_ops import GitError, commit, get_staged_files


class StagedChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.layout = ProjectLayout(root=self.root)
        self.git("init", "-q")
        self.git("config", "user.name", "Synthetic Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("commit", "--allow-empty", "-qm", "initial")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout

    def stage_then_edit(self, filename, staged, unstaged):
        path = self.root / filename
        path.write_text(staged)
        self.git("add", "--", filename)
        path.write_text(unstaged)

    def test_rejects_invalid_staged_json_even_if_worktree_is_clean(self):
        self.stage_then_edit("results.json", '{"value":NaN}', '{"value":1}')
        before = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(GitError, "NaN/Inf"):
            commit(self.layout, "fixture")
        self.assertEqual(before, self.git("rev-parse", "HEAD"))
        self.assertEqual('{"value":NaN}', self.git("show", ":results.json"))

    def test_valid_index_not_rejected_for_unstaged_changes(self):
        self.stage_then_edit("results.json", '{"value":1}', '{"value":NaN}')
        commit(self.layout, "fixture")
        self.assertEqual('{"value":1}', self.git("show", "HEAD:results.json"))
        self.assertEqual('{"value":NaN}', (self.root / "results.json").read_text())

    def test_rejects_unclosed_staged_frontmatter(self):
        self.stage_then_edit("report.md", "---\nsummary: fixture\n", "# Valid\n")
        with self.assertRaisesRegex(GitError, "Unclosed YAML"):
            commit(self.layout, "fixture")

    def test_staged_paths_with_newlines_are_checked(self):
        filename = "two\nlines.json"
        self.stage_then_edit(filename, '{"value":Infinity}', '{"value":1}')
        self.assertEqual([filename], get_staged_files(self.root))
        with self.assertRaisesRegex(GitError, "NaN/Inf"):
            commit(self.layout, "fixture")

    def test_checks_staged_configuration_not_a_worktree_replacement(self):
        # Deliberately synthetic text, not an account credential.
        placeholder = 'api_key = "' + "SyntheticFixture" * 2 + '"'
        for filename in ("settings.py", ".env", ".env.local"):
            with self.subTest(filename=filename):
                self.stage_then_edit(filename, placeholder, "# sanitized")
                with self.assertRaisesRegex(GitError, "Potential API key/secret"):
                    commit(self.layout, "fixture")
                self.git("reset", "--", filename)

    def test_staged_deletion_does_not_read_recreated_file(self):
        (self.root / "old.json").write_text('{"value":1}')
        self.git("add", "old.json")
        self.git("commit", "-qm", "old")
        self.git("rm", "old.json")
        (self.root / "old.json").write_text('{"value":Infinity}')
        commit(self.layout, "remove old")
        self.assertNotIn("old.json", self.git("ls-tree", "--name-only", "HEAD"))
        self.assertTrue((self.root / "old.json").exists())


if __name__ == "__main__":
    unittest.main()
