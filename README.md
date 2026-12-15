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
