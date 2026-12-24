// The voice blob: a glossy, wobbling sphere drawn by a small WebGL shader (no library).
// OkoBlob.set({ state, level }) changes colour and motion; everything eases every frame.
(function () {
  const COLORS = {          // [base, deep] in 0..1 RGB
    idle:      [[0.66, 0.85, 0.42], [0.36, 0.62, 0.20]],
    listening: [[0.52, 0.68, 1.00], [0.25, 0.36, 0.86]],
    thinking:  [[0.98, 0.80, 0.42], [0.86, 0.52, 0.16]],
    acting:    [[0.45, 0.88, 0.62], [0.16, 0.62, 0.40]],
    done:      [[0.45, 0.88, 0.62], [0.16, 0.62, 0.40]],
    error:     [[1.00, 0.55, 0.55], [0.80, 0.24, 0.28]],
    off:       [[0.78, 0.79, 0.86], [0.52, 0.54, 0.64]],
  };
  const MOTION = {          // [wobble amount, speed]
    idle: [0.09, 0.35], listening: [0.12, 0.9], thinking: [0.14, 1.5],
    acting: [0.12, 1.1], done: [0.10, 0.6], error: [0.07, 0.3], off: [0.05, 0.2],
  };

  const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;
  const FRAG = `
precision highp float;
uniform vec2 res; uniform float time; uniform float amp; uniform float lvl;
uniform vec3 base; uniform vec3 deep;
vec3 mod289(vec3 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 mod289(vec4 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 perm(vec4 x){return mod289(((x*34.0)+1.0)*x);}
float snoise(vec3 v){
  const vec2 C=vec2(1.0/6.0,1.0/3.0); const vec4 D=vec4(0.0,0.5,1.0,2.0);
  vec3 i=floor(v+dot(v,C.yyy)); vec3 x0=v-i+dot(i,C.xxx);
  vec3 g=step(x0.yzx,x0.xyz); vec3 l=1.0-g; vec3 i1=min(g.xyz,l.zxy); vec3 i2=max(g.xyz,l.zxy);
  vec3 x1=x0-i1+C.xxx; vec3 x2=x0-i2+C.yyy; vec3 x3=x0-D.yyy; i=mod289(i);
  vec4 p=perm(perm(perm(i.z+vec4(0.0,i1.z,i2.z,1.0))+i.y+vec4(0.0,i1.y,i2.y,1.0))+i.x+vec4(0.0,i1.x,i2.x,1.0));
  float n_=0.142857142857; vec3 ns=n_*D.wyz-D.xzx; vec4 j=p-49.0*floor(p*ns.z*ns.z);
  vec4 x_=floor(j*ns.z); vec4 y_=floor(j-7.0*x_); vec4 x=x_*ns.x+ns.yyyy; vec4 y=y_*ns.x+ns.yyyy;
  vec4 h=1.0-abs(x)-abs(y); vec4 b0=vec4(x.xy,y.xy); vec4 b1=vec4(x.zw,y.zw);
  vec4 s0=floor(b0)*2.0+1.0; vec4 s1=floor(b1)*2.0+1.0; vec4 sh=-step(h,vec4(0.0));
  vec4 a0=b0.xzyw+s0.xzyw*sh.xxyy; vec4 a1=b1.xzyw+s1.xzyw*sh.zzww;
  vec3 p0=vec3(a0.xy,h.x); vec3 p1=vec3(a0.zw,h.y); vec3 p2=vec3(a1.xy,h.z); vec3 p3=vec3(a1.zw,h.w);
  vec4 norm=1.79284291400159-0.85373472095314*vec4(dot(p0,p0),dot(p1,p1),dot(p2,p2),dot(p3,p3));
  p0*=norm.x; p1*=norm.y; p2*=norm.z; p3*=norm.w;
  vec4 m=max(0.6-vec4(dot(x0,x0),dot(x1,x1),dot(x2,x2),dot(x3,x3)),0.0); m=m*m;
  return 42.0*dot(m*m,vec4(dot(p0,x0),dot(p1,x1),dot(p2,x2),dot(p3,x3)));
}
float map(vec3 p){
  float n = snoise(p*1.05 + vec3(0.0, time*0.5, time*0.3))*0.75
          + snoise(p*2.1 - vec3(time*0.4, 0.0, time*0.35))*0.25;
  return length(p) - (0.92 + lvl*0.10) - n*amp;
}
vec3 nrm(vec3 p){ vec2 e=vec2(0.002,0.0);
  return normalize(vec3(map(p+e.xyy)-map(p-e.xyy), map(p+e.yxy)-map(p-e.yxy), map(p+e.yyx)-map(p-e.yyx))); }
void main(){
  vec2 uv=(gl_FragCoord.xy*2.0-res)/min(res.x,res.y);
  vec3 ro=vec3(0.0,0.0,3.2), rd=normalize(vec3(uv*0.40,-1.0));
  float t=0.0, d; bool hit=false;
  for(int i=0;i<64;i++){ d=map(ro+rd*t); if(d<0.001){hit=true;break;} t+=d*0.8; if(t>6.0)break; }
  if(!hit){ gl_FragColor=vec4(0.0); return; }
  vec3 p=ro+rd*t, n=nrm(p), v=-rd;
  vec3 l1=normalize(vec3(-0.5,0.8,0.6)), l2=normalize(vec3(0.7,-0.2,0.5));
  float dif=clamp(dot(n,l1),0.0,1.0);
  float wrap=clamp((dot(n,l1)+0.5)/1.5,0.0,1.0);
  float fres=pow(1.0-clamp(dot(n,v),0.0,1.0),2.2);
  float s1=pow(clamp(dot(reflect(-l1,n),v),0.0,1.0),48.0);
  float s2=pow(clamp(dot(reflect(-l2,n),v),0.0,1.0),18.0);
  vec3 col=mix(deep, base, wrap);
  col += base*0.25*fres;                       // soft jelly rim
  col += vec3(1.0)*(s1*0.9 + s2*0.25);         // glossy highlights
  col = mix(col, vec3(1.0), fres*0.18);
  gl_FragColor=vec4(col, 1.0);
}`;

  const canvas = document.getElementById("blob");
  const target = { state: "idle", level: 0 };
  const cur = { base: COLORS.idle[0].slice(), deep: COLORS.idle[1].slice(), amp: 0.1, speed: 0.35, level: 0, t: 0 };
  let gl = null, u = {};
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  try {
    gl = canvas.getContext("webgl", { premultipliedAlpha: false, alpha: true, antialias: true });
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    ["res", "time", "amp", "lvl", "base", "deep"].forEach((k) => (u[k] = gl.getUniformLocation(prog, k)));
  } catch (e) {
    gl = null;
    canvas.classList.add("fallback");   // CSS sphere instead
  }

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  }

  const ease = (a, b, k) => a + (b - a) * k;
  let last = performance.now();
  function frame(now) {
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    const [base, deep] = COLORS[target.state] || COLORS.idle;
    const [amp, speed] = MOTION[target.state] || MOTION.idle;
    const k = 1 - Math.pow(0.002, dt);          // ~250 ms ease
    for (let i = 0; i < 3; i++) { cur.base[i] = ease(cur.base[i], base[i], k); cur.deep[i] = ease(cur.deep[i], deep[i], k); }
    cur.amp = ease(cur.amp, Math.min(0.2, amp + target.level * 0.07), 1 - Math.pow(0.0005, dt));
    cur.level = ease(cur.level, target.level, 1 - Math.pow(0.0005, dt));
    cur.speed = ease(cur.speed, speed, k);
    target.level *= Math.pow(0.15, dt);         // loudness decays between mic updates
    cur.t += dt * (reduced ? 0.1 : cur.speed);
    canvas.style.setProperty("--blob-base", `rgb(${cur.base.map((c) => Math.round(c * 255)).join(",")})`);
    canvas.style.setProperty("--blob-deep", `rgb(${cur.deep.map((c) => Math.round(c * 255)).join(",")})`);
    if (gl) {
      resize();
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(u.res, canvas.width, canvas.height);
      gl.uniform1f(u.time, cur.t);
      gl.uniform1f(u.amp, cur.amp);
      gl.uniform1f(u.lvl, cur.level);
      gl.uniform3fv(u.base, cur.base);
      gl.uniform3fv(u.deep, cur.deep);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    } else {
      canvas.style.transform = `scale(${1 + cur.level * 0.08})`;
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  window.OkoBlob = {
    set(o) {
      if (o.state) target.state = o.state;
      if (o.level != null) target.level = Math.max(target.level, Math.min(1, o.level));
    },
  };
})();
