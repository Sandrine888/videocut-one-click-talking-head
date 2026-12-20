"""11 草稿恢复与进阶版方案版本（B 拥有，E 的编辑器直接对接）。

三类东西必须分清：
* 原任务 ``base_task``：提供识别结果和剪辑结果的任务。
* 编辑草稿 ``state="draft"``：用户改到一半、尚未重新生成的内容。
* 重新生成的成片 ``result_task``：草稿已经落地的任务。

E 的旧浏览器草稿（localStorage 里的 ``studio-<任务ID>``）仍然可以直接迁入，
迁入后标记 ``legacy=True``，由 E 决定是提示还是静默覆盖。
"""

import json
import math
import threading
from pathlib import Path
import re
import time

from .pipeline import write_json

DRAFT_SCHEMA = 1
TASK_ID = re.compile(r"[a-f0-9]{32}")
OPTION_FIELDS = ("preset", "font", "subtitle_scale", "subtitle_bottom",
                 "audio_mode", "music", "music_track", "music_volume",
                 "manual_cuts", "speed", "speed_ranges", "transitions", "silence_ids",
                 "trim_silence", "chapters", "speakers", "allow_empty_subtitles",
                 "text_color", "accent_color", "outline_color", "box_color", "box_opacity",
                 "effects", "hide_fillers", "max_lines", "subtitle_style", "line_mode",
                 "hidden_filler_ids", "visible_filler_ids")


class DraftError(ValueError):
    """草稿内容或版本不合法；调用方必须如实反馈，不能报告保存成功。"""


def _task_id(task_id):
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise DraftError("任务标识无效。")
    return task_id


def _text_rows(value):
    if not isinstance(value, list) or any(not isinstance(row, str) for row in value):
        raise DraftError("草稿字幕必须是文本列表。")
    return [row.replace("\r\n", "\n").replace("\r", "\n") for row in value]


def _cues(value):
    if value is None:
        return None
    if not isinstance(value, list):
        raise DraftError("草稿时间轴必须是列表。")
    rows = []
    for number, row in enumerate(value, 1):
        if not isinstance(row, dict) or "start" not in row or "end" not in row:
            raise DraftError(f"草稿第 {number} 条时间轴缺少起止时间。")
        try:
            start, end = float(row["start"]), float(row["end"])
        except (TypeError, ValueError):
            raise DraftError(f"草稿第 {number} 条时间轴不是数字。") from None
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise DraftError(f"草稿第 {number} 条时间轴无效。")
        if rows and start < rows[-1]["end"]:
            raise DraftError("草稿字幕时间不能重叠或倒序。")
        rows.append(dict(index=number, start=round(start, 3), end=round(end, 3),
                         text=str(row.get("text", ""))))
    return rows


def normalize(payload):
    """接受 E 的当前草稿和旧浏览器草稿两种形状。"""
    if not isinstance(payload, dict):
        raise DraftError("草稿必须是一个对象。")
    legacy = bool(payload.get("legacy")) or "text" in payload and "options" not in payload
    options = payload.get("options")
    if options is None:
        options = {name: payload[name] for name in OPTION_FIELDS if name in payload}
    if not isinstance(options, dict):
        raise DraftError("草稿设置必须是一个对象。")
    options = {name: options[name] for name in OPTION_FIELDS if name in options}
    if "subtitle_scale" in options:
        scale = options["subtitle_scale"]
        if type(scale) is not int or not 75 <= scale <= 125:
            raise DraftError("草稿的字幕大小超出范围。")
    if "subtitle_bottom" in options and options["subtitle_bottom"] is not None:
        bottom = options["subtitle_bottom"]
        if type(bottom) is not int or not 8 <= bottom <= 35:
            raise DraftError("草稿的字幕底边距超出范围。")
    decisions = payload.get("decisions") or []
    if not isinstance(decisions, list):
        raise DraftError("草稿的候选决定必须是列表。")
    candidates = payload.get("candidates", [])
    if not isinstance(candidates, list) or any(not isinstance(c, dict) for c in candidates):
        raise DraftError("草稿候选必须是对象列表。")
    clip_state = {}
    for key in ("clipCuts", "clipSelected", "clipSuggestions"):
        value = payload.get(key, [])
        if not isinstance(value, list):
            raise DraftError("剪段草稿必须是列表。")
        clip_state[key] = value
    return dict(options=options, text=_text_rows(payload.get("text", [])),
                cues=_cues(payload.get("cues")), decisions=decisions, candidates=candidates, legacy=legacy, **clip_state)


class DraftStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self._lock = threading.RLock()
        self.drafts = self.root / "drafts"
        self.plans = self.root / "plans"
        self.drafts.mkdir(parents=True, exist_ok=True)
        self.plans.mkdir(parents=True, exist_ok=True)

    def _draft_path(self, task_id):
        return self.drafts / (_task_id(task_id) + ".json")

    def _plan_path(self, task_id):
        return self.plans / (_task_id(task_id) + ".json")

    def read(self, task_id):
        path = self._draft_path(task_id)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DraftError("草稿文件已损坏，请重新保存。") from None

    def save(self, task_id, payload, *, base_version=None, result_task=None):
        """保存编辑草稿。``base_version`` 不匹配时拒绝，避免覆盖别人的修改。"""
        with self._lock:
            return self._save(task_id, payload, base_version=base_version, result_task=result_task)

    def _save(self, task_id, payload, *, base_version=None, result_task=None):
        task_id = _task_id(task_id)
        body = normalize(payload)
        current = self.read(task_id) or {}
        version = int(current.get("version", 0))
        if base_version is not None and int(base_version) != version:
            raise DraftError("草稿已被更新，请刷新后重新保存。")
        record = dict(schema=DRAFT_SCHEMA, task_id=task_id, version=version + 1,
                      base_task=_task_id(payload.get("base_task") or current.get("base_task") or task_id),
                      result_task=_task_id(result_task) if result_task else current.get("result_task"),
                      state="regenerated" if result_task else "draft",
                      saved_at=time.time(), **body)
        write_json(self._draft_path(task_id), record)
        return record

    def link_result(self, task_id, result_task, *, expected_version=None):
        """草稿重新生成后，把新成片和原任务关联起来。"""
        with self._lock:
            return self._link_result(task_id, result_task, expected_version=expected_version)

    def _link_result(self, task_id, result_task, *, expected_version=None):
        record = self.read(task_id)
        if record is None:
            raise DraftError("没有可关联的草稿。")
        if expected_version is not None and record["version"] != expected_version:
            return record
        record.update(result_task=_task_id(result_task), state="regenerated", saved_at=time.time())
        write_json(self._draft_path(task_id), record)
        return record

    def clear(self, task_id):
        """Remove the edit draft and every saved plan version; return freed bytes."""
        freed = 0
        for path in (self._draft_path(task_id), self._plan_path(task_id)):
            if path.is_file():
                freed += path.stat().st_size
                path.unlink(missing_ok=True)
        return freed

    def _plan_list(self, task_id):
        path = self._plan_path(task_id)
        if not path.is_file():
            return []
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DraftError("方案文件已损坏，请重新另存。") from None
        return rows if isinstance(rows, list) else []

    def list_plans(self, task_id):
        return [dict(version=row["version"], label=row["label"], saved_at=row["saved_at"],
                     decisions=row["decisions"], state=row["state"])
                for row in self._plan_list(task_id)]

    def save_plan(self, task_id, *, label, decisions, options=None, state="draft", snapshot=None):
        """另存一个方案版本；重复点击同名方案只会新增版本，不会重复生效。"""
        task_id = _task_id(task_id)
        if snapshot is not None:
            snapshot = normalize(snapshot)
        with self._lock:
            return self._save_plan(task_id, label=label, decisions=decisions, options=options, state=state, snapshot=snapshot)

    def _save_plan(self, task_id, *, label, decisions, options=None, state="draft", snapshot=None):
        rows = self._plan_list(task_id)
        record = dict(version=len(rows) + 1, label=str(label or f"方案 {len(rows) + 1}"),
                      decisions=list(decisions or []), options=options or {},
                      state=state, snapshot=snapshot, saved_at=time.time())
        rows.append(record)
        write_json(self._plan_path(task_id), rows)
        return record

    def read_plan(self, task_id, version):
        for row in self._plan_list(task_id):
            if row["version"] == int(version):
                return row
        raise DraftError(f"找不到方案版本 {version}。")
