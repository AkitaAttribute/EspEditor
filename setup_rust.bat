@echo off
setlocal
cd /d "%~dp0"
if not defined CARGO_HOME set "CARGO_HOME=%USERPROFILE%\.cargo"
set "PATH=%CARGO_HOME%\bin;%CD%\.native\tools;%PATH%"
if not exist ".native\tools" mkdir ".native\tools"
if exist ".venv\Scripts\python.exe" goto msvc_venv
py -3 -m backend.msvc_tools
if errorlevel 1 goto failed
goto msvc_done
:msvc_venv
".venv\Scripts\python.exe" -m backend.msvc_tools
if errorlevel 1 goto failed
:msvc_done
where rustup >nul 2>&1
if not errorlevel 1 goto tools
echo Installing Rustup from official Rust distribution...
powershell -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest 'https://static.rust-lang.org/rustup/dist/x86_64-pc-windows-msvc/rustup-init.exe' -OutFile '.native\tools\rustup-init.exe'"
if errorlevel 1 goto failed
".native\tools\rustup-init.exe" -y --profile minimal --default-toolchain stable --no-modify-path
if errorlevel 1 goto failed
where rustup >nul 2>&1
if errorlevel 1 goto failed
:tools
rustup run esp rustc --version >nul 2>&1
if not errorlevel 1 goto flasher
where espup >nul 2>&1
if not errorlevel 1 goto compiler
echo Downloading Espressif toolchain installer...
powershell -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest 'https://github.com/esp-rs/espup/releases/latest/download/espup-x86_64-pc-windows-msvc.exe' -OutFile '.native\tools\espup.exe'"
if errorlevel 1 goto failed
:compiler
rustup run esp rustc --version >nul 2>&1
if not errorlevel 1 goto flasher
echo Installing ESP32-S3 compiler...
espup install --targets esp32s3
if errorlevel 1 goto failed
:flasher
where espflash >nul 2>&1
if not errorlevel 1 goto done
echo Downloading ESP32 flasher...
powershell -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $r=Invoke-RestMethod 'https://api.github.com/repos/esp-rs/espflash/releases/latest'; $a=$r.assets | Where-Object {$_.name -eq 'espflash-x86_64-pc-windows-msvc.zip'} | Select-Object -First 1; if(!$a){throw 'Windows espflash asset not found'}; Invoke-WebRequest $a.browser_download_url -OutFile '.native\tools\espflash.zip'; Expand-Archive '.native\tools\espflash.zip' '.native\tools' -Force; Remove-Item '.native\tools\espflash.zip'"
if errorlevel 1 goto failed
:done
rustup run esp rustc --version
if errorlevel 1 goto failed
espflash --version
if errorlevel 1 goto failed
echo Rust toolchain ready.
if /i not "%~1"=="--noninteractive" pause
exit /b 0
:failed
echo Rust setup failed. See output above. Windows x64 and internet access are required.
if /i not "%~1"=="--noninteractive" pause
exit /b 1
