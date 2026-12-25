

(function () {
  "use strict";
  const { api, toast, esc, fmtBytes, naturalCompare, filesFromDataTransfer } = window.Pano;
  const $ = (id) => document.getElementById(id);

  const STEPS = [
    ["meta", "读取元数据"], ["refine", "特征精修"], ["plan", "覆盖规划"],
    ["exposure", "曝光与融合"], ["fill", "补全天顶"], ["save", "写出成片"],
  ];
  const STAGE_STEP = { queued: -1, meta: 0, refine: 1, plan: 2, exposure: 3, seam: 3, render: 3, fill: 4, save: 5, done: 6 };
  const IMG_EXT = /\.(jpe?g|png|webp)$/i;
  const WIDTH_DESC = {
    auto: ["自动 · 2:1 等距柱状", "自动按 6144 px 输出（6144×3072）；8K 及以上需要更多内存与时间。"],
    "4096": ["4096 × 2048", "4K · 速度快，适合快速预览与分享。"],
    "6144": ["6144 × 3072", "6K · 均衡画质与速度，约 30–60 秒完成。"],
    "8192": ["8192 × 4096", "8K · 高清输出，适合大屏展示与 VR，约需 1–2 GB 内存。"],
    "12288": ["12288 × 6144", "12K · 超清输出，约需 2–3 GB 内存与更长时间。"],
    "16384": ["16384 × 8192", "16K · 极限输出，建议 16 GB 以上内存并关闭其它大型程序。"],
  };

  const state = {
    source: null,
    busy: false,
    starting: false,
    pendingFile: null,
    options: { width: "auto", refine: true, exposure: true, blend: true, blendMode: "seam", fill: true, seam: false, quality: 95 },
    job: null,
    resultItem: null,
    _logKey: "",
    _stepsBuilt: false,
    _scrolledJob: null,
  };

  const els = {};

  function init() {
    [
      "dropzone", "btn-pick-photos", "btn-pick-folder", "file-photos", "file-folder",
      "path-input", "btn-read-path", "source-result", "source-chips", "source-notes",
      "frames-grid", "btn-clear-source", "equirect-box", "equirect-img", "btn-import-equirect",
      "btn-start", "btn-start-text", "seg-width", "width-hint", "width-desc", "sel-quality", "sel-blend-mode",
      "progress-card", "job-steps", "job-bar", "job-msg", "job-pct", "job-elapsed", "job-logs",
      "job-running-actions", "btn-cancel", "job-result", "result-thumb-img", "result-stats",
      "btn-open-result", "btn-reveal-result", "btn-new-job", "job-alert", "job-end", "btn-dismiss",
      "idle-tips", "source-card",
    ].forEach((id) => { els[id] = $(id); });

    api.meta().then((m) => {
      const el = document.getElementById("gpu-status-text");
      if (!el) return;
      if (m.gpu && m.gpu.available) {
        el.textContent = "CUDA GPU 加速已启用：" + m.gpu.name + "（投影、融合与补洞在 GPU 上运行）";
      } else {
        el.textContent = "未检测到可用 CUDA GPU，当前使用 CPU 计算";
      }
    }).catch(() => {});

    els["btn-pick-photos"].addEventListener("click", (e) => { e.stopPropagation(); els["file-photos"].click(); });
    els["btn-pick-folder"].addEventListener("click", (e) => { e.stopPropagation(); els["file-folder"].click(); });
    els.dropzone.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      els["file-photos"].click();
    });
    els.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); els["file-photos"].click(); }
    });
    els["file-photos"].addEventListener("change", () => {
      const files = Array.from(els["file-photos"].files || []);
      els["file-photos"].value = "";
      if (files.length) loadFromFiles(files);
    });
    els["file-folder"].addEventListener("change", () => {
      const files = Array.from(els["file-folder"].files || []);
      els["file-folder"].value = "";
      if (files.length) loadFromFiles(files);
    });

    els["btn-read-path"].addEventListener("click", () => loadFromPath(els["path-input"].value));
    els["path-input"].addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); loadFromPath(els["path-input"].value); }
    });

    els["btn-clear-source"].addEventListener("click", clearSource);

    els["seg-width"].addEventListener("click", (e) => {
      const b = e.target.closest("button[data-width]");
      if (!b) return;
      state.options.width = b.dataset.width;
      els["seg-width"].querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
      updateWidthHint();
    });

    document.querySelectorAll("#options-card .switch[data-opt]").forEach((sw) => {
      sw.addEventListener("click", () => {
        const on = !sw.classList.contains("on");
        sw.classList.toggle("on", on);
        sw.setAttribute("aria-checked", String(on));
        const key = sw.dataset.opt;
        state.options[key] = on;
      });
    });
    els["sel-quality"].addEventListener("change", () => { state.options.quality = Number(els["sel-quality"].value) || 95; });
    els["sel-blend-mode"].addEventListener("change", () => {
      state.options.blendMode = els["sel-blend-mode"].value || "seam";

      state.options.blend = state.options.blendMode !== "linear";
      const sw = document.querySelector('#options-card .switch[data-opt="blend"]');
      if (sw) {
        sw.classList.toggle("on", state.options.blend);
        sw.setAttribute("aria-checked", String(state.options.blend));
      }
    });

    els["btn-start"].addEventListener("click", startJob);
    els["btn-cancel"].addEventListener("click", async () => {
      const jid = window.PanoApp.state.jobId;
      if (!jid) return;
      els["btn-cancel"].disabled = true;
      els["btn-cancel"].textContent = "正在取消…";
      try { await api.cancelJob(jid); } catch (e) { toast(e.message, "err"); }
      els["btn-cancel"].disabled = false;
      els["btn-cancel"].textContent = "取消任务";
    });

    els["btn-open-result"].addEventListener("click", () => {
      if (state.resultItem) window.PanoApp.openViewer(state.resultItem);
    });
    els["btn-reveal-result"].addEventListener("click", async () => {
      if (!state.resultItem) return;
      try { await api.revealItem(state.resultItem.id); } catch (e) { toast(e.message, "err"); }
    });
    els["btn-new-job"].addEventListener("click", dismissJob);
    els["btn-dismiss"].addEventListener("click", dismissJob);

    els["btn-import-equirect"].addEventListener("click", importEquirect);

    let dragDepth = 0;
    const dz = els.dropzone;
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => {
      e.preventDefault(); e.stopPropagation();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
      dz.classList.add("drag");
    }));
    dz.addEventListener("dragleave", (e) => { e.preventDefault(); dz.classList.remove("drag"); });
    dz.addEventListener("drop", async (e) => {
      e.preventDefault(); e.stopPropagation();
      dz.classList.remove("drag");
      if (state.busy) return;
      const files = await filesFromDataTransfer(e.dataTransfer);
      if (files.length) loadFromFiles(files);
      else toast("没有检测到可用的图片文件", "warn");
    });

    window.addEventListener("dragover", (e) => { if (window.PanoApp && window.PanoApp.state.route === "stitch") e.preventDefault(); });
    window.addEventListener("drop", (e) => {
      if (window.PanoApp && window.PanoApp.state.route === "stitch") e.preventDefault();
    });

    buildSteps();
    updateWidthHint();
    updateStartButton();
  }

  function buildSteps() {
    if (state._stepsBuilt) return;
    els["job-steps"].innerHTML = STEPS.map(([k, label], i) =>
      `<li data-step="${i}"><span class="st-dot"><svg><use href="#i-check"/></svg></span><span>${label}</span></li>`).join("");
    state._stepsBuilt = true;
  }

  function updateWidthHint() {
    const d = WIDTH_DESC[state.options.width] || WIDTH_DESC.auto;
    els["width-hint"].textContent = d[0];
    els["width-desc"].textContent = d[1];
  }

  function updateStartButton(text) {
    const ok = !!(state.source && state.source.inspect && state.source.inspect.kind === "dji_frames"
      && state.source.inspect.usable_count >= 2 && !state.busy);
    const running = !!(window.PanoApp && window.PanoApp.state.activeJob);
    els["btn-start"].disabled = !ok || state.starting || running;
    els["btn-start-text"].textContent = text || (running ? "正在拼接全景…" : "开始合并全景");
  }

  function setBusy(busy) {
    state.busy = busy;
    els.dropzone.classList.toggle("busy", busy);
    els["btn-pick-photos"].disabled = busy;
    els["btn-pick-folder"].disabled = busy;
    els["btn-read-path"].disabled = busy;
    els["path-input"].disabled = busy;
    updateStartButton();
  }

  async function loadFromFiles(files) {
    if (state.busy) return;
    const imgs = files.filter((f) => IMG_EXT.test(f.name || ""));
    if (!imgs.length) { toast("没有找到可用的图片文件（支持 JPG / PNG / WebP）", "warn"); return; }
    imgs.sort((a, b) => naturalCompare(a.name, b.name));
    if (imgs.length > 400) { toast("一次最多处理 400 个文件，请选择单组全景文件夹", "warn"); return; }
    setBusy(true);
    const t = toast(`正在上传 ${imgs.length} 个文件…`, "info", 600000);
    const txt = t.querySelector("div");
    try {
      const resp = await api.uploadSource(imgs, (p) => {
        txt.textContent = `正在上传素材 ${Math.round(p * 100)}% · ${imgs.length} 个文件…`;
      });
      t.remove();
      state.pendingFile = (resp.inspect && resp.inspect.kind === "equirect" && imgs.length === 1) ? imgs[0] : null;
      applySource(resp);
    } catch (e) {
      t.remove();
      toast(e.message || "上传失败", "err");
    } finally {
      setBusy(false);
    }
  }

  async function loadFromPath(path) {
    const p = (path || "").trim();
    if (!p) { toast("请先输入文件夹或文件路径", "warn"); els["path-input"].focus(); return; }
    if (state.busy) return;
    setBusy(true);
    try {
      const resp = await api.sourceLocal(p);
      state.pendingFile = null;
      applySource(resp);
      if (resp.inspect && resp.inspect.kind === "dji_frames") {
        toast(`已读取 ${resp.inspect.usable_count} 张全景原始帧`, "ok");
      } else if (resp.inspect && resp.inspect.kind === "equirect") {
        toast("检测到已合成全景图，可直接导入查看", "ok");
      } else {
        toast(resp.notes && resp.notes[0] ? resp.notes[0] : "没有识别到可拼接的大疆全景原始帧", "warn");
      }
    } catch (e) {
      toast(e.message || "读取路径失败", "err");
    } finally {
      setBusy(false);
    }
  }

  function applySource(resp) {
    hideFinishedIfNotActive();
    state.source = resp;
    const info = resp.inspect || {};
    const kind = info.kind || "unknown";
    els["source-result"].hidden = false;

    let chips = "";
    const chip = (html, cls) => `<span class="chip ${cls || ""}">${html}</span>`;
    if (kind === "dji_frames") {
      chips += chip(`<svg><use href="#i-stitch"/></svg>DJI 全景原始帧`, "accent");
      chips += chip(`${info.usable_count} 帧`);
      const models = [...new Set((info.frames || []).map((f) => f.model).filter(Boolean))];
      if (models.length) models.slice(0, 2).forEach((m) => { chips += chip(esc(m)); });
      if ((info.frames || []).every((f) => f.has_gimbal)) chips += chip(`<svg><use href="#i-check"/></svg>XMP 云台姿态`, "good");
      if (info.skipped && info.skipped.length) chips += chip(`忽略 ${info.skipped.length} 个文件`, "warn");
      const hfov = (info.frames || [])[0] ? Math.round(info.frames[0].hfov) : null;
      if (hfov) chips += chip(`水平视场 ≈ ${hfov}°`);
    } else if (kind === "equirect") {
      chips += chip(`<svg><use href="#i-pano"/></svg>已合成 720 全景`, "accent");
      const fr = (info.frames || [])[0];
      if (fr) chips += chip(`${fr.width} × ${fr.height}`);
      chips += chip(`无需拼接`, "good");
    } else {
      chips += chip(`<svg><use href="#i-alert"/></svg>未识别的素材`, "warn");
      chips += chip(`${info.file_count || 0} 个文件`);
    }
    els["source-chips"].innerHTML = chips;

    const notes = (info.notes || []).concat((resp.notes || []).filter((n) => !(info.notes || []).includes(n)));
    els["source-notes"].innerHTML = notes.map((n) => `<li>${esc(n)}</li>`).join("");

    const frames = info.frames || [];
    if (kind === "equirect") {
      els["frames-grid"].hidden = true;
      els["frames-grid"].innerHTML = "";
      els["equirect-box"].hidden = false;
      const src = info.preview_url || "";
      if (src) els["equirect-img"].src = src;
      els["btn-import-equirect"].disabled = false;
    } else {
      els["equirect-box"].hidden = true;
      els["frames-grid"].hidden = false;
      els["frames-grid"].innerHTML = frames.slice(0, 400).map((f, i) => {
        const thumb = f.thumb_url
          ? `<img loading="lazy" src="${esc(f.thumb_url)}" alt="">`
          : `<div style="width:100%;height:100%;display:grid;place-items:center;color:#40517a"><svg style="width:22px;height:22px"><use href="#i-image"/></svg></div>`;
        const cap = f.has_gimbal
          ? `<div class="ft-cap"><i>Y${Math.round(f.yaw || 0)}°</i><span>P${Math.round(f.pitch || 0)}°</span></div>`
          : `<div class="ft-cap"><span>${esc(f.name || "")}</span></div>`;
        return `<div class="frame-tile" style="animation-delay:${Math.min(i * 22, 480)}ms" title="${esc(f.name || "")}">
          ${thumb}<span class="ft-no">${String(i + 1).padStart(2, "0")}</span>${cap}</div>`;
      }).join("");
    }
    updateStartButton();

    els["job-alert"].hidden = true;
  }

  function clearSource() {
    hideFinishedIfNotActive();
    state.source = null;
    state.pendingFile = null;
    els["source-result"].hidden = true;
    els["frames-grid"].innerHTML = "";
    els["path-input"].value = "";
    updateStartButton();
  }

  function hideFinishedIfNotActive() {
    const app = window.PanoApp && window.PanoApp.state;
    if (app && app.activeJob) return;
    if (!els["progress-card"] || els["progress-card"].hidden) return;
    els["progress-card"].hidden = true;
    els["job-result"].hidden = true;
    els["job-alert"].hidden = true;
    els["job-end"].hidden = true;
    if (els["idle-tips"]) els["idle-tips"].style.display = "";
    state.job = null;
    state.resultItem = null;
    state._scrolledJob = null;
    if (app && app.lastJob && ["done", "error", "cancelled"].includes(app.lastJob.status)) window.PanoApp.clearLastJob();
  }

  async function importEquirect() {
    const src = state.source;
    if (!src) return;
    els["btn-import-equirect"].disabled = true;
    try {
      let item;
      if (state.pendingFile) item = await api.importPano(state.pendingFile);
      else item = await api.importLocal(src.local_path || (src.dir || ""));
      toast("已导入作品库，正在打开球幕查看器", "ok");
      await window.PanoApp.refreshLibrary();
      window.PanoApp.openViewer(item);
    } catch (e) {
      toast(e.message || "导入失败", "err");
      els["btn-import-equirect"].disabled = false;
    }
  }

  async function startJob() {
    if (!state.source || state.starting) return;
    if (!state.source.inspect || state.source.inspect.kind !== "dji_frames") return;
    state.starting = true;
    updateStartButton("正在创建任务…");
    const o = state.options;
    const payload = {
      width: o.width === "auto" ? null : Number(o.width),
      refine: !!o.refine, exposure: o.exposure ? "auto" : "none",
      blend: o.blend ? (o.blendMode || "seam") : "linear", seam: false,
      fill_sky: !!o.fill, quality: Number(o.quality) || 95,
    };
    try {
      const job = await api.createJob(state.source.source_id, payload, null);
      state.resultItem = null;
      state._logKey = "";
      els["job-result"].hidden = true;
      els["job-alert"].hidden = true;
      els["job-end"].hidden = true;
      els["progress-card"].hidden = false;
      if (els["idle-tips"]) els["idle-tips"].style.display = "none";
      window.PanoApp.setActiveJob(job);
      renderJob(job);
      els["progress-card"].scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      toast(e.message || "创建任务失败", "err");
    } finally {
      state.starting = false;
      updateStartButton();
    }
  }

  function onJob(job) {
    if (!job) return;
    state.job = job;
    if (!window.PanoApp.state.lastJob || window.PanoApp.state.lastJob.id !== job.id || job.status === "running" || job.status === "queued") {
      els["progress-card"].hidden = false;
      if (els["idle-tips"]) els["idle-tips"].style.display = "none";
    }
    renderJob(job);
    updateStartButton();
    const final = ["done", "error", "cancelled"].includes(job.status);
    if (final && state._scrolledJob !== job.id) {
      state._scrolledJob = job.id;
      if (window.PanoApp.state.route === "stitch") {
        setTimeout(() => els["progress-card"].scrollIntoView({ behavior: "smooth", block: "nearest" }), 80);
      }
    }
  }

  function onEnter() {
    const app = window.PanoApp.state;
    if (app.activeJob) {
      onJob(app.activeJob);
    } else if (app.lastJob) {
      state.job = app.lastJob;
      els["progress-card"].hidden = false;
      if (els["idle-tips"]) els["idle-tips"].style.display = "none";
      renderJob(app.lastJob);
    }
    updateStartButton();
  }

  function dismissJob() {
    els["progress-card"].hidden = true;
    els["job-result"].hidden = true;
    els["job-alert"].hidden = true;
    els["job-end"].hidden = true;
    if (els["idle-tips"]) els["idle-tips"].style.display = "";
    state.job = null;
    state.resultItem = null;
    window.PanoApp.clearLastJob();
    updateStartButton();
  }

  function renderJob(job) {
    if (!job) return;
    const final = ["done", "error", "cancelled"].includes(job.status);
    const activeIdx = STAGE_STEP[job.stage] !== undefined ? STAGE_STEP[job.stage] : -1;

    els["job-steps"].querySelectorAll("li").forEach((li) => {
      const idx = Number(li.dataset.step);
      li.classList.remove("active", "done", "error");
      if (job.status === "done") { li.classList.add("done"); return; }
      if (idx < activeIdx) li.classList.add("done");
      else if (idx === activeIdx && !final) li.classList.add("active");
      else if (idx === activeIdx && job.status === "error") li.classList.add("error", "active");
    });

    const pct = job.status === "done" ? 100 : Math.max(0, Math.min(100, Math.round((job.progress || 0) * 100)));
    els["job-bar"].style.width = pct + "%";
    els["job-pct"].textContent = pct + "%";
    els["job-elapsed"].textContent = `${(job.elapsed || 0).toFixed(1)}s`;
    els["job-msg"].textContent = job.message || (job.status === "queued" ? "排队中…" : "处理中…");

    const logs = job.logs || [];
    const key = `${job.id}:${logs.length}:${logs.length ? logs[logs.length - 1].text : ""}`;
    if (key !== state._logKey) {
      state._logKey = key;
      els["job-logs"].innerHTML = logs.slice(-40).map((l) =>
        `<div><span class="t">+${(l.t || 0).toFixed(1)}s</span><span>${esc(l.text)}</span></div>`).join("");
      els["job-logs"].scrollTop = els["job-logs"].scrollHeight;
    }

    els["job-running-actions"].hidden = final;

    els["job-alert"].hidden = true;
    els["job-end"].hidden = true;
    els["job-result"].hidden = true;

    if (job.status === "done") {
      const res = job.result || {};
      const item = res.item || null;
      state.resultItem = item;
      const al = res.alignment || {};
      const stat = (k, v) => `<div><small>${k}</small><strong>${v}</strong></div>`;
      let stats = "";
      stats += stat("输出尺寸", `${res.width || (item && item.width) || "?"} × ${res.height || (item && item.height) || "?"}${res.kind === "partial" ? " · 局部" : ""}`);
      stats += stat("素材帧数", `${res.frames || "?"} 帧`);
      stats += stat("姿态残差", al.refined ? `${al.rms_before_px}→${al.rms_after_px} px` : "仅云台姿态");
      stats += stat("最大修正", al.refined ? `${al.max_correction_deg}°` : "—");
      stats += stat("用时 / 大小", `${(res.seconds || 0).toFixed(1)}s · ${fmtBytes(res.size_bytes || (item && item.size_bytes))}`);
      stats += stat("球面覆盖", `${res.coverage_pct != null ? res.coverage_pct + "%" : "—"}`);
      els["result-stats"].innerHTML = stats;
      const thumb = (item && item.thumb_url) || "";
      if (thumb) { els["result-thumb-img"].src = thumb; els["result-thumb-img"].style.display = ""; }
      els["btn-reveal-result"].style.display = item ? "" : "none";
      els["btn-open-result"].disabled = !item;
      els["job-result"].hidden = false;
    } else if (job.status === "error") {
      let hint = "";
      if (job.error_code === "no_gimbal") hint = "请使用大疆全景模式拍摄的原始 JPG（带 drone-dji 云台 XMP）；已合成的 720 全景图可在“作品库”导入查看。";
      else if (job.error_code === "too_few_frames") hint = "请选择至少包含 2 张带云台姿态的全景原始帧的文件夹。";
      else if (job.error_code === "internal_error") hint = "请查看后台窗口日志，或尝试降低输出宽度 / 关闭特征精修后重试。";
      els["job-alert"].className = "job-alert err";
      els["job-alert"].innerHTML = `<strong><svg><use href="#i-alert"/></svg>拼接失败</strong><span>${esc(job.error || "未知错误")}${hint ? " " + esc(hint) : ""}</span>`;
      els["job-alert"].hidden = false;
      els["job-end"].hidden = false;
      els["job-msg"].textContent = "任务失败";
    } else if (job.status === "cancelled") {
      els["job-alert"].className = "job-alert info";
      els["job-alert"].innerHTML = `<strong><svg><use href="#i-info"/></svg>任务已取消</strong><span>已停止处理，不会写出半成品文件。</span>`;
      els["job-alert"].hidden = false;
      els["job-end"].hidden = false;
      els["job-msg"].textContent = "已取消";
    }
  }

  window.PanoStitch = { init, onEnter, onJob, clearSource, dismissJob, _state: state, updateStartButton };
})();
