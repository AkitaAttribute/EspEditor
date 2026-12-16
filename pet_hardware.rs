// Waveshare ESP32-S3-Touch-AMOLED-1.43 / 1.43-B.
// Board pinout and QSPI command format follow the vendor's factory examples.
// No external images or framebuffer allocation.
use esp_hal::{
    Blocking, delay::Delay,
    analog::adc::{Adc, AdcConfig, AdcPin, AdcCalCurve, Attenuation},
    dma::{aligned::DmaAlignedMut,DmaRxBuf,DmaTxBuf}, dma_buffers,
    gpio::{Input, InputConfig, Level, Output, OutputConfig, Pull},
    i2c::master::{I2c,Config as I2cConfig,BusTimeout,SoftwareTimeout},
    peripherals::{Peripherals, ADC1, GPIO4, TIMG0},
    timer::timg::{TimerGroup,Wdt,MwdtStage},
    rtc_cntl::reset_reason,
    system::Cpu,
    spi::{Mode, master::{Spi, SpiDma, Config as SpiConfig, Command, Address, DataMode}},
    time::{Instant,Rate,Duration},
};
use super::pet_logic::{Config,Game,Frame,Mood,Debounce,PressIndicator,PowerStatus,power_status,sweep_chunks,HeadDrag,HeadPose,FaceStretch,StretchPose,touch_point,FaceMode,FaceSelector,SelectAction,SELECT_BANDS,SELECT_INNER,SELECT_OUTER,BUTTON_RECT,TOUCH_RECT,BATTERY_RECT,BUTTON_X,TOUCH_X,INDICATOR_Y,classic_glyph_cell,physical_rect};
use super::pet_head::{HeadMesh,HEAD_SIDE,HEAD_STRETCH_SIDE,HEAD_ROWS};
use esp_println::println;
// Release builds omit built-in diagnostics unless the flash option enables
// the Cargo feature. Explicit user print nodes and panic reporting are separate.
macro_rules! pet_log {
    ($($arg:tt)*) => {{
        if cfg!(feature = "pet-diagnostics") { println!($($arg)*); }
    }};
}
use static_cell::ConstStaticCell;

const W: usize = 466;
const ROWS: usize = 8;
const BYTES: usize = W * ROWS * 2;
// Single-owner static workspaces, allocated once and reused after startup.
static RENDER_PIXELS:ConstStaticCell<[u8;BYTES]>=ConstStaticCell::new([0;BYTES]);
static HEAD_MESH:ConstStaticCell<HeadMesh>=ConstStaticCell::new(HeadMesh::empty());
static HEAD_PIXELS:ConstStaticCell<[u8;HEAD_STRETCH_SIDE*HEAD_ROWS*2]>=ConstStaticCell::new([0;HEAD_STRETCH_SIDE*HEAD_ROWS*2]);
static HEAD_DEPTH:ConstStaticCell<[i16;HEAD_STRETCH_SIDE*HEAD_ROWS]>=ConstStaticCell::new([0;HEAD_STRETCH_SIDE*HEAD_ROWS]);
const WHITE: u16 = 0xffff;
const RIM: u16 = 0x07e0;
const TAU: f32 = core::f32::consts::TAU;

