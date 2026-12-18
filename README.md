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

Open **MicroPython / firmware recovery**, then click **Firmware** before connecting to MicroPython. Choose an official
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


## Automatic ESP port detection and board profiles

In the Flow editor, Native Rust editor, and MicroPython/firmware recovery page,
**Refresh ports** passively ranks COM devices using USB VID/description hints.
No port is opened during passive discovery. Use **Detect ESP** to actively probe
serial ports with `esptool read_mac`: this reads the boot ROM's ESP chip family
and unique MAC address without writing flash, but can reset running firmware.
Generic `USB Serial Device` and otherwise unidentified COM ports are also
probed, while obvious Bluetooth COM ports are skipped in the automatic scan.
When exactly one ESP32-S3 is confirmed, its COM port is selected automatically.
For multiple ESP boards, choose the intended port from the list.

The ROM can confirm **ESP32-S3**, not which Waveshare display is attached.
Choose **Board** and click **Remember board** once to associate the verified
ESP MAC address with that model. The mapping is stored in ignored
`.native/devices.json`, keyed by MAC rather than COM number, so a subsequent
Detect ESP recognizes the board after Windows assigns another COM number.
The **Auto** board choice resolves a previously remembered board when flashing;
unknown boards remain generic until explicitly confirmed. Flash operations
perform a fresh ROM check before selecting a board profile, and reject a
previously registered MAC paired with a different manually selected model.

Available profiles are generic ESP32-S3, Waveshare Touch AMOLED 1.43/1.43-B,
and Waveshare ESP32-S3-ePaper-1.69-ER2-EN (400×400 E6 Spectra 6, no battery).
The existing **virtual-pet renderer is AMOLED-only** and will not compile/flash
under the E6 profile. E6 native Rust currently supports generic ESP32-S3 code,
not the display, until an E6 driver and framebuffer/refresh path are built.
The firmware catalog includes Waveshare's official E6 factory demo recovery
binary (merged image at offset 0), as well as the original 1.43-inch demo.
Both factory images are board-restricted when using the updated UI.
Generic MicroPython firmware does not include a working Waveshare display driver.

Tests: `python manage.py test tests.test_device_detection`.

## Repository layout

Core application modules now live in `backend/`, browser-side device detection in
`static/`, hardware-specific Rust implementations in `hardware/`, and the
Django regression suite in `tests/`. The existing `templates/`, `examples/`,
and `native_project/` directories remain in place. The root keeps only the
launcher, Django entry points, setup scripts, dependency manifest and documentation.

On Windows the commands are unchanged: run `start.bat`, or run
`setup_rust.bat` to install the native toolchain. Existing runtime state
(`.native/`, `.firmware/`, `.backups/`, `.venv/`, `.update/`) stays at
the repository root. Run all tests using `python manage.py test tests`.

## Waveshare E6 six-color digital watch

ESPeditor now includes a native Rust watch example for the
**Waveshare ESP32-S3-ePaper-1.69-ER2-EN**. In Advanced tools →
Source code editor, click **Load E6 watch**, choose the E6 board and
Build & flash. This reuses the original Waveshare 400×400 image as a
packed 80 kB firmware asset and draws an HH:MM clock into a small
272×78 cutout, reading the PCF85063 RTC. KEY advances minutes and
BOOT advances hours (set the time on a no-battery board after
losing power). Only changed clock pixels are recomposed in RAM.

Stock display refresh remains a full-screen operation (about 17 s).
An optional **Experimental E6 HOLD** setting sends a per-pixel hold
code for unchanged pixels; it is **not validated on the 1.69 E6**
and does not install a faster waveform.

See [E6 watch guide](examples/E6_WATCH.md) for implementation details,
image origin, and setup instructions.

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
python manage.py test tests.test_native. A successful host unit test does not verify
hardware behavior.


## Visual flow workspace (default)

Run start.bat. The browser opens the flow workspace at /. It restores the last
saved browser draft or shows a working counter example. Drag nodes, edit their
labels and parameter JSON, and choose outgoing connections in the inspector.
Use the JSON tab to edit the entire flow and apply it back to the graph.
Save JSON exports a portable .espflow.json file; Open JSON imports it.
The example is also in examples/counter.espflow.json.

