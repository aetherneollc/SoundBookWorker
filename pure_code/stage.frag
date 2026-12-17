#version 330 compatibility
uniform float t;
#define V vec3
#define U vec2
#define S smoothstep
float hash(U p){V a=fract(p.xyx*.1031);a+=dot(a,a.yzx+33.33);return fract((a.x+a.y)*a.z);}
float noise(U p){U i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(hash(i),hash(i+U(1,0)),f.x),mix(hash(i+U(0,1)),hash(i+1.),f.x),f.y);}
mat2 rot(float a){return mat2(cos(a),sin(a),-sin(a),cos(a));}
float box(V p,V b,float r){V q=abs(p)-b;return length(max(q,0.))+min(max(q.x,max(q.y,q.z)),0.)-r;}
float tube(V p,float r,float h){U d=abs(U(length(p.xz),p.y))-U(r,h);return min(max(d.x,d.y),0.)+length(max(d,0.));}
float y,turn,tilt,lift,lit,signalPower,blink;
V lamp;
U res;
void add(float d,float m){if(d<res.x)res=U(d,m);}

uniform float shot,phase,level,flash,nearby,dawn,rain,save,home,variation;
V boat,ring;
void vessel(V q){
 float bound=length(q)-3.45;
 if(bound>0.1){add(bound,2.);return;}
 q.xy=rot(.047*sin(2.*t))*q.xy;
 V b=q;b.x=abs(b.x);
 add(box(q,V(2.27+.48*clamp(q.y,-.4,.38),.30,.69),.135),6.);
 add(box(q-V(0,.34,0),V(2.44,.04,.79),.064),1.);
 add(box(q-V(0,.14,0),V(2.34,.021,.83),.027),2.);
 add(box(q-V(-.58,.93,0),V(.77,.51,.59),.084),1.);
 add(box(q-V(-.58,1.17,0),V(.82,.196,.69),.03),7.);
 for(int i=0;i<4;i++)add(box(q-V(-1.36+float(i)*.52,1.17,0),V(.024,.23,.72),.012),2.);
 add(box(q-V(-.58,1.54,0),V(.91,.047,.76),.04),6.);
 add(tube(q-V(-.7,2.,0),.036,.54),2.);
 add(length(q-V(-.7,2.57,0))-.09,7.);
 add(box(q-V(-.7,2.27,0),V(.34,.025,.027),.02),1.);
 add(tube(q-V(-1.86,.85,0),.145,.48),2.);
 add(tube(q-V(-1.86,1.3,0),.153,.067),3.);
 add(length(U(length(q.xy-U(-1.91,.02))-.24,q.z-.88))-.069,2.);
 add(length(U(length(q.xy-U(1.83,.02))-.24,q.z-.88))-.069,2.);
 add(length((q-V(.56,-.066,.825))*V(.48,1,1))-.126,1.);
 add(box(q-V(.24,-.062,.83),V(.045,.093,.013),.02),1.);

 // The two raincoats share articulated legs, gloves, hoods and reflective tape.
 for(int j=0;j<2;j++){
  bool adult=j==1;
  if(adult && home<.5)break;
  V a=q-(adult?V(.53,.47,.43):V(1.38,.47,.49));
  float scale=adult?1.14:.93;
  a/=scale;
  float coat=adult?6.:3.;
  V foot=a;foot.x=abs(foot.x)-.115;
  add((tube(foot-V(0,.185,0),.07,.137)-.012)*scale,2.);
  add(box(foot-V(0,.055,.033),V(.052,.031,.089),.032)*scale,2.);
  a.y-=.56;
  a.xy=rot(.08*sin(3.*t)+(save>0.? .24:0.))*a.xy;
  add((tube(a,.169,.217)-.041)*scale,coat);
  add(tube(a-V(0,-.085,0),.216,.023)*scale,1.);
  add(tube(a-V(0,.17,0),.216,.028)*scale,2.);
  add((length(a-V(0,.47,0))-.24)*scale,coat);
  add(box(a-V(.021,.46,.183),V(.113,.055,.029),.064)*scale,2.);
  V eye=a-V(.021,.47,.273);eye.x=abs(eye.x)-.071;
  add((length(eye)-.019)*scale,1.);
  add(box(a-V(0,.62,.138),V(.183,.005,.092),.024)*scale,coat);
  for(int side=-1;side<=1;side+=2){
   V arm=a;arm.x=arm.x*float(side)-.202;arm.y-=.139;
   float angle=side==1?1.85+.49*sin(t*4.):.29;
   if(save>0.)angle=1.43+.24*sin(t*4.);
   arm.xy=rot(-angle)*arm.xy;
   add((tube(arm+V(0,.154,0),.072,.146)-.016)*scale,coat);
   add((length(arm+V(0,.36,0))-.083)*scale,2.);
  }
 }
}
U world(V p){
 res=U(100);
 vessel(p-boat);
 if(save>0.){
  V start=boat+V(1.83,1.12,.49);
  V line=ring+V(-.32,0,-.28)-start;
  add(length(p-start-line*clamp(dot(p-start,line)/dot(line,line),0.,1.))-.022,1.);
  V a=p-ring;
  add(length(U(length(a.xz)-.49,a.y))-.096,3.);
  a.x-=mix(.78,.03,S(.02,.28,save));a.z+=.13;
  add(length(a-V(0,.11,0))-.207,2.);
  a.x-=.26;
  a.xy=rot(.26*sin(t*5.)+1.45*S(.04,.29,save))*a.xy;
  add(tube(a-V(0,.25,0),.064,.29),3.);
  add(length(a-V(0,.59,0))-.092,1.);
 }
 float bd=length(p-V(0,.65,0))-2.;
 if(bd>.1){add(bd,1.);return res;}
 add(tube(p+V(0,.29,0),1.24,.29),6.);
 float r=length(p.xz);
 add(tube(p,1.49,.14)-.04,2.);
 add(tube(p,1.56,.035)-.01,4.);
 add(tube(p,1.38,.19),1.);
 add(length(U(r-1.22,p.y-.19))-.014,4.);
 add(length(U(r-.78,p.y-.19))-.009,2.);
 V q=p-V(0,y,0);q.xz=rot(-turn)*q.xz;
 V b=q+V(0,.52,0);
 add(length(b*V(1,1.12,1))-.325,1.);
 add(tube(b+V(0,.245,0),.21,.062),2.);
 add(tube(b+V(0,.31,0),.17,.018),4.);
 add(tube(b-V(0,.21,0),.205,.11),2.);
 add(tube((b-V(0,0,.31)).xzy,.09,.024),2.);
 add(tube((b-V(0,0,.337)).xzy,.055,.01),4.);
 V a=b;a.x=abs(a.x)-.34;a.y-=.046;
 add(length(a)-.103,2.);
 a.xy=rot(-lift)*a.xy;
 add(box(a-V(0,-.165,0),V(.035,.105,.044),.067),3.);
 add(box(a-V(0,-.32,0),V(.014,.024,.034),.06),2.);
 q.xy=rot(-tilt)*q.xy;
 add(box(q,V(.334,.158,.174),.217),1.);
 V h=q;h.x=abs(h.x);
 add(tube((h-V(.534,0,0)).yxz,.219,.049)-.012,2.);
 add(tube((h-V(.59,0,0)).yxz,.18,.039)-.012,3.);
 add(tube((h-V(.635,0,0)).yxz,.105,.009),1.);
 add(tube((h-V(.648,0,0)).yxz,.061,.01),2.);
 add(box(q-V(0,0,.307),V(.295,.111,.012),.148),2.);
 add(box(h-V(.186,.014,.466),V(.009,.054*blink,.002),.029),4.);
 add(tube(q-V(-.31,.514,0),.018,.165),2.);
 add(tube(q-V(-.31,.385,0),.054,.04),3.);
 add(length(q-V(-.31,.69,0))-.069,5.);
 return res;
}
V amber=V(1,.29,.042),cyan=V(.075,.8,1);
V sky(V d){
 float h=max(d.y,0.);
 V c=mix(V(.79,.287,.19),V(.061,.157,.296),S(0.,.28,h));
 c=mix(c,V(.006,.016,.061),S(.14,.62,h));
 U uv=d.xy/(abs(d.z)+.35);
 U k=uv*165.;
 c+=S(.09,.45,h)*step(.984,hash(floor(k)))*exp(-26.*dot(fract(k)-.5,fract(k)-.5))*(.6+.4*sin(t+floor(k.x)));
 float m=length(d-normalize(V(-.52,.29,-1)));
 c+=V(.63,.78,1)*(1.-S(.071,.073,m)+.15*exp(-9.*m));
 float x=atan(d.x,d.z);
 for(int i=0;i<3;i++){
 float j=float(i),z=x*9.+j*47.;
 float edge=(noise(U(z,3))+.34*noise(U(z*4.,1))+.12*noise(U(z*16.,4)))*(.129-j*.038)-.023;
 c=mix(c,mix(V(.225,.147,.216),V(.018,.045,.086),j*.47),1.-S(edge,edge+.003,h));}
 return c;
}

