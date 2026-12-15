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


def vswhere(environment):
    roots = [environment.get("ProgramFiles(x86)"), environment.get("ProgramFiles"),
             environment.get("ProgramW6432")]
    candidates = [Path(p) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
                  for p in roots if p]
    found = shutil.which("vswhere.exe", path=environment.get("PATH", ""))
    if found:
        candidates.append(Path(found))
    return next((p for p in candidates if p.is_file()), None)


def installations(environment, require_cpp=True, buildtools_only=False):
    locator = vswhere(environment)
    if locator is None:
        return []
    args = [str(locator), "-all", "-products",
            "Microsoft.VisualStudio.Product.BuildTools" if buildtools_only else "*"]
    if require_cpp:
        args.extend(["-requires", COMPONENT])
    args.extend(["-sort", "-property", "installationPath"])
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
    script = root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not script.is_file():
        return None
    cmd = environment.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    # Explicit cmd quoting handles spaces in both the VS and temporary paths.
    with tempfile.TemporaryDirectory() as folder:
        wrapper = Path(folder) / "activate.cmd"
        wrapper.write_text('@echo off\r\ncall "' + str(script) +
                           '" >nul\r\nif errorlevel 1 exit /b 1\r\nset\r\n', encoding="utf-8")
        result = subprocess.run(f'"{cmd}" /d /s /c ""{wrapper}""',
                                executable=cmd, env=environment, capture_output=True,
                                encoding="oem", errors="replace", timeout=60)
    if result.returncode:
        return None
    updated = environment.copy()
    for line in result.stdout.splitlines():
        if "=" in line and not line.startswith("="):
            key, value = line.split("=", 1)
            updated[key.upper()] = value
    return updated if ready(updated) else None


def host_environment(environment):
    if os.name != "nt":
        return environment
    if ready(environment):
        return environment
    for root in installations(environment):
        try:
            result = activate(root, environment)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result is not None:
            return result
    raise MsvcError("Microsoft C++ Build Tools (x64) and Windows SDK not found. "
                    "Click Install Rust setup to install the missing build prerequisites.")


def install(environment):
    if os.name != "nt":
        return
    try:
        host_environment(environment)
        print("Existing Microsoft C++ Build Tools and Windows SDK reused.", flush=True)
        return
    except MsvcError:
        pass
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
