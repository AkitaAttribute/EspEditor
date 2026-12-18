#![no_std]
#![no_main]

// WAVESHARE_E6_WATCH_V1 — Waveshare ESP32-S3-ePaper-1.69-ER2(-EN) watch.
// Source asset: Waveshare's Image6color[80000] from 04_ePaper_Test/ImageData.cpp.
// GPIO, dual-controller command sequence and AXP2101 power rails are derived
// from the same Waveshare example (not from the 1.43-inch AMOLED firmware).
// PCF85063 RTC at I2C address 0x51; KEY and BOOT set hours/minutes.
// First frame uses stock refresh; subsequent frames can use experimental HOLD.

use esp_backtrace as _;
use esp_hal::{
    delay::Delay,
    gpio::{Flex, Input, InputConfig, Level, Output, OutputConfig, Pull},
    i2c::master::{Config as I2cConfig, I2c},
    time::{Instant, Rate},
};
use esp_println::println;
use static_cell::ConstStaticCell;

esp_bootloader_esp_idf::esp_app_desc!();

const W: usize = 400;
const H: usize = 400;
const FRAME_BYTES: usize = W * H / 2;
const BG: &[u8; FRAME_BYTES] = include_bytes!("../assets/waveshare_e6_scene.bin");
const CLOCK_X: usize = (W - CLOCK_W) / 2;
const CLOCK_Y: usize = (H - CLOCK_H) / 2;
const CLOCK_W: usize = 272;
const CLOCK_H: usize = 78;

// The 7.09-inch dual-chip S6 has documented per-pixel HOLD code 7.
// Codes 4 and 7 are candidates; compatibility with this 1.69-inch panel
// remains unverified. The corrected stock driver has been tested on hardware.
const EXPERIMENTAL_HOLD: bool = cfg!(feature = "e6-experimental-hold");
// Alternate hardwired HOLD candidate reported on dual-chip S6 (7.09in).
const HOLD_NIBBLE: u8 = 4;
const PARTIAL_BUDGET: u8 = 10;

static FRAME: ConstStaticCell<[u8; FRAME_BYTES]> = ConstStaticCell::new([0; FRAME_BYTES]);
static PRIOR: ConstStaticCell<[u8; FRAME_BYTES]> = ConstStaticCell::new([0; FRAME_BYTES]);

fn ms() -> u64 { Instant::now().duration_since_epoch().as_millis() }

#[derive(Clone, Copy, PartialEq, Eq)]
struct Time { h: u8, m: u8 }

fn bcd(v: u8) -> u8 { (v / 10) * 16 + v % 10 }
fn unbcd(v: u8) -> Option<u8> {
    if v & 0x0f > 9 || v >> 4 > 9 { None } else { Some((v >> 4) * 10 + (v & 0xf)) }
}

fn rtc_read(i2c: &mut I2c<'static, esp_hal::Blocking>) -> Option<Time> {
    let mut buf = [0u8; 3];
    i2c.write_read(0x51, &[0x04], &mut buf).ok()?;
    if buf[0] & 0x80 != 0 { return None; } // Oscillator-stop flag.
    let m = unbcd(buf[1] & 0x7f)?;
    let h = unbcd(buf[2] & 0x3f)?;
    if h < 24 && m < 60 { Some(Time { h, m }) } else { None }
}

fn rtc_write(i2c: &mut I2c<'static, esp_hal::Blocking>, t: Time) -> bool {
    // Ensure the oscillator is running in 24-hour mode; reset seconds to zero.
    i2c.write(0x51, &[0x00, 0x00]).is_ok()
        && i2c.write(0x51, &[0x04, 0, bcd(t.m), bcd(t.h)]).is_ok()
}