void main(){
 U uv=(gl_FragCoord.xy-U(640,360))/720.;
 float k=phase;
 float burst=flash*S(.01,.09,k)*(1.-S(.2,.77,k));
 lit=level+burst;
 y=1.07+.34*level+.07*sin(2.4*t)+.25*burst;
 turn=.38*sin(t*1.34)*level;
 if(shot==2.||shot==8.)turn=2.37+.19*sin(t*2.);
 tilt=.12*sin(2.*t)*level-.39*(1.-level);
 lift=.18+level*(.43+.44*sin(t*3.))+.97*burst;
 blink=1.-.98*pow(max(cos(2.14*t),0.),64.);
 signalPower=lit*(.67+.32*sin(6.*t))+burst*4.;
 lamp=V(-.31,.69,0);lamp.xy=rot(tilt)*lamp.xy;lamp.xz=rot(turn)*lamp.xz;lamp.y+=y;
 boat=mix(V(9.8,-.29,-10.),V(3.28,-.29,-2.55),nearby);
 boat.y+=.105*sin(t*2.);
 ring=boat+V(1.52+1.8*(1.-save),-.09,1.9-.32*save);
 V ro=V(variation*3.+1.6*k,2.65,6.-1.6*k),at=V(0,1.,0);float f=1.22;
 if(shot==1.){ro=V(-.72+1.29*k+.54*variation,1.47,2.62-.36*k+.36*variation);at.y=y-.16;}
 if(shot==2.){ro=V(-.6,1.81,3.3);at=V(1.37,1.,-1.);}
 if(shot==3.){ro=V(1.56,1.04,1.56+.49*k);at=V(-.17,y+.01,0);}
 if(shot==4.){ro=boat+V(2.9+variation*2.2-3.*k,1.65,5.65+variation*1.5);at=boat+V(.68,.81,0);}
 if(shot==5.){ro=V(3.,7.1+3.*k,4.);at.y=.2;}
 if(shot==6.){ro=ring+V(1.8,1.13,3.78-.86*k);at=ring+V(-.28,.36,0);}
 if(shot==7.){ro=V(-.92+.5*k,.84,2.38);at.y=1.;}
 if(shot==8.){ro=V(.1,1.54,4.12);at=V(1.58,1.,-.9);}
 if(shot==9.){ro=V(-3.-5.*k,2.+3.*k,6.+6.*k);at=V(1.,1.,-1.);}
 V w=normalize(at-ro),u=normalize(cross(w,V(0,1,0))),v=cross(u,w),d=normalize(w*f+uv.x*u+uv.y*v);
 float sea=d.y<0.?(-.49-ro.y)/d.y:1000.;
 V c=sky(d);
 if(sea<300.){
 V p=ro+sea*d;U a=p.xz*U(2,10);
 float n=noise(a+U(0,t*1.3))+.46*noise(a*2.7-t);
 V rd=reflect(d,normalize(V(.038*(noise(a)-.5),1,.19*(n-.73))));
 c=sky(rd)*V(.52,.65,.78)+V(.004,.023,.048);
 float r=length(p.xz);
 c*=.32+.68*S(1.,2.8,r);
 c+=cyan*.25*lit*exp(-abs(p.x)*2.-.48*r)*n;
 c+=amber*flash*3.*exp(-abs(r-k*12.)*4.)*n;
 c+=amber*n*.5*exp(-abs(p.x-boat.x)*1.3-.46*abs(p.z-boat.z));
 c=mix(c,V(.16,.135,.19),S(35.,250.,sea));}

 c*=mix(V(.15,.29,.52),V(1.32,1.02,.91),dawn)+burst*.85;
 float z=.01;
 bool hit=false;U l;
 for(int i=0;i<120;i++){
 if(z>min(sea,32.))break;
 l=world(ro+d*z);if(l.x<.00065){hit=true;break;}z+=l.x*.85;}
 if(hit){
 V p=ro+d*z;U e=U(.001,0);
 V N=normalize(V(world(p+e.xyy).x-world(p-e.xyy).x,world(p+e.yxy).x-world(p-e.yxy).x,world(p+e.yyx).x-world(p-e.yyx).x));
 V L=normalize(V(-.72,.84,-.53));
 float diff=dot(N,L),rim=pow(1.-max(0.,dot(N,-d)),3.);
 float ao=clamp(world(p+N*.16).x/.16,.22,1.);
 V base=l.y==1.?V(.86,.84,.72):l.y==2.?V(.012,.027,.048):V(1,.235,.018);
 if(p.y<.22&&length(p.xz)<1.7)base*=V(.09,.18,.23);
 if(l.y==6.)base=V(.73,.041,.012);
 c=base*(V(.15,.29,.49)*(.66+.34*N.y)+V(1,.59,.29)*S(.03,.14,diff))*ao;
 c+=rim*V(.39,.67,1)*(.35+.65*max(diff,0.))+V(1,.74,.49)*pow(max(dot(reflect(d,N),L),0.),38.);
 c+=base*amber*signalPower*.041/(.04+dot(p-lamp,p-lamp));
 c*=.35+.62*dawn+burst*2.3;
 if(l.y==7.)c=amber*2.35;
 if(l.y==4.)c=cyan*lit*2.;
 if(l.y==5.)c=amber*signalPower*3.;
 }
 V a=lamp-ro;
 if(dot(a,d)<z+.1)c+=amber*signalPower*.019/(.009+pow(length(cross(a,d)),2.));

 V beam=boat+V(-.7,2.57,0)-ro;
 if(dot(beam,d)<z+.2&&dot(beam,d)>0.)c+=amber*.038/(.022+pow(length(cross(beam,d)),2.));
 c+=V(1,.79,.42)*burst*.095;
 for(int j=0;j<2;j++){
 U a=U(uv.x+.14*uv.y,uv.y+t*(1.6+float(j)))*U(142.,9.)+float(j)*37.;
 c+=rain*.13*step(.77,hash(floor(a)))*exp(-68.*abs(fract(a.x)-.5))*sin(fract(a.y)*3.14);}
 c*=1.-.72*dot(uv,uv);
 c=pow(1.-exp(-c*1.52),V(.52));
 gl_FragColor=vec4(c+.021*(hash(gl_FragCoord.xy+t)-.5),1);
}


