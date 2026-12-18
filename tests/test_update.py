import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase, Client
from backend import git_update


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

    @patch("backend.git_update.update_repo", return_value={"changed": False, "output": "up to date"})
    def test_endpoint(self, updater):
        response = self.client.post("/api/update/", {"backup": False}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        updater.assert_called_once_with(git_update.ROOT, backup=False)
        self.assertFalse(response.json()["restart"])


    def test_zip_adoption(self):
        from backend.git_tools import adopt_zip, ensure_git
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            origin, _ = self.make_repos(Path(directory))
            root = Path(directory) / "zip"
            root.mkdir()
            (root / "app.txt").write_text("old local file")
            (root / "project.espflow.json").write_text("my flow")
            executable = ensure_git(root)
            result = adopt_zip(root, executable, origin=str(origin))
            self.assertTrue(result["needs_backup"])
            self.assertFalse((root / ".git").exists())
            self.assertEqual((root / "app.txt").read_text(), "old local file")
            result = adopt_zip(root, executable, backup=True, origin=str(origin))
            self.assertTrue(result["changed"])
            self.assertEqual((root / "app.txt").read_text(), "v1")
            self.assertEqual((root / "project.espflow.json").read_text(), "my flow")
            self.assertEqual(self.run_git(root, "branch", "--show-current"), "main")
            with zipfile.ZipFile(result["backup"]) as archive:
                self.assertEqual(archive.read("app.txt"), b"old local file")

    @patch("backend.git_tools.shutil.which", return_value=None)
    def test_portable_git_discovery(self, which):
        from backend.git_tools import find_git
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / ".update" / "git" / "cmd" / "git.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            self.assertEqual(find_git(root), str(exe.resolve()))