const DIM: u16 = 0x3186;
const CYAN: u16 = 0x07ff;
const SELECT_BLUE:u16=0x249f;
const AMBER: u16 = 0xfd20;
const RED: u16 = 0xf800;
type BatteryAdc = (Adc<'static,ADC1<'static>,Blocking>,
    AdcPin<GPIO4<'static>,ADC1<'static>,AdcCalCurve<ADC1<'static>>>);

#[derive(Clone, Copy, PartialEq, Eq)]
struct Overlay { button: bool, touch: bool, power: PowerStatus, selection:u16, unlock:bool }
impl Overlay {
    // Coordinates follow the logical screen rotation, including strip culling.
    fn dirty_strip(self, old: Self, y: usize, rows: usize, rotation: u16) -> bool {
        let (lo,hi)=if rotation==180 || rotation==270 {(W-y-rows,W-1-y)}else{(y,y+rows-1)};
        let horizontal=rotation==90 || rotation==270;
        let intersects=|x0:usize,x1:usize,y0:usize,y1:usize| {
            let (a,b)=if horizontal {(x0,x1)}else{(y0,y1)};
            lo<=b && hi>=a
        };
        let hit=|(x,y,w,h):(usize,usize,usize,usize)|intersects(x,x+w-1,y,y+h-1);
        (self.button!=old.button && hit(BUTTON_RECT)) ||
        (self.touch!=old.touch && hit(TOUCH_RECT)) ||
        (self.power!=old.power && hit(BATTERY_RECT))
    }
}
pub struct Hardware {
    spi: DisplayBus,
    watchdog:Wdt<TIMG0<'static>>,
    touch_errors:u32,
    last_touch_error_ms:Option<u64>,
    adc_errors:u32,
    last_render_ms:u64,
    render_pixels:&'static mut [u8;BYTES],
    head_mesh:&'static mut HeadMesh,
    head_pixels:&'static mut [u8;HEAD_STRETCH_SIDE*HEAD_ROWS*2],
    head_depth:&'static mut [i16;HEAD_STRETCH_SIDE*HEAD_ROWS],
    touch: I2c<'static,Blocking>,
    button: Input<'static>,
    button_drawn: bool,
    head_drag: HeadDrag,
    last_pose: Option<HeadPose>,
    stretch: FaceStretch,
    last_stretch: Option<StretchPose>,
    selector:FaceSelector,
    selector_drawn:u16,
    unlock_drawn:bool,
    touch_inhibit:bool,
    last_mode:Option<FaceMode>,
    _power: Output<'static>,
    _reset: Output<'static>,
    game: Game,
    frame: Frame,
    last: Option<Frame>,
    last_overlay: Option<Overlay>,
    touch_indicator: PressIndicator,
    battery_adc: Option<BatteryAdc>,
    supply_mv: Option<u16>,
    last_battery_ms: Option<u64>,
    button_edge: Debounce,
    touch_edge: Debounce,
    last_input_ms: Option<u64>,
    inputs_ready: bool,
    last_heartbeat: u64,
    co5300: bool,
}
fn now() -> u64 { Instant::now().duration_since_epoch().as_millis() }
// Software-controlled CS follows the working CO5300 Rust implementation
// and the hardware-tested capsule-radar 1.43-inch driver.
struct DisplayBus {
    qspi: SpiDma<'static,Blocking>,
    cs: Output<'static>,
}
impl DisplayBus {
    fn configure(&mut self, mhz: u32) {
        self.qspi.apply_config(&SpiConfig::default().with_frequency(Rate::from_mhz(mhz)).with_mode(Mode::_0)).unwrap();
    }
    fn write(&mut self, mode: DataMode, opcode: u16, address: u32, data: &[u8]) {
        self.cs.set_low();
        let result=self.qspi.half_duplex_write(mode,Command::_8Bit(opcode,DataMode::Single),
            Address::_24Bit(address,DataMode::Single),0,data);
        self.cs.set_high();
        result.unwrap_or_else(|e| panic!("LCD opcode 0x{:02x} addr 0x{:06x}: {:?}",opcode,address,e));
    }
}
fn command(spi: &mut DisplayBus, cmd: u8, data: &[u8]) {
    spi.write(DataMode::Single,0x02,u32::from(cmd)<<8,data);
}
fn read_register(spi: &mut DisplayBus, reg: u8) -> Option<u8> {
    let mut value=[0u8;1];
    spi.cs.set_low();
    let result=spi.qspi.half_duplex_read(DataMode::Single,Command::_8Bit(0x03,DataMode::Single),
        Address::_24Bit(u32::from(reg)<<8,DataMode::Single),0,&mut value);
    spi.cs.set_high();
    match result {
        Ok(())=>Some(value[0]),
        Err(e)=>{pet_log!("[pet] LCD register 0x{:02x} read failed: {:?}",reg,e);None}
    }
}
fn select_panel(spi: &mut DisplayBus, fallback_co5300: bool, force: bool) -> bool {
    let a=read_register(spi,0xda);
    let b=read_register(spi,0xda);
    let c=read_register(spi,0xda);
    pet_log!("[pet] LCD ID register 0xDA (3 reads): {:02x?}, {:02x?}, {:02x?}",a,b,c);
    if force {
        pet_log!("[pet] Manual controller override selected");
        return fallback_co5300;
    }
    // Factory code selects SH8601 only when register 0xDA returns 0x86;
    // otherwise it uses CO5300, for which its expected ID is 0xFF.
    // All-high is ambiguous (could be an undriven bus), so say so explicitly.
    if [a,b,c].iter().filter(|v| **v==Some(0x86)).count()>=2 {
        pet_log!("[pet] SH8601 ID confirmed");
        return false;
    }
    if a==Some(0xff)&&b==a&&c==a {
        pet_log!("[pet] All-high ID: using vendor CO5300 path; ID alone does not prove communication");
        return true;
    }
    pet_log!("[pet] LCD ID inconclusive; following Waveshare default CO5300 path (force_sh8601 available)");
    true
}
fn window(spi: &mut DisplayBus, y: usize, rows: usize, x_offset:u16) {
    window_rect(spi,0,y,W,rows,x_offset);
}
fn window_rect(spi:&mut DisplayBus,x:usize,y:usize,width:usize,rows:usize,x_offset:u16) {
    let x0=(x as u16+x_offset).to_be_bytes();
    let x1=((x+width-1) as u16+x_offset).to_be_bytes();
    let y0=(y as u16).to_be_bytes();
    let y1=((y+rows-1) as u16).to_be_bytes();
    command(spi,0x2a,&[x0[0],x0[1],x1[0],x1[1]]);
    command(spi,0x2b,&[y0[0],y0[1],y1[0],y1[1]]);
}
fn strip(spi: &mut DisplayBus, y: usize, rows: usize, co5300:bool, pixels:&[u8]) {
    window(spi,y,rows,if co5300 {6}else{0});
    if co5300 {
        // The working 1.43-inch CO5300 driver issues RAMWR on one line
        // before transferring pixel data with the memory-continue opcode.
        command(spi,0x2c,&[]);
        spi.write(DataMode::Quad,0x32,0x003c00,pixels);
    } else {
        spi.write(DataMode::Quad,0x32,0x002c00,pixels);
    }
}
fn region(spi:&mut DisplayBus,x:usize,y:usize,width:usize,rows:usize,co5300:bool,pixels:&[u8]) {
    window_rect(spi,x,y,width,rows,if co5300 {6}else{0});
    if co5300 {
        command(spi,0x2c,&[]);
        spi.write(DataMode::Quad,0x32,0x003c00,pixels);
    } else {
        spi.write(DataMode::Quad,0x32,0x002c00,pixels);
    }
}
fn logical_pixel(x:usize,y:usize,rotation:u16)->(usize,usize) {
    match rotation {
        90=>(y,W-1-x),180=>(W-1-x,W-1-y),
        270=>(W-1-y,x),_=>(x,y),
    }
}
// Small even-aligned physical rectangle covering an angular band.
// Its bounds include both radii, cardinal extrema and a two-pixel margin.
fn arc_rect(cfg:Config,a:f32,b:f32)->(usize,usize,usize,usize) {
    let outer=(W as f32-1.0)*0.5-1.0;
    arc_bounds(cfg.rotation,a,b,outer-cfg.rim_px as f32,outer)
}
fn arc_bounds(rotation:u16,a:f32,b:f32,inner:f32,outer:f32)->(usize,usize,usize,usize) {
    let center=(W as f32-1.0)*0.5;
    let (mut min_x,mut min_y)=(W as f32,W as f32);
    let (mut max_x,mut max_y)=(0.0f32,0.0f32);
    for angle in [a,b,0.0,TAU*0.25,TAU*0.5,TAU*0.75,TAU] {
        if angle<a || angle>b {continue;}
        for radius in [inner,outer] {
            let x=center+radius*libm::sinf(angle);
            let y=center-radius*libm::cosf(angle);
            let (px,py)=match rotation {
                90=>(W as f32-1.0-y,x),180=>(W as f32-1.0-x,W as f32-1.0-y),
                270=>(y,W as f32-1.0-x),_=>(x,y),
            };
            min_x=min_x.min(px);max_x=max_x.max(px);
            min_y=min_y.min(py);max_y=max_y.max(py);
        }
    }
    let x0=(min_x as usize).saturating_sub(2)&!1;
    let y0=(min_y as usize).saturating_sub(2)&!1;
    let x1=((max_x as usize+5)&!1).min(W);
    let y1=((max_y as usize+5)&!1).min(W);
    (x0,y0,x1-x0,y1-y0)
}
fn ring_sample(x:usize,y:usize,cfg:Config)->Option<(u32,f32)> {
    let center=(W as f32-1.0)*0.5;
    let dx=x as f32-center;let dy=y as f32-center;
    let outer=center-1.0;let inner=outer-cfg.rim_px as f32;
    let r2=dx*dx+dy*dy;
    if r2<inner*inner || r2>outer*outer {return None;}
    let angle=(libm::atan2f(dx,-dy)+TAU)%TAU;
    let step=TAU/cfg.segments as f32;
    let slot=((angle/step) as u32).min(cfg.segments-1);
    let local=angle-slot as f32*step;
    let half_gap=cfg.gap_px as f32/(2.0*outer);
    if local>=half_gap && local<=step-half_gap {Some((slot,angle))}else{None}
}
impl Hardware {
    pub fn new(p: Peripherals, c: Config, force_panel: bool) -> Self {
        let delay=Delay::new();
        pet_log!("[pet] Reset reason: {:?}",reset_reason(Cpu::ProCpu));
        let mut watchdog=TimerGroup::new(p.TIMG0).wdt;
        watchdog.set_timeout(MwdtStage::Stage0,Duration::from_millis(5000));
        pet_log!("[pet] Initializing AMOLED; preferred controller: {}", if c.co5300 {"CO5300"}else{"SH8601"});
        let power=Output::new(p.GPIO42,Level::High,OutputConfig::default());
        let mut reset=Output::new(p.GPIO21,Level::High,OutputConfig::default());
        delay.delay_millis(120);
        reset.set_low();delay.delay_millis(120);reset.set_high();delay.delay_millis(120);
        pet_log!("[pet] GPIO42 power on, GPIO21 reset complete");
        let (rx,rd,tx,td)=dma_buffers!(64,BYTES);
        // esp-hal 1.3 requires checked DMA-aligned references, not raw slices.
        let rx_buf = DmaRxBuf::new(DmaAlignedMut::new(rd).unwrap(), DmaAlignedMut::new(rx).unwrap()).unwrap();
        let tx_buf = DmaTxBuf::new(DmaAlignedMut::new(td).unwrap(), DmaAlignedMut::new(tx).unwrap()).unwrap();
        let qspi=Spi::new(p.SPI2,SpiConfig::default().with_frequency(Rate::from_mhz(1)).with_mode(Mode::_0)).unwrap()
            .with_sck(p.GPIO10).with_sio0(p.GPIO11).with_sio1(p.GPIO12)
            .with_sio2(p.GPIO13).with_sio3(p.GPIO14).with_dma(p.DMA_CH0)
            .with_buffers(rx_buf,tx_buf);
        let cs=Output::new(p.GPIO9,Level::High,OutputConfig::default());
        let mut spi=DisplayBus{qspi,cs};
        pet_log!("[pet] QSPI DMA configured with manual GPIO9 CS at 1 MHz");
        let co5300=select_panel(&mut spi,c.co5300,force_panel);
        pet_log!("[pet] Selected controller: {}",if co5300 {"CO5300"}else{"SH8601"});
        // Reinitialize after the ID transaction; reference reset timing.
        reset.set_low();delay.delay_millis(120);reset.set_high();delay.delay_millis(120);
        spi.configure(4);
        if co5300 {
            // Match the hardware-tested 1.43-inch CO5300 sequence.
            command(&mut spi,0x11,&[]);delay.delay_millis(120);
            command(&mut spi,0xfe,&[0x00]);
            command(&mut spi,0xc4,&[0x80]);
            command(&mut spi,0x3a,&[0x55]);
            command(&mut spi,0x53,&[0x20]);
            command(&mut spi,0x63,&[0xff]);
            command(&mut spi,0x29,&[]);
            command(&mut spi,0x51,&[0xd0]);
            command(&mut spi,0x58,&[0x00]);delay.delay_millis(10);
            command(&mut spi,0x20,&[]);
            command(&mut spi,0x36,&[0x00]);
            pet_log!("[pet] CO5300 vendor-page, RGB565, brightness and display-on sequence transmitted");
        } else {
            command(&mut spi,0x36,&[0x00]);command(&mut spi,0x3a,&[0x55]);
            command(&mut spi,0x11,&[]);delay.delay_millis(120);
            command(&mut spi,0x44,&[0x01,0xd1]);command(&mut spi,0x35,&[0x00]);
            command(&mut spi,0x53,&[0x20]);delay.delay_millis(10);
            command(&mut spi,0x51,&[0x00]);delay.delay_millis(10);
            command(&mut spi,0x29,&[]);delay.delay_millis(10);
            command(&mut spi,0x51,&[0xff]);
            pet_log!("[pet] SH8601 factory display-on sequence transmitted");
        }
        pet_log!("[pet] Panel status: power mode 0x0A={:02x?}, pixel format 0x0C={:02x?}",read_register(&mut spi,0x0a),read_register(&mut spi,0x0c));
        // Use a conservative pixel clock, with the original QSPI wire format.
        spi.configure(40);
        pet_log!("[pet] Startup display test: red, green, blue, white, black; 1000 ms total");
        let solid=RENDER_PIXELS.take();
        let cycle_start=now();
        for (index,(name,color)) in [("RED",0xf800u16),("GREEN",0x07e0),("BLUE",0x001f),("WHITE",0xffff),("BLACK",0x0000)].into_iter().enumerate() {
            let bytes=color.to_be_bytes();
            for pixel in solid.chunks_exact_mut(2) {
                pixel.copy_from_slice(&bytes);
            }
            pet_log!("[pet] Sending full-screen {} (RGB565 0x{:04x})",name,color);
            for y in (0..W).step_by(ROWS) {
                let rows=ROWS.min(W-y);
                strip(&mut spi,y,rows,co5300,&solid[..rows*W*2]);
            }
            // Include the SPI transfer time in each 200 ms slot; never add
            // a fixed hold on top of the transfer or accumulate timing drift.
            let deadline=cycle_start+200*(index as u64+1);
            let remaining=deadline.saturating_sub(now());
            pet_log!("[pet] {} transfer complete; remaining slot {} ms",name,remaining);
            delay.delay_millis(deadline.saturating_sub(now()) as u32);
        }
        pet_log!("[pet] Startup color cycle completed in {} ms; starting virtual pet",now().saturating_sub(cycle_start));
        let mut touch=I2c::new(p.I2C0,I2cConfig::default().with_frequency(Rate::from_khz(400))
            .with_timeout(BusTimeout::BusCycles(1024))
            .with_software_timeout(SoftwareTimeout::Transaction(Duration::from_millis(8)))).unwrap()
            .with_sda(p.GPIO47).with_scl(p.GPIO48);
        match touch.write(0x38u8,&[0,0]) {
            Ok(())=>pet_log!("[pet] FT3168 touch controller acknowledged"),
            Err(e)=>pet_log!("[pet] FT3168 initialization failed: {:?}",e),
        }
        let button=Input::new(p.GPIO0,InputConfig::default().with_pull(Pull::Up));
        // GPIO4 / ADC1 channel 3: 200k top, 100k bottom (VCC / 3).
        // Calibration returns millivolts at the ADC pin. A missing calibration
        // must not prevent the pet from starting.
        let mut adc_config=AdcConfig::new();
        let battery_adc=match adc_config.enable_pin_with_cal::<_,AdcCalCurve<_>>(p.GPIO4,Attenuation::_11dB) {
            Ok(pin)=>match Adc::new(p.ADC1,adc_config) {
                Ok(adc)=>Some((adc,pin)),
                Err(e)=>{pet_log!("[pet] Battery ADC init failed: {:?}",e);None}
            },
            Err(e)=>{pet_log!("[pet] Battery ADC calibration unavailable: {:?}",e);None}
        };
        let mut game=Game::new(c,now());let frame=game.update(now());
        let mut hw=Self{spi,watchdog,touch_errors:0,last_touch_error_ms:None,adc_errors:0,last_render_ms:0,render_pixels:solid,head_mesh:HEAD_MESH.take(),head_pixels:HEAD_PIXELS.take(),head_depth:HEAD_DEPTH.take(),touch,button,button_drawn:false,head_drag:HeadDrag::default(),last_pose:None,stretch:FaceStretch::default(),last_stretch:None,selector:FaceSelector::default(),selector_drawn:0,unlock_drawn:false,touch_inhibit:false,last_mode:None,_power:power,_reset:reset,game,frame,last:None,
            last_overlay:None,touch_indicator:PressIndicator::default(),
            battery_adc,supply_mv:None,last_battery_ms:None,
            button_edge:Debounce::default(),touch_edge:Debounce::default(),last_input_ms:None,inputs_ready:false,last_heartbeat:0,co5300};
        // A blocked peripheral cannot permanently freeze the device. Arm
        // before initial rendering and feed only when a render pass completes.
        hw.watchdog.enable();hw.watchdog.feed();
        hw.sample_battery(now());
        pet_log!("[pet] Drawing initial frame; face={:?}",c.face_mode());
        hw.render();
        pet_log!("[pet] Initial frame transmitted; game loop running");
        hw.game=Game::new(c,now());hw.frame=hw.game.update(now());
        hw.inputs_ready=true;
        pet_log!("[pet] Input polling enabled; runtime ready");
        hw
    }
    pub fn tick(&mut self) {
        let time=now();
        self.frame=self.game.update(time);
        self.sample_battery(time);
        if time.saturating_sub(self.last_heartbeat)>=1000 {
            self.last_heartbeat=time;
            pet_log!("[pet] Alive: mood={:?} completed={} blank={} render_ms={} i2c_errors={} adc_errors={}",
                self.frame.mood,self.frame.completed,self.frame.blank,self.last_render_ms,self.touch_errors,self.adc_errors);
        }
    }
    fn sample_battery(&mut self, time:u64) {
        if self.last_battery_ms.is_some_and(|last| time.saturating_sub(last)<5000) { return; }
        self.last_battery_ms=Some(time);
        let Some((adc,pin))=self.battery_adc.as_mut() else { return; };
        let mut total=0u32;
        // Average eight calibrated samples, but never spin indefinitely
        // waiting for conversion completion. Preserve the previous valid
        // voltage on transient errors and retry at the next scheduled poll.
        let deadline=now().saturating_add(8);
        for _ in 0..8 {
            loop {
                match adc.read_oneshot(pin) {
                    Ok(mv)=>{total+=u32::from(mv);break;},
                    Err(nb::Error::WouldBlock) if now()<deadline=>{},
                    Err(e)=>{
                        self.adc_errors=self.adc_errors.saturating_add(1);
                        pet_log!("[pet] Battery ADC conversion failed or timed out: {:?}",e);
                        return;
                    }
                }
            }
        }
        let mv=((total*3+4)/8) as u16;
        self.supply_mv=Some(mv);
        pet_log!("[pet] Supply {} mV; power={:?}",mv,power_status(mv));
    }
    fn overlay(&self, time:u64) -> Overlay {
        Overlay { button:self.button_drawn, touch:self.touch_indicator.visible(time),
            power:self.supply_mv.map(power_status).unwrap_or(PowerStatus::Unknown),selection:self.selector_drawn,unlock:self.unlock_drawn }
    }
    pub fn input(&mut self) {
        let time=now();
        if !self.inputs_ready {return;}
        // The raw button is sampled at every service point, independently of
        // I2C polling. Transfer its own tiny rectangle on either edge.
        let down=self.button.is_low();
        self.button_edge.sample(down,time);
        if down!=self.button_drawn {self.draw_button(down);}
        let action=self.selector.button(self.button_edge.held(),time);
        self.selection_action(action,time);
        if self.last_input_ms.is_some_and(|last|time.saturating_sub(last)<5) {self.service_selection(time);return;}
        self.last_input_ms=Some(time);
        let mut report=[0u8;5];
        let touch_result=self.touch.write_read(0x38u8,&[0x02],&mut report);
        let tap=if touch_result.is_ok() {
            let touched=(report[0]&0x0f)!=0;
            let point=touch_point(report).map(|(x,y)| {
                let (lx,ly)=logical_pixel(x,y,self.game.config.rotation);
                (lx as i32,ly as i32)
            });
            let blocked=self.selector.blocks_face();
            if blocked && touched {self.touch_inhibit=true;}
            let action=self.selector.touch(point,touched);
            self.selection_action(action,time);
            let inhibit=blocked || self.touch_inhibit || self.selector.blocks_face();
            if !touched {self.touch_inhibit=false;}
            if !inhibit && self.game.config.face_3d {
                if self.game.config.stretch_face {self.stretch.sample(point,time);}
                else {self.head_drag.sample(point);}
            }else{
                self.head_drag.sample(None);
                if blocked {self.stretch=FaceStretch::default();}
            }
            let edge=self.touch_edge.sample(touched,time);
            self.touch_indicator.sample(self.touch_edge.held(),time);
            edge && !inhibit
        } else {
            self.touch_errors=self.touch_errors.saturating_add(1);
            if self.last_touch_error_ms.is_none_or(|last|time.saturating_sub(last)>=1000) {
                self.last_touch_error_ms=Some(time);
                pet_log!("[pet] Touch transaction failed: {:?}; total={}",touch_result,self.touch_errors);
            }
            self.touch_edge.missing_report();
            self.head_drag.sample(None);
            false
        };
        if tap {self.apply_comfort(time);}
        self.service_selection(time);
    }
    fn selection_action(&mut self,action:SelectAction,time:u64) {
        match action {
            SelectAction::None=>{},
            SelectAction::Comfort=>self.apply_comfort(time),
            SelectAction::Enter|SelectAction::Exit=>{
                self.head_drag.sample(None);
                self.stretch=FaceStretch::default();
                self.touch_inhibit=self.touch_edge.held();
            },
            SelectAction::Next|SelectAction::Previous=>{
                let mode=self.game.config.face_mode().next(action==SelectAction::Next);
                self.game.config.set_face_mode(mode);
                self.head_drag=HeadDrag::default();
                self.stretch=FaceStretch::default();
            }
        }
    }
    fn service_selection(&mut self,time:u64) {
        // Independent angular updates: no full-screen redraw, no timer reset.
        // Bound work per input service so cancellation cannot starve touch.
        let target=self.selector.progress(time);
        let rotation=self.game.config.rotation;
        let span=TAU/f32::from(SELECT_BANDS);
        let mut pixels=[0u8;24*24*2];
        for _ in 0..24 {
            let old=self.selector_drawn;
            if old==target {break;}
            let next=if old<target {old+1}else{old-1};
            let band=old.min(next);
            let (x0,y0,width,rows)=arc_bounds(rotation,f32::from(band)*span,
                f32::from(band+1)*span,SELECT_INNER,SELECT_OUTER);
            for row in 0..rows {
                for col in 0..width {
                    let (lx,ly)=logical_pixel(x0+col,y0+row,rotation);
                    let bytes=selection_pixel(lx,ly,next).unwrap_or(0).to_be_bytes();
                    let i=(row*width+col)*2;pixels[i]=bytes[0];pixels[i+1]=bytes[1];
                }
            }
            region(&mut self.spi,x0,y0,width,rows,self.co5300,&pixels[..width*rows*2]);
            self.selector_drawn=next;
        }
        if self.unlock_drawn!=self.selector.active {
            self.unlock_drawn=self.selector.active;
            let overlay=self.overlay(time);
            self.draw_status_rect(212,372,42,42,self.frame,overlay);
        }
    }
    fn apply_comfort(&mut self,time:u64) {
        self.frame=self.game.update(time);
        if self.game.comfort(){
            self.frame=self.game.update(time);
            pet_log!("[pet] Comfort applied: {:?}; next mood decrease protected",self.frame.mood);
        }
    }
    fn draw_button(&mut self,down:bool) {
        // 24x24 even-aligned rectangle, entirely inside the rim and away
        // from the face. Both edges go directly to the display, even while
        // the main frame is being drawn or the flow is waiting.
        const SIDE:usize=24;
        let rotation=self.game.config.rotation;
        let (x,y,w,h)=BUTTON_RECT;
        let (x0,y0,_,_)=physical_rect(x,y,w,h,rotation);
        let mut pixels=[0u8;SIDE*SIDE*2];
        for row in 0..SIDE {
            for col in 0..SIDE {
                let (lx,ly)=logical_pixel(x0+col,y0+row,rotation);
                let color=indicator_pixel(lx,ly,BUTTON_X,down,AMBER).unwrap_or(0).to_be_bytes();
                let i=(row*SIDE+col)*2;
                pixels[i]=color[0];pixels[i+1]=color[1];
            }
        }
        region(&mut self.spi,x0,y0,SIDE,SIDE,self.co5300,&pixels);
        self.button_drawn=down;
    }
    // Keep the flow's configured delay, but continue sampling inputs during it.
    pub fn wait_ms(&mut self, duration:u32) {
        let deadline=now().saturating_add(u64::from(duration));
        let delay=Delay::new();
        loop {
            self.input();
            let remaining=deadline.saturating_sub(now());
            if remaining==0 {break;}
            delay.delay_millis(remaining.min(5) as u32);
        }
    }
    // Draw changed angular bands directly, clockwise, at native transfer
    // speed. No sleep, whole-screen redraw, or eight-frame animation.
    fn sweep_ring(&mut self,old:Frame,target:Frame,cfg:Config) {
        let radius=(W as f32-1.0)*0.5-1.0;
        let span=TAU/cfg.segments as f32;
        let chunks=sweep_chunks(span,radius);
        let mut pixels=[0u8;32*32*2];
        for slot in 0..cfg.segments {
            if old.rim_lit(slot)==target.rim_lit(slot) {continue;}
            let start=slot as f32*span;
            for index in 1..=chunks {
                self.input();
                let a=start+span*(index-1) as f32/chunks as f32;
                let b=start+span*index as f32/chunks as f32;
                let (x0,y0,width,rows)=arc_rect(cfg,a,b);
                // Each band spans at most 3 tangential pixels and a maximum
                // 10-pixel rim; even alignment and margins fit in 32x32.
                for row in 0..rows {
                    for col in 0..width {
                        let (lx,ly)=logical_pixel(x0+col,y0+row,cfg.rotation);
                        let color=if let Some(c)=selection_pixel(lx,ly,self.selector_drawn) {c}
                        else if let Some((pixel_slot,angle))=ring_sample(lx,ly,cfg) {
                            // Rectangles overlap; preserve the exact current
                            // angular frontier, including neighboring slots.
                            let reached=pixel_slot<slot ||
                                (pixel_slot==slot && (angle<=b || index==chunks));
                            let lit=if reached {target.rim_lit(pixel_slot)}else{old.rim_lit(pixel_slot)};
                            if lit {RIM}else{0}
                        }else{0};
                        let offset=(row*width+col)*2;
                        let bytes=color.to_be_bytes();
                        pixels[offset]=bytes[0];pixels[offset+1]=bytes[1];
                    }
                }
                region(&mut self.spi,x0,y0,width,rows,self.co5300,&pixels[..width*rows*2]);
            }
        }
    }
    fn clear_face(&mut self) {
        let side=HEAD_STRETCH_SIDE;
        let left=(W-side)/2;
        self.head_pixels.fill(0);
        for y in (0..side).step_by(HEAD_ROWS) {
            self.input();
            let rows=HEAD_ROWS.min(side-y);
            region(&mut self.spi,left,left+y,side,rows,self.co5300,&self.head_pixels[..side*rows*2]);
        }
    }
    #[inline(never)]
    fn draw_head(&mut self,pose:HeadPose,mood:Mood,rotation:u16,stretch:Option<StretchPose>,dog:bool) {
        if !self.inputs_ready {pet_log!("[pet] Building initial head mesh");}
        self.head_mesh.rebuild(pose,mood,rotation,dog,stretch);
        if !self.inputs_ready {pet_log!("[pet] Initial head mesh ready; rasterizing");}
        let side=if stretch.is_some(){HEAD_STRETCH_SIDE}else{HEAD_SIDE};
        let left=(W-side)/2;
        for y in (0..side).step_by(HEAD_ROWS) {
            self.input();
            let rows=HEAD_ROWS.min(side-y);
            self.head_mesh.raster_strip(y,rows,self.head_pixels,self.head_depth);
            region(&mut self.spi,left,left+y,side,rows,self.co5300,
                &self.head_pixels[..side*rows*2]);
        }
        if !self.inputs_ready {pet_log!("[pet] Initial head raster complete");}
    }
    // Model frames only touch the central rectangle. Status overlays get
    // their own small rectangles, so a battery/touch change cannot erase it.
    fn draw_status_rect(&mut self,x:usize,y:usize,w:usize,h:usize,frame:Frame,overlay:Overlay) {
        let cfg=self.game.config;
        let (x0,y0,width,rows)=physical_rect(x,y,w,h,cfg.rotation);
        // Small stack buffer; this routine can run inside input polling
        // while the main renderer owns its separate static strip.
        let mut pixels=[0u8;52*ROWS*2];
        for start in (0..rows).step_by(ROWS) {
            let n=ROWS.min(rows-start);
            for row in 0..n {
                for col in 0..width {
                    let (lx,ly)=logical_pixel(x0+col,y0+start+row,cfg.rotation);
                    let bytes=pixel(lx,ly,frame,cfg,overlay).to_be_bytes();
                    let i=(row*width+col)*2;
                    pixels[i]=bytes[0];pixels[i+1]=bytes[1];
                }
            }
            region(&mut self.spi,x0,y0+start,width,n,self.co5300,&pixels[..width*n*2]);
        }
    }
    #[inline(never)]
    pub fn render(&mut self) {
        let render_start=now();
        self.input();
        // Snapshot the visible frame; input may change live state during DMA.
        // Any new state is rendered on the next pass, never cached prematurely.
        let frame=self.frame;
        let cfg=self.game.config;
        let mode=cfg.face_mode();
        let mode_dirty=self.last_mode!=Some(mode);
        let stretchy=cfg.stretch_face;
        let pose=if stretchy {HeadPose::default()}else{self.head_drag.pose};
        let stretch=if stretchy {Some(self.stretch.visual(now()))}else{None};
        let pose_dirty=cfg.face_3d && (self.last_pose!=Some(pose) || self.last_stretch!=stretch);
        let overlay=self.overlay(now());
        let touch_pending=self.touch_indicator.take_pending();
        let changed=self.last!=Some(frame);
        let full=self.last.is_none() || self.last_overlay.is_none();
        if !changed && !pose_dirty && !mode_dirty && self.last_overlay==Some(overlay){
            if touch_pending {self.touch_indicator.presented(now());}
            self.finish_render(render_start);
            return;
        }
        if let Some(old)=self.last {self.sweep_ring(old,frame,cfg);}
        if mode_dirty && !full {self.clear_face();}
        let mood_dirty=self.last.is_some_and(|old|old.mood!=frame.mood);
        // Ring changes have already been sent in angular order. Only refresh
        // the face/overlay rows when necessary, or the initial full frame.
        for y in (0..W).step_by(ROWS) {
            self.input();
            let rows=ROWS.min(W-y);
            if cfg.face_3d && !full {continue;}
            let face_half=if cfg.rotation==90 || cfg.rotation==270 {42}else{66};
            let face_dirty=(mood_dirty || mode_dirty) && y<W/2+face_half && y+rows>W/2-face_half;
            if !full && !face_dirty && self.last_overlay.is_some_and(|old| !overlay.dirty_strip(old,y,rows,cfg.rotation)) {continue;}
            // A button edge may have been drawn by input() above. Do not
            // overwrite it with the older full-frame snapshot.
            let live_overlay=Overlay{button:self.button_drawn,selection:self.selector_drawn,unlock:self.unlock_drawn,..overlay};
            for row in 0..rows {
                for x in 0..W {
                    let (lx,ly)=logical_pixel(x,y+row,cfg.rotation);
                    let color=pixel(lx,ly,frame,cfg,live_overlay).to_be_bytes();
                    let offset=(row*W+x)*2;
                    self.render_pixels[offset]=color[0];self.render_pixels[offset+1]=color[1];
                }
            }
            strip(&mut self.spi,y,rows,self.co5300,&self.render_pixels[..rows*W*2]);
        }
        if !self.inputs_ready {pet_log!("[pet] Initial background transmitted");}
        if cfg.face_3d {
            if !full {
                if self.last_overlay.is_some_and(|old|old.touch!=overlay.touch) {
                    let (x,y,w,h)=TOUCH_RECT;
                    self.draw_status_rect(x,y,w,h,frame,overlay);
                }
                if self.last_overlay.is_some_and(|old|old.power!=overlay.power) {
                    let (x,y,w,h)=BATTERY_RECT;
                    self.draw_status_rect(x,y,w,h,frame,overlay);
                }
            }
            if full || mood_dirty || pose_dirty || mode_dirty {
                self.draw_head(pose,frame.mood,cfg.rotation,stretch,cfg.dog_face);
                self.last_pose=Some(pose);
                self.last_stretch=stretch;
            }
        }
        self.last=Some(frame);
        self.last_mode=Some(mode);
        self.last_overlay=Some(Overlay{button:self.button_drawn,selection:self.selector_drawn,unlock:self.unlock_drawn,..overlay});
        if touch_pending {self.touch_indicator.presented(now());}
        self.finish_render(render_start);
    }
    fn finish_render(&mut self,start:u64) {
        self.last_render_ms=now().saturating_sub(start);
        if self.last_render_ms>=250 {
            pet_log!("[pet] Slow render: {} ms",self.last_render_ms);
        }
        self.watchdog.feed();
    }
}
// 5x7 text glyphs rendered at 12x scale; no image assets.
fn glyph(ch:u8)->[u8;7] {
    match ch {
        b':'=>[0,0,4,4,0,4,4],
        b'3'=>[30,1,1,14,1,1,30],
        b'|'=>[4,4,4,4,4,4,4],
        b'('=>[2,4,8,8,8,4,2],
        _=>[0;7],
    }
}
// Small, separate circles just inside the rim. Dim outlines remain visible
// when idle, with a filled circle for the corresponding held input.
fn indicator_pixel(x:usize,y:usize,center_x:i32,active:bool,color:u16)->Option<u16> {
    let dx=x as i32-center_x; let dy=y as i32-INDICATOR_Y;
    let r2=dx*dx+dy*dy;
    if r2>64 {None} else if active {Some(color)} else if r2>=36 {Some(DIM)} else {None}
}
fn battery_pixel(x:usize,y:usize,power:PowerStatus)->Option<u16> {
    // Translate the original battery glyph inward by 18 logical pixels.
    let (_,top,_,_)=BATTERY_RECT;
    let y=y.checked_sub(top-28)?;
    if !(209..=259).contains(&x) || !(30..=49).contains(&y) {return None;}
    let color=match power {
        PowerStatus::Unknown=>DIM, PowerStatus::External=>CYAN,
        PowerStatus::Battery(0..=1)=>RED, PowerStatus::Battery(2)=>AMBER,
        PowerStatus::Battery(_)=>RIM,
    };
    if x>=255 {
        return if (36..=43).contains(&y) {Some(color)}else{None};
    }
    if x<=210 || x>=253 || y<=31 || y>=48 {return Some(color);}
    match power {
        PowerStatus::Battery(bars)=>{
            if (213..=250).contains(&x) && (34..=45).contains(&y) {
                let pos=x-213;
                if pos%8<6 && pos/8<usize::from(bars) {return Some(color);}
            }
        },
        PowerStatus::External=>{
            // Cyan lightning bolt: USB/system supply, not a charge estimate.
            if (37..=41).contains(&y) && (226..=238).contains(&x) ||
                (33..=36).contains(&y) && (229..=234).contains(&x) ||
                (42..=46).contains(&y) && (232..=237).contains(&x) {return Some(color);}
        },
        PowerStatus::Unknown=>{
            if (36..=43).contains(&y) && (224..=240).contains(&x) &&
                (y==39 || y==40) {return Some(color);}
        }
    }
    None
}
fn selection_pixel(x:usize,y:usize,progress:u16)->Option<u16> {
    let center=(W as f32-1.0)*0.5;
    let dx=x as f32-center;let dy=y as f32-center;
    let r2=dx*dx+dy*dy;
    if r2<SELECT_INNER*SELECT_INNER || r2>SELECT_OUTER*SELECT_OUTER {return None;}
    let angle=(libm::atan2f(dx,-dy)+TAU)%TAU;
    if progress!=0 && (progress==SELECT_BANDS || angle<TAU*f32::from(progress)/f32::from(SELECT_BANDS)) {Some(SELECT_BLUE)}else{Some(0)}
}
fn unlock_pixel(x:usize,y:usize)->Option<u16> {
    // White open padlock, centered below the default face orientation.
    let x=x as i32-233;let y=y as i32-392;
    let body=x.abs()<=12 && (0..=15).contains(&y);
    let border=body && (x.abs()>=10 || y<=2 || y>=13);
    let key=x.abs()<=1 && (5..=10).contains(&y);
    let shackle_r=x*x+(y+8)*(y+8);
    let shackle=(64..=121).contains(&shackle_r) && y<=-8;
    let stem=(-11..=-8).contains(&x) && (-8..=1).contains(&y);
    let open=(8..=11).contains(&x) && (-8..=-4).contains(&y);
    if border||key||shackle||stem||open {Some(WHITE)}else{None}
}
fn pixel(x:usize,y:usize,frame:Frame,cfg:Config,overlay:Overlay)->u16 {
    if let Some(c)=selection_pixel(x,y,overlay.selection) {return c;}
    if overlay.unlock {
        if let Some(c)=unlock_pixel(x,y) {return c;}
    }
    if let Some(c)=indicator_pixel(x,y,BUTTON_X,overlay.button,AMBER) {return c;}
    if let Some(c)=indicator_pixel(x,y,TOUCH_X,overlay.touch,CYAN) {return c;}
    if let Some(c)=battery_pixel(x,y,overlay.power) {return c;}
    if !frame.blank {
        if let Some((slot,_))=ring_sample(x,y,cfg) {
            if frame.rim_lit(slot) {return RIM;}
        }
    }
    if cfg.face_3d {return 0;}
    if let Some((col,row))=classic_glyph_cell(x,y) {
        let face=match frame.mood {Mood::Happy=>b'3',Mood::Neutral=>b'|',Mood::Sad=>b'('};
        let (ch,bit)=if col<5 {(b':',col)}else if col>5{(face,col-6)}else{return 0;};
        if glyph(ch)[row]&(1<<(4-bit))!=0{return WHITE;}
    }
    0
}