Version 1 uses nodes, directed edges with named ports, typed variables and
layout positions. Variables are initialized once. Start has one outgoing edge,
decisions require true and false edges, Stop has none, and other nodes have
one next edge. Cycles are supported; the loop marker is a labeled transition,
not a separate structured loop. Rust executes the actual graph using a state
machine. Moving a node never changes its execution. Expressions may be simple
restricted expressions or structured JSON literal/var/binary_op objects.
A custom Rust action has a descriptive label and actual Rust statements; it
cannot compile a description alone. Rust action code is trusted local source,
not sandboxed; review imported programs before building them. Variables in Rust
actions use v_NAME. The template provides delay and initialized peripherals.
No automatic display, audio, touch, ROM or emulator drivers are included;
custom actions can implement logic against the available Rust dependencies.
Generated Rust is derived from the JSON, never the source of truth.

Validation catches invalid references, duplicate outputs, unreachable nodes,
missing branches, bad types and unsupported expressions. Cargo performs further
Rust validation. Build and flash use the existing native Rust toolchain.
Run setup_rust.bat once if needed, then Check Rust setup in the UI. Flash
replaces firmware. Advanced Rust / Python-like and MicroPython / firmware
recovery remain accessible in the header. Run all tests with
python manage.py test tests.


### Firmware and toolchain controls

The default flow workspace now has a dedicated firmware dropdown with the
current flow (native Rust), downloadable MicroPython and Waveshare recovery
images, and a custom local binary. Select an entry and use Flash selected
firmware. Prebuilt binaries can be downloaded or flashed before Rust is
installed. Native Rust is compiled application firmware, not a generic
interpreter image. The factory recovery option requires confirmation of the
correct board variant.

Use Install Rust setup in the main toolbar to install Rustup, the ESP32-S3
toolchain and espflash directly from the browser. Setup runs locally on the
Windows computer, does not flash the board, reports progress in the output
panel, and enables native builds after successful installation. Existing
components are reused. setup_rust.bat remains an optional manual fallback.
Advanced source and MicroPython file editors are grouped under Advanced tools.


### Updating ESPeditor

Click **Update from Git** in the main header. The current commit is displayed
alongside the button. This fetches official origin/main and fast-forwards the
local main branch, downloading only the required Git objects and updating
changed tracked files. If tracked application files have been edited, the
button asks whether to save those edits in a Git stash before proceeding.
The stash is retained (not automatically reapplied). See git stash list and
git stash show to inspect it. Untracked and ignored files are not removed;
collisions stop the update. Local commits and other branches are not reset.
No git clean or reset --hard is used.

When launched through start.bat, the supervisor restarts Django, installs
changed Python requirements if needed, and the existing browser tab reloads
after the new server is ready. Browser drafts, .venv, .native, and .firmware
are preserved. If launched directly via manage.py, restart manually after
updating. The updater requires an existing Git clone with Git on PATH.


### Read from Device

The main toolbar includes Read from Device. Full backup uses esptool read_flash
0 ALL to read the detected flash without writing or erasing it. It may reset
the board. Backups are saved under .backups and offered as .bin downloads,
with size and SHA-256 shown. Flash security settings may prohibit readback.
A conventional unencrypted full backup can be restored to the same device
using Custom local .bin at offset 0x0; do not assume cross-device compatibility.
MicroPython source mode browses and downloads UTF-8 files through its serial REPL.

New flow builds embed checksummed JSON in their firmware. Readback scans for
valid embedded records and offers to export JSON or open the project. Old,
factory, Arduino, or arbitrary Rust firmware cannot be reconstructed into
original source or a flow. Multiple records may be present in flash, including
stale OTA images; the UI does not assume which is active. Source metadata
increases firmware size and is readable by anyone able to read the flash.


### Automatic Git installation

On Windows, start.bat automatically finds Git (including installations outside
PATH) or downloads a checksum-verified official MinGit distribution into
.update/git. No administrator access or global PATH modification is required.
Update from Git also installs Git on demand if it is absent. ZIP downloads
can be adopted into a real Git checkout: existing application files that
would be replaced are backed up to .update/zip-backup-*.zip after confirmation.
Unrelated local files and installed dependencies are untouched. Files absent
from the latest repository remain as untracked files rather than being deleted.

