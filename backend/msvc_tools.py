"""Discover, activate and install the Windows host C++ toolchain for Rust."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

WORKLOAD = "Microsoft.VisualStudio.Workload.VCTools"
COMPONENT = "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
BOOTSTRAPPER = "https://aka.ms/vs/17/release/vs_BuildTools.exe"


class MsvcError(Exception):
    pass


def normalize(environment):
    # os.environ on Windows exposes uppercase keys, and dict.get is
    # case-sensitive after copying it. Normalize at every discovery boundary.
    return {key.upper(): value for key, value in environment.items()}


def program_roots(environment):
    env = normalize(environment)
    roots = [env.get("PROGRAMFILES(X86)"), env.get("PROGRAMFILES"),
             env.get("PROGRAMW6432")]
    if os.name == "nt":
        drive = env.get("SYSTEMDRIVE", "C:")
        roots.extend([drive + r"\Program Files (x86)", drive + r"\Program Files"])
    return list(dict.fromkeys(Path(p) for p in roots if p))


def vswhere(environment):
    environment = normalize(environment)
    roots = program_roots(environment)
    candidates = [Path(p) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
                  for p in roots if p]
    found = shutil.which("vswhere.exe", path=environment.get("PATH", ""))
    if found:
        candidates.append(Path(found))
    return next((p for p in candidates if p.is_file()), None)


def installations(environment, require_cpp=True, buildtools_only=False):
    environment = normalize(environment)
    locator = vswhere(environment)
    if locator is None:
        return []
    args = [str(locator), "-all", "-products",
            "Microsoft.VisualStudio.Product.BuildTools" if buildtools_only else "*"]
    if require_cpp:
        args.extend(["-requires", COMPONENT])
    args.extend(["-sort", "-utf8", "-property", "installationPath"])
    result = subprocess.run(args, env=environment, capture_output=True,
                            encoding="utf-8", errors="replace", timeout=20)
    if result.returncode:
        return []
    return [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]


def ready(environment):
    # Merely finding link.exe is insufficient (Git also ships a link utility).
    # Ensure the actual MSVC tools and the Windows SDK libraries are present.
    environment = {key.upper(): value for key, value in environment.items()}
    vc = environment.get("VCTOOLSINSTALLDIR")
    if not vc:
        return False
    binpath = Path(vc) / "bin" / "Hostx64" / "x64"
    if not all((binpath / name).is_file() for name in ("link.exe", "cl.exe")):
        return False
    libs = [Path(p) for p in environment.get("LIB", "").split(os.pathsep) if p]
    return all(any((p / name).is_file() for p in libs)
               for name in ("kernel32.lib", "libcmt.lib", "ucrt.lib"))


def activate(root, environment):
    environment = normalize(environment)
    script = root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not script.is_file():
        raise MsvcError("Missing activation script: " + str(script))
    cmd = environment.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    # Run the vendor script from its own directory. Avoid nested quotes
    # around temporary paths and preserve the actual failure diagnostics.
    result = subprocess.run([cmd, "/d", "/c", "call vcvars64.bat >nul && set"],
                            cwd=script.parent, env=environment, capture_output=True,
                            encoding="oem", errors="replace", timeout=90)
    if result.returncode:
        raise MsvcError(f"vcvars64.bat exited {result.returncode}: {result.stderr.strip()[-1500:]}")
    updated = environment.copy()
    for line in result.stdout.splitlines():
        if "=" in line and not line.startswith("="):
            key, value = line.split("=", 1)
            updated[key.upper()] = value
    if not ready(updated):
        vc = updated.get("VCTOOLSINSTALLDIR", "")
        libs = [Path(p) for p in updated.get("LIB", "").split(os.pathsep) if p]
        missing = [name for name in ("kernel32.lib", "libcmt.lib", "ucrt.lib")
                   if not any((p / name).is_file() for p in libs)]
        raise MsvcError("Activation completed but toolchain files are missing; "
                        f"VCToolsInstallDir={vc or '(unset)'}; missing libraries={missing}")
    return updated


def discover(environment):
    environment = normalize(environment)
    roots = installations(environment)
    # Try registered instances even if their component metadata is incomplete.
    roots.extend(installations(environment, require_cpp=False))
    # Also discover conventional locations when vswhere isn't available.
    for parent in program_roots(environment):
        base = parent / "Microsoft Visual Studio"
        if base.is_dir():
            for version in sorted(base.iterdir(), reverse=True):
                if version.is_dir():
                    for edition in version.iterdir():
                        if (edition / "VC" / "Auxiliary" / "Build" / "vcvars64.bat").is_file():
                            roots.append(edition)
    return list(dict.fromkeys(roots))


def host_environment(environment):
    if os.name != "nt":
        return environment
    environment = normalize(environment)
    if ready(environment):
        return environment
    diagnostics = []
    roots = discover(environment)
    for root in roots:
        try:
            result = activate(root, environment)
            return result
        except (MsvcError, OSError, subprocess.TimeoutExpired) as exc:
            diagnostics.append(f"{root}: {exc}")
    locator = vswhere(environment)
    detail = "\n".join(diagnostics) if diagnostics else "No Visual Studio installation directories found."
    raise MsvcError("Microsoft C++ Build Tools could not be activated.\n"
                    f"vswhere: {locator or 'not found'}\n{detail}")


def linker_path(environment):
    env = normalize(environment)
    return Path(env["VCTOOLSINSTALLDIR"]) / "bin" / "Hostx64" / "x64" / "link.exe"


def install(environment):
    if os.name != "nt":
        return
    try:
        host_environment(environment)
        print("Existing Microsoft C++ Build Tools and Windows SDK reused.", flush=True)
        return
    except MsvcError as exc:
        print("Existing installation check: " + str(exc), flush=True)
    environment = normalize(environment)
    existing = installations(environment, require_cpp=False, buildtools_only=True)
    print("Downloading official Visual Studio 2022 Build Tools installer...", flush=True)
    with tempfile.TemporaryDirectory() as directory:
        installer = Path(directory) / "vs_BuildTools.exe"
        request = urllib.request.Request(BOOTSTRAPPER, headers={"User-Agent":"ESPeditor"})
        with urllib.request.urlopen(request, timeout=60) as source, installer.open("wb") as target:
            shutil.copyfileobj(source, target)
        args = [str(installer)]
        if existing:
            args.extend(["modify", "--installPath", str(existing[0])])
        args.extend(["--add", WORKLOAD, "--includeRecommended", "--passive",
                     "--wait", "--norestart"])
        print("Installing C++ compiler, linker and Windows SDK. Approve the Windows "
              "administrator prompt if shown. The installer may download several GB.", flush=True)
        result = subprocess.run(args, env=environment)
        if result.returncode not in (0, 3010, 1641):
            raise MsvcError(f"Visual Studio Build Tools installer failed (exit {result.returncode}). "
                            "Open Visual Studio Installer and add the C++ build tools workload.")
        if result.returncode in (3010, 1641):
            print("The installer reports a restart may be required.", flush=True)
    host_environment(environment)
    print("Microsoft C++ Build Tools and Windows SDK ready.", flush=True)


if __name__ == "__main__":
    try:
        install(os.environ.copy())
    except (MsvcError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit("Error: " + str(exc))
