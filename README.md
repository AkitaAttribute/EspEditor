# ESPeditor

Minimal Django + vanilla JavaScript editor for ESP32 MicroPython over USB serial.
Runs on the computer physically connected to the board. No database, Node.js, or CDN.

## Windows setup

Install Python 3.10+ and Git, then in PowerShell:

```powershell
git clone https://github.com/AkitaAttribute/EspEditor.git
cd EspEditor
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --noreload
```

Open http://127.0.0.1:8000, select COM5 (or the detected port), and click Connect.
Close Thonny, Arduino serial monitor, and other programs that have the port open.

## Firmware

The board must already run MicroPython with a serial REPL accessible over USB.
The stock Waveshare AMOLED demo is not necessarily MicroPython. A COM port does not
prove MicroPython is installed. If Connect fails, try Read serial or check with
`python -m mpremote connect COM5 exec "import sys; print(sys.implementation)"`
using the virtual environment's Python.

See https://micropython.org/download/ESP32_GENERIC_S3/ and the documentation for
your exact Waveshare board. Back up factory firmware before changing it and verify
flash/PSRAM configuration. Generic MicroPython does not include the Waveshare
display/touch drivers automatically. ESPeditor never flashes firmware.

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
