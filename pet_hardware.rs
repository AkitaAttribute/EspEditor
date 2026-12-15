// Waveshare ESP32-S3-Touch-AMOLED-1.43 / 1.43-B.
// Board pinout and QSPI command format follow the vendor's factory examples.
// No external images or framebuffer allocation.
use esp_hal::{
    Blocking, delay::Delay,
    dma::{aligned::DmaAlignedMut,DmaRxBuf,DmaTxBuf}, dma_buffers,
    gpio::{Input, InputConfig, Level, Output, OutputConfig, Pull},
    i2c::master::{I2c,Config as I2cConfig},
    peripherals::Peripherals,
    spi::{Mode, master::{Spi, SpiDma, Config as SpiConfig, Command, Address, DataMode}},
    time::{Instant,Rate},
};
use super::pet_logic::{Config,Game,Frame,Mood,Debounce};
use esp_println::println;

const W: usize = 466;
const ROWS: usize = 8;
const BYTES: usize = W * ROWS * 2;
const WHITE: u16 = 0xffff;
const RIM: u16 = 0x07e0;
const TAU: f32 = core::f32::consts::TAU;

pub struct Hardware {
    spi: DisplayBus,
    touch: I2c<'static,Blocking>,
    button: Input<'static>,
    _power: Output<'static>,
    _reset: Output<'static>,
    game: Game,
    frame: Frame,
    last: Option<Frame>,
    button_edge: Debounce,
    touch_edge: Debounce,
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
        Err(e)=>{println!("[pet] LCD register 0x{:02x} read failed: {:?}",reg,e);None}
    }
}
fn select_panel(spi: &mut DisplayBus, fallback_co5300: bool, force: bool) -> bool {
    let a=read_register(spi,0xda);
    let b=read_register(spi,0xda);
    let c=read_register(spi,0xda);
    println!("[pet] LCD ID register 0xDA (3 reads): {:02x?}, {:02x?}, {:02x?}",a,b,c);
    if force {
        println!("[pet] Manual controller override selected");
        return fallback_co5300;
    }
    // Factory code selects SH8601 only when register 0xDA returns 0x86;
    // otherwise it uses CO5300, for which its expected ID is 0xFF.
    // All-high is ambiguous (could be an undriven bus), so say so explicitly.
    if [a,b,c].iter().filter(|v| **v==Some(0x86)).count()>=2 {
        println!("[pet] SH8601 ID confirmed");
        return false;
    }
    if a==Some(0xff)&&b==a&&c==a {
        println!("[pet] All-high ID: using vendor CO5300 path; ID alone does not prove communication");
        return true;
    }
    println!("[pet] LCD ID inconclusive; following Waveshare default CO5300 path (force_sh8601 available)");
    true
}
fn window(spi: &mut DisplayBus, y: usize, rows: usize, x_offset:u16) {
    let x0=x_offset.to_be_bytes();
    let x1=(W as u16-1+x_offset).to_be_bytes();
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
impl Hardware {
    pub fn new(p: Peripherals, c: Config, force_panel: bool) -> Self {
        let delay=Delay::new();
        println!("[pet] Initializing AMOLED; preferred controller: {}", if c.co5300 {"CO5300"}else{"SH8601"});
        let power=Output::new(p.GPIO42,Level::High,OutputConfig::default());
        let mut reset=Output::new(p.GPIO21,Level::High,OutputConfig::default());
        delay.delay_millis(120);
        reset.set_low();delay.delay_millis(120);reset.set_high();delay.delay_millis(120);
        println!("[pet] GPIO42 power on, GPIO21 reset complete");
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
        println!("[pet] QSPI DMA configured with manual GPIO9 CS at 1 MHz");
        let co5300=select_panel(&mut spi,c.co5300,force_panel);
        println!("[pet] Selected controller: {}",if co5300 {"CO5300"}else{"SH8601"});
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
            println!("[pet] CO5300 vendor-page, RGB565, brightness and display-on sequence transmitted");
        } else {
            command(&mut spi,0x36,&[0x00]);command(&mut spi,0x3a,&[0x55]);
            command(&mut spi,0x11,&[]);delay.delay_millis(120);
            command(&mut spi,0x44,&[0x01,0xd1]);command(&mut spi,0x35,&[0x00]);
            command(&mut spi,0x53,&[0x20]);delay.delay_millis(10);
            command(&mut spi,0x51,&[0x00]);delay.delay_millis(10);
            command(&mut spi,0x29,&[]);delay.delay_millis(10);
            command(&mut spi,0x51,&[0xff]);
            println!("[pet] SH8601 factory display-on sequence transmitted");
        }
        println!("[pet] Panel status: power mode 0x0A={:02x?}, pixel format 0x0C={:02x?}",read_register(&mut spi,0x0a),read_register(&mut spi,0x0c));
        // Use a conservative pixel clock, with the original QSPI wire format.
        spi.configure(40);
        println!("[pet] Startup display test: red, green, blue, white, black; 1000 ms total");
        let mut solid=[0u8;BYTES];
        let cycle_start=now();
        for (index,(name,color)) in [("RED",0xf800u16),("GREEN",0x07e0),("BLUE",0x001f),("WHITE",0xffff),("BLACK",0x0000)].into_iter().enumerate() {
            let bytes=color.to_be_bytes();
            for pixel in solid.chunks_exact_mut(2) {
                pixel.copy_from_slice(&bytes);
            }
            println!("[pet] Sending full-screen {} (RGB565 0x{:04x})",name,color);
            for y in (0..W).step_by(ROWS) {
                let rows=ROWS.min(W-y);
                strip(&mut spi,y,rows,co5300,&solid[..rows*W*2]);
            }
            // Include the SPI transfer time in each 200 ms slot; never add
            // a fixed hold on top of the transfer or accumulate timing drift.
            let deadline=cycle_start+200*(index as u64+1);
            let remaining=deadline.saturating_sub(now());
            println!("[pet] {} transfer complete; remaining slot {} ms",name,remaining);
            delay.delay_millis(deadline.saturating_sub(now()) as u32);
        }
        println!("[pet] Startup color cycle completed in {} ms; starting virtual pet",now().saturating_sub(cycle_start));
        let mut touch=I2c::new(p.I2C0,I2cConfig::default().with_frequency(Rate::from_khz(400))).unwrap()
            .with_sda(p.GPIO47).with_scl(p.GPIO48);
        match touch.write(0x38u8,&[0,0]) {
            Ok(())=>println!("[pet] FT3168 touch controller acknowledged"),
            Err(e)=>println!("[pet] FT3168 initialization failed: {:?}",e),
        }
        let button=Input::new(p.GPIO0,InputConfig::default().with_pull(Pull::Up));
        let mut game=Game::new(c,now());let frame=game.update(now());
        let mut hw=Self{spi,touch,button,_power:power,_reset:reset,game,frame,last:None,
            button_edge:Debounce::default(),touch_edge:Debounce::default(),last_heartbeat:0,co5300};
        println!("[pet] Drawing initial frame");
        hw.render();
        println!("[pet] Initial frame transmitted; game loop running");
        hw.game=Game::new(c,now());hw.frame=hw.game.update(now());
        hw
    }
    pub fn tick(&mut self) {
        let time=now();
        self.frame=self.game.update(time);
        if time.saturating_sub(self.last_heartbeat)>=1000 {
            self.last_heartbeat=time;
            println!("[pet] Alive: mood={:?} completed={} blank={}",self.frame.mood,self.frame.completed,self.frame.blank);
        }
    }
    pub fn input(&mut self) {
        let mut count=[0u8;1];
        let touched=self.touch.write_read(0x38u8,&[0x02],&mut count).is_ok() && (count[0]&0x0f)!=0;
        let tap=self.touch_edge.sample(touched);
        let press=self.button_edge.sample(self.button.is_low());
        if (tap||press)&&self.game.comfort(){self.frame=self.game.update(now());println!("[pet] Comfort applied: {:?}; next mood decrease protected",self.frame.mood);}
    }
    pub fn render(&mut self) {
        if self.last==Some(self.frame){return;}
        let mut pixels=[0u8;BYTES];
        let cfg=self.game.config;
        // Render only when the visible state changes; strip DMA keeps memory bounded.
        for y in (0..W).step_by(ROWS) {
            let rows=ROWS.min(W-y);
            for row in 0..rows {
                for x in 0..W {
                    let (lx,ly)=match cfg.rotation {
                        90=>(y+row,W-1-x),180=>(W-1-x,W-1-y-row),
                        270=>(W-1-y-row,x),_=>(x,y+row),
                    };
                    let color=pixel(lx,ly,self.frame,cfg).to_be_bytes();
                    let offset=(row*W+x)*2;
                    pixels[offset]=color[0];pixels[offset+1]=color[1];
                }
            }
            strip(&mut self.spi,y,rows,self.co5300,&pixels[..rows*W*2]);
        }
        self.last=Some(self.frame);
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
fn pixel(x:usize,y:usize,frame:Frame,cfg:Config)->u16 {
    let cx=(W as f32-1.0)*0.5;
    let dx=x as f32-cx;let dy=y as f32-cx;
    let outer=cx-1.0;let inner=outer-cfg.rim_px as f32;
    let r2=dx*dx+dy*dy;
    if !frame.blank && r2>=inner*inner && r2<=outer*outer {
        // Clockwise from 12 o'clock; angular slots narrow at the inner radius.
        let angle=(libm::atan2f(dx,-dy)+TAU)%TAU;
        let step=TAU/cfg.segments as f32;
        let slot=(angle/step) as u32;
        let local=angle-slot as f32*step;
        let half_gap=cfg.gap_px as f32/(2.0*outer);
        if local>=half_gap && local<=step-half_gap &&
            (slot<frame.completed || (slot==frame.completed&&frame.blinking)) {return RIM;}
    }
    const SCALE:usize=12;
    const WIDTH:usize=11*SCALE;
    const HEIGHT:usize=7*SCALE;
    let left=(W-WIDTH)/2;let top=(W-HEIGHT)/2;
    if x>=left&&x<left+WIDTH&&y>=top&&y<top+HEIGHT {
        let col=(x-left)/SCALE;let row=(y-top)/SCALE;
        let face=match frame.mood {Mood::Happy=>b'3',Mood::Neutral=>b'|',Mood::Sad=>b'('};
        let (ch,bit)=if col<5 {(b':',col)}else if col>5{(face,col-6)}else{return 0;};
        if glyph(ch)[row]&(1<<(4-bit))!=0{return WHITE;}
    }
    0
}
