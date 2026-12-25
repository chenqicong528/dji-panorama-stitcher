"""Background stitch jobs with progress, log lines and cancellation."""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .pano.blend import Cancelled
from .pano.pipeline import StitchError, StitchOptions, stitch


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Job:
    def __init__(self, kind: str, meta: dict, params: dict):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.meta = meta or {}
        self.params = params or {}
        self.status = "queued"
        self.progress = 0.0
        self.stage = "queued"
        self.message = "排队中…"
        self.logs: list[dict] = []
        self.result: dict | None = None
        self.error: str | None = None
        self.error_code: str | None = None
        self.detail: str | None = None
        self.created_at = _now_iso()
        self.started_ts: float | None = None
        self.finished_ts: float | None = None
        self.cancel_event = threading.Event()
        self._lock = threading.Lock()

    def add_log(self, stage: str, message: str, progress: float | None = None) -> None:
        with self._lock:
            if progress is not None:
                p = max(0.0, min(1.0, float(progress)))
                # never let the bar jump backwards within a stage
                self.progress = max(self.progress, p) if self.status == "running" else p
            self.stage = stage
            self.message = message
            text = (message or "").strip()
            if text and (not self.logs or self.logs[-1]["text"] != text):
                self.logs.append({"t": round(time.time() - (self.started_ts or time.time()), 2),
                                  "stage": stage, "text": text})
                if len(self.logs) > 60:
                    self.logs = self.logs[-60:]

    def public(self, include_logs: bool = True) -> dict:
        now = time.time()
        if self.started_ts:
            elapsed = (self.finished_ts or now) - self.started_ts
        else:
            elapsed = 0.0
        out = {
            "id": self.id, "kind": self.kind, "status": self.status,
            "progress": round(float(self.progress), 4) if self.status != "done" else 1.0,
            "stage": self.stage, "message": self.message,
            "created_at": self.created_at, "elapsed": round(elapsed, 1),
            "result": self.result, "error": self.error, "error_code": self.error_code,
            "meta": {"title": self.meta.get("title", ""), "source_name": self.meta.get("source_name", "")},
            "params": self.params,
        }
        if include_logs:
            with self._lock:
                out["logs"] = list(self.logs)
        return out


class JobManager:
    def __init__(self, max_workers: int = 1):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="stitch")
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def active(self) -> Job | None:
        with self._lock:
            for jid in reversed(self._order):
                j = self._jobs[jid]
                if j.status in ("queued", "running"):
                    return j
        return None

    def recent(self, limit: int = 8) -> list[dict]:
        with self._lock:
            ids = self._order[-limit:][::-1]
            return [self._jobs[i].public(include_logs=False) for i in ids]

    def cancel(self, job_id: str) -> bool:
        j = self.get(job_id)
        if not j:
            return False
        if j.status in ("done", "error", "cancelled"):
            return False
        j.cancel_event.set()
        if j.status == "queued":
            j.status = "cancelled"
            j.message = "已取消"
        else:
            j.message = "正在取消…"
        return True

    def submit_stitch(self, paths: list[str], output_path: str, options: dict,
                      thumb_path: str, preview_path: str, meta: dict | None = None,
                      on_done=None) -> Job:
        meta = meta or {}
        job = Job("stitch", meta, options)
        job.add_log("queued", "任务已创建，排队中…", 0.0)
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            # prune very old finished jobs
            while len(self._order) > 60:
                old = self._order.pop(0)
                self._jobs.pop(old, None)

        def progress_cb(stage: str, message: str, frac: float | None):
            job.add_log(stage, message, frac)

        def work():
            if job.cancel_event.is_set():
                job.status = "cancelled"
                job.message = "已取消"
                return
            job.status = "running"
            job.started_ts = time.time()
            job.add_log("meta", "开始处理…", 0.01)
            try:
                opts = StitchOptions(
                    width=options.get("width") or None,
                    refine=bool(options.get("refine", True)),
                    exposure=options.get("exposure", "auto"),
                    blend=options.get("blend", "seam"),
                    seam=bool(options.get("seam", False)),
                    fill_sky=bool(options.get("fill_sky", True)),
                    quality=int(options.get("quality", 95) or 95),
                    use_gpu=bool(options.get("use_gpu", True)),
                )
                res = stitch(paths, output_path, opts, progress_cb=progress_cb,
                             cancel_cb=job.cancel_event.is_set, thumb_path=thumb_path,
                             preview_path=preview_path)
                if on_done:
                    try:
                        item = on_done(res, meta)
                        if item:
                            res["item"] = item
                            res["item_id"] = item["id"]
                    except Exception:
                        res["library_error"] = traceback.format_exc(limit=3)
                job.result = res
                job.status = "done"
                job.progress = 1.0
                job.stage = "done"
                job.message = f"完成：{res['width']}×{res['height']}，用时 {res['seconds']:.1f}s"
            except Cancelled:
                job.status = "cancelled"
                job.message = "已取消拼接"
            except StitchError as exc:
                job.status = "error"
                job.error = exc.message
                job.error_code = exc.code
                job.message = exc.message
            except Exception as exc:  # unexpected
                job.status = "error"
                job.error = f"拼接失败：{type(exc).__name__}: {exc}"
                job.error_code = "internal_error"
                job.message = job.error
                job.detail = traceback.format_exc()
            finally:
                job.finished_ts = time.time()

        self._pool.submit(work)
        return job