For older installations that cannot update yet, download backend/git_tools.py from
the repository and run it with --root pointing to your ESPeditor folder and
--bootstrap. It is a standalone Python script that installs Git and updates
the application before you next launch start.bat.


## Virtual pet prototype

Use Virtual pet example in the flow workspace or import
examples/virtual_pet.espflow.json. Select current flow and build/flash.
The example includes native display, button and touchscreen support for
the standard Waveshare ESP32-S3-Touch-AMOLED-1.43 / 1.43-B, not 1.43C.
Pin assignments follow the Waveshare factory example. Default SH8601;
select co5300 in the configuration node's Panel field if your panel is the CO5300 revision.
The CO5300 option uses the vendor's six-pixel column offset.
Set rotation to 0, 90, 180 or 270 to adjust orientation.

Select the Pet configuration node in the flow editor: segments (default 5), segment_ms (5000),
blank_ms (5000), blink_ms (500), rim_px (8), gap_px (4). Segment angle is
360 / segments. Radial thickness stays constant regardless of count.
Each segment lasts segment_ms; an entire rotation lasts segments *
segment_ms, plus the separate blank period. The event worsens mood once
at the end of the active rotation unless a successful comfort interaction
protected that boundary. Touch and the programmable button share one
comfort allowance per cycle; a press during the blank phase counts toward
the following rotation. Successful comfort raises mood immediately, skips
the next scheduled decrease, and permits another successful interaction
after that boundary. The visual rim continues without resetting. Text faces are drawn using a
small fixed glyph font; no pet image assets are needed. Color is green
for the rim and white for the face against black. The first version
redraws only on visible state changes using 8-row QSPI DMA strips.

The native Rust example is based on the current esp-hal 1.3.0 API and
requires a compatible recent Xtensa Rust toolchain. Hardware testing
is required to confirm display, timing and touch on the physical board.


### Existing Rust installations

Check Rust setup now checks Rustup, the ESP32-specific compiler, Cargo and
ESPflash separately, resolves absolute executable paths using the current
environment and freshly read Windows registry PATH, and reuses existing
components. Install Rust setup is idempotent and skips a complete installation.
The status panel identifies missing components rather than assuming all of
Rust is absent. Standard desktop Rust alone is not the ESP32 Xtensa toolchain.


Pet configuration is a single declarative node with labeled numeric and dropdown fields. It does not require execution edges. Older projects with program.pet are migrated on load or compilation. Settings are stored in the node's data object and included in exported and embedded flow JSON.


Build and flash operations now report live subprocess output in the console, including Cargo downloads/compilation, ESPflash/esptool output, elapsed time and time since last output. The console is resizable and its contents can be copied. Stages are derived from the actual tool output; the UI does not fabricate build completion percentages. The current HTTP operation remains active until the command exits.


### Windows C++ host build prerequisites

Rust's Windows MSVC host must compile build scripts and procedural macros even
when targeting the ESP32. ESPeditor now checks the actual C++ compiler/linker
and Windows SDK libraries, discovers Visual Studio installations with vswhere,
and activates vcvars64 for Cargo. Install Rust setup installs missing C++
Build Tools via Microsoft's official Visual Studio 2022 bootstrapper, reusing
existing tools when possible. Installation may require administrator approval,
several GB of disk space and a restart. No full Visual Studio IDE is required.

Windows toolchain discovery normalizes environment-variable names, checks registered Visual Studio installations and conventional installation directories, and reports activation diagnostics instead of treating all detection errors as missing installations. The Windows CI test checks the real host linker with a small Rust executable.

After native flashing, ESPeditor samples runtime serial output without treating a missing console as a flash failure. The pet firmware logs display reset, QSPI setup, panel sleep-out, brightness, touch acknowledgement, initial rendering and periodic game heartbeats. Panel controller selection remains explicit; if startup succeeds but the display stays blank, verify SH8601 versus CO5300 in the configuration node.

