// Small software 3D renderer: opaque flat-shaded triangles, perspective,
// strip-local depth buffer, no heap, GPU, external assets or full framebuffer.
use super::pet_logic::{HeadPose,Mood,StretchPose,stretch_weight};
pub const HEAD_SIDE:usize=190;
pub const HEAD_STRETCH_SIDE:usize=246;
pub const HEAD_ROWS:usize=8;
// Packed projected vertices keep the expanded mesh close to the original RAM budget.
const MAX_TRIANGLES:usize=384;
const SIDES:usize=8;
const RINGS:[(f32,f32,f32);4]=[(0.84,0.48,0.47),(0.35,0.83,0.72),(-0.36,0.78,0.68),(-0.78,0.48,0.43)];
#[derive(Clone,Copy)]
struct Vec3 {x:f32,y:f32,z:f32}
fn v(x:f32,y:f32,z:f32)->Vec3 {Vec3{x,y,z}}
#[derive(Clone,Copy,Default)]
struct Point {x:i16,y:i16,z:i16}
#[derive(Clone,Copy,Default)]
struct Triangle {p:[Point;3],color:u16}
pub struct HeadMesh {triangles:[Triangle;MAX_TRIANGLES],count:usize,sy:f32,cy:f32,sp:f32,cp:f32,rotation:u16,scale:f32,side:usize,stretch:Option<StretchPose>}
impl HeadMesh {
    pub const fn empty()->Self {
        const P:Point=Point{x:0,y:0,z:0};
        const T:Triangle=Triangle{p:[P;3],color:0};
        Self{triangles:[T;MAX_TRIANGLES],count:0,sy:0.0,cy:1.0,sp:0.0,cp:1.0,
            rotation:0,scale:72.0,side:HEAD_SIDE,stretch:None}
    }
    #[cfg(test)]
    pub fn new(pose:HeadPose,mood:Mood,rotation:u16,dog:bool,stretch:Option<StretchPose>)->Self {
        let mut mesh=Self::empty();
        mesh.rebuild(pose,mood,rotation,dog,stretch);
        mesh
    }
    // Rebuild in place. Firmware owns one static mesh, avoiding large return
    // values and stack copies even when changing to the dinosaur.
    #[inline(never)]
    pub fn rebuild(&mut self,pose:HeadPose,mood:Mood,rotation:u16,dog:bool,stretch:Option<StretchPose>) {
        let yaw=pose.yaw as f32*core::f32::consts::PI/1800.0;
        let pitch=pose.pitch as f32*core::f32::consts::PI/1800.0;
        self.count=0;
        self.sy=libm::sinf(yaw);self.cy=libm::cosf(yaw);
        self.sp=libm::sinf(pitch);self.cp=libm::cosf(pitch);
        self.rotation=rotation;
        self.scale=if stretch.is_some(){66.0}else if dog {62.0}else{72.0};
        self.side=if stretch.is_some(){HEAD_STRETCH_SIDE}else{HEAD_SIDE};
        self.stretch=stretch;
        let m=self;
        if stretch.is_some() {m.dinosaur(mood);return;}
        if dog {m.dog(mood);return;}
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
    }
    // Front-facing domed surface with shared concentric vertices. More
    // subdivisions than the original head give the elastic mesh finer detail.
    fn dome(&mut self,center:Vec3,rx:f32,ry:f32,rise:f32,sides:usize,layers:usize,
            color:[u8;3],shade:bool) {
        let point=|ring:usize,i:usize| {
            let t=ring as f32/layers as f32;
            let a=core::f32::consts::TAU*i as f32/sides as f32;
            v(center.x+rx*t*libm::cosf(a),center.y+ry*t*libm::sinf(a),
                center.z+rise*libm::sqrtf((1.0-t*t).max(0.0)))
        };
        for i in 0..sides {
            let j=(i+1)%sides;
            self.tri(point(0,0),point(1,i),point(1,j),color,shade);
            for r in 1..layers {
                self.quad(point(r,i),point(r+1,i),point(r+1,j),point(r,j),color,shade);
            }
        }
    }
    fn dinosaur(&mut self,mood:Mood) {
        // Friendly, stylized baby theropod. Separate 3D surfaces share
        // the same deformation field so facial details follow a grab.
        let skin=match mood {Mood::Happy=>[101,191,102],Mood::Neutral=>[91,177,119],Mood::Sad=>[82,151,132]};
        let snout=[151,211,107];
        let cream=[229,221,147];
        let crest=[232,164,72];
        let dark=[24,54,42];
        // Small dorsal crest behind the rounded head.
        for (x,y,tip) in [(-0.43,0.73,1.01),(0.0,0.83,1.18),(0.43,0.73,1.01)] {
            let a=v(x-0.20,y,0.12);let b=v(x+0.20,y,0.12);
            let c=v(x,tip,0.15);let d=v(x,y+0.10,0.36);
            self.tri(a,c,d,crest,true);self.tri(c,b,d,crest,true);
            self.tri(a,b,d,[187,108,42],true);
        }
        self.dome(v(0.0,0.06,0.08),0.93,0.98,0.64,14,3,skin,true);
        // Pale lower jaw, broad forward muzzle and raised eye sockets.
        self.dome(v(0.0,-0.57,0.39),0.65,0.35,0.43,12,2,cream,true);
        self.dome(v(0.0,-0.17,0.50),0.78,0.47,0.66,14,3,snout,true);
        for s in [-1.0f32,1.0] {
            let x=s*0.43;
            self.dome(v(x,0.40,0.46),0.29,0.32,0.30,8,2,skin,true);
            let eye_height=match mood {Mood::Happy=>0.235,Mood::Neutral=>0.205,Mood::Sad=>0.17};
            self.dome(v(x,0.39,0.69),0.197,eye_height,0.13,10,1,[246,245,211],false);
            self.dome(v(x-s*0.028,0.38,0.82),0.115,0.145,0.035,10,1,[219,153,54],false);
            self.dome(v(x-s*0.028,0.38,0.857),0.060,0.112,0.020,8,1,[18,36,29],false);
            self.dome(v(x-s*0.028-0.027,0.43,0.88),0.029,0.036,0.004,5,1,[255,255,246],false);
            // Raised brow shifts with mood; eye highlights and irises sit
            // on the same surface and stretch rather than sliding away.
            let inner=match mood {Mood::Happy=>0.62,Mood::Neutral=>0.59,Mood::Sad=>0.65};
            let outer=if mood==Mood::Sad {0.52}else{0.60};
            self.quad(v(s*0.20,inner,0.72),v(s*0.60,outer,0.70),
                v(s*0.65,outer+0.06,0.68),v(s*0.23,inner+0.06,0.69),[61,127,70],true);
            // Recess-like nostrils on the projecting snout.
            self.dome(v(s*0.27,-0.02,1.092),0.083,0.045,0.012,8,1,[45,79,42],false);
            self.dome(v(s*0.29,-0.065,1.086),0.077,0.017,0.004,5,1,[185,230,131],false);
            // Small colored scale facets, placed toward the outer cheeks.
            for (x,y,z,r) in [(0.72,0.08,0.59,0.047),(0.79,-0.08,0.48,0.044),(0.67,0.19,0.62,0.035)] {
                self.dome(v(s*x,y,z),r,r*0.70,0.025,5,1,[54,139,87],false);
            }
        }
        // Curved mouth on the muzzle, deep shadow, pale teeth and a lower
        // tongue accent. Its shape changes with satisfaction.
        let end_y=match mood {Mood::Happy=>-0.31,Mood::Neutral=>-0.40,Mood::Sad=>-0.49};
        let mid_y=match mood {Mood::Happy=>-0.50,Mood::Neutral=>-0.43,Mood::Sad=>-0.38};
        let half=match mood {Mood::Happy=>0.065,Mood::Neutral=>0.027,Mood::Sad=>0.030};
        let xs=[-0.54,-0.36,-0.18,0.0,0.18,0.36,0.54];
        let mut upper=[v(0.0,0.0,0.0);7];
        let mut lower=upper;
        for i in 0..7 {
            let x=xs[i];let t:f32=x/0.54;
            let y=mid_y+(end_y-mid_y)*t*t;
            // Just ahead of both the muzzle and jaw depth surfaces.
            let z=1.075-0.16*t*t;
            let h=half*(1.0-0.65*t*t);
            upper[i]=v(x,y+h,z);lower[i]=v(x,y-h,z);
        }
        for i in 0..6 {self.quad(upper[i],upper[i+1],lower[i+1],lower[i],dark,false);}
        if mood==Mood::Happy {
            for i in [1usize,2,4,5] {
                let a=upper[i];let b=upper[i+1];
                let x=(a.x+b.x)*0.5;let y=(a.y+b.y)*0.5;let z=(a.z+b.z)*0.5+0.025;
                self.tri(v(x-0.047,y-0.006,z),v(x+0.047,y-0.006,z),
                    v(x,y-0.055,z),[253,245,211],false);
            }
            self.dome(v(0.0,mid_y-0.037,1.10),0.12,0.021,0.004,8,1,[218,124,111],false);
        }
    }
    fn dog(&mut self,mood:Mood) {
        // A floppy-eared puppy with a true projecting muzzle. All features
        // are model-space geometry and rotate/occlude with the skull.
        let fur=[202,142,83];
        let ear=[124,76,43];
        let cream=[248,219,172];
        let dark=[29,21,25];
        let mut rings=[[v(0.0,0.0,0.0);SIDES];3];
        for (r,(y,rx,rz)) in [(0.62,0.55,0.50),(0.17,0.74,0.67),(-0.50,0.58,0.53)].into_iter().enumerate() {
            for i in 0..SIDES {
                let a=(i as f32+0.5)*core::f32::consts::TAU/SIDES as f32;
                rings[r][i]=v(rx*libm::sinf(a),y,rz*libm::cosf(a));
            }
        }
        for i in 0..SIDES {
            let j=(i+1)%SIDES;
            self.tri(v(0.0,0.86,0.0),rings[0][i],rings[0][j],fur,true);
            for r in 0..2 {
                self.quad(rings[r][i],rings[r+1][i],rings[r+1][j],rings[r][j],fur,true);
            }
            self.tri(v(0.0,-0.72,0.0),rings[2][j],rings[2][i],cream,true);
        }
        for side in [-1.0f32,1.0] {
            // Solid ear wedges; happy ears are slightly perkier, sad ears droop.
            let tip_y=match mood {Mood::Happy=>-0.39,Mood::Neutral=>-0.49,Mood::Sad=>-0.62};
            let a=v(side*0.45,0.52,0.30);
            let b=v(side*0.97,0.39,0.22);
            let c=v(side*0.83,tip_y,0.24);
            let d=v(a.x,a.y,-0.19);let e=v(b.x,b.y,-0.13);let f=v(c.x,c.y,-0.09);
            self.tri(a,b,c,ear,true);self.tri(d,f,e,ear,true);
            self.quad(a,d,e,b,ear,true);self.quad(b,e,f,c,ear,true);self.quad(c,f,d,a,ear,true);
            // Eyes on the forward skull plane with bright highlights.
            let x=side*0.34;
            let eye_y=if mood==Mood::Sad {0.30}else{0.32};
            self.quad(v(x-0.115,eye_y+0.10,0.66),v(x+0.115,eye_y+0.10,0.66),
                v(x+0.09,eye_y-0.10,0.69),v(x-0.09,eye_y-0.10,0.69),dark,false);
            self.quad(v(x-0.046,eye_y+0.065,0.70),v(x+0.025,eye_y+0.065,0.70),
                v(x+0.025,eye_y+0.005,0.71),v(x-0.046,eye_y+0.005,0.71),[255,250,239],false);
        }
        // Beveled snout: a wider rear ring transitions to a smaller front
        // ring, creating visible depth from profile and three-quarter views.
        let mut rear=[v(0.0,0.0,0.0);SIDES];
        let mut front=rear;
        for i in 0..SIDES {
            let a=(i as f32+0.5)*core::f32::consts::TAU/SIDES as f32;
            rear[i]=v(0.49*libm::sinf(a),-0.22+0.31*libm::cosf(a),0.36);
            front[i]=v(0.35*libm::sinf(a),-0.23+0.23*libm::cosf(a),0.98);
        }
        for i in 0..SIDES {
            let j=(i+1)%SIDES;
            self.quad(rear[i],rear[j],front[j],front[i],cream,true);
            self.tri(front[i],front[j],v(0.0,-0.23,0.98),cream,true);
        }
        // Angular, raised black nose with separate lit top and dark underside.
        let top=v(0.0,-0.055,1.07);
        let left=v(-0.18,-0.12,1.025);let right=v(0.18,-0.12,1.025);
        let bottom=v(0.0,-0.245,1.055);let nose=v(0.0,-0.15,1.18);
        self.tri(top,left,nose,[54,44,49],true);
        self.tri(top,nose,right,[54,44,49],true);
        self.tri(left,bottom,nose,dark,true);self.tri(nose,bottom,right,dark,true);
        // Mouth stays on the snout and changes with satisfaction.
        let end_y=match mood {Mood::Happy=>-0.295,Mood::Neutral=>-0.355,Mood::Sad=>-0.395};
        let mid_y=match mood {Mood::Happy=>-0.40,Mood::Neutral=>-0.355,Mood::Sad=>-0.30};
        for side in [-1.0f32,1.0] {
            self.quad(v(0.0,mid_y+0.024,1.00),v(side*0.24,end_y+0.024,1.00),
                v(side*0.24,end_y-0.024,1.00),v(0.0,mid_y-0.024,1.00),dark,false);
        }
        if mood==Mood::Happy {
            self.quad(v(-0.095,-0.38,1.014),v(0.095,-0.38,1.014),
                v(0.075,-0.53,1.025),v(-0.075,-0.53,1.025),[235,105,120],false);
            self.tri(v(-0.075,-0.53,1.025),v(0.075,-0.53,1.025),v(0.0,-0.58,1.02),[235,105,120],false);
        }
    }
    fn rotate(&self,p:Vec3)->Vec3 {
        let x=p.x*self.cy+p.z*self.sy;let z=p.z*self.cy-p.x*self.sy;
        v(x,p.y*self.cp-z*self.sp,p.y*self.sp+z*self.cp)
    }
    fn deform(&self,p:Vec3)->Vec3 {
        let Some(grab)=self.stretch else{return p;};
        if grab.dx==0 && grab.dy==0 {return p;}
        let scale=self.scale*4.0/(4.0-p.z);
        let weight=stretch_weight(232.5+p.x*scale,232.5-p.y*scale,p.z,grab);
        let dx=grab.dx as f32*weight;let dy=grab.dy as f32*weight;
        // Deform model vertices before computing normals and perspective.
        // Keep a slight depth bulge for a tangible elastic effect.
        {
            let z=p.z+(dx*dx+dy*dy)*0.000030;
            let new_scale=self.scale*4.0/(4.0-z);
            // Keep the pulled surface inside its reserved display rectangle.
            let x=(p.x*scale+dx).clamp(-119.0,119.0);
            let y=(p.y*scale-dy).clamp(-119.0,119.0);
            v(x/new_scale,y/new_scale,z)
        }
    }
    fn project(&self,p:Vec3)->Point {
        let scale=self.scale*4.0/(4.0-p.z);
        let x=p.x*scale;let y=-p.y*scale;
        let (x,y)=match self.rotation {90=>(-y,x),180=>(-x,-y),270=>(y,-x),_=>(x,y)};
        let center=(self.side as f32-1.0)*0.5;
        Point{x:(center+x+0.5) as i16,y:(center+y+0.5) as i16,z:(p.z*4096.0) as i16}
    }
    fn tri(&mut self,a:Vec3,b:Vec3,c:Vec3,base:[u8;3],shade:bool) {
        let (a,b,c)=(self.rotate(self.deform(a)),self.rotate(self.deform(b)),self.rotate(self.deform(c)));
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
        assert!(self.count<MAX_TRIANGLES,"head mesh capacity exceeded");
        self.triangles[self.count]=Triangle{p:[self.project(a),self.project(b),self.project(c)],color:((r>>3)<<11)|((g>>2)<<5)|(bcol>>3)};
        self.count+=1;
    }
    fn quad(&mut self,a:Vec3,b:Vec3,c:Vec3,d:Vec3,color:[u8;3],shade:bool) {
        self.tri(a,b,c,color,shade);self.tri(a,c,d,color,shade);
    }
    pub fn raster_strip(&self,y0:usize,rows:usize,pixels:&mut [u8],depth:&mut [i16]) {
        let size=rows*self.side;
        pixels[..size*2].fill(0);depth[..size].fill(i16::MIN);
        for t in &self.triangles[..self.count] {
            let [a,b,c]=t.p.map(|p|RasterPoint{x:i32::from(p.x),y:i32::from(p.y),z:i32::from(p.z)});
            let area=edge(a,b,c.x,c.y);
            if area==0 {continue;}
            let sign=if area<0 {-1}else{1};
            let denom=area*sign;
            let xmin=a.x.min(b.x).min(c.x).max(0);
            let xmax=a.x.max(b.x).max(c.x).min(self.side as i32-1);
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
                        let i=(y as usize-y0)*self.side+x as usize;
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
#[derive(Clone,Copy)]
struct RasterPoint {x:i32,y:i32,z:i32}
fn edge(a:RasterPoint,b:RasterPoint,x:i32,y:i32)->i32 {(x-a.x)*(b.y-a.y)-(y-a.y)*(b.x-a.x)}

#[cfg(test)]
mod tests {
    use super::*;
    fn image(mesh:&HeadMesh)->Vec<u8> {
        let mut result=vec![0u8;mesh.side*mesh.side*2];
        let mut depth=vec![i16::MIN;mesh.side*HEAD_ROWS];
        for y in (0..mesh.side).step_by(HEAD_ROWS) {
            let rows=HEAD_ROWS.min(mesh.side-y);
            mesh.raster_strip(y,rows,&mut result[y*mesh.side*2..],&mut depth);
        }
        result
    }
    #[test] fn dinosaur_detail_and_deformation_render() {
        let rest=HeadMesh::new(HeadPose::default(),Mood::Happy,0,false,Some(StretchPose::default()));
        assert!(rest.count>250 && rest.count<=MAX_TRIANGLES);
        let original=image(&rest);
        let lit=original.chunks_exact(2).filter(|p|p[0]!=0 || p[1]!=0).count();
        assert!(lit>5000);
        let pulled=HeadMesh::new(HeadPose::default(),Mood::Happy,0,false,
            Some(StretchPose{x:233,y:247,dx:50,dy:20}));
        assert_eq!(rest.count,pulled.count);
        let changed=original.chunks_exact(2).zip(image(&pulled).chunks_exact(2)).filter(|(a,b)|a!=b).count();
        assert!(changed>500);
        let sad=HeadMesh::new(HeadPose::default(),Mood::Sad,0,false,Some(StretchPose::default()));
        assert_ne!(original,image(&sad));
    }
    #[test] fn all_models_fit_capacity_and_dinosaur_stays_in_region() {
        for rotation in [0,90,180,270] {
            for mood in [Mood::Happy,Mood::Neutral,Mood::Sad] {
                for dog in [false,true] {
                    let mesh=HeadMesh::new(HeadPose{yaw:730,pitch:400},mood,rotation,dog,None);
                    assert!(mesh.count<=MAX_TRIANGLES);
                }
                for (x,y,dx,dy) in [(233,233,65,65),(290,235,65,0),(176,235,-65,0),(233,165,0,-65)] {
                    let mesh=HeadMesh::new(HeadPose::default(),mood,rotation,false,Some(StretchPose{x,y,dx,dy}));
                    assert!(mesh.triangles[..mesh.count].iter().flat_map(|t|t.p).all(|p|
                        p.x>=0 && p.y>=0 && (p.x as usize)<mesh.side && (p.y as usize)<mesh.side));
                }
            }
        }
    }
}
