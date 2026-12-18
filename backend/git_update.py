"""Update only the official main branch; preserve local work."""
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend.git_tools import find_git, ensure_git, adopt_zip, GitError

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

ROOT = Path(__file__).resolve().parent.parent
INSTANCE = uuid.uuid4().hex
RESTART_TOKEN = os.environ.get("ESPEDITOR_RESTART_TOKEN", "")
RESTART_FILE = ROOT / ".update" / "restart.json"
ORIGINS = {
    "https://github.com/akitaattribute/espeditor",
    "https://github.com/akitaattribute/espeditor.git",
    "git@github.com:akitaattribute/espeditor.git",
    "git@github.com:akitaattribute/espeditor",
    "ssh://git@github.com/akitaattribute/espeditor.git",
    "ssh://git@github.com/akitaattribute/espeditor",
}


class UpdateError(Exception):
    pass


def git(root, *args, timeout=90):
    executable = find_git(root)
    if not executable:
        raise UpdateError("Git is unavailable. Click Update from Git to install it automatically.")
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    try:
        result = subprocess.run([executable, *args], cwd=root, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("Git operation timed out: " + args[0]) from exc
    if result.returncode:
        raise UpdateError((result.stderr + "\n" + result.stdout).strip() or
                          "Git operation failed: " + args[0])
    return result.stdout.strip()


def inspect_repo(root, verify_origin=True):
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise UpdateError("ESPeditor must be its own Git clone.")
    branch = git(root, "branch", "--show-current")
    if branch != "main":
        raise UpdateError("Switch to the main branch before updating. Your current branch is preserved.")
    if verify_origin and git(root, "remote", "get-url", "origin").lower().rstrip("/") not in ORIGINS:
        raise UpdateError("The origin remote is not the official ESPeditor repository.")
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        path = Path(git(root, "rev-parse", "--git-path", name))
        if not path.is_absolute():
            path = root / path
        if path.exists():
            raise UpdateError("Finish or abort the existing Git operation before updating.")
    return git(root, "rev-parse", "HEAD")


def update_repo(root, backup=False, verify_origin=True):
    executable = ensure_git(root)
    if not (root / '.git').exists():
        return adopt_zip(root, executable, backup=backup)
    before = inspect_repo(root, verify_origin)
    git(root, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    target = git(root, "rev-parse", "refs/remotes/origin/main")
    if before == target:
        return {"changed": False, "revision": before, "output": "ESPeditor is already up to date."}
    # Never reset a branch with local commits or rewritten upstream history.
    try:
        git(root, "merge-base", "--is-ancestor", before, target)
    except UpdateError as exc:
        raise UpdateError("Local main contains commits not in the remote main branch. No files were changed. Resolve the history manually.") from exc
    dirty = git(root, "status", "--porcelain=v1", "--untracked-files=no")
    if dirty and not backup:
        return {"changed": False, "needs_backup": True, "revision": before,
                "output": "Local tracked files have changes:\n" + dirty}
    saved = None
    if dirty:
        label = "ESPeditor updater backup " + datetime.now(timezone.utc).isoformat()
        git(root, "-c", "user.name=ESPeditor", "-c", "user.email=espeditor@localhost", "stash", "push", "--message", label)
        saved = git(root, "rev-parse", "refs/stash")
        if git(root, "status", "--porcelain=v1", "--untracked-files=no"):
            raise UpdateError("Some tracked files remain modified; update stopped. Backup stash: " + saved)
    try:
        # Refuse to overwrite both ordinary and ignored untracked files.
        # No reset --hard, clean, forced checkout, or stash pop.
        result = git(root, "merge", "--ff-only", "--no-overwrite-ignore", target)
    except UpdateError as exc:
        message = str(exc)
        if saved:
            message += "\nTracked changes remain saved in Git stash " + saved + "."
        raise UpdateError(message) from exc
    after = git(root, "rev-parse", "HEAD")
    changed_files = git(root, "diff", "--name-status", before, after)
    output = f"Updated {before[:8]} → {after[:8]}.\n{changed_files}\n{result}"
    if saved:
        output += "\nLocal tracked edits saved in Git stash " + saved + " (not reapplied)."
    return {"changed": True, "revision": after, "backup": saved, "output": output}


@require_GET
def info(request):
    try:
        revision = git(ROOT, "rev-parse", "HEAD", timeout=5)
    except (UpdateError, OSError):
        revision = None
    return JsonResponse({"instance": INSTANCE, "revision": revision,
                         "automatic_restart": bool(RESTART_TOKEN)})


@require_POST
def update(request):
    from espeditor import LOCK
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "A device operation or setup is already running."}, status=409)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        result = update_repo(ROOT, backup=data.get("backup") is True)
        result["instance"] = INSTANCE
        result["restart"] = False
        if result["changed"] and RESTART_TOKEN:
            try:
                RESTART_FILE.parent.mkdir(exist_ok=True)
                tmp = RESTART_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"token": RESTART_TOKEN,
                                          "revision": result["revision"]}), encoding="utf-8")
                tmp.replace(RESTART_FILE)
                result["restart"] = True
            except OSError as exc:
                result["output"] += "\nAutomatic restart could not be requested: " + str(exc)
        if result["changed"] and not result["restart"]:
            result["output"] += "\nRestart ESPeditor to load the new version."
        return JsonResponse(result)
    except (UpdateError, GitError, OSError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    finally:
        LOCK.release()
