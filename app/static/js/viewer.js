

(function () {
  "use strict";

  const DEG = Math.PI / 180;
  const MIN_FOV = 25, MAX_FOV = 105;
  const MAX_PITCH = 89 * DEG;
  const PX_PER_DEG = 2.2;
  const DIRS = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"];

  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const wrapPi = (a) => { a = (a + Math.PI) % (2 * Math.PI); if (a < 0) a += 2 * Math.PI; return a - Math.PI; };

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
    uniform sampler2D uTex;
    uniform vec3 uFwd, uRight, uUp;
    uniform float uTanHalfFov;
    uniform vec2 uRes;
    uniform vec4 uCrop;
    uniform float uLon0;
    uniform float uPlanet;
    uniform float uPlanetK;
    uniform float uPlanetYaw;
    uniform vec3 uBg;
    const float PI = 3.141592653589793;
    const float TAU = 6.283185307179586;
    void main() {
      vec2 ndc = vUv * 2.0 - 1.0;
      float aspect = uRes.x / uRes.y;

      // normal perspective camera
      vec3 dP = normalize(uFwd + uRight * (ndc.x * aspect * uTanHalfFov) + uUp * (ndc.y * uTanHalfFov));

      // little planet (stereographic from nadir, radius uPlanetK = horizon)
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
      vec3 col = texture2D(uTex, clamp(uv, 0.0005, 0.9995)).rgb;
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

  class PanoView {
    constructor() {
      this.el = document.getElementById("viewer");
      this.canvas = document.getElementById("pano-canvas");
      this.loading = document.getElementById("v-loading");
      this.loadingText = document.getElementById("v-loading-text");
      this.titleEl = document.getElementById("v-title");
      this.subEl = document.getElementById("v-sub");
      this.badgeEl = document.getElementById("v-badge");
      this.hintEl = document.getElementById("v-hint");
      this.compassStrip = document.getElementById("v-compass-strip");
      this.headingDeg = document.getElementById("v-heading-deg");
      this.headingDir = document.getElementById("v-heading-dir");
      this.infoPanel = document.getElementById("v-info");
      this.infoList = document.getElementById("v-info-list");

      this.open = false;
      this.item = null;
      this.token = 0;
      this.hasTexture = false;
      this.texW = 0; this.texH = 0;
      this.maxTex = 4096;

      this.yaw = 0; this.pitch = 0; this.fov = 75 * DEG; this.targetFov = 75 * DEG;
      this.home = { yaw: 0, pitch: 0, fov: 75 * DEG };
      this.crop = [0, 0, 1, 1];
      this.lon0 = 0;
      this.aspect = 16 / 9;

      this.autoRotate = false;
      this.planet = false; this.planetT = 0; this.planetK = 0.95; this.planetYaw = 0; this._planetUntil = 0;
      this._beforePlanet = { yaw: 0, pitch: 0, fov: 75 * DEG };
      this.gyroOn = false; this._gyro = null;
      this.basis = null;

      this.pointers = new Map();
      this.dragging = false;
      this.lastX = 0; this.lastY = 0; this.lastT = 0;
      this.velYaw = 0; this.velPitch = 0;
      this.pinchDist = 0;

      this._raf = 0;
      this._lastFrame = 0;
      this._hintTimer = 0;
      this._dirty = true;
      this._glReady = false;
      this.bounds = null;
      this._idleTimer = 0;
      this._hoverUI = false;
      this._lastInteract = 0;
      this._gyroOffsetRad = null;
      this._gyroSmooth = null;
      this._keepView = null;
      this.elLoadBar = document.getElementById("v-load-bar-fill");
      this.elLoadPct = document.getElementById("v-load-pct");
      this.elHdStatus = document.getElementById("v-hd-status");
      this.btnPrev = document.getElementById("v-prev");
      this.btnNext = document.getElementById("v-next");

      this._buildCompass();
      this._bindUI();
      this._bindPointer();
      this._bindKeys();
    }

    _initGL() {
      if (this._glReady) return;
      const opts = { antialias: false, alpha: false, depth: false, stencil: false, preserveDrawingBuffer: false, powerPreference: "high-performance" };
      const gl = this.canvas.getContext("webgl", opts) || this.canvas.getContext("experimental-webgl", opts);
      if (!gl) throw new Error("当前浏览器不支持 WebGL，无法显示球幕全景");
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
      for (const n of ["uTex", "uFwd", "uRight", "uUp", "uTanHalfFov", "uRes", "uCrop", "uLon0", "uPlanet", "uPlanetK", "uPlanetYaw", "uBg"]) {
        this.u[n] = gl.getUniformLocation(prog, n);
      }
      gl.uniform1i(this.u.uTex, 0);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      try { gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE); } catch (e) {   }

      this.tex = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([8, 14, 26, 255]));

      this.maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE) || 4096;
      this._glReady = true;
    }

    _upload(img) {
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
        src = c; w = c.width; h = c.height;
      }
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      try {
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
      } catch (e) {

        const s = 4096 / Math.max(w, h);
        const c = document.createElement("canvas");
        c.width = Math.round(w * s); c.height = Math.round(h * s);
        c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
        w = c.width; h = c.height;
      }
      this.texW = w; this.texH = h;
      this.hasTexture = true;
      this._dirty = true;
    }

    _buildCompass() {
      const html = [];
      for (let i = 0; i <= 1080; i += 5) {
        const d = i % 360;
        const x = (i * PX_PER_DEG).toFixed(1);
        const major = d % 15 === 0;
        html.push(`<i class="tick${major ? " major" : ""}" style="left:${x}px"></i>`);
        if (d % 45 === 0) {
          const label = DIRS[(d / 45) % 8];
          const cls = "lbl" + (d % 90 === 0 ? " cardinal" : "") + (d === 0 ? " north" : "");
          html.push(`<span class="${cls}" style="left:${x}px">${label}</span>`);
        }
      }
      this.compassStrip.innerHTML = html.join("");
    }

    _bindUI() {
      const $ = (id) => document.getElementById(id);
      $("v-back").addEventListener("click", () => { if (window.PanoApp) window.PanoApp.closeViewer(); });
      $("v-reset").addEventListener("click", () => this.resetView());
      $("v-auto").addEventListener("click", () => this.toggleAuto());
      $("v-planet").addEventListener("click", () => this.togglePlanet());
      $("v-gyro").addEventListener("click", () => this.toggleGyro());
      $("v-save").addEventListener("click", () => this.saveView());
      $("v-fs").addEventListener("click", () => this.toggleFullscreen());
      $("v-info-btn").addEventListener("click", () => this.toggleInfo());
      $("v-info-close").addEventListener("click", () => this.toggleInfo(false));
      if (this.btnPrev) this.btnPrev.addEventListener("click", () => this.switchScene(-1));
      if (this.btnNext) this.btnNext.addEventListener("click", () => this.switchScene(1));
      const dock = $("v-dock"), topBar = document.querySelector(".v-top");
      for (const el of [dock, topBar]) {
        if (!el) continue;
        el.addEventListener("pointerenter", () => { this._hoverUI = true; this._pokeActivity(); });
        el.addEventListener("pointerleave", () => { this._hoverUI = false; this._pokeActivity(); });
      }
      this.el.addEventListener("pointermove", () => this._pokeActivity(false), { passive: true });
      this.el.addEventListener("pointerdown", () => this._pokeActivity(true), { passive: true });
      this.el.addEventListener("wheel", () => this._pokeActivity(true), { passive: true });
      document.addEventListener("fullscreenchange", () => {
        const on = !!document.fullscreenElement;
        const b = $("v-fs");
        b.classList.toggle("active", on);
        b.querySelector("span").textContent = on ? "退出全屏" : "全屏";
        this._resize();
      });
    }

    _bindKeys() {
      document.addEventListener("keydown", (e) => {
        if (!this.open) return;
        const tag = (e.target && e.target.tagName) || "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if (tag === "BUTTON" && (e.key === " " || e.key === "Enter")) return;
        let used = true;
        const step = 4 * DEG;
        this._pokeActivity(true);
        switch (e.key) {
          case "ArrowLeft":
            if (this.planet) { this.planetYaw -= step * 2; this.yaw = wrapPi(this.planetYaw); }
            else { this.yaw = wrapPi(this.yaw - step); }
            break;
          case "ArrowRight":
            if (this.planet) { this.planetYaw += step * 2; this.yaw = wrapPi(this.planetYaw); }
            else { this.yaw = wrapPi(this.yaw + step); }
            break;
          case "ArrowUp": if (this.planet) this.planetK = clamp(this.planetK + 0.08, 0.25, 6); else { this.pitch = clamp(this.pitch + step, -MAX_PITCH, MAX_PITCH); } break;
          case "ArrowDown": if (this.planet) this.planetK = clamp(this.planetK - 0.08, 0.25, 6); else { this.pitch = clamp(this.pitch - step, -MAX_PITCH, MAX_PITCH); } break;
          case "+": case "=": this.targetFov = clamp(this.targetFov * 0.88, MIN_FOV * DEG, MAX_FOV * DEG); break;
          case "-": case "_": this.targetFov = clamp(this.targetFov / 0.88, MIN_FOV * DEG, MAX_FOV * DEG); break;
          case " ": this.toggleAuto(); break;
          case "PageDown": case "]": this.switchScene(1); break;
          case "PageUp": case "[": this.switchScene(-1); break;
          case "Escape":
            if (this.infoPanel && !this.infoPanel.hidden) { this.toggleInfo(false); }
            else if (window.PanoApp) window.PanoApp.closeViewer();
            break;
          default: used = false;
        }
        if (used) { e.preventDefault(); this._dirty = true; }
      });
    }

    _bindPointer() {
      const c = this.canvas;
      const getPos = (e) => ({ x: e.clientX, y: e.clientY });
      c.addEventListener("contextmenu", (e) => e.preventDefault());

      c.addEventListener("pointerdown", (e) => {
        if (!this.open) return;
        try { c.setPointerCapture(e.pointerId); } catch (err) {   }
        this.pointers.set(e.pointerId, getPos(e));
        this._dirty = true;
        if (this.pointers.size === 1) {
          this.dragging = true;
          this.lastX = e.clientX; this.lastY = e.clientY; this.lastT = performance.now();
          this.velYaw = 0; this.velPitch = 0;
          c.classList.add("grabbing");
        } else if (this.pointers.size === 2) {
          this.dragging = false;
          const pts = [...this.pointers.values()];
          this.pinchDist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        }
      });

      c.addEventListener("pointermove", (e) => {
        if (!this.open || !this.pointers.has(e.pointerId)) return;
        this.pointers.set(e.pointerId, getPos(e));
        this._dirty = true;
        if (this.pointers.size === 2) {
          this._lastInteract = performance.now();
          const pts = [...this.pointers.values()];
          const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
          if (this.pinchDist > 0) {
            const ratio = d / this.pinchDist;
            if (this.planet) {
              this.planetK = clamp(this.planetK * ratio, 0.25, 6);
            } else {
              this.targetFov = clamp(this.targetFov / ratio, MIN_FOV * DEG, MAX_FOV * DEG);
            }
          }
          this.pinchDist = d;
          return;
        }
        if (!this.dragging) return;
        this._lastInteract = performance.now();
        const now = performance.now();
        const dx = e.clientX - this.lastX, dy = e.clientY - this.lastY;
        const dt = Math.max(1, now - this.lastT) / 1000;
        this.lastX = e.clientX; this.lastY = e.clientY; this.lastT = now;
        if (this.gyroOn) return;
        if (this.planet) {
          const dYaw = -dx * 0.0042;
          const dK = dy * 0.0028 * Math.max(0.6, this.planetK);
          this.planetYaw += dYaw;
          this.planetK = clamp(this.planetK + dK, 0.25, 6);
          this.yaw = wrapPi(this.planetYaw);
        } else {
          const w = c.clientWidth || 1, h = c.clientHeight || 1;
          const radPxY = 2 * Math.tan(this.fov / 2) / h;
          const dYaw = -dx * radPxY * (w / h);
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
        try { c.releasePointerCapture(e.pointerId); } catch (err) {   }
        if (this.pointers.size === 0) {
          this.dragging = false;
          c.classList.remove("grabbing");
          if (performance.now() - this.lastT > 90) { this.velYaw = 0; this.velPitch = 0; }
          if (this.planet || this.gyroOn) { this.velYaw = 0; this.velPitch = 0; }
        } else if (this.pointers.size === 1) {
          const pt = [...this.pointers.values()][0];
          this.dragging = true; this.lastX = pt.x; this.lastY = pt.y; this.lastT = performance.now();
        }
      };
      c.addEventListener("pointerup", release);
      c.addEventListener("pointercancel", release);

      c.addEventListener("wheel", (e) => {
        if (!this.open) return;
        e.preventDefault();
        this._dirty = true;
        const dy = e.deltaMode === 1 ? e.deltaY * 32 : e.deltaY;
        if (this.gyroOn) return;
        if (this.planet) {
          this.planetK = clamp(this.planetK * Math.exp(-dy * 0.0011), 0.25, 6);
        } else {
          this.targetFov = clamp(this.targetFov * Math.exp(dy * 0.0011), MIN_FOV * DEG, MAX_FOV * DEG);
        }
      }, { passive: false });

      c.addEventListener("dblclick", () => { if (this.open) this.resetView(); });

      window.addEventListener("resize", () => { if (this.open) this._resize(); });
    }

    async openItem(item, opts) {
      opts = opts || {};
      this.item = item;
      this.token++;
      const token = this.token;
      this.open = true;
      this.el.hidden = false;
      document.body.classList.add("viewer-open");
      requestAnimationFrame(() => this.el.classList.add("visible"));

      this._initGL();
      this._resize();

      this.autoRotate = false; this.planet = false; this.planetT = 0; this.planetK = 0.95;
      this._planetUntil = 0; this.gyroOn = false; this._gyro = null; this.basis = null;
      this._setDock("v-auto", false); this._setDock("v-planet", false); this._setDock("v-gyro", false);
      this.toggleInfo(false);
      this.velYaw = 0; this.velPitch = 0; this.dragging = false; this.pointers.clear();

      const fw = item.full_w || item.width || 1, fh = item.full_h || item.height || 1;
      const left = item.left || 0, top = item.top || 0;
      const iw = item.width || fw, ih = item.height || fh;
      this.crop = [left / fw, top / fh, clamp(iw / fw, 1e-4, 1), clamp(ih / fh, 1e-4, 1)];
      this.lon0 = (item.kind === "stitched" && !item.is_partial) ? (Number(item.pose_heading || 0) * DEG) : 0;
      const initYaw = Number(item.initial_yaw || 0) * DEG;
      const latTopDeg = 90 - (top / fh) * 180;
      const latBotDeg = 90 - ((top + ih) / fh) * 180;
      const vaovDeg = Math.max(4, latTopDeg - latBotDeg);
      if (item.is_partial) {
        const haovDeg = clamp((iw / fw) * 360, 5, 360);
        this.bounds = { partial: true, yawC: wrapPi(initYaw), halfYawDeg: haovDeg / 2, pitchC: (latTopDeg + latBotDeg) * 0.5 * DEG, halfPitchDeg: vaovDeg / 2 };
      } else {
        this.bounds = null;
      }
      const homeFovDeg = item.is_partial ? clamp(Math.min(88, vaovDeg * 1.15), 25, 85) : 75;
      this.home = { yaw: wrapPi(initYaw), pitch: this.bounds ? this.bounds.pitchC : 0, fov: homeFovDeg * DEG };
      this.yaw = this.home.yaw; this.pitch = this.home.pitch;
      this.fov = this.home.fov; this.targetFov = this.home.fov;
      if (this._keepView) {
        this.yaw = wrapPi(this._keepView.yaw);
        this.pitch = clamp(this._keepView.pitch, -MAX_PITCH, MAX_PITCH);
        this.fov = clamp(this._keepView.fov, MIN_FOV * DEG, this._maxFovRad());
        this.targetFov = this.fov;
        this._clampView();
      }
      this._keepView = null;
      const hasMulti = ((window.PanoApp && window.PanoApp.state.library) || []).length > 1;
      if (this.btnPrev) this.btnPrev.hidden = !hasMulti;
      if (this.btnNext) this.btnNext.hidden = !hasMulti;

      this.titleEl.textContent = item.title || "720 全景";
      const resTxt = `${item.width || "?"}×${item.height || "?"}`;
      const kindTxt = item.kind === "stitched" ? (item.is_partial ? "局部全景" : "360° 球面全景") : (item.is_partial ? "导入 · 局部全景" : "导入 · 720 全景");
      this.subEl.textContent = `${kindTxt} · ${resTxt}`;
      this.badgeEl.textContent = item.kind === "stitched" && !item.is_partial ? "360° · GPano" : (item.is_partial ? "局部全景" : "720°");
      this._fillInfo(item);
      this._updateCompass();

      this.hasTexture = false;
      this.loading.classList.remove("hide");
      this.loadingText.textContent = "正在加载 720 全景…";
      if (this.elLoadBar) this.elLoadBar.style.width = "0%";
      if (this.elLoadPct) this.elLoadPct.textContent = "0%";
      if (this.elHdStatus) this.elHdStatus.hidden = true;
      this.hintEl.classList.remove("fade");
      clearTimeout(this._hintTimer);
      this._hintTimer = setTimeout(() => this.hintEl.classList.add("fade"), 5200);
      this._pokeActivity(true);

      this._lastFrame = performance.now();
      if (!this._raf) this._raf = requestAnimationFrame((t) => this._loop(t));

      const fullUrl = item.file_url;
      const previewUrl = item.preview_url || item.thumb_url || fullUrl;
      const setBar = (p) => {
        const pct = Math.max(0, Math.min(100, Math.round(p * 100)));
        if (this.elLoadBar) this.elLoadBar.style.width = pct + "%";
        if (this.elLoadPct) this.elLoadPct.textContent = pct + "%";
      };
      try {
        const firstUrl = opts.highQuality ? fullUrl : previewUrl;
        const first = await this._loadImageTracked(firstUrl, setBar);
        if (token !== this.token) return;
        this._upload(first);
        this.loading.classList.add("hide");
        if (opts.highQuality) return;
        if (fullUrl !== previewUrl && this.elHdStatus) {
          this.elHdStatus.hidden = false;
          this.elHdStatus.textContent = "高清原图加载中…";
        }
        try {
          const full = await this._loadImageTracked(fullUrl, (p) => {
            if (this.elHdStatus) this.elHdStatus.textContent = `高清原图 ${Math.round(p * 100)}%`;
          });
          if (token !== this.token) return;
          this._upload(full);
          if (this.elHdStatus) {
            this.elHdStatus.textContent = "高清已就绪";
            clearTimeout(this._hdTimer);
            this._hdTimer = setTimeout(() => { if (token === this.token && this.elHdStatus) this.elHdStatus.hidden = true; }, 1200);
          }
        } catch (e) {
          if (this.elHdStatus) this.elHdStatus.hidden = true;
        }
      } catch (e) {
        if (token !== this.token) return;
        if (previewUrl !== fullUrl) {
          try {
            const full = await loadImg(fullUrl);
            if (token !== this.token) return;
            this._upload(full);
            this.loading.classList.add("hide");
            return;
          } catch (e2) {   }
        }
        this.loadingText.textContent = "全景图加载失败，请返回重试";
      }
    }

    close() {
      this.token++;
      clearTimeout(this._idleTimer);
      clearTimeout(this._hdTimer);
      this.el.classList.remove("hud-hidden");
      this.open = false;
      this._stopGyro();
      this.el.classList.remove("visible");
      document.body.classList.remove("viewer-open");
      clearTimeout(this._hintTimer);
      if (this._raf) { cancelAnimationFrame(this._raf); this._raf = 0; }
      if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); }
      setTimeout(() => { if (!this.open) { this.el.hidden = true; this.hasTexture = false; } }, 280);
    }

    _setDock(id, on) {
      const b = document.getElementById(id);
      if (b) b.classList.toggle("active", !!on);
    }

    _fillInfo(item) {
      const rows = [];
      const add = (k, v) => { if (v !== undefined && v !== null && v !== "") rows.push(`<dt>${k}</dt><dd>${v}</dd>`); };
      add("分辨率", `${item.width} × ${item.height}`);
      add("全景范围", item.is_partial ? "局部裁切（GPano）" : "360° × 180°");
      add("来源", item.kind === "stitched" ? "AeroPano 拼接" : "外部导入");
      if (item.kind === "stitched") {
        add("素材帧数", `${item.frames} 帧`);
        add("相机", item.camera_model || "DJI");
        if (item.alignment && item.alignment.refined) {
          add("对齐残差", `${item.alignment.rms_before_px}px → ${item.alignment.rms_after_px}px`);
          add("最大姿态修正", `${item.alignment.max_correction_deg}°`);
          add("匹配点数", `${item.alignment.matches}`);
        } else add("姿态对齐", "云台姿态直接投影");
        if (item.coverage_pct != null) add("球面覆盖", `${item.coverage_pct}%`);
        if (item.seconds != null) add("拼接用时", `${item.seconds}s`);
      }
      if (item.size_bytes) add("文件大小", `${(item.size_bytes / 1048576).toFixed(1)} MB`);
      if (item.created_at) add("创建时间", item.created_at);
      if (this.bounds && this.bounds.partial) add("可环视范围", `约 ${Math.round(this.bounds.halfYawDeg * 2)}° × ${Math.round(this.bounds.halfPitchDeg * 2)}°`);
      add("快捷切换", "左右边缘按钮 / PageUp · PageDown");
      if (item.notes && item.notes.length) add("备注", item.notes.join("；"));
      this.infoList.innerHTML = rows.join("");
    }

    toggleInfo(force) {
      const show = force === undefined ? this.infoPanel.hidden : force;
      this.infoPanel.hidden = !show;
      this._setDock("v-info-btn", show);
    }

    resetView() {
      if (this.planet) { this.togglePlanet(false); return; }
      this.yaw = this.home.yaw; this.pitch = this.home.pitch;
      this.targetFov = this.home.fov; this.fov = this.home.fov;
      this.velYaw = 0; this.velPitch = 0;
      this._dirty = true;
    }

    toggleAuto(force) {
      this.autoRotate = force === undefined ? !this.autoRotate : !!force;
      this._setDock("v-auto", this.autoRotate);
      this._dirty = true;
    }

    togglePlanet(force) {
      const on = force === undefined ? !this.planet : !!force;
      if (on === this.planet) return;
      if (on) {
        this._beforePlanet = { yaw: this.yaw, pitch: this.pitch, fov: this.targetFov };
        this.planetYaw = this.yaw;
        this.planetK = 0.95;
        this.planet = true;
        this.yaw = wrapPi(this.planetYaw);
        this.targetFov = this.home.fov;
      } else {
        this.planet = false;
        this.yaw = this._beforePlanet.yaw; this.pitch = this._beforePlanet.pitch;
        this.targetFov = this._beforePlanet.fov;
      }
      this._planetUntil = performance.now() + 900;
      this._setDock("v-planet", this.planet);
      this.velYaw = 0; this.velPitch = 0;
      this._dirty = true;
    }

    async toggleGyro() {
      if (this.gyroOn) { this._stopGyro(); this._setDock("v-gyro", false); return; }
      const DOE = window.DeviceOrientationEvent;
      if (!DOE) { if (window.PanoApp) window.PanoApp.toast("当前设备 / 浏览器不支持陀螺仪", "warn"); return; }
      try {
        if (typeof DOE.requestPermission === "function") {
          const res = await DOE.requestPermission();
          if (res !== "granted") { if (window.PanoApp) window.PanoApp.toast("未获得陀螺仪权限", "warn"); return; }
        }
      } catch (e) {   }
      this._gyroHandler = (ev) => this._onDeviceOrientation(ev);
      window.addEventListener("deviceorientation", this._gyroHandler, true);
      this.gyroOn = true;
      this._gyroOffsetRad = null;
      this._gyroSmooth = null;
      this.planet = false; this._planetUntil = 0; this._setDock("v-planet", false);
      this._setDock("v-gyro", true);
      this.velYaw = 0; this.velPitch = 0;
      if (window.PanoApp) window.PanoApp.toast("陀螺仪已开启，转动手机环视全景", "info");

      clearTimeout(this._gyroTimer);
      this._gyroTimer = setTimeout(() => {
        if (this.gyroOn && !this._gyro) {
          this._stopGyro();
          this._setDock("v-gyro", false);
          if (window.PanoApp) window.PanoApp.toast("没有检测到陀螺仪数据，当前设备可能不支持", "warn");
        }
      }, 1500);
    }

    _stopGyro() {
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
        this.basis = null;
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

      if (this._gyroOffsetRad === null || this._gyroOffsetRad === undefined) {
        const rawYaw = Math.atan2(fwd0[0], fwd0[2]);
        this._gyroOffsetRad = wrapPi(this.yaw - rawYaw);
      }
      const d = this._gyroOffsetRad || 0;
      if (Math.abs(d) > 1e-6) {
        fwd0 = normalize(rotAxis(fwd0, [0, 1, 0], d));
        right0 = normalize(rotAxis(right0, [0, 1, 0], d));
        up0 = normalize(rotAxis(up0, [0, 1, 0], d));
      }

      const k = 0.24;
      let fwd, right, up;
      if (this._gyroSmooth) {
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

    toggleFullscreen() {
      if (!document.fullscreenElement) {
        const p = this.el.requestFullscreen ? this.el.requestFullscreen() : null;
        if (p && p.catch) p.catch(() => {});
      } else {
        document.exitFullscreen().catch(() => {});
      }
    }

    saveView() {
      try {
        const aspect = this.canvas.width / Math.max(1, this.canvas.height);
        let W, H;
        if (aspect >= 1) { W = 3840; H = Math.max(2, Math.round(W / aspect / 2) * 2); }
        else { H = 3840; W = Math.max(2, Math.round(H * aspect / 2) * 2); }
        const prevW = this.canvas.width, prevH = this.canvas.height;
        this.canvas.width = W; this.canvas.height = H;
        this._draw(W, H);
        this.canvas.toBlob((blob) => {
          if (blob) {
            const name = ((this.item && this.item.title) || "aeropano").replace(/[\\/:*?"<>|]/g, "_");
            const a = document.createElement("a");
            a.href = URL.createObjectURL(blob);
            a.download = `${name}${this.planet ? "_小行星" : ""}_${W}x${H}.jpg`;
            document.body.appendChild(a); a.click(); a.remove();
            setTimeout(() => URL.revokeObjectURL(a.href), 4000);
            if (window.PanoApp) window.PanoApp.toast("已保存当前视角画面", "ok");
          }
        }, "image/jpeg", 0.92);
        this.canvas.width = prevW; this.canvas.height = prevH;
        this._resize();
        this._draw();
      } catch (e) {
        if (window.PanoApp) window.PanoApp.toast("保存失败：" + e.message, "err");
      }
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

    _pokeActivity(interactive) {
      if (!this.open) return;
      if (interactive) this._lastInteract = performance.now();
      this.el.classList.remove("hud-hidden");
      clearTimeout(this._idleTimer);
      this._idleTimer = setTimeout(() => this._maybeIdle(), 3500);
    }

    _maybeIdle() {
      if (!this.open) return;
      if (this._hoverUI || this.dragging || (this.infoPanel && !this.infoPanel.hidden)) {
        clearTimeout(this._idleTimer);
        this._idleTimer = setTimeout(() => this._maybeIdle(), 1500);
        return;
      }
      this.el.classList.add("hud-hidden");
    }

    async switchScene(dir) {
      try {
        let items = (window.PanoApp && window.PanoApp.state.library) || [];
        if (!items.length && window.Pano) {
          const r = await window.Pano.api.library();
          items = r.items || [];
        }
        if (!items.length || !this.item) return;
        const idx = items.findIndex((x) => x.id === this.item.id);
        const base = idx < 0 ? 0 : idx;
        const next = items[((base + dir) % items.length + items.length) % items.length];
        if (!next || next.id === this.item.id) return;
        this._keepView = { yaw: this.yaw, pitch: this.pitch, fov: this.targetFov };
        window.PanoApp.openViewer(next);
      } catch (e) {   }
    }

    _loadImageTracked(url, onProgress) {
      return new Promise((resolve, reject) => {
        const plainImg = () => {
          const im = new Image();
          im.decoding = "async";
          im.onload = () => resolve(im);
          im.onerror = () => reject(new Error("load failed"));
          im.src = url;
        };
        let finished = false;
        try {
          const xhr = new XMLHttpRequest();
          xhr.open("GET", url, true);
          xhr.responseType = "blob";
          xhr.onprogress = (e) => {
            if (e.lengthComputable && e.total > 0 && onProgress) onProgress(e.loaded / e.total);
          };
          xhr.onload = () => {
            if (finished) return;
            finished = true;
            if (xhr.status >= 200 && xhr.status < 300 && xhr.response && xhr.response.size > 0) {
              const blobUrl = URL.createObjectURL(xhr.response);
              const im = new Image();
              im.decoding = "async";
              im.onload = () => { URL.revokeObjectURL(blobUrl); resolve(im); };
              im.onerror = () => { URL.revokeObjectURL(blobUrl); reject(new Error("image decode failed")); };
              im.src = blobUrl;
            } else {
              plainImg();
            }
          };
          xhr.onerror = () => { if (!finished) { finished = true; plainImg(); } };
          xhr.send();
        } catch (e) {
          if (!finished) { finished = true; plainImg(); }
        }
      });
    }

    _resize() {
      const c = this.canvas;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(2, Math.round((c.clientWidth || window.innerWidth) * dpr));
      const h = Math.max(2, Math.round((c.clientHeight || window.innerHeight) * dpr));
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      this.aspect = w / h;
      if (this.gl) this.gl.viewport(0, 0, w, h);
      this._dirty = true;
    }

    _loop(now) {
      if (!this.open) { this._raf = 0; return; }
      this._raf = requestAnimationFrame((t) => this._loop(t));
      const dt = Math.min(0.05, Math.max(0.001, (now - this._lastFrame) / 1000));
      this._lastFrame = now;
      let active = this._dirty;

      if (Math.abs(this.fov - this.targetFov) > 1e-5) {
        this.fov += (this.targetFov - this.fov) * Math.min(1, dt * 16);
        active = true;
      }

      const pTarget = this.planet ? 1 : 0;
      if (Math.abs(this.planetT - pTarget) > 1e-4) {
        const speed = this._planetUntil > now ? dt / 0.85 : dt * 3.0;
        this.planetT += clamp(pTarget - this.planetT, -speed, speed);
        active = true;
      } else if (this.planetT !== pTarget) { this.planetT = pTarget; active = true; }

      if (!this.gyroOn) {
        if (!this.dragging) {
          if (Math.abs(this.velYaw) > 1e-4 || Math.abs(this.velPitch) > 1e-4) {
            if (!this.planet) {
              this.yaw = wrapPi(this.yaw + this.velYaw * dt);
              this.pitch = clamp(this.pitch + this.velPitch * dt, -MAX_PITCH, MAX_PITCH);
              if (Math.abs(this.pitch) >= MAX_PITCH) this.velPitch = 0;
            }
            const damp = Math.exp(-dt * 4.6);
            this.velYaw *= damp; this.velPitch *= damp;
            if (Math.abs(this.velYaw) < 2e-4) this.velYaw = 0;
            if (Math.abs(this.velPitch) < 2e-4) this.velPitch = 0;
            active = true;
          } else if (this.autoRotate && (now - (this._lastInteract || 0)) > 2000) {
            const speed = 0.055;
            if (this.planet) { this.planetYaw += speed * dt; this.yaw = wrapPi(this.planetYaw); }
            else { this.yaw = wrapPi(this.yaw + speed * dt); }
            active = true;
          }
        }
      }

      this._clampView();
      if (active || this._dirty) {
        this._draw();
        this._updateCompass();
      }
      this._dirty = false;
    }

    _draw(forceW, forceH) {
      const gl = this.gl;
      if (!gl) return;
      const w = forceW || this.canvas.width, h = forceH || this.canvas.height;
      const aspect = w / h;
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
      const u = this.u;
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
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }

    _updateCompass() {
      let headingDeg = (this.yaw / DEG) % 360;
      if (headingDeg < 0) headingDeg += 360;
      const norm = headingDeg;
      const winW = 320;
      const x = winW / 2 - (norm + 360) * PX_PER_DEG;
      this.compassStrip.style.transform = `translateX(${x.toFixed(1)}px)`;
      this.headingDeg.textContent = `${Math.round(norm)}°`;
      this.headingDir.textContent = DIRS[Math.round(norm / 45) % 8];
    }
  }

  function normalize(v) {
    const l = Math.hypot(v[0], v[1], v[2]) || 1;
    return [v[0] / l, v[1] / l, v[2] / l];
  }

  window.PanoView = PanoView;
})();
