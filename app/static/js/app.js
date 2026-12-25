

(function () {
  "use strict";
  const { api, toast } = window.Pano;
  const $ = (id) => document.getElementById(id);

  const STAGE_LABEL = {
    queued: "排队中", meta: "读取元数据", refine: "姿态精修", plan: "覆盖规划",
    exposure: "曝光估算", seam: "接缝优化", render: "球面融合", fill: "补全天顶",
    save: "写出成片", done: "完成",
  };
  const PAGES = ["stitch", "library", "guide"];

  const state = {
    route: null,
    lastPage: "library",
    meta: null,
    library: [],
    jobId: null,
    activeJob: null,
    lastJob: null,
    viewerItem: null,
  };

  let viewer = null;
  let viewerToken = 0;

  function parseHash() {
    const raw = (location.hash || "").replace(/^#\/?/, "");
    const parts = raw.split("/").filter(Boolean);
    return { name: (parts[0] || "stitch").toLowerCase(), arg: parts[1] ? decodeURIComponent(parts[1]) : null };
  }

  function showPage(name, silent) {
    state.route = name;
    if (!silent) window.scrollTo({ top: 0 });
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + name));
    document.querySelectorAll(".nav-item").forEach((a) => a.classList.toggle("active", a.dataset.nav === name));
    if (name === "stitch") window.PanoStitch.onEnter();
    if (name === "library") window.PanoLibrary.refresh();
  }

  function route() {
    const { name, arg } = parseHash();
    if (name === "view" && arg) {
      if (!state.route) showPage("library", true);
      openViewerById(arg);
      return;
    }
    const page = PAGES.includes(name) ? name : "stitch";
    if (viewer && viewer.open) viewer.close();
    state.lastPage = page;
    showPage(page);
  }

  async function openViewerById(id) {
    const token = ++viewerToken;
    let item = state.viewerItem && state.viewerItem.id === id ? state.viewerItem : null;
    if (!item) item = (state.library || []).find((x) => x.id === id) || null;
    if (!item) {
      try { item = await api.getItem(id); }
      catch (e) {
        if (token !== viewerToken) return;
        toast("这张全景不存在或已被删除", "warn");
        location.hash = "#/library";
        return;
      }
    }
    if (token !== viewerToken) return;
    const cur = parseHash();
    if (cur.name !== "view" || cur.arg !== id) return;
    state.viewerItem = item;
    try {
      await viewer.openItem(item);
    } catch (e) {
      if (token !== viewerToken) return;
      toast(e.message || "无法打开全景查看器", "err");
      location.hash = "#/" + (state.lastPage || "library");
    }
  }

  function openViewer(item) {
    if (!item || !item.id) return;
    state.lastPage = PAGES.includes(state.route) ? state.route : (state.lastPage || "library");
    state.viewerItem = item;
    const target = "#/view/" + encodeURIComponent(item.id);
    if (location.hash === target) openViewerById(item.id);
    else location.hash = target;
  }

  function closeViewer() {
    if (location.hash.startsWith("#/view")) location.hash = "#/" + (state.lastPage || "library");
    else if (viewer && viewer.open) viewer.close();
  }

  function setActiveJob(job) {
    if (!job) return;
    state.jobId = job.id;
    state.activeJob = job;
    state.lastJob = job;
    updateSideJob(job);
    window.PanoStitch.updateStartButton();
  }

  function clearLastJob() {
    state.lastJob = null;
    window.PanoStitch.updateStartButton();
  }

  function updateSideJob(job) {
    const box = $("side-job");
    if (!box) return;
    if (!job) { box.hidden = true; return; }
    box.hidden = false;
    $("side-job-stage").textContent = STAGE_LABEL[job.stage] || "处理中";
    const pct = Math.max(0, Math.min(100, Math.round((job.progress || 0) * 100)));
    $("side-job-pct").textContent = pct + "%";
    $("side-job-bar").style.width = pct + "%";
    $("side-job-msg").textContent = job.message || "";
  }

  async function pollJob() {
    try {
      if (state.jobId) {
        const job = await api.getJob(state.jobId);
        if (!job) {
          state.jobId = null; state.activeJob = null; updateSideJob(null);
          window.PanoStitch.updateStartButton();
        } else if (job.status === "done" || job.status === "error" || job.status === "cancelled") {
          state.jobId = null; state.activeJob = null; state.lastJob = job;
          window.PanoStitch.onJob(job);
          window.PanoStitch.updateStartButton();
          updateSideJob(null);
          if (job.status === "done") {
            toast(job.message || "全景拼接完成", "ok");
            await window.PanoLibrary.refresh();
          } else if (job.status === "error") {
            toast(job.error || "拼接失败", "err");
          } else {
            toast("已取消拼接", "info");
          }
        } else {
          state.activeJob = job; state.lastJob = job;
          window.PanoStitch.onJob(job);
          updateSideJob(job);
        }
      } else {
        const r = await api.activeJob();
        const job = r && r.job;
        if (job && (job.status === "running" || job.status === "queued")) {
          state.jobId = job.id; state.activeJob = job; state.lastJob = job;
          window.PanoStitch.onJob(job);
          updateSideJob(job);
        } else if (state.activeJob) {
          state.activeJob = null;
          updateSideJob(null);
          window.PanoStitch.updateStartButton();
        }
      }
    } catch (e) {   }
    setTimeout(pollJob, 650);
  }

  async function refreshLibrary() {
    await window.PanoLibrary.refresh();
  }

  async function boot() {

    try {
      const meta = await api.meta();
      state.meta = meta;
      const info = $("engine-info");
      if (info) info.textContent = `v${meta.version} · 本地引擎就绪`;
    } catch (e) {
      toast("无法连接本地服务，请确认已在终端运行 run.py", "err", 8000);
    }

    viewer = new PanoView();
    PanoApp.viewer = viewer;

    window.PanoStitch.init();
    window.PanoLibrary.init();

    await refreshLibrary();
    window.addEventListener("hashchange", route);
    route();

    pollJob();
  }

  const PanoApp = {
    state, toast, init: boot, openViewer, closeViewer, setActiveJob, clearLastJob,
    refreshLibrary, viewer: null,
  };
  window.PanoApp = PanoApp;

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