The virtual pet now probes the panel ID three times at 1 MHz, before display initialization. A repeated 0x86 selects SH8601; repeated 0xff follows Waveshare's CO5300 selection rule (all-high is not proof of a connected panel). Existing sh8601/co5300 values remain fallback preferences when the probe is inconclusive; auto uses the vendor CO5300 fallback. Force options bypass automatic selection. Startup logs include register values and a full-screen red, green, blue, white and black test (five 200 ms slots, including transfer time, targeting one second total) before game rendering. The diagnostic does not assert that a successful SPI transfer means the panel displayed it.


### Display transport reference implementations

The display bus now drives GPIO9 chip select in software, uses separate command/address phases, and uses the CO5300 RAMWR + RAMWRC pixel sequence and complete CO5300 initialization based on the 1.43-inch hardware-tested [capsule-radar](https://github.com/socquique/capsule-radar) implementation and the Rust [waveshare-watch-rs](https://github.com/infinition/waveshare-watch-rs) project. SH8601 retains its own initialization and pixel-write path, informed by [sh8601-rs](https://github.com/theembeddedrustacean/sh8601-rs). As in Waveshare's factory firmware, inconclusive ID reads now select CO5300 unless an explicit force option is used. Existing sh8601/co5300 values are non-forcing legacy preferences. Pixel clock is 40 MHz, as in the 1.43-inch vendor examples; the one-second color test is retained. Physical display operation still needs verification.

### Virtual pet face models

In the Pet configuration node, **Face mode** selects `low_poly` (original 3D head, default), `low_poly_dog` (floppy-eared puppy with a projecting muzzle and mood-dependent expression), or `classic` (original text face). Both 3D models rotate with horizontal and vertical touchscreen drags. Apply the configuration and rebuild/flash to switch models. The dog uses the same bounded strip-local depth renderer and does not require an external model file.

The `stretch_face` option adds a fixed-view, elastic green dinosaur 3D head with a rounded muzzle, crest, sculpted jaw, detailed eyes and mood-dependent mouth. Grab the snout, cheek, or another part of the face and drag to stretch nearby mesh vertices; release to spring back. The head never rotates in this mode, and it uses a slightly larger central rendering region to accommodate deformation. Other pet modes and game rules are unchanged.

### On-device face selection

Hold the physical GPIO0 button for 3 seconds: the first second is hidden, then a blue inner ring fills clockwise over 2 seconds. Release and swipe horizontally in the face's normal orientation (right = next, left = previous) to cycle classic, head, dog and dinosaur. Rotation/stretch and comfort touches are disabled during selection and during the button hold. Tap the open padlock below the face, or hold the physical button again for 3 seconds (1 second hidden, 2 seconds retracting the blue ring), to return to normal interaction. Releasing a hold early cancels that transition. The selected face is kept in RAM until restart; the editor configuration remains the startup choice. The satisfaction timer is not reset. Short physical presses comfort on release so they are distinct from long holds.

All face modes share the same logical upright orientation. The classic emoticon is rotated so its two eyes sit above its mouth. The battery and both input indicators are inset from the selection ring and remain outside the largest face redraw region.

The pet renderer now uses single-owner static workspaces for its main display strip, projected mesh, head color buffer and depth strip. The mesh is rebuilt in place. Startup serial diagnostics distinguish background transfer, mesh construction, rasterization, and the first runtime heartbeat; the post-flash console samples for six seconds. A successful flash alone does not verify runtime health.

Runtime protection: touch transactions have an 8 ms software timeout and a finite bus timeout; battery ADC conversion polling is bounded to 8 ms per sample batch. A 5-second TIMG0 watchdog is fed only after a completed rendering pass, and restarts the device if a peripheral stalls indefinitely. Serial output includes boot reset reason, I2C/ADC error counts, and render duration. The watchdog is recovery, not proof that a particular peripheral caused a freeze.

### Optional firmware diagnostics

The **Firmware diagnostics** checkbox next to the native flash controls is unchecked by default. When enabled, native builds use Cargo's `pet-diagnostics` feature and flashing captures six seconds of serial output. When unchecked, built-in pet diagnostic printing is compiled out and automatic serial capture is skipped. User-authored Print/log nodes, the panic handler, peripheral timeouts, and the watchdog are unchanged. The setting also applies to Build, and does not modify saved flow JSON. Direct Cargo builds can use `--features pet-diagnostics` to enable the same diagnostics.
