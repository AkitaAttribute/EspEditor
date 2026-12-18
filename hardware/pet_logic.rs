// Hardware-independent virtual pet state; compiled on host for tests.
#[derive(Clone, Copy, Debug)]
pub struct Config {
    pub segments: u32,
    pub segment_ms: u64,
    pub blank_ms: u64,
    pub blink_ms: u64,
    pub rim_px: u16,
    pub gap_px: u16,
    pub rotation: u16,
    pub face_3d: bool,
    pub dog_face: bool,
    pub stretch_face: bool,
    pub co5300: bool,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FaceMode {Classic,Head,Dog,Dinosaur}
impl FaceMode {
    pub fn next(self,right:bool)->Self {
        use FaceMode::*;
        match (self,right) {
            (Classic,true)|(Dog,false)=>Head,
            (Head,true)|(Dinosaur,false)=>Dog,
            (Dog,true)|(Classic,false)=>Dinosaur,
            (Dinosaur,true)|(Head,false)=>Classic,
        }
    }
}
impl Config {
    pub fn face_mode(self)->FaceMode {
        if self.stretch_face {FaceMode::Dinosaur}
        else if self.dog_face {FaceMode::Dog}
        else if self.face_3d {FaceMode::Head}
        else {FaceMode::Classic}
    }
    pub fn set_face_mode(&mut self,mode:FaceMode) {
        self.face_3d=mode!=FaceMode::Classic;
        self.dog_face=mode==FaceMode::Dog;
        self.stretch_face=mode==FaceMode::Dinosaur;
    }
}
pub const SELECT_HIDDEN_MS:u64=1000;
pub const SELECT_DRAW_MS:u64=2000;
pub const SELECT_BANDS:u16=480;
// Logical screen coordinates, before the common display rotation.
// The status rectangles are separated from both the blue ring and the
// largest central face region (110..356 on each axis).
pub const BUTTON_RECT:(usize,usize,usize,usize)=(106,82,24,24);
pub const TOUCH_RECT:(usize,usize,usize,usize)=(336,82,24,24);
pub const BATTERY_RECT:(usize,usize,usize,usize)=(208,46,52,24);
pub const SELECT_INNER:f32=210.0;
pub const SELECT_OUTER:f32=214.0;
pub const INDICATOR_Y:i32=94;
pub const BUTTON_X:i32=118;
pub const TOUCH_X:i32=348;
// The source glyphs are horizontal emoticons; rotate the entire text
// layout clockwise so the eyes are above the mouth in logical space.
pub fn classic_glyph_cell(x:usize,y:usize)->Option<(usize,usize)> {
    const W:usize=466;
    const SCALE:usize=12;
    let (sx,sy)=(y,W-1-x);
    let left=(W-11*SCALE)/2;let top=(W-7*SCALE)/2;
    if sx>=left && sx<left+11*SCALE && sy>=top && sy<top+7*SCALE {
        Some(((sx-left)/SCALE,(sy-top)/SCALE))
    }else{None}
}
pub fn physical_rect(x:usize,y:usize,w:usize,h:usize,rotation:u16)->(usize,usize,usize,usize) {
    const W:usize=466;
    match rotation {
        90=>(W-y-h,x,h,w),180=>(W-x-w,W-y-h,w,h),
        270=>(y,W-x-w,h,w),_=>(x,y,w,h),
    }
}
#[derive(Clone,Copy,Debug,PartialEq,Eq)]
pub enum SelectAction {None,Comfort,Enter,Exit,Next,Previous}
#[derive(Default)]
pub struct FaceSelector {
    pub active:bool,hold:Option<u64>,consumed:bool,
    contact:bool,anchor:Option<(i32,i32)>,last:Option<(i32,i32)>,
}
impl FaceSelector {
    pub fn holding(&self)->bool {self.hold.is_some()}
    pub fn blocks_face(&self)->bool {self.active || self.holding()}
    pub fn button(&mut self,down:bool,time:u64)->SelectAction {
        if down {
            let start=*self.hold.get_or_insert(time);
            if !self.consumed && time.saturating_sub(start)>=SELECT_HIDDEN_MS+SELECT_DRAW_MS {
                self.consumed=true;
                self.active=!self.active;
                self.anchor=None;
                return if self.active {SelectAction::Enter}else{SelectAction::Exit};
            }
        } else if let Some(start)=self.hold.take() {
            let short=!self.consumed && !self.active && time.saturating_sub(start)<SELECT_HIDDEN_MS;
            self.consumed=false;
            self.anchor=None;
            if short {return SelectAction::Comfort;}
        }
        SelectAction::None
    }
    pub fn progress(&self,time:u64)->u16 {
        let base=if self.active {SELECT_BANDS}else{0};
        if self.consumed {return base;}
        if let Some(start)=self.hold {
            let elapsed=time.saturating_sub(start).saturating_sub(SELECT_HIDDEN_MS).min(SELECT_DRAW_MS);
            let count=(elapsed*u64::from(SELECT_BANDS)/SELECT_DRAW_MS) as u16;
            if self.active {SELECT_BANDS-count}else{count}
        }else{base}
    }
    pub fn unlock_hit(x:i32,y:i32)->bool {(207..=259).contains(&x)&&(365..=419).contains(&y)}
    pub fn touch(&mut self,point:Option<(i32,i32)>,touched:bool)->SelectAction {
        if touched {
            if !self.contact {
                self.contact=true;
                self.anchor=if self.active && !self.holding(){point}else{None};
            }
            if let Some(p)=point {self.last=Some(p);}
            if !self.active || self.holding() {self.anchor=None;return SelectAction::None;}
            if let (Some((sx,sy)),Some((x,y)))=(self.anchor,point) {
                let dx=x-sx;let dy=y-sy;
                if !Self::unlock_hit(sx,sy) && dx.abs()>=45 && dx.abs()>dy.abs() {
                    self.anchor=None;
                    return if dx>0 {SelectAction::Next}else{SelectAction::Previous};
                }
            }
        } else {
            self.contact=false;
            let anchor=self.anchor.take();
            let last=self.last.take();
            if self.active && !self.holding() {
                if let (Some((sx,sy)),Some((x,y)))=(anchor,last) {
                    if Self::unlock_hit(sx,sy) && Self::unlock_hit(x,y) &&
                        (x-sx).abs()<24 && (y-sy).abs()<24 {
                        self.active=false;
                        return SelectAction::Exit;
                    }
                }
            }
        }
        SelectAction::None
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mood { Happy, Neutral, Sad }
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub mood: Mood,
    pub completed: u32,
    pub blinking: bool,
    pub blank: bool,
}
impl Frame {
    pub fn rim_lit(self,slot:u32)->bool {
        !self.blank && (slot<self.completed || (slot==self.completed && self.blinking))
    }
}
// Spatial resolution, not an animation frame count: each consecutive
// display transaction advances by at most three outer-edge pixels.
pub fn sweep_chunks(span:f32,radius:f32)->usize {
    ((span*radius/3.0) as usize+1).max(1)
}
// Tenths of a degree, avoiding floating-point equality for dirty tracking.
#[derive(Clone,Copy,Debug,Default,PartialEq,Eq)]
pub struct HeadPose {pub yaw:i32,pub pitch:i32}
#[derive(Default)]
pub struct HeadDrag {pub pose:HeadPose,last:Option<(i32,i32)>}
impl HeadDrag {
    pub fn sample(&mut self,point:Option<(i32,i32)>) {
        if let (Some((x,y)),Some((px,py)))=(point,self.last) {
            self.pose.yaw=(self.pose.yaw+(x-px)*8).rem_euclid(3600);
            self.pose.pitch=(self.pose.pitch+(y-py)*8).clamp(-750,750);
        }
        self.last=point;
    }
}
// A single-finger grab in logical display pixels. A release keeps its
// anchor while the displacement decays, with a small elastic overshoot.
#[derive(Clone,Copy,Debug,Default,PartialEq,Eq)]
pub struct StretchPose {pub x:i32,pub y:i32,pub dx:i32,pub dy:i32}
#[derive(Default)]
pub struct FaceStretch {
    grab:Option<(i32,i32)>, contact:bool, pose:StretchPose,
    release_ms:Option<u64>,
}
impl FaceStretch {
    pub fn sample(&mut self,point:Option<(i32,i32)>,time:u64) {
        match point {
            Some((x,y))=>{
                if !self.contact {
                    self.contact=true;
                    let (cx,cy)=(x-233,y-233);
                    if cx*cx+cy*cy<=92*92 {
                        self.grab=Some((x,y));
                        self.pose=StretchPose{x,y,dx:0,dy:0};
                        self.release_ms=None;
                    }
                }
                if let Some((gx,gy))=self.grab {
                    self.pose.dx=(x-gx).clamp(-65,65);
                    self.pose.dy=(y-gy).clamp(-65,65);
                }
            },
            None=>{
                if self.grab.take().is_some() {self.release_ms=Some(time);}
                self.contact=false;
            }
        }
    }
    pub fn visual(&self,time:u64)->StretchPose {
        let mut p=self.pose;
        if let Some(start)=self.release_ms {
            let elapsed=time.saturating_sub(start);
            let factor=match elapsed {
                0..=180=>{let t=180-elapsed as i32; t*t*1000/(180*180)},
                181..=245=>-((elapsed as i32-180)*100/65),
                246..=330=>-((330-elapsed as i32)*100/85),
                _=>0,
            };
            p.dx=p.dx*factor/1000;p.dy=p.dy*factor/1000;
        }
        if p.dx==0 && p.dy==0 {StretchPose::default()}else{p}
    }
}
// Smooth compact falloff in the projected face; back-side vertices are
// anchored progressively so the grab deforms actual 3D geometry.
pub fn stretch_weight(px:f32,py:f32,z:f32,grab:StretchPose)->f32 {
    let x=px-grab.x as f32;let y=py-grab.y as f32;
    let radial=(1.0-(x*x+y*y)/(68.0*68.0)).clamp(0.0,1.0);
    radial*radial*((z+0.45)/0.9).clamp(0.0,1.0)
}
// FT3168 TD_STATUS, P1_XH/XL and P1_YH/YL, all in one coherent read.
pub fn touch_point(report:[u8;5])->Option<(usize,usize)> {
    if report[0]&0x0f==0 {return None;}
    let x=(usize::from(report[1]&0x0f)<<8)|usize::from(report[2]);
    let y=(usize::from(report[3]&0x0f)<<8)|usize::from(report[4]);
    if x<466 && y<466 {Some((x,y))}else{None}
}
pub struct Game {
    pub config: Config,
    pub mood: Mood,
    start_ms: u64,
    events: u64,
    comfort_used: bool,
}
impl Game {
    pub fn new(config: Config, now: u64) -> Self {
        Self { config, mood: Mood::Happy, start_ms: now, events: 0, comfort_used: false }
    }
    pub fn update(&mut self, now: u64) -> Frame {
        let elapsed = now.saturating_sub(self.start_ms);
        let active = self.config.segment_ms * u64::from(self.config.segments);
        let cycle = active + self.config.blank_ms;
        let events = if elapsed < active { 0 } else { 1 + (elapsed - active) / cycle };
        if events > self.events {
            // Successful comfort cancels the next scheduled mood decrease.
            // The rim still cycles, and the allowance renews even when decay
            // is skipped, so a sad pet can recover over consecutive rotations.
            let losses = (events - self.events).saturating_sub(u64::from(self.comfort_used));
            if losses > 0 {
                self.mood = match (self.mood, losses) {
                    (Mood::Happy, 1) => Mood::Neutral,
                    _ => Mood::Sad,
                };
            }
            self.events = events;
            // Blank period belongs to the following comfort allowance.
            self.comfort_used = false;
        }
        let phase = elapsed % cycle;
        let blank = phase >= active;
        Frame { mood: self.mood, completed: if blank {0} else {(phase / self.config.segment_ms) as u32},
            blinking: !blank && (phase % self.config.segment_ms / self.config.blink_ms) % 2 == 0,
            blank }
    }
    pub fn comfort(&mut self) -> bool {
        if self.comfort_used || self.mood == Mood::Happy { return false; }
        self.mood = match self.mood { Mood::Sad => Mood::Neutral, _ => Mood::Happy };
        self.comfort_used = true;
        true
    }
}
// Accept the first valid down report; debounce only the release so a
// short press cannot be lost waiting for a second positive sample.
#[derive(Default)]
pub struct Debounce { held: bool, release_since: Option<u64> }
impl Debounce {
    pub fn sample(&mut self, down: bool, now: u64) -> bool {
        if down {
            self.release_since=None;
            if !self.held {self.held=true;return true;}
        } else if self.held {
            let since=*self.release_since.get_or_insert(now);
            if now.saturating_sub(since)>=20 {self.held=false;self.release_since=None;}
        }
        false
    }
    pub fn held(&self)->bool {self.held}
    // A failed I2C transaction is not evidence of a release.
    pub fn missing_report(&mut self) {self.release_since=None;}
}

// A captured tap stays pending until its indicator actually reaches the
// display; hold the visible flash for 150 ms from presentation.
#[derive(Default)]
pub struct PressIndicator { down: bool, pending: bool, visible_until: u64 }
impl PressIndicator {
    pub fn sample(&mut self, down: bool, now: u64) {
        if down && !self.down {self.pending=true;self.visible_until=now.saturating_add(150);}
        self.down=down;
    }
    pub fn visible(&self, now: u64) -> bool {self.down || self.pending || now < self.visible_until}
    pub fn take_pending(&mut self)->bool {core::mem::take(&mut self.pending)}
    pub fn presented(&mut self, now:u64) {
        self.visible_until=self.visible_until.max(now.saturating_add(150));
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PowerStatus { Unknown, External, Battery(u8) }

// The 200k/100k divider measures VCC, not the cell directly on USB.
// Five bars approximate a typical 4.2 V single-cell Li-ion discharge curve.
pub fn power_status(mv: u16) -> PowerStatus {
    if mv >= 4400 && mv <= 5500 { return PowerStatus::External; }
    if !(2800..4400).contains(&mv) { return PowerStatus::Unknown; }
    const CURVE: [(u16, u8); 7] = [(3300,0),(3500,5),(3650,15),(3750,35),
        (3850,60),(4000,85),(4200,100)];
    let percent = if mv <= CURVE[0].0 { 0 } else if mv >= 4200 { 100 } else {
        let mut percent=0;
        for pair in CURVE.windows(2) {
            let (lo,lp)=pair[0]; let (hi,hp)=pair[1];
            if mv <= hi {
                percent=lp+((u32::from(mv-lo)*u32::from(hp-lp))/u32::from(hi-lo)) as u8;
                break;
            }
        }
        percent
    };
    PowerStatus::Battery(percent.div_ceil(20))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn cfg() -> Config { Config {segments:5,segment_ms:5000,blank_ms:5000,
        blink_ms:500,rim_px:8,gap_px:4,rotation:270,face_3d:false,dog_face:false,stretch_face:false,co5300:false} }
    #[test] fn pulse_targets_keep_original_timing() {
        let mut g=Game::new(cfg(),0);
        for slot in 0..5 {
            let start=u64::from(slot)*5000;
            assert!(g.update(start).rim_lit(slot));
            assert!(g.update(start+499).rim_lit(slot));
            let dark=g.update(start+500);
            assert!(!dark.rim_lit(slot));
            assert!(!g.update(start+999).rim_lit(slot));
            assert!(g.update(start+1000).rim_lit(slot));
            if slot>0 {assert!(dark.rim_lit(slot-1));}
            assert!(!dark.rim_lit(slot+1));
        }
        assert!(!g.update(25000).rim_lit(0));
    }
    #[test] fn clockwise_sweep_has_pixel_scale_resolution() {
        let radius=231.5;
        for count in [1,5,12,120] {
            let span=core::f32::consts::TAU/count as f32;
            let n=sweep_chunks(span,radius);
            assert!(span*radius/n as f32<=3.0);
            let mut previous=0.0;
            for i in 1..=n {
                let next=span*i as f32/n as f32;
                assert!(next>previous);
                previous=next;
            }
            assert!((previous-span).abs()<0.00001);
        }
        assert!(sweep_chunks(core::f32::consts::TAU/5.0,radius)>90);
    }
    #[test] fn status_rectangles_clear_ring_and_face() {
        for rect in [BUTTON_RECT,TOUCH_RECT,BATTERY_RECT] {
            let (x,y,w,h)=rect;
            for px in x..x+w {for py in y..y+h {
                let dx=px as f32-232.5;let dy=py as f32-232.5;
                // Include the extra margins used by angular DMA rectangles.
                assert!(dx*dx+dy*dy<(SELECT_INNER-10.0)*(SELECT_INNER-10.0));
                assert!(!(110..356).contains(&px) || !(110..356).contains(&py));
            }}
            for rotation in [0,90,180,270] {
                let (px,py,pw,ph)=physical_rect(x,y,w,h,rotation);
                assert_eq!(pw*ph,w*h);
                assert_eq!(px%2,0);assert_eq!(py%2,0);
                assert!(px+pw<=466 && py+ph<=466);
            }
        }
    }
    #[test] fn classic_eyes_above_mouth_and_horizontal() {
        // Original colon pixels at row 2 and 4, column 2 become
        // horizontally separated eyes on one logical screen row.
        assert_eq!(classic_glyph_cell(244,197),Some((2,2)));
        assert_eq!(classic_glyph_cell(220,197),Some((2,4)));
        assert_eq!(classic_glyph_cell(232,269),Some((8,3)));
        assert_eq!(classic_glyph_cell(233,150),None);
    }
    #[test] fn selector_timing_and_cancel() {
        let mut s=FaceSelector::default();
        assert_eq!(s.button(true,10),SelectAction::None);
        assert!(s.blocks_face());assert_eq!(s.progress(1009),0);
        assert_eq!(s.progress(2010),SELECT_BANDS/2);
        assert_eq!(s.button(false,2010),SelectAction::None);
        assert_eq!(s.progress(2010),0);assert!(!s.blocks_face());
        s.button(true,3000);
        assert_eq!(s.button(true,5999),SelectAction::None);
        assert_eq!(s.button(true,6000),SelectAction::Enter);
        assert_eq!(s.progress(6000),SELECT_BANDS);
        assert_eq!(s.button(true,10000),SelectAction::None);
        s.button(false,10001);s.button(true,11000);
        assert_eq!(s.progress(11999),SELECT_BANDS);
        assert_eq!(s.progress(13000),SELECT_BANDS/2);
        assert_eq!(s.button(true,14000),SelectAction::Exit);
        assert_eq!(s.progress(14000),0);
        s.button(false,14010);assert!(!s.blocks_face());
        s.button(true,15000);assert_eq!(s.button(false,15100),SelectAction::Comfort);
    }
    #[test] fn selector_swipes_and_icon() {
        let mut s=FaceSelector::default();
        s.button(true,0);s.button(true,3000);s.button(false,3010);
        assert_eq!(s.touch(Some((120,220)),true),SelectAction::None);
        assert_eq!(s.touch(Some((190,220)),true),SelectAction::Next);
        assert_eq!(s.touch(Some((300,220)),true),SelectAction::None);
        s.touch(None,false);
        s.touch(Some((300,220)),true);
        assert_eq!(s.touch(Some((230,225)),true),SelectAction::Previous);
        s.touch(None,false);
        s.touch(Some((233,390)),true);
        assert_eq!(s.touch(None,false),SelectAction::Exit);
        assert!(!s.active);
        let mut c=cfg();c.set_face_mode(FaceMode::Dinosaur);
        assert_eq!(c.face_mode(),FaceMode::Dinosaur);
        assert_eq!(c.face_mode().next(true),FaceMode::Classic);
        assert_eq!(FaceMode::Classic.next(false),FaceMode::Dinosaur);
        c.set_face_mode(FaceMode::Dog);assert!(c.face_3d && c.dog_face && !c.stretch_face);
    }
    #[test] fn face_stretch_grabs_locally_and_springs_back() {
        let mut s=FaceStretch::default();
        s.sample(Some((233,233)),100);
        assert_eq!(s.visual(100),StretchPose::default());
        s.sample(Some((273,213)),110);
        let held=StretchPose{x:233,y:233,dx:40,dy:-20};
        assert_eq!(s.visual(110),held);
        assert_eq!(s.visual(500),held);
        s.sample(None,500);
        assert_eq!(s.visual(500),held);
        assert!(s.visual(590).dx>0 && s.visual(590).dx<40);
        assert!(s.visual(745).dx<0);
        assert_eq!(s.visual(830),StretchPose::default());
        s.sample(Some((20,20)),900);s.sample(Some((233,233)),920);
        assert_eq!(s.visual(920),StretchPose::default());
        s.sample(None,930);s.sample(Some((240,230)),940);
        s.sample(Some((465,0)),950);
        assert_eq!(s.visual(950),StretchPose{x:240,y:230,dx:65,dy:-65});
    }
    #[test] fn stretch_falloff_is_local_and_front_weighted() {
        let p=StretchPose{x:233,y:233,dx:40,dy:0};
        assert_eq!(stretch_weight(233.0,233.0,0.8,p),1.0);
        assert!(stretch_weight(260.0,233.0,0.8,p)<1.0);
        assert_eq!(stretch_weight(310.0,233.0,0.8,p),0.0);
        assert_eq!(stretch_weight(233.0,233.0,-0.8,p),0.0);
    }
    #[test] fn head_drag_reanchors_and_clamps() {
        let mut drag=HeadDrag::default();
        drag.sample(Some((100,100)));assert_eq!(drag.pose,HeadPose::default());
        drag.sample(Some((125,80)));assert_eq!(drag.pose,HeadPose{yaw:200,pitch:-160});
        drag.sample(None);drag.sample(Some((300,400)));
        assert_eq!(drag.pose,HeadPose{yaw:200,pitch:-160});
        drag.sample(Some((300,0)));assert_eq!(drag.pose.pitch,-750);
        drag.sample(Some((300,465)));assert_eq!(drag.pose.pitch,750);
        drag.sample(Some((0,465)));assert_eq!(drag.pose.yaw,1400);
    }
    #[test] fn ft3168_coordinate_packet() {
        assert_eq!(touch_point([1,0x81,0x23,0x01,0x45]),Some((291,325)));
        assert_eq!(touch_point([0,0,0,0,0]),None);
        assert_eq!(touch_point([1,0x0f,0xff,0,0]),None);
    }
    #[test] fn timeline() {
        let mut g=Game::new(cfg(),0);
        assert_eq!(g.update(0),Frame{mood:Mood::Happy,completed:0,blinking:true,blank:false});
        assert!(!g.update(500).blinking);
        assert_eq!(g.update(5000).completed,1);
        assert_eq!(g.update(24999).completed,4);
        assert!(g.update(25000).blank);
        assert_eq!(g.mood,Mood::Neutral);
        assert!(g.update(29999).blank);
        assert_eq!(g.update(30000).completed,0);
        assert_eq!(g.update(55000).mood,Mood::Sad);
        assert_eq!(g.update(85000).mood,Mood::Sad);
    }
    #[test] fn comfort_once_including_blank() {
        let mut g=Game::new(cfg(),0);
        assert!(!g.comfort());
        g.update(55000);
        assert!(g.comfort()); assert_eq!(g.mood,Mood::Neutral);
        assert!(!g.comfort()); g.update(60000); assert!(!g.comfort());
        // The protected boundary renews the allowance without losing mood.
        assert_eq!(g.update(85000).mood,Mood::Neutral);
        assert!(g.comfort()); assert_eq!(g.mood,Mood::Happy);
        assert!(!g.comfort());
        assert_eq!(g.update(115000).mood,Mood::Happy);
        // No successful interaction in the next cycle: decay resumes.
        assert_eq!(g.update(145000).mood,Mood::Neutral);
        assert_eq!(g.update(175000).mood,Mood::Sad);
    }
    #[test] fn comfort_does_not_reset_rim_or_accumulate_protection() {
        let mut g=Game::new(cfg(),0);
        g.update(55000);
        let before=g.update(71000);
        assert!(g.comfort());
        let after=g.update(71000);
        assert_eq!(before.completed,after.completed);
        assert_eq!(before.blinking,after.blinking);
        assert_eq!(before.blank,after.blank);
        assert_eq!(after.mood,Mood::Neutral);
        assert!(!g.comfort());
        // Two elapsed boundaries: skip exactly one, then decay normally.
        assert_eq!(g.update(115000).mood,Mood::Sad);
    }
    #[test] fn different_count_and_time() {
        let mut c=cfg(); c.segments=10; c.segment_ms=1000;
        let mut g=Game::new(c,100);
        assert_eq!(g.update(9100).completed,9);
        assert!(g.update(10100).blank);
        assert!(!g.update(15100).blank);
        assert_eq!(c.rim_px,8);
    }
    #[test] fn press_indicator_independent_and_visible_for_quick_taps() {
        let mut button=PressIndicator::default();
        let mut touch=PressIndicator::default();
        assert!(!button.visible(0));
        button.sample(true,100); button.sample(false,120);
        assert!(button.visible(249)); assert!(button.visible(1000));
        assert!(button.take_pending()); button.presented(1000);
        assert!(button.visible(1149)); assert!(!button.visible(1150));
        assert!(!touch.visible(120));
        touch.sample(true,300);
        assert!(touch.take_pending()); touch.presented(300);
        assert!(touch.visible(900));
        touch.sample(false,900); assert!(!touch.visible(900));
    }
    #[test] fn voltage_bars_and_external_power() {
        assert_eq!(power_status(0),PowerStatus::Unknown);
        assert_eq!(power_status(3300),PowerStatus::Battery(0));
        assert_eq!(power_status(3500),PowerStatus::Battery(1));
        assert_eq!(power_status(3750),PowerStatus::Battery(2));
        assert_eq!(power_status(3850),PowerStatus::Battery(3));
        assert_eq!(power_status(4000),PowerStatus::Battery(5));
        assert_eq!(power_status(4200),PowerStatus::Battery(5));
        assert_eq!(power_status(4900),PowerStatus::External);
        assert_eq!(power_status(6000),PowerStatus::Unknown);
        let mut last=0;
        for mv in 3300..=4200 {
            if let PowerStatus::Battery(bars)=power_status(mv) {
                assert!(bars>=last && bars<=5); last=bars;
            } else { panic!("unexpected power status"); }
        }
    }
    #[test] fn single_sample_tap_and_failed_touch_report() {
        let mut d=Debounce::default();
        assert!(d.sample(true,0));
        assert!(!d.sample(false,5));
        d.missing_report();
        assert!(!d.sample(false,50)); assert!(d.held());
        assert!(!d.sample(false,70)); assert!(!d.held());
        assert!(d.sample(true,75));
    }
    #[test] fn held_button() {
        let mut d=Debounce::default();
        assert!(d.sample(true,0)); assert!(!d.sample(true,5));
        assert!(!d.sample(false,10)); assert!(!d.sample(true,15)); // bounce
        assert!(!d.sample(false,20)); assert!(!d.sample(false,39)); assert!(d.held());
        assert!(!d.sample(false,40)); assert!(!d.held());
        assert!(d.sample(true,45)); // independent quick press
        assert!(!d.sample(true,1000));
    }
}
