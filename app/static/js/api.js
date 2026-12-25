

(function () {
  "use strict";

  const ICONS = {
    ok: "i-check", err: "i-alert", warn: "i-alert", info: "i-info",
  };

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  async function request(method, url, body, isForm) {
    const opts = { method, headers: {} };
    if (body !== undefined && body !== null) {
      if (isForm) opts.body = body;
      else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    }
    let res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      throw new Error("无法连接本地服务，请确认 AeroPano 仍在运行");
    }
    let data = null;
    const text = await res.text();
    if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
    if (!res.ok) {
      const msg = (data && (data.error || data.detail)) || `请求失败（${res.status}）`;
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  const api = {
    meta: () => request("GET", "/api/meta"),
    sourceLocal: (path) => request("POST", "/api/source/local", { path }),
    createJob: (source_id, options, title) => request("POST", "/api/jobs", { source_id, options, title }),
    getJob: (id) => request("GET", `/api/jobs/${id}`),
    activeJob: () => request("GET", "/api/jobs/active"),
    cancelJob: (id) => request("POST", `/api/jobs/${id}/cancel`),
    library: () => request("GET", "/api/library"),
    getItem: (id) => request("GET", `/api/library/${id}`),
    renameItem: (id, title) => request("PATCH", `/api/library/${id}`, { title }),
    deleteItem: (id) => request("DELETE", `/api/library/${id}`),
    revealItem: (id) => request("POST", `/api/library/${id}/reveal`),
    importLocal: (path, title) => request("POST", "/api/library/import-local", { path, title }),
    importPano: (file, title) => {
      const fd = new FormData();
      fd.append("file", file, file.name);
      if (title) fd.append("title", title);
      return request("POST", "/api/library/import", fd, true);
    },
    uploadSource: (files, onProgress) => new Promise((resolve, reject) => {
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f, f.name));
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/source/upload");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch (e) {   }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else {
          const m = (data && (data.error || data.detail)) || `上传失败（${xhr.status}）`;
          reject(new Error(typeof m === "string" ? m : JSON.stringify(m)));
        }
      };
      xhr.onerror = () => reject(new Error("上传失败：无法连接本地服务"));
      xhr.send(fd);
    }),
  };

  function toast(message, type, ms) {
    type = type || "info";
    const box = document.getElementById("toasts");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.innerHTML = `<svg><use href="#${ICONS[type] || ICONS.info}"/></svg><div>${esc(message)}</div>`;
    box.appendChild(el);
    const ttl = ms || (type === "err" ? 5200 : 3400);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 280); }, ttl);
    return el;
  }

  function modal(opts) {
    return new Promise((resolve) => {
      const root = document.getElementById("modal-root");
      const mask = document.createElement("div");
      mask.className = "modal-mask";
      const hasInput = opts.input !== undefined;
      mask.innerHTML = `
        <div class="modal" role="dialog" aria-modal="true">
          <h3>${esc(opts.title || "")}</h3>
          ${opts.text ? `<p>${esc(opts.text)}</p>` : ""}
          ${hasInput ? `<input type="text" id="modal-input" spellcheck="false" autocomplete="off" placeholder="${esc(opts.placeholder || "")}" value="${esc(opts.input || "")}">` : ""}
          <div class="modal-actions">
            ${opts.cancelText === null ? "" : `<button class="btn btn-ghost" data-act="cancel" type="button">${esc(opts.cancelText || "取消")}</button>`}
            <button class="btn ${opts.danger ? "btn-danger" : "btn-primary"}" data-act="ok" type="button">${esc(opts.confirmText || "确定")}</button>
          </div>
        </div>`;
      root.appendChild(mask);
      const input = mask.querySelector("#modal-input");
      const close = (val) => { mask.remove(); document.removeEventListener("keydown", onKey); resolve(val); };
      const ok = () => close(hasInput ? (input.value.trim() || null) : true);
      const onKey = (e) => {
        if (e.key === "Escape") { e.preventDefault(); close(null); }
        else if (e.key === "Enter" && (hasInput || document.activeElement !== mask.querySelector("[data-act=cancel]"))) { e.preventDefault(); ok(); }
      };
      mask.addEventListener("mousedown", (e) => { if (e.target === mask) close(null); });
      mask.querySelector('[data-act="cancel"]')?.addEventListener("click", () => close(null));
      mask.querySelector('[data-act="ok"]').addEventListener("click", ok);
      document.addEventListener("keydown", onKey);
      setTimeout(() => { if (input) { input.focus(); input.select(); } else mask.querySelector('[data-act="ok"]').focus(); }, 30);
    });
  }

  const fmtBytes = (n) => {
    if (n == null) return "-";
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(0)} KB`;
    return `${(n / 1048576).toFixed(1)} MB`;
  };
  const DIRS = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"];
  const dirLabel = (deg) => {
    let d = Number(deg) || 0;
    d = ((d % 360) + 360) % 360;
    return DIRS[Math.round(d / 45) % 8];
  };

  function naturalCompare(a, b) {
    return String(a).localeCompare(String(b), "zh-CN", { numeric: true, sensitivity: "base" });
  }

  async function filesFromDataTransfer(dt) {
    const items = dt.items;
    const canEntries = items && items.length && typeof items[0].webkitGetAsEntry === "function";
    if (canEntries) {
      const entries = [];
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        if (it.kind !== "file") continue;
        const en = it.webkitGetAsEntry();
        if (en) entries.push(en);
      }
      if (entries.length) {
        const out = [];
        const walk = async (entry, depth) => {
          if (!entry || out.length > 500) return;
          if (entry.isFile) {
            const f = await new Promise((res, rej) => entry.file(res, rej));
            out.push(f);
          } else if (entry.isDirectory && depth < 4) {
            const reader = entry.createReader();
            for (let guard = 0; guard < 20; guard++) {
              const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
              if (!batch || !batch.length) break;
              for (const e of batch) await walk(e, depth + 1);
            }
          }
        };
        for (const en of entries) await walk(en, 0);
        if (out.length) return out;
      }
    }
    return Array.from(dt.files || []);
  }

  window.Pano = { api, toast, modal, esc, fmtBytes, dirLabel, naturalCompare, filesFromDataTransfer };
})();
