"""Managed Git for Windows and safe adoption of GitHub ZIP installations.
Standard-library only so this can also bootstrap older ESPeditor versions.
"""
import argparse
import filecmp
import hashlib
import os
import platform
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://github.com/AkitaAttribute/EspEditor.git"
RELEASE = "v2.56.1.windows.2"
ASSETS = {
    "x64": ("MinGit-2.56.1.2-64-bit.zip", "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28"),
    "arm64": ("MinGit-2.56.1.2-arm64.zip", "84ae1d8b39131a6ad363004a3681cc9fa7490ce8eb82bc4f956fa047a2701caf"),
}


class GitError(Exception):
    pass


def find_git(root):
    """Find Git even when the current process inherited a stale PATH."""
    portable = root / ".update" / "git" / "cmd" / "git.exe"
    candidates = [portable, shutil.which("git")]
    if os.name == "nt":
        for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
            value = os.environ.get(key)
            if value:
                candidates.extend([Path(value) / "Git" / "cmd" / "git.exe",
                                   Path(value) / "Programs" / "Git" / "cmd" / "git.exe"])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return None


def architecture():
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine()).lower()
    if machine in ("amd64", "x86_64"):
        return "x64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    raise GitError("Automatic Git installation supports Windows x64 and ARM64.")


def ensure_git(root):
    found = find_git(root)
    if found:
        return found
    if os.name != "nt":
        raise GitError("Git is missing. Automatic portable installation is available on Windows.")
    name, expected = ASSETS[architecture()]
    parent = root / ".update"
    parent.mkdir(exist_ok=True)
    destination = parent / "git"
    url = f"https://github.com/git-for-windows/git/releases/download/{RELEASE}/{name}"
    print("Downloading official portable Git for Windows...", flush=True)
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        folder = Path(folder)
        archive = folder / "git.zip"
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":"ESPeditor"}), timeout=60) as source, archive.open("wb") as target:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > 128 * 1024 * 1024:
                    raise GitError("Portable Git download exceeds expected size.")
                digest.update(chunk)
                target.write(chunk)
        if digest.hexdigest() != expected:
            raise GitError("Portable Git checksum mismatch. No files installed.")
        staged = folder / "extracted"
        staged.mkdir()
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                path = (staged / entry.filename).resolve()
                if not path.is_relative_to(staged.resolve()):
                    raise GitError("Unsafe path in portable Git archive.")
            z.extractall(staged)
        if not (staged / "cmd" / "git.exe").is_file():
            raise GitError("Portable Git archive did not contain git.exe.")
        result = subprocess.run([str(staged / "cmd" / "git.exe"), "--version"],
                                capture_output=True, timeout=30)
        if result.returncode:
            raise GitError("Downloaded Git could not run.")
        if destination.exists():
            # Preserve an incomplete or older installation instead of deleting it.
            destination.rename(parent / ("git.previous-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")))
        staged.rename(destination)
    print("Portable Git installed.", flush=True)
    return str(destination / "cmd" / "git.exe")


