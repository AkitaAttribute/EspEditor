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
    pub co5300: bool,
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
// Two consecutive equal samples required; each held input produces one edge.
#[derive(Default)]
pub struct Debounce { stable: bool, last: bool }
impl Debounce {
    pub fn sample(&mut self, down: bool) -> bool {
        let mut edge = false;
        if down == self.last && down != self.stable {
            self.stable = down;
            edge = down;
        }
        self.last = down;
        edge
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn cfg() -> Config { Config {segments:5,segment_ms:5000,blank_ms:5000,
        blink_ms:500,rim_px:8,gap_px:4,rotation:270,co5300:false} }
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
    #[test] fn held_button() {
        let mut d=Debounce::default();
        assert!(!d.sample(true)); assert!(d.sample(true)); assert!(!d.sample(true));
        assert!(!d.sample(false)); assert!(!d.sample(false));
        assert!(!d.sample(true)); assert!(d.sample(true));
    }
}
