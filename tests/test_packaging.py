"""Running from a clone versus an installed copy, and what `smeep submit` does."""

import os
import tempfile
import unittest
from pathlib import Path

from smeep_runner import __version__, cli, paths

REPO = Path(__file__).resolve().parent.parent

RESULT = {
    "result_id": "1234abcd-0000-4000-8000-000000000000",
    "plan": {"id": "speed", "version": "1"},
    "model": {"id": "lfm3:1.7b"},
    "hardware": {"fingerprint": "mac18-5-16gb-metal"},
    "runtime": {"name": "ollama", "version": "0.40.22"},
    "summary": {"score": "4/4", "passes": 4, "fails": 0, "errors": 0, "skips": 0,
                "by_tier": {"1": "2/2"}},
    "smeep_version": "v1.0.0",
}


class InstalledMode:
    def __enter__(self):
        os.environ["SMEEP_INSTALLED_MODE"] = "1"
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        return Path(self.tmp.name).resolve()

    def __exit__(self, *_):
        os.chdir(self.cwd)
        self.tmp.cleanup()
        del os.environ["SMEEP_INSTALLED_MODE"]


class PathsTest(unittest.TestCase):
    def test_clone_uses_the_repo(self):
        self.assertEqual(paths.checkout(), REPO)
        self.assertEqual(paths.plans_dir(), REPO / "plans")
        self.assertEqual(paths.schemas_dir(), REPO / "schemas")
        self.assertEqual(paths.results_parent(), REPO)

    def test_installed_copy_uses_package_data_and_the_current_directory(self):
        with InstalledMode() as cwd:
            self.assertIsNone(paths.checkout())
            self.assertEqual(paths.plans_dir(), paths.PACKAGE_DIR / "data" / "plans")
            self.assertEqual(paths.results_parent().resolve(), cwd)

    def test_installed_version_is_the_release_not_some_other_repo(self):
        # An installed copy can sit inside an unrelated git repo (a venv in a
        # project); its commit must not end up in results.
        with InstalledMode():
            self.assertEqual(cli.smeep_version(), f"v{__version__}")

    def test_installed_copy_refuses_to_aggregate(self):
        with InstalledMode():
            self.assertEqual(cli.main(["aggregate"]), 1)


class SubmitTest(unittest.TestCase):
    rel = Path("results/speed/v1/mac18-5-16gb-metal/lfm3-1.7b/2026-12-16-x-1234abcd.json")

    def steps(self, fork):
        return cli.submit_steps(RESULT, Path("/x.json"), self.rel, "agentstatelabs/SMEEP",
                                Path("/tmp/w"), fork, "someone")

    def test_contributor_pushes_to_a_fork(self):
        cmds = [c for _, c, _ in self.steps(fork=True) if c]
        self.assertIn(["gh", "repo", "fork", "--remote", "--remote-name", "fork"], cmds)
        self.assertIn(["git", "push", "-u", "fork", "result/speed-1234abcd"], cmds)
        pr = cmds[-1]
        self.assertEqual(pr[:3], ["gh", "pr", "create"])
        self.assertEqual(pr[pr.index("--head") + 1], "someone:result/speed-1234abcd")
        self.assertEqual(pr[pr.index("--repo") + 1], "agentstatelabs/SMEEP")

    def test_maintainer_pushes_to_the_repo(self):
        cmds = [c for _, c, _ in self.steps(fork=False) if c]
        self.assertFalse(any(c[:3] == ["gh", "repo", "fork"] for c in cmds))
        self.assertIn(["git", "push", "-u", "origin", "result/speed-1234abcd"], cmds)

    def test_clone_is_fresh_and_shallow(self):
        what, cmd, where = self.steps(fork=True)[0]
        self.assertEqual(cmd, ["gh", "repo", "clone", "agentstatelabs/SMEEP", "/tmp/w",
                               "--", "--depth", "1"])
        self.assertIsNone(where)

    def test_result_must_sit_under_results(self):
        self.assertEqual(cli._results_parent_of(Path("/a/b/results/speed/v1/h/m/f.json")),
                         Path("/a/b"))
        self.assertIsNone(cli._results_parent_of(Path("/a/b/f.json")))


if __name__ == "__main__":
    unittest.main()
