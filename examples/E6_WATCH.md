# Waveshare 1.69-inch E6 digital watch (Rust)

**Target:** ESP32-S3-ePaper-1.69-ER2-EN (no battery), 400 × 400 Spectra 6,
dual-controller EPD, ESP32-S3R8, AXP2101 and PCF85063 RTC.

## Load, build and flash

1. Open **Advanced tools → Source code editor** in ESPeditor.
2. Click **Load E6 watch**. This loads `examples/e6_watch.rs` in Advanced
   Rust mode, selects the 1.69-inch E6 hardware profile and leaves
   **Experimental E6 HOLD** **off**.
3. Hold BOOT while powering on the E6 to enter ROM download mode. Do not click Detect ESP before flashing.
4. Build and flash. Alternatively, select **Waveshare 1.69 E6 Rust Watch** in the flow editor firmware dropdown and click Flash selected firmware. The E6 path builds first and attempts native USB reset first and falls back to no-reset ROM synchronization. The existing Native builder copies
   `native_project/assets/waveshare_e6_scene.bin` into its Cargo build
   directory automatically.

The display should show the original Waveshare 400 × 400 six-color image,
with a contrasting digital HH:MM panel centered on the circular display. The E6 needs
approximately 17 seconds for a normal full refresh.

## Background image provenance

`native_project/assets/waveshare_e6_scene.bin` is the byte-for-byte
conversion of Waveshare's 80,000-byte `Image6color` array from:

https://github.com/waveshareteam/ESP32-S3-ePaper-1.69-ER2/blob/main/examples/arduino/examples/04_ePaper_Test/ImageData.cpp

This preserves the 4-bit six-color palette {0,1,2,3,5,6}, two pixels per
byte, at 400 × 400 pixels. It is not decoded to RGB and re-quantized.
Waveshare's original license headers and attribution remain in upstream source.
Only the clock cutout is repainted; background pixels elsewhere are untouched
in the firmware's **host framebuffer**.

## Setting the time and power

The PCF85063 RTC is read over I2C (GPIO18 SDA, GPIO17 SCL).
If its oscillator-stop flag is set, the watch initializes it at 12:00.
While the watch is running:

- **KEY** (GPIO1): advance time by one minute per press.
- **BOOT** (GPIO0): advance by one hour per press.

The RTC is not synchronized with Internet time; set the time with buttons
before relying on it. A **no-battery** board loses its backed-up RTC clock if
its power source is removed. Keep USB power connected for a continuously
running clock; on a fresh power-up, set it again if the clock was lost.
PWR is managed by the AXP2101 and is not used for time editing.

The application keeps the MCU awake and checks the RTC every 250 ms, but
redraws only if HH:MM has changed. It does not update every 250 ms.

## Refresh modes

**Stock (default):** uses Waveshare's dual-chip initialization,
power-on / refresh / power-off sequence and 80 kB native image encoding.
The software updates only the 272 × 78 clock insert in memory, but
**the panel receives and refreshes the full frame**. The full refresh is
not shorter just because most pixels in RAM are unchanged.

**Experimental E6 HOLD (firmware dropdown experiment):** the 7.09-inch dual-chip Spectra 6
research reports that palette codes 4 and 7 are per-pixel HOLD codes. This
feature substitutes HOLD only for *unchanged* pixels in each subsequent
frame; changed pixels keep their true six-color values. The mode is not
proven on Waveshare's 1.69-inch E6 and **does not replace its stock
17-second waveforms with a faster custom LUT**. It may not hold the
unchanged background correctly. The firmware dropdown explicitly enables the code-4 experiment; the Advanced editor retains its explicit toggle. The first frame always uses real palette values.

Published research to adapt and measure before any faster-LUT claim:

- InkBoy: https://github.com/kuslota/InkBoy/blob/main/docs/how-it-works.md
- S6 waveform/partial research:
  https://github.com/jonasniesner/epaper-lut-research/blob/main/docs/partial-modes.md

Neither project validates a waveform for Waveshare's 1.69-inch dual-chip E6.
Optimized custom LUTs and controller-window support require physical tests.
Do not promise a sub-second or region-only display refresh from this example.

## Firmware restoration

Waveshare's original E6 factory demo remains available from the ESPeditor
Firmware catalog (choose the E6 board profile). Back up the device flash
before switching from the factory program if you want to retain its state.

## Standalone CI compilation

```bash
cp examples/e6_watch.rs native_project/src/main.rs
cd native_project
cargo +esp build --release
# Optional experiment:
cargo +esp build --release --features e6-experimental-hold
```

Both modes use the existing EspEditor ESP-HAL 1.3.0 Xtensa toolchain.

### Power and download mode

The factory green LED blinks during display refresh, not ROM download. The factory application can turn off main power through the AXP2101. Start flashing before waking the board; if necessary hold BOOT and briefly press and release PWR when the connection stage starts. Release BOOT after power-on. Do not hold PWR continuously. USB reset can interrupt running firmware but cannot power on an ESP whose PMIC has switched off its supply.

The startup sequence now mirrors the vendor white clear, two-second delay, and image presentation. Each SPI data byte has its own chip-select pulse, as in DEV_Config.cpp / EPD_1in69e.cpp. A conservative 1 us clock half-period avoids relying on Arduino GPIO overhead.

### Isolated update experiment
Enable Experimental E6 HOLD in the Advanced editor to test the stock waveform with unchanged pixels encoded as 4, now using the corrected per-byte SPI framing. A full refresh is forced after ten experimental updates or a failed refresh. Serial output separates framebuffer transfer duration from DRF BUSY duration. Do not interrupt DRF when the digits first appear: that is not a documented completion signal. The Advanced editor defaults to stock; the firmware dropdown explicitly enables the code-4 experiment.

### Research basis
Waveshare's Arduino EPD_1in69e.cpp uses DRF 12 00 for every image and documents no partial waveform. InkBoy docs/how-it-works.md uses an explicit no-drive state and a one-frame volatile LUT on SSD1681, not this controller. Spectra 6 research docs/format-s6.md section 7 identifies both 4 and 7 as hardwired holds on its 7.09-inch dual-chip sample, but not on all S6 controllers. This experiment tests code 4 with the known-good SPI framing; it does not shorten the stock LUT. If the background still flashes, obtain the exact controller register specification and read its active stock LUT before attempting a panel-specific volatile waveform. Do not copy SSD1681 commands or another panel's voltage settings.

### Hardware result: code 4 rejected
The 1.69-inch panel displayed black in unchanged areas with code 4 and still ran the full refresh. The dropdown now explicitly disables HOLD. Neither candidate code is qualified for this panel. Restore the complete image using stock palette values before further waveform work.

### Code 7 hardware trial
The watch dropdown now explicitly requests the Cargo HOLD feature, and the Rust driver honors it. The initial frame remains stock; subsequent changed pixels use their normal palette values and unchanged pixels use 7. Code 4 is rejected. This tests the factory waveform only; no LUT changes or shortened refresh are claimed.

### Code 7 hardware result
Code 7 produced dark blue on the unchanged background. Both code 4 and code 7 are rejected under the stock waveform. HOLD is disabled in firmware even if the feature is requested. Next step is controller-specific volatile LUT investigation, not another palette substitution.
