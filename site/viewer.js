(function () {
  "use strict";

  const DEG = Math.PI / 180;
  const TAU = Math.PI * 2;
  const MIN_FOV = 25, MAX_FOV = 105;
  const MAX_PITCH = 89 * DEG;
  const DIRS = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"];

  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const wrapPi = (a) => { a = (a + Math.PI) % TAU; if (a < 0) a += TAU; return a - Math.PI; };
  const normalize = (v) => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; };

  const VERT = `
    attribute vec2 aPos;
    varying vec2 vUv;
    void main() {
      vUv = aPos * 0.5 + 0.5;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }`;

  const FRAG = `
    precision highp float;
    varying vec2 vUv;
    uniform sampler2D uTexA;
    uniform sampler2D uTexB;
    uniform vec3 uFwd, uRight, uUp;
    uniform float uTanHalfFov;
    uniform vec2 uRes;
    uniform vec4 uCrop;
    uniform float uLon0;
    uniform float uPlanet;
    uniform float uPlanetK;
    uniform float uPlanetYaw;
    uniform vec3 uBg;
    uniform float uMix;
    uniform float uSplit;
    const float PI = 3.141592653589793;
    const float TAU = 6.283185307179586;
    void main() {
      vec2 ndc = vUv * 2.0 - 1.0;
      float aspect = uRes.x / uRes.y;
      vec3 dP = normalize(uFwd + uRight * (ndc.x * aspect * uTanHalfFov) + uUp * (ndc.y * uTanHalfFov));
      vec2 p = vec2(ndc.x * aspect, ndc.y);
      float rho = length(p);
      float c = 2.0 * atan(rho / max(uPlanetK, 0.05));
      float pLat = -PI * 0.5 + c;
      float pLon = uPlanetYaw + atan(p.x, p.y);
      vec3 dS = vec3(cos(pLat) * sin(pLon), sin(pLat), cos(pLat) * cos(pLon));
      float t = smoothstep(0.0, 1.0, uPlanet);
      vec3 d = normalize(mix(dP, dS, t));
      float lon = atan(d.x, d.z);
      float lat = asin(clamp(d.y, -1.0, 1.0));
      float u = fract(0.5 + (lon - uLon0) / TAU);
      float v = 0.5 - lat / PI;
      vec2 uv = (vec2(u, v) - uCrop.xy) / uCrop.zw;
      if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        gl_FragColor = vec4(uBg, 1.0);
        return;
      }
      vec3 a = texture2D(uTexA, clamp(uv, 0.0005, 0.9995)).rgb;
      vec3 b = texture2D(uTexB, clamp(uv, 0.0005, 0.9995)).rgb;
      vec3 col = mix(a, b, clamp(uMix, 0.0, 1.0));
      if (uSplit >= 0.0) {
        col = vUv.x < uSplit ? a : b;
      }
      gl_FragColor = vec4(col, 1.0);
    }`;

  function compile(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      throw new Error("Shader compile failed: " + gl.getShaderInfoLog(sh));
    }
    return sh;
  }

  class SphereViewer {
    constructor(opts) {
      this.canvas = opts.canvas;
      this.stage = opts.stage;
      this.onLoad = opts.onLoad || function () {};
      this.onFrame = opts.onFrame || function () {};
      this.onToast = opts.onToast || function () {};
      this.onSplitChange = opts.onSplitChange || function () {};
      this.hasTexture = false;
      this.loading = false;
      this.sceneId = "";
      this.hasB = false;
      this.viewMode = "b";
      this.split = 0.5;
      this.mix = 1;
      this.targetMix = 1;
      this.yaw = 0;
      this.pitch = 0;
      this.fov = 78 * DEG;
      this.targetFov = 78 * DEG;
      this.home = { yaw: 0, pitch: 0, fov: 78 * DEG };
      this.crop = [0, 0, 1, 1];
      this.lon0 = 0;
      this.aspect = 16 / 10;
      this.bounds = null;
      this.autoRotate = false;
      this.planet = false;
      this.planetT = 0;
      this.planetK = 0.95;
      this.planetYaw = 0;
      this._planetUntil = 0;
      this._beforePlanet = { yaw: 0, pitch: 0, fov: 78 * DEG };
      this.gyroOn = false;
      this._gyro = null;
      this._gyroSmooth = null;
      this._gyroHandler = null;
      this.pointers = new Map();
      this.dragging = false;
      this.splitDrag = false;
      this.lastX = 0;
      this.lastY = 0;
      this.lastT = 0;
      this.velYaw = 0;
      this.velPitch = 0;
      this.pinchDist = 0;
      this._lastInteract = 0;
      this._dirty = true;
      this._glReady = false;
      this._token = 0;
      this._raf = 0;
      this._lastFrame = 0;
      this._initGL();
      this._bindPointer();
      window.addEventListener("resize", () => this._resize());
      document.addEventListener("fullscreenchange", () => this._resize());
      this._resize();
      this._lastFrame = performance.now();
      this._raf = requestAnimationFrame((t) => this._loop(t));
    }

    _initGL() {
      const opts = { antialias: false, alpha: false, depth: false, stencil: false, preserveDrawingBuffer: false, powerPreference: "high-performance" };
      const gl = this.canvas.getContext("webgl", opts) || this.canvas.getContext("experimental-webgl", opts);
      if (!gl) throw new Error("当前浏览器不支持 WebGL，无法显示 360° 球幕全景");
      this.gl = gl;
      const prog = gl.createProgram();
      gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
      gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error("Shader link failed: " + gl.getProgramInfoLog(prog));
      gl.useProgram(prog);
      this.prog = prog;
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(prog, "aPos");
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      this.u = {};
      for (const n of ["uTexA", "uTexB", "uFwd", "uRight", "uUp", "uTanHalfFov", "uRes", "uCrop", "uLon0", "uPlanet", "uPlanetK", "uPlanetYaw", "uBg", "uMix", "uSplit"]) {
        this.u[n] = gl.getUniformLocation(prog, n);
      }
      gl.uniform1i(this.u.uTexA, 0);
      gl.uniform1i(this.u.uTexB, 1);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      try { gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE); } catch (e) { }
      this.texA = this._makeTex();
      this.texB = this._makeTex();
      this.maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE) || 4096;
      this._glReady = true;
    }

    _makeTex() {
      const gl = this.gl;
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([10, 18, 34, 255]));
      return t;
    }

    _upload(tex, img) {
      const gl = this.gl;
      let w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
      if (!w || !h) return;
      let src = img;
      if (Math.max(w, h) > this.maxTex) {
        const s = this.maxTex / Math.max(w, h);
        const c = document.createElement("canvas");
        c.width = Math.max(1, Math.floor(w * s));
        c.height = Math.max(1, Math.floor(h * s));
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        src = c;
      }
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      try {
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
      } catch (e) {
        const s = Math.min(1, 4096 / Math.max(w, h));
        const c = document.createElement("canvas");
        c.width = Math.round(w * s);
        c.height = Math.round(h * s);
        c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
      }
      return { w: img.naturalWidth || img.width, h: img.naturalHeight || img.height };
    }

    _loadImage(src, onProgress) {
      return new Promise((resolve, reject) => {
        const loadPlain = (url) => {
          const im = new Image();
          im.decoding = "async";
          im.onload = () => resolve(im);
          im.onerror = () => reject(new Error("图片解码失败，请使用 JPG / PNG 格式的等距柱状全景图"));
          im.src = url;
        };
        if (src instanceof Blob) {
          if (onProgress) onProgress(1);
          loadPlain(URL.createObjectURL(src));
          return;
        }
        let done = false;
        try {
          const xhr = new XMLHttpRequest();
          xhr.open("GET", src, true);
          xhr.responseType = "blob";
          xhr.onprogress = (e) => {
            if (e.lengthComputable && e.total > 0 && onProgress) onProgress(e.loaded / e.total);
          };
          xhr.onload = () => {
            if (done) return;
            done = true;
            if (xhr.status >= 200 && xhr.status < 300 && xhr.response && xhr.response.size > 0) {
              const u = URL.createObjectURL(xhr.response);
              const im = new Image();
              im.decoding = "async";
              im.onload = () => { URL.revokeObjectURL(u); resolve(im); };
              im.onerror = () => { URL.revokeObjectURL(u); reject(new Error("图片解码失败")); };
              im.src = u;
            } else {
              loadPlain(src);
            }
          };
          xhr.onerror = () => { if (!done) { done = true; loadPlain(src); } };
          xhr.send();
        } catch (e) {
          if (!done) { done = true; loadPlain(src); }
        }
      });
    }

    async loadScene(cfg) {
      const token = ++this._token;
      this.loading = true;
      this.sceneId = cfg.id || "custom";
      this.hasTexture = false;
      this.onLoad({ loading: true, progress: 0, text: "正在加载全景贴图…" });
      try {
        const pa = this._loadImage(cfg.srcA, (p) => {
          if (token !== this._token) return;
          const base = cfg.srcB ? p * 0.5 : p;
          this.onLoad({ loading: true, progress: base, text: cfg.srcB ? `正在加载旧版贴图 ${Math.round(p * 100)}%` : `正在加载全景 ${Math.round(p * 100)}%` });
        });
        const pb = cfg.srcB ? this._loadImage(cfg.srcB, (p) => {
          if (token !== this._token) return;
          this.onLoad({ loading: true, progress: 0.5 + p * 0.5, text: `正在加载新版贴图 ${Math.round(p * 100)}%` });
        }) : Promise.resolve(null);
        const [imgA, imgB] = await Promise.all([pa, pb]);
        if (token !== this._token) return;
        const size = this._upload(this.texA, imgA);
        if (imgB) {
          this._upload(this.texB, imgB);
          this.hasB = true;
        } else {
          this._upload(this.texB, imgA);
          this.hasB = false;
        }
        this.crop = cfg.crop || [0, 0, 1, 1];
        this.lon0 = (cfg.lon0Deg || 0) * DEG;
        this.bounds = cfg.bounds || null;
        const initYaw = (cfg.homeYawDeg || 0) * DEG;
        const initPitch = (cfg.homePitchDeg || 0) * DEG;
        const initFov = clamp(cfg.homeFovDeg || 78, MIN_FOV, MAX_FOV) * DEG;
        this.home = { yaw: wrapPi(initYaw), pitch: this.bounds ? this.bounds.pitchC : initPitch, fov: initFov };
        if (this.planet) { this.planet = false; this.planetT = 0; }
        this.autoRotate = false;
        this.velYaw = 0;
        this.velPitch = 0;
        this.pointers.clear();
        this.dragging = false;
        this.splitDrag = false;
        if (this.bounds && this.bounds.partial) {
          this.yaw = this.bounds.yawC;
          this.pitch = this.bounds.pitchC;
          this.fov = this.targetFov = clamp(this.bounds.halfPitchDeg * 2.3, MIN_FOV, 90) * DEG;
        } else {
          this.yaw = this.home.yaw;
          this.pitch = this.home.pitch;
          this.fov = this.targetFov = this.home.fov;
        }
        this.viewMode = cfg.defaultView || (this.hasB ? "split" : "b");
        this.split = 0.5;
        this.mix = this.targetMix = this.viewMode === "a" ? 0 : 1;
        this.hasTexture = true;
        this.loading = false;
        this._dirty = true;
        this.onLoad({ loading: false, progress: 1, text: "", size });
      } catch (e) {
        if (token !== this._token) return;
        this.loading = false;
        this.onLoad({ loading: false, error: e.message || String(e), progress: 0 });
      }
    }

    setViewMode(mode) {
      if (!this.hasB && mode !== "b") mode = "b";
      this.viewMode = mode;
      this.targetMix = mode === "a" ? 0 : 1;
      if (mode === "split") this.targetMix = 1;
      this._dirty = true;
    }

    setSplit(v) {
      this.split = clamp(v, 0.05, 0.95);
      this._dirty = true;
      this.onSplitChange(this.split);
    }

    setAutoRotate(on) {
      this.autoRotate = !!on;
      if (this.autoRotate) this._lastInteract = performance.now() - 2100;
      this._dirty = true;
    }

    togglePlanet(force) {
      const next = typeof force === "boolean" ? force : !this.planet;
      if (next === this.planet) return;
      this.planet = next;
      this._planetUntil = performance.now() + 850;
      if (next) {
        this._beforePlanet = { yaw: this.yaw, pitch: this.pitch, fov: this.targetFov };
        this.planetYaw = this.yaw;
        this.planetK = 0.95;
        if (this.gyroOn) this.stopGyro();
      } else {
        this.yaw = this._beforePlanet.yaw;
        this.pitch = this._beforePlanet.pitch;
        this.targetFov = this._beforePlanet.fov;
      }
      this.velYaw = 0;
      this.velPitch = 0;
      this._dirty = true;
    }

    resetView() {
      if (this.planet) {
        this.planet = false;
        this._planetUntil = 0;
        this.planetT = 0;
      }
      this.yaw = this.bounds && this.bounds.partial ? this.bounds.yawC : this.home.yaw;
      this.pitch = this.bounds && this.bounds.partial ? this.bounds.pitchC : this.home.pitch;
      this.fov = this.targetFov = this.home.fov;
      this.velYaw = 0;
      this.velPitch = 0;
      this._dirty = true;
    }

    zoomBy(factor) {
      if (this.planet) this.planetK = clamp(this.planetK / factor, 0.25, 6);
      else this.targetFov = clamp(this.targetFov / factor, MIN_FOV * DEG, this._maxFovRad());
      this._dirty = true;
    }

    async toggleGyro() {
      if (this.gyroOn) { this.stopGyro(); return; }
      try {
        const DOE = window.DeviceOrientationEvent;
        if (!DOE) { this.onToast("当前设备不支持陀螺仪", "warn"); return; }
        if (typeof DOE.requestPermission === "function") {
          const res = await DOE.requestPermission();
          if (res !== "granted") { this.onToast("未获得陀螺仪权限", "warn"); return; }
        }
        if (this.planet) this.togglePlanet(false);
        this._gyroHandler = (ev) => this._onDeviceOrientation(ev);
        window.addEventListener("deviceorientation", this._gyroHandler, true);
        this.gyroOn = true;
        this._gyroSmooth = null;
        this._gyro = null;
        this.velYaw = 0;
        this.velPitch = 0;
        this._dirty = true;
        clearTimeout(this._gyroTimer);
        this._gyroTimer = setTimeout(() => {
          if (this.gyroOn && !this._gyro) {
            this.stopGyro();
            this.onToast("未检测到陀螺仪数据，当前设备可能不支持", "warn");
          }
        }, 1800);
      } catch (e) {
        this.onToast("陀螺仪开启失败：" + (e.message || e), "warn");
      }
    }

    stopGyro() {
      clearTimeout(this._gyroTimer);
      if (this._gyroHandler) {
        window.removeEventListener("deviceorientation", this._gyroHandler, true);
        this._gyroHandler = null;
      }
      if (this.gyroOn) {
        this.gyroOn = false;
        if (this._gyro) {
          this.yaw = Math.atan2(this._gyro.fwd[0], this._gyro.fwd[2]);
          this.pitch = clamp(Math.asin(clamp(this._gyro.fwd[1], -1, 1)), -MAX_PITCH, MAX_PITCH);
        }
        this._gyro = null;
        this._dirty = true;
      }
    }

    _onDeviceOrientation(ev) {
      if (ev.alpha == null || ev.beta == null || ev.gamma == null) return;
      const a = ev.alpha * DEG, b = ev.beta * DEG, g = ev.gamma * DEG;
      const ca = Math.cos(a), sa = Math.sin(a);
      const cb = Math.cos(b), sb = Math.sin(b);
      const cg = Math.cos(g), sg = Math.sin(g);
      const Rz = [[ca, -sa, 0], [sa, ca, 0], [0, 0, 1]];
      const Rx = [[1, 0, 0], [0, cb, -sb], [0, sb, cb]];
      const Ry = [[cg, 0, sg], [0, 1, 0], [-sg, 0, cg]];
      const mul = (A, B) => A.map((r) => [0, 1, 2].map((j) => r[0] * B[0][j] + r[1] * B[1][j] + r[2] * B[2][j]));
      const R = mul(mul(Rz, Rx), Ry);
      const toWorld = (v) => [v[0], v[2], v[1]];
      const col = (j) => [R[0][j], R[1][j], R[2][j]];
      const cross = (u, v) => [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
      const dot = (u, v) => u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
      const rotAxis = (v, k, phi) => {
        const c = Math.cos(phi), s = Math.sin(phi);
        const cxv = cross(k, v), kv = dot(k, v);
        return v.map((x, i) => x * c + cxv[i] * s + k[i] * kv * (1 - c));
      };
      const dz = toWorld(col(2));
      let fwd0 = normalize([-dz[0], -dz[1], -dz[2]]);
      let right0 = toWorld(col(0));
      let up0 = toWorld(col(1));
      const soDeg = (window.screen && screen.orientation && typeof screen.orientation.angle === "number") ? screen.orientation.angle : (window.orientation || 0);
      if (soDeg) {
        const phi = -(Number(soDeg) || 0) * DEG;
        right0 = normalize(rotAxis(right0, fwd0, phi));
        up0 = normalize(rotAxis(up0, fwd0, phi));
      }
      let fwd, right, up;
      if (this._gyroSmooth) {
        const k = 0.22;
        const sm = this._gyroSmooth;
        fwd = normalize(fwd0.map((x, i) => sm.fwd[i] * (1 - k) + x * k));
        const um = up0.map((x, i) => sm.up[i] * (1 - k) + x * k);
        right = normalize(cross(um, fwd));
        up = normalize(cross(fwd, right));
      } else {
        fwd = fwd0;
        right = normalize(cross(up0, fwd0));
        up = normalize(cross(fwd, right));
      }
      this._gyroSmooth = { fwd, right, up };
      this._gyro = { fwd, right, up };
      this._dirty = true;
    }

    _maxFovRad() {
      if (this.bounds && this.bounds.partial) {
        return Math.min(MAX_FOV * DEG, Math.max(35 * DEG, this.bounds.halfPitchDeg * 2 * 1.7 * DEG));
      }
      return MAX_FOV * DEG;
    }

    _clampView() {
      const mf = this._maxFovRad();
      if (this.targetFov > mf) this.targetFov = mf;
      if (this.fov > mf) this.fov = mf;
      if (this.bounds && this.bounds.partial && this.planetT < 0.01) {
        const b = this.bounds;
        const fovDeg = this.fov / DEG;
        const hfovDeg = 2 * Math.atan(Math.tan(this.fov / 2) * (this.aspect || 1)) / DEG;
        const limY = Math.max(0, (b.halfYawDeg - hfovDeg * 0.5)) * DEG;
        const limP = Math.max(0, (b.halfPitchDeg - fovDeg * 0.5)) * DEG;
        const dy = clamp(wrapPi(this.yaw - b.yawC), -limY, limY);
        this.yaw = wrapPi(b.yawC + dy);
        this.pitch = clamp(this.pitch, b.pitchC - limP, b.pitchC + limP);
      }
    }

    _bindPointer() {
      const c = this.canvas;
      const pos = (e) => ({ x: e.clientX, y: e.clientY });
      c.addEventListener("contextmenu", (e) => e.preventDefault());
      c.addEventListener("pointerdown", (e) => {
        try { c.setPointerCapture(e.pointerId); } catch (err) { }
        this.pointers.set(e.pointerId, pos(e));
        this._lastInteract = performance.now();
        if (this.pointers.size === 1) {
          this.dragging = true;
          this.lastX = e.clientX;
          this.lastY = e.clientY;
          this.lastT = performance.now();
          this.velYaw = 0;
          this.velPitch = 0;
        } else if (this.pointers.size === 2) {
          this.dragging = false;
          const pts = [...this.pointers.values()];
          this.pinchDist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        }
        this._dirty = true;
      });
      c.addEventListener("pointermove", (e) => {
        if (!this.pointers.has(e.pointerId)) return;
        this.pointers.set(e.pointerId, pos(e));
        this._dirty = true;
        if (this.pointers.size === 2) {
          this._lastInteract = performance.now();
          const pts = [...this.pointers.values()];
          const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
          if (this.pinchDist > 0) this.zoomBy(this.pinchDist / d);
          this.pinchDist = d;
          return;
        }
        if (!this.dragging) return;
        this._lastInteract = performance.now();
        const now = performance.now();
        const dx = e.clientX - this.lastX, dy = e.clientY - this.lastY;
        const dt = Math.max(1, now - this.lastT) / 1000;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
        this.lastT = now;
        if (this.gyroOn) return;
        if (this.planet) {
          const dYaw = -dx * 0.0042;
          this.planetYaw += dYaw;
          this.planetK = clamp(this.planetK + dy * 0.0028 * Math.max(0.6, this.planetK), 0.25, 6);
          this.yaw = wrapPi(this.planetYaw);
        } else {
          const h = c.clientHeight || 1;
          const radPxY = 2 * Math.tan(this.fov / 2) / h;
          const dYaw = -dx * radPxY;
          const dPitch = dy * radPxY;
          this.yaw = wrapPi(this.yaw + dYaw);
          this.pitch = clamp(this.pitch + dPitch, -MAX_PITCH, MAX_PITCH);
          const k = Math.min(1, dt * 18);
          this.velYaw = this.velYaw * (1 - k) + (dYaw / dt) * k;
          this.velPitch = this.velPitch * (1 - k) + (dPitch / dt) * k;
        }
      });
      const release = (e) => {
        if (!this.pointers.has(e.pointerId)) return;
        this.pointers.delete(e.pointerId);
        try { c.releasePointerCapture(e.pointerId); } catch (err) { }
        if (this.pointers.size === 0) {
          this.dragging = false;
          if (performance.now() - this.lastT > 90 || this.planet || this.gyroOn) {
            this.velYaw = 0;
            this.velPitch = 0;
          }
        } else if (this.pointers.size === 1) {
          const pt = [...this.pointers.values()][0];
          this.dragging = true;
          this.lastX = pt.x;
          this.lastY = pt.y;
          this.lastT = performance.now();
        }
      };
      c.addEventListener("pointerup", release);
      c.addEventListener("pointercancel", release);
      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        const dy = e.deltaMode === 1 ? e.deltaY * 32 : e.deltaY;
        this._lastInteract = performance.now();
        this.zoomBy(Math.exp(-dy * 0.0011));
      }, { passive: false });
      c.addEventListener("dblclick", () => this.resetView());
    }

    _draw() {
      const gl = this.gl;
      if (!gl || !this._glReady) return;
      const w = this.canvas.width, h = this.canvas.height;
      gl.viewport(0, 0, w, h);
      gl.useProgram(this.prog);
      let fwd, right, up;
      if (this.gyroOn && this._gyro) {
        fwd = this._gyro.fwd; right = this._gyro.right; up = this._gyro.up;
      } else {
        const y = this.yaw, p = this.pitch;
        fwd = [Math.cos(p) * Math.sin(y), Math.sin(p), Math.cos(p) * Math.cos(y)];
        right = [Math.cos(y), 0, -Math.sin(y)];
        up = [fwd[1] * right[2] - fwd[2] * right[1], fwd[2] * right[0] - fwd[0] * right[2], fwd[0] * right[1] - fwd[1] * right[0]];
      }
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.texA);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.hasB ? this.texB : this.texA);
      const u = this.u;
      gl.uniform1i(u.uTexA, 0);
      gl.uniform1i(u.uTexB, 1);
      gl.uniform3f(u.uFwd, fwd[0], fwd[1], fwd[2]);
      gl.uniform3f(u.uRight, right[0], right[1], right[2]);
      gl.uniform3f(u.uUp, up[0], up[1], up[2]);
      gl.uniform1f(u.uTanHalfFov, Math.tan(this.fov / 2));
      gl.uniform2f(u.uRes, w, h);
      gl.uniform4f(u.uCrop, this.crop[0], this.crop[1], this.crop[2], this.crop[3]);
      gl.uniform1f(u.uLon0, this.lon0);
      gl.uniform1f(u.uPlanet, this.planetT);
      gl.uniform1f(u.uPlanetK, this.planetK);
      gl.uniform1f(u.uPlanetYaw, this.planetYaw);
      gl.uniform3f(u.uBg, 0.016, 0.028, 0.055);
      gl.uniform1f(u.uMix, this.mix);
      gl.uniform1f(u.uSplit, this.viewMode === "split" && this.hasB ? this.split : -1);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.activeTexture(gl.TEXTURE0);
    }

    _resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(2, Math.round((this.canvas.clientWidth || 800) * dpr));
      const h = Math.max(2, Math.round((this.canvas.clientHeight || 500) * dpr));
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
      this.aspect = w / h;
      if (this.gl) this.gl.viewport(0, 0, w, h);
      this._dirty = true;
    }

    _loop(now) {
      this._raf = requestAnimationFrame((t) => this._loop(t));
      const dt = Math.min(0.05, Math.max(0.001, (now - this._lastFrame) / 1000));
      this._lastFrame = now;
      let active = this._dirty;

      if (Math.abs(this.fov - this.targetFov) > 1e-5) {
        this.fov += (this.targetFov - this.fov) * Math.min(1, dt * 16);
        active = true;
      }
      if (Math.abs(this.mix - this.targetMix) > 1e-3) {
        this.mix += (this.targetMix - this.mix) * Math.min(1, dt * 14);
        if (Math.abs(this.mix - this.targetMix) <= 1e-3) this.mix = this.targetMix;
        active = true;
      }
      const pTarget = this.planet ? 1 : 0;
      if (Math.abs(this.planetT - pTarget) > 1e-4) {
        const speed = this._planetUntil > now ? dt / 0.85 : dt * 3.0;
        this.planetT = clamp(this.planetT + clamp(pTarget - this.planetT, -speed, speed), 0, 1);
        active = true;
      } else if (this.planetT !== pTarget) {
        this.planetT = pTarget;
        active = true;
      }
      if (!this.gyroOn) {
        if (!this.dragging) {
          if (Math.abs(this.velYaw) > 1e-4 || Math.abs(this.velPitch) > 1e-4) {
            if (!this.planet) {
              this.yaw = wrapPi(this.yaw + this.velYaw * dt);
              this.pitch = clamp(this.pitch + this.velPitch * dt, -MAX_PITCH, MAX_PITCH);
              if (Math.abs(this.pitch) >= MAX_PITCH) this.velPitch = 0;
            }
            const damp = Math.exp(-dt * 4.6);
            this.velYaw *= damp;
            this.velPitch *= damp;
            if (Math.abs(this.velYaw) < 2e-4) this.velYaw = 0;
            if (Math.abs(this.velPitch) < 2e-4) this.velPitch = 0;
            active = true;
          } else if (this.autoRotate && (now - this._lastInteract) > 1200) {
            const speed = 0.06;
            if (this.planet) {
              this.planetYaw += speed * dt;
              this.yaw = wrapPi(this.planetYaw);
            } else {
              this.yaw = wrapPi(this.yaw + speed * dt);
            }
            active = true;
          }
        }
      }
      this._clampView();
      if (active && this.gl) {
        this._draw();
        this._updateCompass();
      }
      this._dirty = false;
      this.onFrame(this.getState());
    }

    _updateCompass() {
      let deg = (this.yaw / DEG) % 360;
      if (deg < 0) deg += 360;
      const el = document.getElementById("compass-deg");
      const dir = document.getElementById("compass-dir");
      const bar = document.getElementById("compass-fill");
      if (el) el.textContent = `${Math.round(deg)}°`;
      if (dir) dir.textContent = DIRS[Math.round(deg / 45) % 8];
      if (bar) bar.style.width = `${(deg / 360 * 100).toFixed(1)}%`;
    }

    getState() {
      let headingDeg = (this.yaw / DEG) % 360;
      if (headingDeg < 0) headingDeg += 360;
      return {
        sceneId: this.sceneId,
        yawDeg: headingDeg,
        pitchDeg: this.pitch / DEG,
        fovDeg: this.fov / DEG,
        viewMode: this.viewMode,
        split: this.split,
        hasB: this.hasB,
        hasTexture: this.hasTexture,
        loading: this.loading,
        autoRotate: this.autoRotate,
        planet: this.planet,
        gyroOn: this.gyroOn,
        partial: !!(this.bounds && this.bounds.partial),
        planetT: this.planetT,
      };
    }

    saveSnapshot() {
      if (!this.hasTexture) { this.onToast("全景还在加载中，请稍候", "warn"); return; }
      try {
        const aspect = this.canvas.width / Math.max(1, this.canvas.height);
        let W, H;
        if (aspect >= 1) { W = 3840; H = Math.max(2, Math.round(W / aspect / 2) * 2); }
        else { H = 3840; W = Math.max(2, Math.round(H * aspect / 2) * 2); }
        const prevW = this.canvas.width, prevH = this.canvas.height;
        this.canvas.width = W;
        this.canvas.height = H;
        this._draw();
        this.canvas.toBlob((blob) => {
          if (blob) {
            const a = document.createElement("a");
            a.href = URL.createObjectURL(blob);
            a.download = `AeroPano_${this.sceneId || "view"}_${this.planet ? "小行星_" : ""}${W}x${H}.jpg`;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(a.href), 5000);
            this.onToast("已保存 3840 像素宽当前视角截图", "ok");
          }
        }, "image/jpeg", 0.92);
        this.canvas.width = prevW;
        this.canvas.height = prevH;
        this._resize();
        this._draw();
      } catch (e) {
        this._resize();
        this.onToast("保存截图失败：" + (e.message || e), "err");
      }
    }
  }

  window.AeroPanoSphereViewer = SphereViewer;
})();
