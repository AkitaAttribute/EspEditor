import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase, Client
import git_update


class UpdateTests(SimpleTestCase):
    def run_git(self, root, *args):
        return git_update.git(root, *args)

    def make_repos(self, root):
        origin, local = root / "origin", root / "local"
        origin.mkdir()
        self.run_git(origin, "init", "-b", "main")
        self.run_git(origin, "config", "user.email", "test@example.invalid")
        self.run_git(origin, "config", "user.name", "Test")
        (origin / "app.txt").write_text("v1")
        (origin / ".gitignore").write_text(".native/\n")
        self.run_git(origin, "add", ".")
        self.run_git(origin, "commit", "-m", "initial")
        self.run_git(root, "clone", str(origin), str(local))
        self.run_git(local, "config", "user.email", "test@example.invalid")
        self.run_git(local, "config", "user.name", "Test")
        return origin, local

    def advance(self, origin):
        (origin / "app.txt").write_text("v2")
        self.run_git(origin, "add", "app.txt")
        self.run_git(origin, "commit", "-m", "update")

    def test_update_and_preservation(self):
        with tempfile.TemporaryDirectory() as directory:
            origin, local = self.make_repos(Path(directory))
            self.assertFalse(git_update.update_repo(local, verify_origin=False)["changed"])
            (local / "project.espflow.json").write_text("my flow")
            (local / ".native").mkdir()
            (local / ".native" / "tool").write_text("installed")
            self.advance(origin)
            result = git_update.update_repo(local, verify_origin=False)
            self.assertTrue(result["changed"])
            self.assertEqual((local / "app.txt").read_text(), "v2")
            self.assertEqual((local / "project.espflow.json").read_text(), "my flow")
            self.assertEqual((local / ".native" / "tool").read_text(), "installed")

    def test_dirty_requires_permission_and_stashes(self):
        with tempfile.TemporaryDirectory() as directory:
            origin, local = self.make_repos(Path(directory))
            (local / "app.txt").write_text("local edits")
            self.advance(origin)
            result = git_update.update_repo(local, verify_origin=False)
            self.assertTrue(result["needs_backup"])
            self.assertEqual((local / "app.txt").read_text(), "local edits")
            result = git_update.update_repo(local, backup=True, verify_origin=False)
            self.assertTrue(result["changed"])
            self.assertEqual((local / "app.txt").read_text(), "v2")
            self.assertEqual(self.run_git(local, "show", result["backup"] + ":app.txt"), "local edits")

    def test_divergence_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            origin, local = self.make_repos(Path(directory))
            (local / "app.txt").write_text("local commit")
            self.run_git(local, "add", "app.txt")
            self.run_git(local, "commit", "-m", "local")
            self.advance(origin)
            with self.assertRaises(git_update.UpdateError):
                git_update.update_repo(local, backup=True, verify_origin=False)
            self.assertEqual((local / "app.txt").read_text(), "local commit")

    def test_ignored_collision_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            origin, local = self.make_repos(Path(directory))
            (local / ".native").mkdir()
            (local / ".native" / "tool").write_text("installed")
            (origin / ".native").mkdir()
            (origin / ".native" / "tool").write_text("remote")
            self.run_git(origin, "add", "-f", ".native/tool")
            self.run_git(origin, "commit", "-m", "collision")
            with self.assertRaises(git_update.UpdateError):
                git_update.update_repo(local, verify_origin=False)
            self.assertEqual((local / ".native" / "tool").read_text(), "installed")

    def test_routes_and_csrf(self):
        self.assertContains(self.client.get("/"), "Update from Git")
        self.assertIn("instance", self.client.get("/api/update/info/").json())
        self.assertEqual(Client(enforce_csrf_checks=True).post("/api/update/", {}).status_code, 403)

    @patch("git_update.update_repo", return_value={"changed": False, "output": "up to date"})
    def test_endpoint(self, updater):
        response = self.client.post("/api/update/", {"backup": False}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        updater.assert_called_once_with(git_update.ROOT, backup=False)
        self.assertFalse(response.json()["restart"])
