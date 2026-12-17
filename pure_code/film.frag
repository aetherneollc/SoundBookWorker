#version 330 compatibility
uniform sampler2D picture, depthMap;
const vec2 pixel=1./vec2(1280,720);
float dist(vec2 p){return .024/(1.0001334-texture(depthMap,p).r);}
void main(){
 vec2 uv=gl_FragCoord.xy*pixel;
 vec3 col=texture(picture,uv).rgb;
 float z=dist(uv);
 float ao=0.,edge=0.;
 vec3 halo=vec3(0),avg=vec3(0);
 for(int i=0;i<8;i++){
  float a=float(i)*.785398;
  vec2 v=vec2(cos(a),sin(a))*pixel;
  float h=(dist(uv+v*1.15)-z)/z;
  edge+=smoothstep(.024,.115,h);
  float d=z-dist(uv+v*clamp(36./z,2.,13.));
  ao+=smoothstep(.025,.14,d)*(1.-smoothstep(.24,1.5,d));
  avg+=texture(picture,uv+v*.82).rgb;
  vec3 b=textureLod(picture,uv+v*14.,4.).rgb;
  halo+=max(b-vec3(.65,.54,.42),vec3(0));
 }
 // Preserve fine detail on flat materials and soften high-contrast silhouettes.
 vec3 smoothCol=avg*.125;
 float delta=length(col-smoothCol);
 col=mix(col,smoothCol,.055+.31*smoothstep(.09,.54,delta));
 col+=.14*(col-textureLod(picture,uv,1.6).rgb)*(1.-smoothstep(.02,.19,delta));
 col*=1.-min(.31,edge*.096)-ao*.034;
 col+=halo*.069*vec3(1.,.73,.42);
 float l=dot(col,vec3(.24,.68,.08));
 col=mix(vec3(l),col,1.17);
 col=col*1.085-.029;
 col+=vec3(.005,.038,.063)*pow(1.-min(l,1.),3.);
 col*=1.-.62*dot(uv-.5,uv-.5);
 float grain=fract(52.982*fract(dot(gl_FragCoord.xy,vec2(.0671,.00584))));
 gl_FragColor=vec4(col+.016*(grain-.5),1.);
}