fn pmic_reg(i2c: &mut I2c<'static, esp_hal::Blocking>, reg: u8) -> Result<u8, ()> {
    let mut value = [0u8];
    i2c.write_read(0x34, &[reg], &mut value).map_err(|_| ())?;
    Ok(value[0])
}
fn pmic_update(i2c: &mut I2c<'static, esp_hal::Blocking>, reg: u8, mask: u8, bits: u8)
    -> Result<(), ()> {
    let old = pmic_reg(i2c, reg)?;
    i2c.write(0x34, &[reg, (old & !mask) | (bits & mask)]).map_err(|_| ())
}
fn power_epaper(i2c: &mut I2c<'static, esp_hal::Blocking>) -> Result<(), ()> {
    // AXP2101 ALDO2 -> 3.3 V, exactly as the Waveshare reference.
    pmic_update(i2c, 0x93, 0x1f, 28)?;
    pmic_update(i2c, 0x90, 0x02, 0x02)
}

struct E6 {
    clk: Output<'static>,
    io: Flex<'static>,
    cs0: Output<'static>,
    cs1: Output<'static>,
    dc: Output<'static>,
    reset: Output<'static>,
    busy: Input<'static>,
    ms: Output<'static>,
    delay: Delay,
}
impl E6 {
    fn new(p: esp_hal::peripherals::Peripherals) -> (Self, I2c<'static, esp_hal::Blocking>, Input<'static>, Input<'static>) {
        let i2c = I2c::new(p.I2C0, I2cConfig::default().with_frequency(Rate::from_khz(100)))
            .unwrap().with_sda(p.GPIO18).with_scl(p.GPIO17);
        let mut io = Flex::new(p.GPIO12);
        io.apply_output_config(&OutputConfig::default());
        io.apply_input_config(&InputConfig::default());
        io.set_input_enable(true);
        io.set_low();
        io.set_output_enable(true);
        let e6 = Self {
            clk: Output::new(p.GPIO11, Level::Low, OutputConfig::default()),
            io,
            cs0: Output::new(p.GPIO9, Level::High, OutputConfig::default()),
            cs1: Output::new(p.GPIO10, Level::High, OutputConfig::default()),
            dc: Output::new(p.GPIO8, Level::Low, OutputConfig::default()),
            reset: Output::new(p.GPIO7, Level::High, OutputConfig::default()),
            busy: Input::new(p.GPIO6, InputConfig::default().with_pull(Pull::Up)),
            ms: Output::new(p.GPIO13, Level::Low, OutputConfig::default()),
            delay: Delay::new(),
        };
        let key = Input::new(p.GPIO1, InputConfig::default().with_pull(Pull::Up));
        let boot = Input::new(p.GPIO0, InputConfig::default().with_pull(Pull::Up));
        (e6, i2c, key, boot)
    }
    #[inline(always)]
    fn write_byte(&mut self, byte: u8) {
        for bit in (0..8).rev() {
            self.io.set_level(if byte & (1 << bit) != 0 { Level::High } else { Level::Low });
            self.delay.delay_micros(1);
            self.clk.set_high();
            self.delay.delay_micros(1);
            self.clk.set_low();
        }
    }
    fn select(&mut self, chips: u8) {
        if chips & 1 != 0 { self.cs0.set_low() }
        if chips & 2 != 0 { self.cs1.set_low() }
    }
    fn deselect(&mut self) { self.cs0.set_high(); self.cs1.set_high(); }
    fn cmd(&mut self, chips: u8, cmd: u8, payload: &[u8]) {
        self.dc.set_low();
        self.select(chips);
        self.write_byte(cmd);
        self.deselect();
        if !payload.is_empty() { self.data(chips, payload); }
    }
    fn data(&mut self, chips: u8, bytes: &[u8]) {
        self.dc.set_high();
        for &byte in bytes {
            self.select(chips);
            self.write_byte(byte);
            self.deselect();
        }
    }
    fn read_byte(&mut self, chips: u8) -> u8 {
        self.io.set_output_enable(false);
        self.dc.set_high();
        self.select(chips);
        let mut value = 0;
        for _ in 0..8 {
            value = (value << 1) | u8::from(self.io.is_high());
            self.clk.set_high();
            self.clk.set_low();
        }
        self.deselect();
        self.io.set_output_enable(true);
        value
    }
    fn wait_ready(&mut self) -> Result<(), &'static str> {
        let start = ms();
        while self.busy.is_low() {
            if ms().saturating_sub(start) > 65_000 { return Err("e-paper BUSY timeout"); }
            self.delay.delay_millis(10);
        }
        self.delay.delay_millis(10);
        Ok(())
    }
    fn do_reset(&mut self) {
        self.reset.set_high(); self.delay.delay_millis(30);
        self.reset.set_low(); self.delay.delay_millis(30);
        self.reset.set_high(); self.delay.delay_millis(10);
    }
    fn initialize(&mut self, i2c: &mut I2c<'static, esp_hal::Blocking>) -> Result<(), &'static str> {
        power_epaper(i2c).map_err(|_| "AXP2101 ALDO2 power failed")?;
        self.delay.delay_millis(100);
        self.do_reset(); self.wait_ready()?;
        self.ms.set_high(); self.do_reset(); self.ms.set_low(); self.wait_ready()?;
        self.cmd(3, 0x00, &[0x0f, 0x69]);

        self.cmd(1, 0x40, &[]);
        self.delay.delay_millis(100);
        self.wait_ready()?;
        let temperature = self.read_byte(1);
        let _fraction = self.read_byte(1);
        self.ms.set_high();
        self.cmd(3, 0x00, &[0x0f, 0x69]);
        self.cmd(3, 0x01, &[0x00]);
        self.cmd(3, 0xe0, &[0x03]);
        self.cmd(3, 0xe5, &[temperature]);
        self.wait_ready()?;
        self.cmd(3, 0x04, &[]); self.wait_ready()?; self.delay.delay_millis(10);
        self.cmd(3, 0x02, &[0]); self.wait_ready()?; self.delay.delay_millis(10);
        self.ms.set_low();

        self.cmd(3, 0xf0, &[]);
        for _ in 0..208 { let _ = self.read_byte(1); }
        let vcom = self.read_byte(1);
        self.cmd(3, 0xf5, &[0xa5]);
        self.cmd(3, 0x94, &[]);
        let _dummy = self.read_byte(1);
        let mut otp = [0u8; 5];
        for item in &mut otp { *item = self.read_byte(1); }
        self.cmd(3, 0xf5, &[0]);
        self.ms.set_high(); self.do_reset(); self.ms.set_low();
        self.wait_ready()?;

        self.cmd(3, 0x66, &[0x49, 0x55, 0x13, 0x5d, 0x05, 0x10]);
        self.cmd(3, 0x13, &[0, 0]);
        self.cmd(3, 0xe0, &[1]);
        self.cmd(3, 0x00, &[0x13, 0xe9]);
        self.cmd(1, 0x01, &[0x0f, otp[0], otp[1], otp[2], otp[3], otp[4]]);
        self.cmd(2, 0x01, &[0, 0]);
        self.cmd(3, 0x06, &[0xd7, 0xde, 0x12]);
        self.cmd(3, 0x61, &[0, 200, 1, 144]); // each controller covers 200 x 400
        self.cmd(3, 0x82, &[vcom]);
        self.cmd(3, 0xe3, &[1]);
        self.cmd(3, 0xe9, &[1]);
        Ok(())
    }
    fn write_plane(&mut self, chip: u8, frame: &[u8; FRAME_BYTES], prev: Option<&[u8; FRAME_BYTES]>) {
        // The vendor splits each pair of packed image bytes into two planes:
        // chip 0 receives low nibbles, chip 1 receives high nibbles.
        // This is interleaved, not a 200-column contiguous left/right split.
        self.cmd(chip, 0x00, if chip == 1 { &[0x13, 0xe9] } else { &[0x17, 0xe9] });
        self.cmd(chip, 0x10, &[]);
        self.delay.delay_millis(10);
        self.dc.set_high();
        for j in 0..H {
            for i in 0..W/4 {
                let index = j * (W / 2) + 2*i;
                let a = changed_byte(frame[index], prev.map(|p| p[index]));
                let b = changed_byte(frame[index+1], prev.map(|p| p[index+1]));
                let value = if chip == 1 { (a << 4) | (b & 0x0f) }
                            else { (a & 0xf0) | (b >> 4) };
                self.select(chip);
                self.write_byte(value);
                self.deselect();
            }
        }
    }
    fn clear_white(&mut self) -> Result<(), &'static str> {
        for chip in [1, 2] {
            self.cmd(chip, 0x00, if chip == 1 { &[0x13, 0xe9] } else { &[0x17, 0xe9] });
            self.cmd(chip, 0x10, &[]);
            self.delay.delay_millis(10);
            self.dc.set_high();
            for _ in 0..FRAME_BYTES/2 {
                self.select(chip);
                self.write_byte(0x11);
                self.deselect();
            }
        }
        self.refresh()
    }
    fn present(&mut self, frame: &[u8; FRAME_BYTES], prev: Option<&[u8; FRAME_BYTES]>)
        -> Result<(), &'static str> {
        let started = ms();
        self.write_plane(1, frame, prev);
        self.write_plane(2, frame, prev);
        println!("E6 transfer {} ms; HOLD={} code={}", ms()-started, EXPERIMENTAL_HOLD && prev.is_some(), HOLD_NIBBLE);
        self.refresh()
    }
    fn refresh(&mut self) -> Result<(), &'static str> {
        self.cmd(3, 0x04, &[]); self.wait_ready()?;
        self.delay.delay_millis(10);
        let started = ms();
        self.cmd(3, 0x12, &[0]); self.delay.delay_millis(10); self.wait_ready()?;
        println!("E6 DRF complete {} ms", ms()-started);
        self.cmd(3, 0x02, &[0]); self.wait_ready()?;
        self.delay.delay_millis(20);
        Ok(())
    }
}

