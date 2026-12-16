// Small software 3D renderer: opaque flat-shaded triangles, perspective,
// strip-local depth buffer, no heap, GPU, external assets or full framebuffer.
use super::pet_logic::{HeadPose,Mood};
pub const HEAD_SIDE:usize=190;
pub const HEAD_LEFT:usize=138;
pub const HEAD_ROWS:usize=8;
const MAX_TRIANGLES:usize=128;
const SIDES:usize=8;
const RINGS:[(f32,f32,f32);4]=[(0.84,0.48,0.47),(0.35,0.83,0.72),(-0.36,0.78,0.68),(-0.78,0.48,0.43)];
#[derive(Clone,Copy)]
struct Vec3 {x:f32,y:f32,z:f32}
fn v(x:f32,y:f32,z:f32)->Vec3 {Vec3{x,y,z}}
#[derive(Clone,Copy,Default)]
struct Point {x:i32,y:i32,z:i32}
#[derive(Clone,Copy,Default)]
struct Triangle {p:[Point;3],color:u16}
pub struct HeadMesh {triangles:[Triangle;MAX_TRIANGLES],count:usize,sy:f32,cy:f32,sp:f32,cp:f32,rotation:u16}
impl HeadMesh {
    pub fn new(pose:HeadPose,mood:Mood,rotation:u16)->Self {
        let yaw=pose.yaw as f32*core::f32::consts::PI/1800.0;
        let pitch=pose.pitch as f32*core::f32::consts::PI/1800.0;
        let mut m=Self{triangles:[Triangle::default();MAX_TRIANGLES],count:0,
            sy:libm::sinf(yaw),cy:libm::cosf(yaw),sp:libm::sinf(pitch),cp:libm::cosf(pitch),rotation};
        let mut rings=[[v(0.0,0.0,0.0);SIDES];4];
        for (r,(y,rx,rz)) in RINGS.into_iter().enumerate() {
            for i in 0..SIDES {
                let a=(i as f32+0.5)*core::f32::consts::TAU/SIDES as f32;
                rings[r][i]=v(rx*libm::sinf(a),y,rz*libm::cosf(a));
            }
        }
        let skin=match mood {Mood::Happy=>[74,201,205],Mood::Neutral=>[104,164,214],Mood::Sad=>[158,142,208]};
        for i in 0..SIDES {
            let j=(i+1)%SIDES;
            m.tri(v(0.0,1.0,0.0),rings[0][i],rings[0][j],skin,true);
            for r in 0..3 {
                m.tri(rings[r][i],rings[r+1][i],rings[r][j],skin,true);
                m.tri(rings[r][j],rings[r+1][i],rings[r+1][j],skin,true);
            }
            m.tri(v(0.0,-0.91,0.0),rings[3][j],rings[3][i],skin,true);
        }
        // Eyes and mouth are 3D geometry in head space, not screen-space stickers.
        // Their slight surface offset makes them visible in front and occluded behind.
        for side in [-1.0f32,1.0] {
            let x=side*0.32;
            m.quad(v(x-0.11,0.26,0.70),v(x+0.11,0.26,0.70),
                v(x+0.09,0.045,0.72),v(x-0.09,0.045,0.72),[15,26,43],false);
            m.quad(v(x-0.045,0.215,0.72),v(x+0.025,0.215,0.72),
                v(x+0.025,0.145,0.73),v(x-0.045,0.145,0.73),[245,250,255],false);
        }
        let nose=v(0.0,-0.07,0.96);
        let nl=v(-0.13,-0.16,0.66);let nr=v(0.13,-0.16,0.66);let nt=v(0.0,0.16,0.69);
        m.tri(nt,nl,nose,skin,true);m.tri(nt,nose,nr,skin,true);m.tri(nl,nr,nose,skin,true);
        let ends=match mood {Mood::Happy=>-0.25,Mood::Neutral=>-0.37,Mood::Sad=>-0.46};
        let middle=match mood {Mood::Happy=>-0.45,Mood::Neutral=>-0.37,Mood::Sad=>-0.28};
        let xs=[-0.30,-0.15,0.0,0.15,0.30];
        let ys=[ends,(ends+middle)*0.5,middle,(ends+middle)*0.5,ends];
        for i in 0..4 {
            let x=xs[i];let nx=xs[i+1];let y=ys[i];let ny=ys[i+1];
            // lower face tapers: keep the narrow mouth just above its surface
            let z=0.70;let nz=0.70;
            m.quad(v(x,y+0.033,z),v(nx,ny+0.033,nz),
                v(nx,ny-0.033,nz),v(x,y-0.033,z),[18,29,44],false);
        }
        m
    }
    fn rotate(&self,p:Vec3)->Vec3 {
        let x=p.x*self.cy+p.z*self.sy;let z=p.z*self.cy-p.x*self.sy;
        v(x,p.y*self.cp-z*self.sp,p.y*self.sp+z*self.cp)
    }
    fn project(&self,p:Vec3)->Point {
        let scale=72.0*4.0/(4.0-p.z);
        let x=p.x*scale;let y=-p.y*scale;
        let (x,y)=match self.rotation {90=>(-y,x),180=>(-x,-y),270=>(y,-x),_=>(x,y)};
        let center=(HEAD_SIDE as f32-1.0)*0.5;
        Point{x:(center+x+0.5) as i32,y:(center+y+0.5) as i32,z:(p.z*4096.0) as i32}
    }
    fn tri(&mut self,a:Vec3,b:Vec3,c:Vec3,base:[u8;3],shade:bool) {
        let (a,b,c)=(self.rotate(a),self.rotate(b),self.rotate(c));
        let u=v(b.x-a.x,b.y-a.y,b.z-a.z);
        let w=v(c.x-a.x,c.y-a.y,c.z-a.z);
        let mut n=v(u.y*w.z-u.z*w.y,u.z*w.x-u.x*w.z,u.x*w.y-u.y*w.x);
        // Orient shell/nose normals away from the model center.
        if n.x*(a.x+b.x+c.x)+n.y*(a.y+b.y+c.y)+n.z*(a.z+b.z+c.z)<0.0 {n=v(-n.x,-n.y,-n.z);}
        let len=libm::sqrtf(n.x*n.x+n.y*n.y+n.z*n.z).max(0.0001);
        let light=if shade {0.39+0.61*((-0.35*n.x+0.55*n.y+0.76*n.z)/len).max(0.0)}else{1.0};
        let r=(base[0] as f32*light) as u16;
        let g=(base[1] as f32*light) as u16;
        let bcol=(base[2] as f32*light) as u16;
        self.triangles[self.count]=Triangle{p:[self.project(a),self.project(b),self.project(c)],color:((r>>3)<<11)|((g>>2)<<5)|(bcol>>3)};
        self.count+=1;
    }
    fn quad(&mut self,a:Vec3,b:Vec3,c:Vec3,d:Vec3,color:[u8;3],shade:bool) {
        self.tri(a,b,c,color,shade);self.tri(a,c,d,color,shade);
    }
    pub fn raster_strip(&self,y0:usize,rows:usize,pixels:&mut [u8],depth:&mut [i16]) {
        let size=rows*HEAD_SIDE;
        pixels[..size*2].fill(0);depth[..size].fill(i16::MIN);
        for t in &self.triangles[..self.count] {
            let [a,b,c]=t.p;
            let area=edge(a,b,c.x,c.y);
            if area==0 {continue;}
            let sign=if area<0 {-1}else{1};
            let denom=area*sign;
            let xmin=a.x.min(b.x).min(c.x).max(0);
            let xmax=a.x.max(b.x).max(c.x).min(HEAD_SIDE as i32-1);
            let ymin=a.y.min(b.y).min(c.y).max(y0 as i32);
            let ymax=a.y.max(b.y).max(c.y).min((y0+rows-1) as i32);
            if xmin>xmax || ymin>ymax {continue;}
            let color=t.color.to_be_bytes();
            for y in ymin..=ymax {
                let mut wa=edge(b,c,xmin,y)*sign;
                let mut wb=edge(c,a,xmin,y)*sign;
                let mut wc=edge(a,b,xmin,y)*sign;
                let da=(c.y-b.y)*sign;let db=(a.y-c.y)*sign;let dc=(b.y-a.y)*sign;
                for x in xmin..=xmax {
                    if wa>=0 && wb>=0 && wc>=0 {
                        let z=((wa*a.z+wb*b.z+wc*c.z)/denom) as i16;
                        let i=(y as usize-y0)*HEAD_SIDE+x as usize;
                        if z>=depth[i] {
                            depth[i]=z;pixels[i*2]=color[0];pixels[i*2+1]=color[1];
                        }
                    }
                    wa+=da;wb+=db;wc+=dc;
                }
            }
        }
    }
}
fn edge(a:Point,b:Point,x:i32,y:i32)->i32 {(x-a.x)*(b.y-a.y)-(y-a.y)*(b.x-a.x)}