def run_git(executable, root, *args, timeout=120):
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    try:
        result = subprocess.run([executable, *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GitError("Git operation timed out: " + args[0]) from exc
    if result.returncode:
        raise GitError((result.stderr + "\n" + result.stdout).strip() or "Git operation failed.")
    return result.stdout.strip()


def adopt_zip(root, executable, backup=False, origin=ORIGIN):
    """Attach a real Git checkout without erasing unrelated local files."""
    if (root / ".git").exists():
        raise GitError("This folder already contains Git metadata.")
    parent = root / ".update"
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        checkout = Path(temp) / "checkout"
        run_git(executable, root, "clone", "--branch", "main", "--single-branch", origin, str(checkout), timeout=180)
        revision = run_git(executable, checkout, "rev-parse", "HEAD")
        paths = run_git(executable, checkout, "ls-files", "-z").split("\0")
        changed, collisions = [], []
        for name in filter(None, paths):
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts or relative.parts[0].lower() in (".git", ".update", ".venv", ".native", ".firmware", ".backups"):
                raise GitError("Unexpected application path: " + name)
            src, dst = checkout / relative, root / relative
            if src.is_symlink() or not src.is_file():
                raise GitError("Unsupported tracked file: " + name)
            if any(p.is_symlink() or (p.exists() and not p.is_dir()) for p in dst.parents if p != root and root in p.parents):
                raise GitError("Conflicting local folder: " + name)
            if dst.is_symlink() or (dst.exists() and not dst.is_file()):
                raise GitError("Conflicting local path: " + name)
            if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
                changed.append((relative, src, dst))
                if dst.exists():
                    collisions.append((relative, dst))
        if collisions and not backup:
            return {"changed": False, "needs_backup": True, "revision": None,
                    "output": "This is a ZIP installation. Existing application files need updating:\n" +
                              "\n".join(str(p) for p, _ in collisions)}
        archive = None
        if collisions:
            archive = parent / ("zip-backup-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f") + ".zip")
            with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as z:
                for relative, dst in collisions:
                    z.write(dst, relative.as_posix())
        # Backups are complete before any application file is replaced.
        try:
            for relative, src, dst in changed:
                dst.parent.mkdir(parents=True, exist_ok=True)
                temp_file = dst.with_name(dst.name + ".espeditor-update-" + uuid.uuid4().hex)
                try:
                    shutil.copy2(src, temp_file)
                    os.replace(temp_file, dst)
                finally:
                    temp_file.unlink(missing_ok=True)
            (checkout / ".git").rename(root / ".git")
        except OSError as exc:
            raise GitError("ZIP conversion stopped: " + str(exc) +
                           (". Original changed files saved in " + str(archive) if archive else "")) from exc
        output = f"Converted ZIP installation to Git main at {revision[:8]}. Updated {len(changed)} files."
        if archive:
            output += "\nOriginal application files saved in " + str(archive)
        return {"changed": True, "revision": revision, "backup": str(archive) if archive else None,
                "output": output}


def main():
    parser = argparse.ArgumentParser(description="ESPeditor Git bootstrap")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bootstrap", action="store_true", help="Install Git and update an existing ESPeditor folder.")
    args = parser.parse_args()
    root = args.root.resolve()
    if not (root / "start.bat").is_file() or not (root / "espeditor.py").is_file():
        raise GitError("Choose your existing ESPeditor folder with --root.")
    executable = ensure_git(root)
    print("Git available: " + executable)
    if not args.bootstrap:
        return
    if not (root / ".git").exists():
        result = adopt_zip(root, executable)
        if result.get("needs_backup"):
            print(result["output"])
            if input("Back up these files and continue? [y/N] ").lower() != "y":
                return
            result = adopt_zip(root, executable, backup=True)
        print(result["output"])
    else:
        branch = run_git(executable, root, "branch", "--show-current")
        remote = run_git(executable, root, "remote", "get-url", "origin").lower().rstrip("/")
        if branch != "main" or remote not in (ORIGIN.lower(), ORIGIN.lower()[:-4],
                  "git@github.com:akitaattribute/espeditor.git", "git@github.com:akitaattribute/espeditor"):
            raise GitError("Expected the official ESPeditor main branch.")
        run_git(executable, root, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
        before = run_git(executable, root, "rev-parse", "HEAD")
        target = run_git(executable, root, "rev-parse", "origin/main")
        if before != target:
            run_git(executable, root, "merge-base", "--is-ancestor", before, target)
            dirty = run_git(executable, root, "status", "--porcelain", "--untracked-files=no")
            if dirty:
                print(dirty)
                if input("Save tracked edits in a Git stash and update? [y/N] ").lower() != "y":
                    return
                run_git(executable, root, "-c", "user.name=ESPeditor", "-c", "user.email=espeditor@localhost",
                        "stash", "push", "-m", "ESPeditor bootstrap backup")
            print(run_git(executable, root, "merge", "--ff-only", "--no-overwrite-ignore", target))
        else:
            print("ESPeditor is already up to date.")
    print("Run start.bat to open the updated editor.")


if __name__ == "__main__":
    try:
        main()
    except (GitError, OSError, ValueError, zipfile.BadZipFile) as exc:
        raise SystemExit("Error: " + str(exc))