fn changed_byte(new: u8, old: Option<u8>) -> u8 {
    if !EXPERIMENTAL_HOLD { return new; }
    match old {
        None => new,
        Some(old) => {
            let hi = if (new & 0xf0) == (old & 0xf0) { HOLD_NIBBLE << 4 } else { new & 0xf0 };
            let lo = if (new & 0x0f) == (old & 0x0f) { HOLD_NIBBLE } else { new & 0x0f };
            hi | lo
        }
    }
}

fn pixel(image: &mut [u8; FRAME_BYTES], x: usize, y: usize, c: u8) {
    if x >= W || y >= H { return; }
    let i = y * (W / 2) + x / 2;
    if x & 1 == 0 { image[i] = (image[i] & 0x0f) | (c << 4); }
    else { image[i] = (image[i] & 0xf0) | c; }
}
fn rect(image: &mut [u8; FRAME_BYTES], x: usize, y: usize, w: usize, h: usize, color: u8) {
    for yy in y..y+h { for xx in x..x+w { pixel(image, xx, yy, color); } }
}
// Segment numbers: top, upper-right, lower-right, bottom, lower-left,
// upper-left, middle. Printed as a 7-segment digital clock.
const SEG: [u8; 10] = [0x3f,0x06,0x5b,0x4f,0x66,0x6d,0x7d,0x07,0x7f,0x6f];
fn digit(image: &mut [u8; FRAME_BYTES], x: usize, y: usize, n: u8) {
    let s = SEG[n as usize];
    let bar = |img: &mut [u8; FRAME_BYTES], mask, xx, yy, ww, hh| {
        if s & mask != 0 { rect(img, xx, yy, ww, hh, 0); }
    };
    bar(image, 0x01, x+7, y, 30, 6);
    bar(image, 0x02, x+37, y+5, 6, 20);
    bar(image, 0x04, x+37, y+28, 6, 20);
    bar(image, 0x08, x+7, y+47, 30, 6);
    bar(image, 0x10, x+1, y+28, 6, 20);
    bar(image, 0x20, x+1, y+5, 6, 20);
    bar(image, 0x40, x+7, y+24, 30, 6);
}

