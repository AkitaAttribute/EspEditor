// Host-only harness: use standard floating point functions in place of libm.
extern crate self as libm;
pub fn sinf(x:f32)->f32 {x.sin()}
pub fn cosf(x:f32)->f32 {x.cos()}
pub fn sqrtf(x:f32)->f32 {x.sqrt()}
#[allow(dead_code)]
mod pet_logic;
#[allow(dead_code)]
mod pet_head;
