(function () {
  "use strict";

  const DEG = Math.PI / 180;
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const wrapPi = (a) => { const t = Math.PI * 2; a = (a + Math.PI) % t; if (a < 0) a += t; return a - Math.PI; };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const SCENES = {
    valley: {
      id: "valley",
      title: "山野环视",
      badge: "360° · GPano · CC0",
      sub: "Poly Haven CC0 实景 · 自由拖动、缩放与小行星投影",
      srcA: "./assets/pano-valley.jpg",
      srcB: null,
      homeYawDeg: 22,
      homePitchDeg: 4,
      homeFovDeg: 80,
      isCompare: false,
      defaultView: "b",
      descTitle: "CC0 山野实景 · 像 DJI Fly 一样拖动环视",
      descBody: "真实 2:1 等距柱状全景贴在球体内部。拖动环视四周，点击「小行星」看地平线卷成一颗小星球，或者切「自动旋转」躺着看风景。",
      metaInfo: [["素材来源", "Poly Haven Kloofendal（CC0）"], ["原始尺寸", "8192 × 4096"], ["贴图尺寸", "4096 × 2048"], ["版权", "CC0 公有领域，可自由商用"]]
    },
    deghost: {
      id: "deghost",
      title: "去重影对比 · 近楼视差",
      badge: "A/B 亚像素对齐",
      sub: "纯合成近楼 + CC0 天空（0.30m 机身漂移多帧输入）",
      srcA: "./assets/deghost-before.jpg",
      srcB: "./assets/deghost-after.jpg",
      homeYawDeg: -113.9,
      homePitchDeg: -15.9,
      homeFovDeg: 52,
      isCompare: true,
      defaultView: "split",
      labels: { a: "左：旧版 smooth · 多帧平均重影", b: "右：新版 seam · 单帧接缝清晰" },
      descTitle: "去重影：多帧平均为什么会把窗户抹花？",
      descBody: "<span class='legend-a'></span><b>左侧 A（旧版 smooth）</b>多帧重叠区加权平均，视差楼体叠成半透明双影（裁切锐度 7611）。<br><span class='legend-b'></span><b>右侧 B（新版 seam）</b>局部对比度接缝归属 + 双频段融合，窗格恢复实心单帧（锐度 10216，+34.2%）。<br>拖中间圆球滑块、按 <b>B</b> 键或点底部按钮切换。",
      metaInfo: [["测试集", "纯合成近楼 + CC0 天空"], ["相机漂移", "0.30 m 模拟飞行抖动"], ["A 模式", "blend = smooth（多帧平均）"], ["B 模式", "blend = seam（默认接缝）"], ["窗口锐度", "7611 → 10216（+34.2%）"]]
    },
    color: {
      id: "color",
      title: "色差消除对比 · 晴空色块",
      badge: "PSNR +17.02 dB",
      sub: "CC0 晴空 25 帧曝光 ±12% 抖动合成 · 同像素对齐",
      srcA: "./assets/color-before.jpg",
      srcB: "./assets/color-after.jpg",
      homeYawDeg: -141.9,
      homePitchDeg: -16.3,
      homeFovDeg: 72,
      isCompare: true,
      defaultView: "split",
      labels: { a: "左：exposure=none · 深浅色块", b: "右：默认引擎 · 均匀蓝天" },
      descTitle: "去色差：曝光抖动引起的深一块浅一块",
      descBody: "<span class='legend-a'></span><b>左侧 A（exposure=none）</b>每帧亮度未做二维增益补偿，接缝处切出明显明暗色块（PSNR 26.08 dB，MAE 9.75）。<br><span class='legend-b'></span><b>右侧 B（默认引擎）</b>自动曝光增益场 + 平滑边缘衰减 + 双频段融合（PSNR 43.10 dB，MAE 1.11）。",
      metaInfo: [["测试集", "Poly Haven CC0 晴空 25 帧"], ["曝光抖动", "±12% 随机曝光变化"], ["A 模式", "seam + exposure=none"], ["B 模式", "默认（seam + 自动曝光均衡）"], ["PSNR / MAE", "26.08 → 43.10 dB · 9.75 → 1.11"]]
    }
  };

  let currentScene = SCENES.valley;
  let customMeta = null;
  let lastCustomBlob = null;
  let lastCustomName = "";
  let lastReadoutT = 0;
  let toastTimer = 0;

  function toast(msg, type) {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast show " + (type || "ok");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = "toast"; }, 2800);
  }

  function showLoading(st) {
    const box = $("v-loading");
    const txt = $("v-loading-text");
    const fill = $("v-load-fill");
    if (st.loading) {
      box.classList.remove("hide");
      txt.textContent = st.text || "正在加载…";
      fill.style.width = `${Math.round((st.progress || 0) * 100)}%`;
      return;
    }
    if (st.error) {
      box.classList.remove("hide");
      txt.textContent = st.error;
      fill.style.width = "0%";
      toast(st.error, "err");
      return;
    }
    fill.style.width = "100%";
    setTimeout(() => { if (!viewer.loading) box.classList.add("hide"); }, 160);
    applySceneChrome();
    syncDock();
  }

  function applySceneChrome() {
    const st = viewer.getState();
    if (customMeta && currentScene.id === "custom") {
      $("hud-title").textContent = customMeta.title;
      $("hud-badge").textContent = st.partial ? "局部全景 · 视角约束" : "360° · GPano";
      $("hud-sub").textContent = customMeta.sub;
    } else {
      $("hud-title").textContent = currentScene.title;
      $("hud-badge").textContent = currentScene.badge;
      $("hud-sub").textContent = currentScene.sub;
    }
    $("ab-controls").hidden = !viewer.hasB;
    document.querySelectorAll(".scene-card").forEach((b) => {
      b.classList.toggle("active", b.dataset.scene === currentScene.id);
    });
    $("scene-desc-title").textContent = customMeta && currentScene.id === "custom" ? customMeta.descTitle : currentScene.descTitle;
    $("scene-desc-body").innerHTML = customMeta && currentScene.id === "custom" ? customMeta.descBody : currentScene.descBody;
    updateSplitUI();
    renderInfoPanel();
  }

  function updateSplitUI() {
    const st = viewer.getState();
    const isSplit = st.viewMode === "split" && st.hasB;
    $("split-line").hidden = !isSplit;
    $("tag-left").hidden = !isSplit;
    $("tag-right").hidden = !isSplit;
    if (isSplit) {
      const labels = currentScene.labels || { a: "左：原图 A", b: "右：对比图 B" };
      $("tag-left").textContent = labels.a;
      $("tag-right").textContent = labels.b;
      const pct = (st.split * 100).toFixed(2) + "%";
      $("split-line").style.left = pct;
      $("split-range").value = String(Math.round(st.split * 100));
      $("split-handle").setAttribute("aria-valuenow", String(Math.round(st.split * 100)));
    }
    document.querySelectorAll(".seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === st.viewMode);
    });
    const wrapEl = document.querySelector(".split-slider-wrap");
    if (wrapEl) wrapEl.classList.toggle("disabled", !isSplit);
  }

  function renderInfoPanel() {
    const st = viewer.getState();
    const rows = [];
    const add = (k, v) => rows.push(`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`);
    add("当前航向", `${st.yawDeg.toFixed(1)}°`);
    add("当前俯仰", `${st.pitchDeg.toFixed(1)}°`);
    add("视场角 FOV", `${st.fovDeg.toFixed(1)}°`);
    add("投影", st.planet ? "小行星立体投影" : "球幕透视相机");
    add("全景类型", st.partial ? "GPano 局部裁切（已锁定视角范围）" : "360° × 180° 完整球面");
    if (st.hasB) {
      const labels = currentScene.labels || { a: "A 图", b: "B 图" };
      add("左侧 / A", labels.a);
      add("右侧 / B", labels.b);
    }
    if (customMeta && currentScene.id === "custom" && customMeta.metaInfo) {
      customMeta.metaInfo.forEach(([k, v]) => add(k, v));
    } else if (currentScene.metaInfo) {
      currentScene.metaInfo.forEach(([k, v]) => add(k, v));
    }
    add("渲染引擎", "WebGL 1 片元着色器球面射线映射");
    $("info-list").innerHTML = rows.join("");
  }

  const syncCache = {};
  function setBtnActive(id, on, key) {
    const k = id + ":" + key;
    if (syncCache[k] === on) return;
    syncCache[k] = on;
    const el = $(id);
    if (el) el.classList.toggle("active", !!on);
  }

  function syncDock() {
    const st = viewer.getState();
    setBtnActive("btn-auto", st.autoRotate, "a");
    setBtnActive("btn-planet", st.planet, "p");
    setBtnActive("btn-gyro", st.gyroOn, "g");
    setBtnActive("btn-info", !$("info-panel").hidden, "i");
  }

  const viewer = new window.AeroPanoSphereViewer({
    canvas: $("pano-canvas"),
    stage: $("stage"),
    onLoad: showLoading,
    onFrame: (st) => {
      syncDock();
      const now = performance.now();
      if (now - lastReadoutT > 120) {
        lastReadoutT = now;
        $("live-readout").textContent = `航向 ${st.yawDeg.toFixed(1)}° · 俯仰 ${st.pitchDeg.toFixed(1)}° · FOV ${st.fovDeg.toFixed(0)}°`;
        if (!$("info-panel").hidden) renderInfoPanel();
      }
    },
    onToast: toast,
    onSplitChange: updateSplitUI
  });

  function loadBuiltin(id) {
    const cfg = SCENES[id];
    if (!cfg) return;
    currentScene = cfg;
    customMeta = null;
    viewer.loadScene({
      id: cfg.id,
      srcA: cfg.srcA,
      srcB: cfg.srcB,
      homeYawDeg: cfg.homeYawDeg,
      homePitchDeg: cfg.homePitchDeg,
      homeFovDeg: cfg.homeFovDeg,
      defaultView: cfg.defaultView
    });
    applySceneChrome();
  }

  document.querySelectorAll(".scene-card").forEach((btn) => {
    btn.addEventListener("click", () => loadBuiltin(btn.dataset.scene));
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      viewer.setViewMode(btn.dataset.mode);
      updateSplitUI();
    });
  });

  $("split-range").addEventListener("input", (e) => {
    viewer.setSplit(Number(e.target.value) / 100);
  });

  (function bindSplitHandle() {
    const handle = $("split-handle");
    const stage = $("stage");
    let dragging = false;
    const move = (e) => {
      if (!dragging) return;
      const r = stage.getBoundingClientRect();
      viewer.setSplit((e.clientX - r.left) / Math.max(1, r.width));
    };
    handle.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      e.preventDefault();
      dragging = true;
      try { handle.setPointerCapture(e.pointerId); } catch (err) { }
    });
    handle.addEventListener("pointermove", move);
    const up = (e) => {
      if (!dragging) return;
      dragging = false;
      try { handle.releasePointerCapture(e.pointerId); } catch (err) { }
    };
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
    handle.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { viewer.setSplit(viewer.split - 0.04); e.preventDefault(); e.stopPropagation(); }
      if (e.key === "ArrowRight") { viewer.setSplit(viewer.split + 0.04); e.preventDefault(); e.stopPropagation(); }
    });
  })();

  $("btn-auto").addEventListener("click", () => { viewer.setAutoRotate(!viewer.autoRotate); syncDock(); });
  $("btn-planet").addEventListener("click", () => viewer.togglePlanet());
  $("btn-gyro").addEventListener("click", () => viewer.toggleGyro());
  $("btn-zoom-in").addEventListener("click", () => viewer.zoomBy(1.15));
  $("btn-zoom-out").addEventListener("click", () => viewer.zoomBy(1 / 1.15));
  $("btn-reset").addEventListener("click", () => { viewer.resetView(); syncDock(); });
  $("btn-shot").addEventListener("click", () => viewer.saveSnapshot());
  $("btn-fullscreen").addEventListener("click", () => {
    const stage = $("stage");
    if (!document.fullscreenElement) {
      if (stage.requestFullscreen) stage.requestFullscreen().catch(() => toast("浏览器未允许全屏，可用系统自带 F11", "warn"));
      else toast("当前浏览器不支持网页内全屏，可横屏体验", "warn");
    } else {
      document.exitFullscreen().catch(() => {});
    }
  });

  function toggleInfo(force) {
    const p = $("info-panel");
    p.hidden = force === undefined ? !p.hidden : !force;
    if (!p.hidden) renderInfoPanel();
    syncDock();
  }
  $("btn-info").addEventListener("click", () => toggleInfo());
  $("btn-close-info").addEventListener("click", () => toggleInfo(false));

  document.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (tag === "BUTTON" && (e.key === " " || e.key === "Enter")) return;
    if (tag === "SUMMARY" && e.key === " ") return;
    let used = true;
    const step = 4 * DEG;
    switch (e.key) {
      case "b": case "B":
        if (viewer.hasB) {
          const order = ["b", "split", "a"];
          const next = order[(order.indexOf(viewer.viewMode) + 1) % order.length];
          viewer.setViewMode(next);
          updateSplitUI();
        }
        break;
      case "f": case "F": $("btn-fullscreen").click(); break;
      case "i": case "I": toggleInfo(); break;
      case " ": viewer.setAutoRotate(!viewer.autoRotate); syncDock(); break;
      case "ArrowLeft": viewer.yaw = wrapPi(viewer.yaw - step); viewer._dirty = true; break;
      case "ArrowRight": viewer.yaw = wrapPi(viewer.yaw + step); viewer._dirty = true; break;
      case "ArrowUp": viewer.pitch = clamp(viewer.pitch + step, -89 * DEG, 89 * DEG); viewer._dirty = true; break;
      case "ArrowDown": viewer.pitch = clamp(viewer.pitch - step, -89 * DEG, 89 * DEG); viewer._dirty = true; break;
      case "+": case "=": viewer.zoomBy(1.12); break;
      case "-": case "_": viewer.zoomBy(1 / 1.12); break;
      case "Escape": if (!$("info-panel").hidden) toggleInfo(false); else used = false; break;
      default: used = false;
    }
    if (used) e.preventDefault();
  });

  function readTag(txt, tag) {
    const r1 = new RegExp("(?:GPano:|drone-dji:)?" + tag + '="([^"]+)"').exec(txt);
    if (r1) return parseFloat(r1[1]);
    const r2 = new RegExp("<(?:GPano:|drone-dji:)?" + tag + ">([^<]+)<").exec(txt);
    if (r2) return parseFloat(r2[1]);
    return NaN;
  }

  async function parseGpanoFromBlob(blob) {
    try {
      const slice = blob.slice(0, 262144);
      const txt = new TextDecoder("utf-8").decode(await slice.arrayBuffer());
      if (txt.indexOf("GPano:") === -1 && txt.indexOf("CroppedAreaImageWidthPixels") === -1) return null;
      const fw = readTag(txt, "FullPanoWidthPixels");
      const fh = readTag(txt, "FullPanoHeightPixels");
      const cw = readTag(txt, "CroppedAreaImageWidthPixels");
      const ch = readTag(txt, "CroppedAreaImageHeightPixels");
      const left = readTag(txt, "CroppedAreaLeftPixels");
      const top = readTag(txt, "CroppedAreaTopPixels");
      let heading = readTag(txt, "InitialViewHeadingDegrees");
      if (!Number.isFinite(heading)) heading = readTag(txt, "PoseHeadingDegrees");
      if (!Number.isFinite(heading)) heading = 0;
      if (![fw, fh, cw, ch].every((v) => Number.isFinite(v) && v > 0)) return null;
      const l = Number.isFinite(left) ? left : 0;
      const t = Number.isFinite(top) ? top : 0;
      return { full_w: fw, full_h: fh, crop_w: cw, crop_h: ch, left: l, top: t, heading };
    } catch (e) {
      return null;
    }
  }

  async function handleFile(file) {
    if (!file) return;
    if (!/image\/(jpeg|png|webp)/i.test(file.type) && !/\.(jpe?g|png|webp)$/i.test(file.name)) {
      toast("请拖入 JPG / PNG / WebP 全景图片", "warn");
      return;
    }
    lastCustomBlob = file;
    lastCustomName = file.name || "本地全景";
    const gpano = await parseGpanoFromBlob(file);
    const probe = new Image();
    const u = URL.createObjectURL(file);
    probe.onload = () => {
      const iw0 = probe.naturalWidth || probe.width;
      const ih0 = probe.naturalHeight || probe.height;
      URL.revokeObjectURL(u);
      let fw = iw0, fh = ih0, left = 0, top = 0, cropW = iw0, cropH = ih0, heading = 0, isPartial = false;
      const notes = [];
      if (gpano) {
        fw = gpano.full_w; fh = gpano.full_h;
        cropW = gpano.crop_w; cropH = gpano.crop_h;
        left = gpano.left; top = gpano.top;
        heading = gpano.heading || 0;
        isPartial = cropW !== fw || cropH !== fh || left !== 0 || top !== 0;
      } else {
        const ratio = iw0 / Math.max(1, ih0);
        if (!(1.93 <= ratio && ratio <= 2.07)) notes.push(`宽高比 ${ratio.toFixed(2)} 非 2:1，按完整球面显示`);
      }
      const crop = [left / fw, top / fh, clamp(cropW / fw, 1e-4, 1), clamp(cropH / fh, 1e-4, 1)];
      const latTopDeg = 90 - (top / fh) * 180;
      const latBotDeg = 90 - ((top + cropH) / fh) * 180;
      const vaovDeg = Math.max(4, latTopDeg - latBotDeg);
      const bounds = isPartial ? {
        partial: true,
        yawC: wrapPi(heading * DEG),
        halfYawDeg: clamp((cropW / fw) * 360, 5, 360) / 2,
        pitchC: (latTopDeg + latBotDeg) * 0.5 * DEG,
        halfPitchDeg: vaovDeg / 2
      } : null;
      currentScene = { id: "custom", isCompare: false, labels: null };
      customMeta = {
        title: lastCustomName.length > 32 ? lastCustomName.slice(0, 30) + "…" : lastCustomName,
        sub: `本地预览 ${iw0}×${ih0} · ${gpano ? (isPartial ? "已读取 GPano 局部裁切与朝向" : "已读取 GPano 朝向") : "未含 GPano 标签"} · 纯本地处理不上传`,
        descTitle: isPartial ? "已识别 GPano 局部全景，视角范围已按可拍区域锁定" : "你的本地全景已就绪（纯浏览器本地渲染）",
        descBody: `${notes.length ? esc(notes.join("；")) + "<br>" : ""}可以直接拖动环视、缩放、切小行星或保存截图。${isPartial ? "试着往边缘拖动，视角会自动限制在 GPano 裁切覆盖的角度范围内，越界部分显示深色背景——和桌面版完全一致。" : "想看看修复色差和重影的效果，点左侧另外两个 A/B 场景即可。"}`,
        metaInfo: [["文件大小", `${(file.size / 1048576).toFixed(2)} MB`], ["全幅尺寸", `${fw} × ${fh}`], ["有效裁切", `${cropW} × ${cropH} @ (${left}, ${top})`], ["初始航向", `${heading.toFixed(1)}°`]]
      };
      viewer.loadScene({
        id: "custom",
        srcA: file,
        srcB: null,
        crop,
        bounds,
        homeYawDeg: heading,
        homePitchDeg: isPartial ? (latTopDeg + latBotDeg) * 0.5 : 0,
        homeFovDeg: isPartial ? clamp(Math.min(88, vaovDeg * 1.15), 25, 85) : 75,
        lon0Deg: 0,
        defaultView: "b"
      });
      applySceneChrome();
      const exp = document.getElementById("experience");
      if (exp && exp.getBoundingClientRect().top < -100) exp.scrollIntoView({ behavior: "smooth" });
      toast("已在本地打开全景（未上传任何服务器）", "ok");
    };
    probe.onerror = () => { URL.revokeObjectURL(u); toast("图片读取失败，文件可能已损坏", "err"); };
    probe.src = u;
  }

  $("btn-pick-file").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) handleFile(e.target.files[0]);
    e.target.value = "";
  });

  let dragDepth = 0;
  document.addEventListener("dragenter", (e) => {
    if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) {
      dragDepth++;
      $("dropzone").classList.add("drag-over");
      $("stage").classList.add("drag-over");
    }
  });
  document.addEventListener("dragover", (e) => {
    if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) e.preventDefault();
  });
  document.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) {
      $("dropzone").classList.remove("drag-over");
      $("stage").classList.remove("drag-over");
    }
  });
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    $("dropzone").classList.remove("drag-over");
    $("stage").classList.remove("drag-over");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0]);
  });

  $("btn-copy-setup").addEventListener("click", async () => {
    const cmd = $("setup-cmd").textContent;
    try {
      await navigator.clipboard.writeText(cmd);
      toast("运行命令已复制到剪贴板", "ok");
    } catch (e) {
      const ta = document.createElement("textarea");
      ta.value = cmd;
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); toast("运行命令已复制", "ok"); } catch (e2) { toast("复制失败，请手动选中命令复制", "warn"); }
      ta.remove();
    }
  });

  window.AeroPanoDemo = {
    viewer,
    scenes: SCENES,
    loadScene: loadBuiltin,
    getState: () => viewer.getState(),
    openLocalFile: handleFile,
    parseGpanoFromBlob
  };

  loadBuiltin("valley");
})();