fn render_clock(frame: &mut [u8; FRAME_BYTES], t: Time) {
    // Only restore the image under the clock, not the full image.
    for y in CLOCK_Y..CLOCK_Y+CLOCK_H {
        let begin = y * W/2 + CLOCK_X/2;
        let end = begin + CLOCK_W/2;
        frame[begin..end].copy_from_slice(&BG[begin..end]);
    }
    // E6 6-color nibbles: black=0, white=1, yellow=2, red=3,
    // blue=5, green=6. A white clock insert guarantees contrast.
    rect(frame, CLOCK_X, CLOCK_Y, CLOCK_W, CLOCK_H, 0);
    rect(frame, CLOCK_X+3, CLOCK_Y+3, CLOCK_W-6, CLOCK_H-6, 1);
    digit(frame, CLOCK_X+27, CLOCK_Y+12, t.h / 10);
    digit(frame, CLOCK_X+74, CLOCK_Y+12, t.h % 10);
    rect(frame, CLOCK_X+125, CLOCK_Y+26, 7, 7, 0);
    rect(frame, CLOCK_X+125, CLOCK_Y+47, 7, 7, 0);
    digit(frame, CLOCK_X+145, CLOCK_Y+12, t.m / 10);
    digit(frame, CLOCK_X+192, CLOCK_Y+12, t.m % 10);
}

