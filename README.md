# ESPeditor

Minimal Django + vanilla JavaScript editor for ESP32 MicroPython over USB serial.
Runs on the computer physically connected to the board. No database, Node.js, or CDN.

## Windows setup

Double-click `start.bat` in the repository folder. It creates the virtual
environment, installs dependencies on first run or when requirements change,
starts Django, and opens your browser. If Python is missing, it attempts to
install Python 3.12 through winget. No manual PowerShell commands are needed.

Select COM5 or your detected port. Close other programs using the port.

## Firmware

Click **Firmware** before connecting to MicroPython. Choose an official
firmware, optionally download it first, and click Flash firmware. The two
MicroPython octal-PSRAM releases support Python editing; the standard Waveshare
1.43/1.43-B factory image restores the original demo. Do not use that factory
image on a 1.43C. Custom ESP32-S3 .bin images are also supported with a configurable
offset. Catalog images use offset 0x0. Flashing replaces firmware and may erase
files. Back up important data; the generic MicroPython builds do not include the
Waveshare screen/touch drivers automatically. If automatic bootloader entry fails,
hold BOOT, tap RESET, release BOOT, refresh ports and retry at 115200 baud.

Flash output appears after completion; no live progress stream. Firmware files
are cached locally under .firmware. After flashing, refresh ports and connect
only if the installed firmware supports the MicroPython REPL.

## Features

- List USB serial ports, prefer COM5 when present, verify MicroPython.
- Browse folders, open UTF-8 files, create files and folders, save explicitly.
- Run the current editor buffer without saving it to the board.
- Execute MicroPython commands and display output; read a two-second raw serial sample.
- Ctrl+S, unsaved-change prompts, plain monospace editor.
- Local-only HTTP service, CSRF protection, serialized serial operations and timeouts.

Each mpremote request opens and closes the serial port; Connect verifies the device
but does not reserve the port. Filesystem and Run operations can interrupt a
running program and soft-reset the interpreter. Execute uses resume mode.
Run is limited to 30 seconds on the host; a timed-out device program might still
need to be interrupted or reset. Console output is returned after each operation,
not streamed live. Disconnect clears the UI, not the device firmware. Saving
replaces existing files; keep backups of important scripts. Maximum editable file
size is 128 KiB. Do not expose this service through a proxy or public interface;
it intentionally permits execution of code on the attached board.

## Tests

```powershell
.\.venv\Scripts\python.exe manage.py test tests
```

Tests mock serial communication and cover API routing, validation, CSRF and basic
file operations. Physical device testing requires your ESP32.


## Native Rust editor

Open Native Rust editor from the main page. On Windows x64, run setup_rust.bat
once to install the official ESP32-S3 Rust compiler and espflash. Click Check
toolchain afterward. Generate Rust needs no toolchain or device. Build compiles
the source for ESP32-S3; Build & flash rebuilds and flashes the ELF to the
selected port. The compiler and dependencies are cached in .native and Cargo.

The friendly language is a deliberately restricted Python syntax frontend,
not full Python. Integers are signed 32-bit and wrap; shifts mask their count;
conditions require bool; block locals do not escape the block; range supports
one or two arguments; print and sleep_ms are builtins. Unsupported syntax is
rejected with line numbers. Advanced Rust mode lets you edit the generated
bare-metal source. No emulator, AMOLED/touch driver, PSRAM allocator, or
arbitrary Cargo dependency editor is included yet. Native flashing replaces
the running firmware. The original MicroPython and firmware recovery features
remain separate.

Rust builds use a pinned esp-hal template, no Python interpreter. The first
build fetches crates and can take longer. Compiler output is returned when
the command finishes. Run the native compiler unit tests with
python manage.py test test_native. A successful host unit test does not verify
hardware behavior.
