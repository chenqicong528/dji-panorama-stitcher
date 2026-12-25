

(function () {
  "use strict";
  const { api, toast, modal, esc, fmtBytes } = window.Pano;
  const $ = (id) => document.getElementById(id);
  const IMG_EXT = /\.(jpe?g|png|webp)$/i;
  let dragCounter = 0;
  const els = {};

  function init() {
    ["library-grid", "library-empty", "library-count", "btn-import-pano", "btn-empty-import",
      "btn-empty-stitch", "btn-import-local-path", "file-import", "lib-drop"].forEach((id) => { els[id] = $(id); });

    els["btn-import-pano"].addEventListener("click", () => els["file-import"].click());
    els["btn-empty-import"].addEventListener("click", () => els["file-import"].click());
    els["btn-empty-stitch"].addEventListener("click", () => { location.hash = "#/stitch"; });
    els["btn-import-local-path"].addEventListener("click", importLocalPrompt);
    els["file-import"].addEventListener("change", () => {
      const files = Array.from(els["file-import"].files || []);
      els["file-import"].value = "";
      if (files.length) importFiles(files);
    });

    els["library-grid"].addEventListener("click", async (e) => {
      const openEl = e.target.closest("[data-open]");
      if (openEl) { openItem(openEl.dataset.open); return; }
      const actEl = e.target.closest("[data-act]");
      if (!actEl) return;
      const card = actEl.closest(".lib-card");
      const id = card && card.dataset.id;
      if (!id) return;
      const item = (window.PanoApp.state.library || []).find((x) => x.id === id);
      if (!item) return;
      if (actEl.dataset.act === "rename") await renameItem(item);
      else if (actEl.dataset.act === "delete") await deleteItem(item);
      else if (actEl.dataset.act === "reveal") {
        try { await api.revealItem(id); } catch (err) { toast(err.message, "err"); }
      }
    });

    window.addEventListener("dragenter", (e) => {
      if (!isLibRoute() || !hasFiles(e)) return;
      e.preventDefault();
      dragCounter++;
      els["lib-drop"].classList.add("show");
    });
    window.addEventListener("dragover", (e) => {
      if (!isLibRoute() || !hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    });
    window.addEventListener("dragleave", (e) => {
      if (!isLibRoute()) return;
      dragCounter = Math.max(0, dragCounter - 1);
      if (dragCounter === 0) els["lib-drop"].classList.remove("show");
    });
    window.addEventListener("drop", async (e) => {
      if (!isLibRoute()) return;
      e.preventDefault();
      dragCounter = 0;
      els["lib-drop"].classList.remove("show");
      const files = await window.Pano.filesFromDataTransfer(e.dataTransfer);
      const imgs = files.filter((f) => IMG_EXT.test(f.name || ""));
      if (!imgs.length) { toast("请拖入 JPG / PNG / WebP 全景图片", "warn"); return; }
      importFiles(imgs);
    });
  }

  function isLibRoute() {
    return window.PanoApp && window.PanoApp.state.route === "library";
  }

  function hasFiles(e) {
    const t = e.dataTransfer && e.dataTransfer.types;
    return !!t && Array.from(t).includes("Files");
  }

  async function refresh() {
    try {
      const data = await api.library();
      window.PanoApp.state.library = data.items || [];
      render();
    } catch (e) {
      console.warn("library refresh failed", e);
    }
  }

  function render() {
    const items = window.PanoApp.state.library || [];
    const count = items.length;
    els["library-count"].textContent = String(count);
    const navCount = $("nav-count");
    if (navCount) navCount.textContent = String(count);
    els["library-empty"].hidden = count > 0;
    els["library-grid"].style.display = count > 0 ? "" : "none";
    if (!count) { els["library-grid"].innerHTML = ""; return; }

    els["library-grid"].innerHTML = items.map((it, i) => {
      let badge;
      if (it.kind === "stitched") badge = `<span class="lib-badge primary"><svg><use href="#i-logo"/></svg>${it.is_partial ? "局部全景" : "360° 球面"}</span>`;
      else badge = `<span class="lib-badge primary"><svg><use href="#i-pano"/></svg>${it.is_partial ? "导入 · 局部" : "导入"}</span>`;
      const gpano = it.kind === "stitched" ? `<span class="lib-badge">GPano</span>` : "";
      const blendNames = { seam: "去重影接缝", multiband: "多频段", smooth: "平滑平均", linear: "快速加权" };
      const blendBadge = it.blend_mode && blendNames[it.blend_mode] ? `<span class="lib-badge">${blendNames[it.blend_mode]}</span>` : "";
      const frames = it.kind === "stitched" ? `${it.frames || "?"} 帧` : "外部全景";
      const thumb = it.thumb_url || it.preview_url || it.file_url || "";
      return `
      <article class="lib-card" data-id="${esc(it.id)}" style="animation-delay:${Math.min(i * 45, 400)}ms">
        <div class="lib-thumb" data-open="${esc(it.id)}" title="点击拖动查看 720 全景">
          <img src="${esc(thumb)}" alt="${esc(it.title)}" loading="lazy">
          <div class="lib-badges">${badge}${blendBadge}${gpano}</div>
          <button class="lib-open" data-open="${esc(it.id)}" type="button"><svg><use href="#i-eye"/></svg>拖动查看</button>
        </div>
        <div class="lib-body">
          <div class="lib-title" title="${esc(it.title)}">${esc(it.title)}</div>
          <div class="lib-meta">
            <span><svg><use href="#i-image"/></svg>${it.width || "?"}×${it.height || "?"}</span>
            <span><svg><use href="#i-stitch"/></svg>${esc(frames)}</span>
            <span><svg><use href="#i-download"/></svg>${fmtBytes(it.size_bytes)}</span>
          </div>
          <div class="lib-actions">
            <button class="btn btn-soft sm" data-open="${esc(it.id)}" type="button"><svg><use href="#i-eye"/></svg>查看</button>
            <span class="spacer"></span>
            <button class="icon-btn" data-act="reveal" title="在文件夹中定位" type="button"><svg><use href="#i-folder-open"/></svg></button>
            <button class="icon-btn" data-act="rename" title="重命名" type="button"><svg><use href="#i-edit"/></svg></button>
            <button class="icon-btn danger" data-act="delete" title="删除" type="button"><svg><use href="#i-trash"/></svg></button>
          </div>
        </div>
      </article>`;
    }).join("");
  }

  function openItem(id) {
    const item = (window.PanoApp.state.library || []).find((x) => x.id === id);
    if (!item) { toast("作品不存在或已删除", "warn"); refresh(); return; }
    window.PanoApp.openViewer(item);
  }

  async function renameItem(item) {
    const title = await modal({
      title: "重命名全景", text: "给这张全景起一个容易找到的名字。",
      input: item.title || "", placeholder: "全景名称", confirmText: "保存",
    });
    if (!title || title === item.title) return;
    try {
      await api.renameItem(item.id, title);
      await refresh();
      toast("已重命名", "ok");
    } catch (e) { toast(e.message, "err"); }
  }

  async function deleteItem(item) {
    const ok = await modal({
      title: "删除这张全景？",
      text: `“${item.title}” 的图片文件与作品记录都会被移除，此操作无法撤销。`,
      confirmText: "删除", danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteItem(item.id);
      await refresh();
      toast("已删除", "ok");
    } catch (e) { toast(e.message, "err"); }
  }

  async function importLocalPrompt() {
    const path = await modal({
      title: "从本机路径导入 720 全景",
      text: "支持 DJI Fly 导出的 2:1 全景 JPG，或带 GPano 元数据的等距柱状图片。无需复制文件，直接读取本机路径。",
      input: "", placeholder: "例如 D:\\Pictures\\DJI_20261224_全景.jpg", confirmText: "导入",
    });
    if (!path) return;
    const t = toast("正在导入全景图…", "info", 30000);
    try {
      const item = await api.importLocal(path);
      t.remove();
      await refresh();
      toast("已导入作品库", "ok");
      window.PanoApp.openViewer(item);
    } catch (e) {
      t.remove();
      toast(e.message || "导入失败", "err");
    }
  }

  async function importFiles(files, opts) {
    opts = opts || {};
    const imgs = files.filter((f) => IMG_EXT.test(f.name || ""));
    if (!imgs.length) { toast("没有可导入的图片（支持 JPG / PNG / WebP）", "warn"); return; }
    const t = toast(`正在导入 1/${imgs.length} 张全景图…`, "info", 600000);
    const txt = t.querySelector("div");
    const imported = [];
    for (let i = 0; i < imgs.length; i++) {
      txt.textContent = `正在导入 ${i + 1}/${imgs.length} 张全景图…`;
      try {
        const item = await api.importPano(imgs[i]);
        imported.push(item);
      } catch (e) {
        toast(`${imgs[i].name}：${e.message || "导入失败"}`, "err");
      }
    }
    t.remove();
    if (!imported.length) return;
    await refresh();
    toast(`已导入 ${imported.length} 张全景图`, "ok");
    if (!opts.noOpen) window.PanoApp.openViewer(imported[0]);
  }

  window.PanoLibrary = { init, refresh, render, importFiles, importLocalPrompt, openItem };
})();