#[esp_hal::main]
fn main() -> ! {
    let p = esp_hal::init(esp_hal::Config::default());
    let (mut epd, mut i2c, key, boot) = E6::new(p);
    let frame = FRAME.take();
    let prior = PRIOR.take();
    frame.copy_from_slice(BG);
    if let Err(err) = epd.initialize(&mut i2c) {
        println!("E6 init failed: {}", err);
        loop { epd.delay.delay_millis(1000); }
    }

    if let Err(err) = epd.clear_white() {
        println!("E6 initial clear failed: {}", err);
        loop { epd.delay.delay_millis(1000); }
    }
    epd.delay.delay_millis(2000);
    let mut t = rtc_read(&mut i2c).unwrap_or(Time { h: 12, m: 0 });
    if rtc_read(&mut i2c).is_none() {
        println!("RTC unset. Starting at 12:00; KEY adds minutes, BOOT adds hours.");
        if !rtc_write(&mut i2c, t) { println!("RTC write failed"); }
    }
    let mut last_displayed = None;
    let mut partial_count = 0u8;
    let mut last_key = false;
    let mut last_boot = false;
    let mut last_press_ms = 0u64;
    let mut last_key_step = 0u64;
    let mut last_boot_step = 0u64;
    let mut editing = false;

    loop {
        if let Some(current) = rtc_read(&mut i2c) { t = current; }
        let now_ms = ms();
        let key_now = key.is_low();
        let boot_now = boot.is_low();
        // Tap once or hold to repeat. Defer display refresh until the
        // user stops editing so 59 minute presses don't cost 59 x 17 s.
        let minute_step = key_now && (!last_key || now_ms.saturating_sub(last_key_step) >= 250);
        let hour_step = boot_now && (!last_boot || now_ms.saturating_sub(last_boot_step) >= 650);
        if minute_step || hour_step {
            let change = if minute_step {
                Time { h: t.h, m: (t.m+1)%60 }
            } else {
                Time { h: (t.h+1)%24, m:t.m }
            };
            if rtc_write(&mut i2c, change) {
                t = change;
                last_press_ms = now_ms;
                editing = true;
                if minute_step { last_key_step = now_ms; }
                if hour_step { last_boot_step = now_ms; }
            } else { println!("RTC time set failed"); }
        }
        if !key_now && !boot_now && now_ms.saturating_sub(last_press_ms) > 2_000 {
            editing = false;
        }
        last_key = key_now;
        last_boot = boot_now;
        if last_displayed != Some(t) && (last_displayed.is_none() || !editing) {
            prior.copy_from_slice(frame);
            render_clock(frame, t);
            let old = if EXPERIMENTAL_HOLD && last_displayed.is_some() && partial_count < PARTIAL_BUDGET { Some(&*prior) } else { None };
            let partial = old.is_some();
            println!("Watch {:02}:{:02}, E6 present", t.h, t.m);
            match epd.present(frame, old) {
                Ok(()) => {
                    last_displayed = Some(t);
                    partial_count = if partial { partial_count + 1 } else { 0 };
                },
                Err(err) => {
                    println!("E6 present failed: {}", err);
                    last_displayed = None;
                    partial_count = 0;
                    epd.delay.delay_millis(1000);
                    let _ = epd.initialize(&mut i2c);
                },
            }
        }
        epd.delay.delay_millis(250);
    }
}
