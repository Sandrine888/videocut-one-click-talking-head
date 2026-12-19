"""Single-worker job boundary owned by B. UI never parses console output."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import threading
import time
import uuid

from .drafts import DraftStore
from .pipeline import GenerateOptions, GenerationError, generate, write_json


class BusyError(RuntimeError):
    pass


class JobManager:
    def __init__(self, workspace, adapters=None, runner=generate):
        self.root = Path(workspace).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.adapters, self.runner = adapters, runner
        self.drafts = DraftStore(self.root)
        self._lock = threading.RLock()
        self._queue = threading.Condition(self._lock)
        self._paused = False
        self._executing = None
        self._cancel_events = {}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="videocut")
        self._jobs, self._active, self._closing = {}, None, False
        directory = self.root / "jobs"
        directory.mkdir(exist_ok=True)
        pending = []
        for path in directory.glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["status"] in {"queued", "running"}:
                    options = job.get("options") or {}
                    # Never replay an external service call after a crash.
                    if (job.get("resume_version") == 1 and options.get("mode") == "quick"
                            and job.get("task_id") == path.stem and len(path.stem) == 32
                            and path.stem.isalnum() and Path(options.get("video", "")).is_file()
                            and Path(options["output_dir"]).resolve() == (self.root / "results").resolve()):
                        task_dir = self.root / "results" / path.stem
                        done = task_dir / "result.json"
                        if done.is_file():
                            result = json.loads(done.read_text(encoding="utf-8"))
                            job.update(status="completed", result=result, message="已恢复完成记录。")
                        else:
                            if task_dir.exists():
                                if task_dir.resolve().parent != (self.root / "results").resolve():
                                    raise ValueError("任务目录无效")
                                task_dir.rename(task_dir.with_name(path.stem + ".interrupted." + uuid.uuid4().hex[:6]))
                            job.update(status="queued", stage="等待", events=[], message="恢复本地任务，复用识别进度。")
                            pending.append((job, GenerateOptions(**options)))
                    else:
                        job.update(status="failed", message="服务已重启，原片不可用或需手动重新提交。")
                    write_json(path, job)
                self._jobs[job["task_id"]] = job
            except (OSError, ValueError, KeyError, TypeError):
                continue

        with self._lock:
            for job, options in sorted(pending, key=lambda pair: pair[0]["created_at"]):
                self._submit(job["task_id"], options)

    def _submit(self, task_id, options):
        self._active = self._active or task_id
        self._pool.submit(self._run, task_id, options)

    def _save(self, job):
        write_json(self.root / "jobs" / (job["task_id"] + ".json"), job)

    def snapshot(self, task_id):
        with self._lock:
            if task_id not in self._jobs:
                raise KeyError("找不到该任务。")
            # Return a detached snapshot; workers must not mutate HTTP responses.
            return json.loads(json.dumps(self._jobs[task_id], ensure_ascii=False))

    def start(self, options, *, request_key=None, enqueue=False):
        with self._lock:
            if self._closing:
                raise BusyError("工具正在退出，请重新启动后生成。")
            if self._active:
                for active in self._jobs.values():
                    if (request_key and active.get("request_key") == request_key
                            and active["status"] in ("queued", "running")):
                        return self.snapshot(active["task_id"])
                if not enqueue:
                    raise BusyError("已有视频正在处理，请等当前任务完成。")
            task_id = uuid.uuid4().hex
            job = dict(task_id=task_id, status="queued", stage="等待",
                       message="已开始准备生成。", request_key=request_key,
                       created_at=time.time(), options=asdict(options), events=[])
            job["resume_version"] = 1
            source = options.reburn_task or options.base_task
            draft = self.drafts.read(source) if source else None
            if draft is not None:
                job.update(draft_source=source, draft_version=draft["version"])
            self._save(job)
            self._jobs[task_id] = job
            self._submit(task_id, options)
            return self.snapshot(task_id)

    @property
    def paused(self):
        with self._lock:
            return self._paused

    def pause_queue(self, paused):
        with self._queue:
            if type(paused) is not bool:
                raise ValueError("请指定暂停或继续。")
            self._paused = paused
            self._queue.notify_all()

    def cancel_waiting(self, task_id):
        with self._queue:
            job = self._jobs[task_id]
            if job["status"] != "queued" or task_id == self._executing:
                raise BusyError("只能移出尚未开始的任务。")
            job.update(status="cancelled", message="已从等待队列移出。")
            self._save(job)
            self._queue.notify_all()

    def cancel_running(self, task_id):
        from .media import JobCancelled
        with self._queue:
            job = self._jobs[task_id]
            if job["status"] == "queued" and task_id != self._executing:
                self.cancel_waiting(task_id)
                return
            if task_id != self._executing or job["status"] not in {"queued", "running"}:
                raise BusyError("该任务已经结束。")
            event = self._cancel_events[task_id]
            job["message"] = "正在终止任务…"
            self._save(job)
            event.set()

    def _run(self, task_id, options):
        with self._queue:
            self._queue.wait_for(lambda: not self._paused or
                                 self._jobs.get(task_id, {}).get("status") != "queued")
            job = self._jobs.get(task_id)
            if not job or job["status"] != "queued":
                self._advance()
                return
            self._active = task_id
            self._executing = task_id
            cancel_event = threading.Event()
            self._cancel_events[task_id] = cancel_event

        def progress(event):
            from .media import JobCancelled
            if cancel_event.is_set():
                raise JobCancelled("用户已终止任务。")
            with self._lock:
                job = self._jobs[task_id]
                job.update(status="running", stage=event["stage"], message=event["message"])
                job["events"].append(event)
                self._save(job)
        from .media import JobCancelled, set_cancel_event
        set_cancel_event(cancel_event)
        try:
            result = self.runner(options, adapters=self.adapters, on_event=progress, task_id=task_id)
            with self._lock:
                job = self._jobs[task_id]
                if cancel_event.is_set():
                    job.update(status="cancelled", message="用户已终止任务。")
                else:
                    job.update(status="completed", result=result, message="生成已结束，请预览并查看检查状态。")
                    if job.get("draft_source"):
                        try:
                            self.drafts.link_result(job["draft_source"], task_id,
                                                   expected_version=job["draft_version"])
                        except (OSError, ValueError) as exc:
                            job["message"] += " 草稿关联未保存，请重新打开检查。"
                            job["draft_warning"] = str(exc)
        except Exception as exc:
            with self._lock:
                job = self._jobs[task_id]
                job.update(status="cancelled" if cancel_event.is_set() or isinstance(exc, JobCancelled) else "failed", message=str(exc),
                           stage=getattr(exc, "stage", job["stage"]),
                           task_dir=getattr(exc, "task_dir", None))
        finally:
            set_cancel_event(None)
            with self._lock:
                self._cancel_events.pop(task_id, None)
                self._save(self._jobs[task_id])
                self._advance()

    def _advance(self):
        self._executing = None
        self._active = next((j["task_id"] for j in self._jobs.values()
                             if j["status"] in ("queued", "running")), None)

    def close(self):
        self.pause_queue(False)
        self._pool.shutdown(wait=True)

    def begin_shutdown(self):
        with self._lock:
            if self._active:
                raise BusyError("视频正在处理，完成后再退出工具。")
            self._closing = True

    @staticmethod
    def _dir_size(path: Path) -> int:
        if not path.exists():
            return 0
        if path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                return 0
        total = 0
        for item in path.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    continue
        return total

    def list_jobs(self):
        with self._lock:
            rows = []
            results_root = self.root / "results"
            for job in self._jobs.values():
                result = job.get("result") or {}
                options = job.get("options") or {}
                task_dir = Path(result["task_dir"]) if result.get("task_dir") else (results_root / job["task_id"])
                source_path = (result.get("input_media") or {}).get("path") or options.get("video") or ""
                name = Path(source_path).name if source_path else ""
                try:
                    meta = Path(source_path).parent / "media.json"
                    if meta.resolve().is_relative_to(self.root / "imports"):
                        name = json.loads(meta.read_text(encoding="utf8"))["name"]
                except (OSError, KeyError, ValueError):
                    pass
                rows.append(dict(
                    task_id=job["task_id"],
                    status=job["status"],
                    stage=job.get("stage", ""),
                    message=job.get("message", ""),
                    mode=options.get("mode", "quick"),
                    action=result.get("action"),
                    preset=result.get("preset") or options.get("preset") or "default",
                    quality_status=result.get("quality_status"),
                    created_at=job.get("created_at", 0),
                    video_name=name,
                    disk_bytes=self._dir_size(task_dir) if task_dir.exists() else 0,
                ))
            rows.sort(key=lambda item: item["created_at"], reverse=True)
            return rows

    def delete_job(self, task_id):
        with self._lock:
            if task_id not in self._jobs:
                raise KeyError("找不到该任务。")
            job = self._jobs[task_id]
            if self._active == task_id or job.get("status") in {"queued", "running"}:
                raise BusyError("正在处理的任务不能删除，请等待完成后再试。")
            freed = 0
            results_root = (self.root / "results").resolve()
            task_dir = (results_root / task_id).resolve()
            if task_dir.is_dir() and task_dir.is_relative_to(results_root):
                freed += self._dir_size(task_dir)
                shutil.rmtree(task_dir, ignore_errors=True)
            meta_file = self.root / "jobs" / f"{task_id}.json"
            if meta_file.is_file():
                freed += self._dir_size(meta_file)
                meta_file.unlink(missing_ok=True)
            # An edit draft belongs to its task; deleting the film removes it too.
            freed += self.drafts.clear(task_id)
            del self._jobs[task_id]
            return dict(deleted=task_id, freed_bytes=freed, freed_mb=round(freed / 1048576, 2))

    def cleanup_storage(self):
        with self._lock:
            if self._active:
                raise BusyError("视频正在处理，完成后再清理缓存。")
            imports_root = (self.root / "imports").resolve()
            results_root = (self.root / "results").resolve()
            referenced_imports = set()
            for job in self._jobs.values():
                req = job.get("request_key") or ""
                if ":" in req:
                    referenced_imports.add(req.split(":", 1)[0])
                video = (job.get("options") or {}).get("video") or ""
                if video:
                    try:
                        rel = Path(video).resolve().relative_to(imports_root)
                        if rel.parts:
                            referenced_imports.add(rel.parts[0])
                    except ValueError:
                        pass
                reference_id = (job.get("options") or {}).get("reference_id") or ""
                if reference_id:
                    referenced_imports.add(reference_id)
            removed_imports, removed_orphans, freed = 0, 0, 0
            if imports_root.is_dir():
                for entry in list(imports_root.iterdir()):
                    if entry.is_dir() and entry.name not in referenced_imports:
                        freed += self._dir_size(entry)
                        shutil.rmtree(entry, ignore_errors=True)
                        removed_imports += 1
            if results_root.is_dir():
                for entry in list(results_root.iterdir()):
                    if entry.name == "cache":
                        continue
                    if entry.is_dir() and entry.name not in self._jobs:
                        freed += self._dir_size(entry)
                        shutil.rmtree(entry, ignore_errors=True)
                        removed_orphans += 1
            return dict(removed_imports=removed_imports, removed_orphans=removed_orphans,
                        freed_bytes=freed, freed_mb=round(freed / 1048576, 2))
