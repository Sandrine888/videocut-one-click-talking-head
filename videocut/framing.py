"""Offline YuNet sampling, conservative horizontal tracking and ASS face avoidance."""
import math
import os
from pathlib import Path
import subprocess

from .media import tool

SAMPLES = 3
MODEL = Path(__file__).with_name("assets") / "yunet.onnx"


def detect(video, width, height):
    """Return a time series of normalized boxes, never retain frames or embeddings."""
    if os.getenv("VIDEOCUT_FACES", "auto") == "off":
        return [], "disabled"
    try:
        import cv2
        import numpy as np
    except (ImportError, OSError):
        return [], "missing_opencv"
    if not MODEL.is_file():
        return [], "missing_model"
    scale = min(1, 640 / max(width, height))
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    frames = []
    try:
        # Reading bytes avoids OpenCV's narrow Windows path conversion.
        detector = cv2.FaceDetectorYN.create(
            "onnx", np.frombuffer(MODEL.read_bytes(), np.uint8), np.array([], np.uint8),
            (w, h), .79, .3, 100)
        cmd = [tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(video), "-map", "0:V:0",
               "-vf", f"fps={SAMPLES}:start_time=0,scale={w}:{h}", "-pix_fmt", "bgr24",
               "-f", "rawvideo", "-"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as proc:
            try:
                while True:
                    raw = proc.stdout.read(w * h * 3)
                    if not raw:
                        break
                    image = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
                    _, rows = detector.detect(image)
                    boxes = []
                    if rows is not None:
                        for row in rows:
                            x, y, bw, bh = map(float, row[:4])
                            boxes.append((max(0, x/w), max(0, y/h),
                                          min(1, (x+bw)/w), min(1, (y+bh)/h)))
                    frames.append(boxes)
                if proc.wait():
                    return [], "decode_failed"
            finally:
                if proc.poll() is None:
                    proc.kill()
    except (OSError, ValueError, TypeError, cv2.error, AttributeError):
        return [], "detector_failed"
    return frames, "detected" if any(frames) else "no_face"


def _dominant(boxes):
    return max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))


def _iou(a, b):
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return 0.0
    inter = ix * iy
    union = ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / union if union > 0 else 0.0


def _subject_series(frames):
    """多人画面按身份连续性锁定主导主体（IoU 关联 + 换人滞回）。

    每帧至多保留一条被跟踪的脸，且**只保留真实检测**：空帧输出空列表，绝不
    沿用旧框充当检测（否则覆盖率检查会被幽灵框骗过，人物离场仍报跟踪成功）。
    短暂漏检由 tracking 的覆盖率/间隔阈值兜底：超过容错即 low_coverage /
    lost_subject，交回上层回退安全画幅。规则：优先延续上一帧主体
    （IoU≥.3 视为同一人）；只有当另一张脸连续 2 个采样占主导且与当前主体
    几乎无重叠（IoU<.15）时才换人。检测框大小的轻微交替不会来回切换。
    注意：这是「视觉主导者」而非「正在讲话的人」，与 C 说话人信息的对应
    须由上层显式指定，不能默认最大脸=说话人。
    """
    series, current, pending, pending_n = [], None, None, 0
    for boxes in frames:
        if not boxes:
            series.append([])  # 丢检：如实计空，不造幽灵框
            continue
        if current is None:
            current = _dominant(boxes)
            series.append([current])
            continue
        best = max(boxes, key=lambda b: _iou(b, current))
        if _iou(best, current) >= .3:
            current, pending, pending_n = best, None, 0
            series.append([best])
            continue
        cand = _dominant(boxes)
        if pending is not None and _iou(cand, pending) >= .3:
            pending_n += 1
        else:
            pending, pending_n = cand, 1
        if pending_n >= 2 and _iou(cand, current) < .15:
            current, pending, pending_n = cand, None, 0
            series.append([current])
        else:
            series.append([current])  # 滞回期内维持旧主体（本帧确有该主体）
    return series


def tracking(frames, width, crop_width, *, allow_multi=False):
    """Require one consistently visible subject. Clamp smoothing to safe face bounds.

    进阶版：allow_multi=True 时多人画面用 _subject_series 身份锁定跟踪主导主体
    （IoU 关联 + 换人滞回，防检测框大小抖动换人），大幅往复横跳返回
    unstable_track 由调用方回退安全画幅；默认仍拒绝多人，保持基础版行为不变。
    """
    has_multi = any(len(boxes) > 1 for boxes in frames)
    if has_multi and not allow_multi:
        return [], "multiple_faces"
    if has_multi:
        frames = _subject_series(frames)
    valid = [(i, boxes[0]) for i, boxes in enumerate(frames) if len(boxes) == 1]
    if len(valid) < max(2, len(frames) * .75):
        return [], "low_coverage"
    if valid[0][0] > 1 or len(frames) - valid[-1][0] > 2:
        return [], "missing_ends"
    track = []
    for j, (index, (left, _, right, _)) in enumerate(valid):
        if j and index - valid[j-1][0] > SAMPLES:
            return [], "lost_subject"
        pad = .12 * (right - left)
        minimum = max(0, math.ceil(((right + pad) * width - crop_width) / 2) * 2)
        maximum = min(width - crop_width, math.floor((left - pad) * width / 2) * 2)
        if minimum > maximum:
            return [], "too_close"
        centers = [(box[0] + box[2]) * width / 2 for _, box in valid[max(0, j-1):j+2]]
        center = sum(centers) / len(centers)
        x = max(minimum, min(maximum, 2 * round((center - crop_width/2) / 2)))
        if track and abs(x - track[-1][1]) > crop_width * .6:
            return [], "abrupt_motion"
        if track and abs(x - track[-1][1]) < crop_width * .025:
            x = max(minimum, min(maximum, track[-1][1]))
        track.append((index / SAMPLES, x))
    diffs = [track[i][1] - track[i - 1][1] for i in range(1, len(track))]
    swings = sum(1 for a, b in zip(diffs, diffs[1:])
                 if a * b < 0 and min(abs(a), abs(b)) > crop_width * .1)
    if swings >= 3:
        return [], "unstable_track"  # 反复横跳：交回调用方走安全画幅
    return track, ("tracked_multi" if has_multi else "tracked")


def track_direction(path, crop_width):
    """进阶版：给 E 的轨迹方向摘要（stationary/left_to_right/right_to_left/none）。"""
    if not path:
        return "none"
    xs = [x for _, x in path]
    if max(xs) - min(xs) < crop_width * .15:
        return "stationary"
    return "left_to_right" if xs[-1] > xs[0] else "right_to_left"


def dynamic_plan(video, plan, source, dest, mode, directory):
    w, h = source
    dw, dh = dest
    if mode not in ("auto", "crop", "multi") or w <= h or dw >= dh:
        return plan
    frames, status = detect(video, w, h)
    cw = max(2, 2 * round(h * dw / dh / 2))
    path = []
    if status == "detected":
        path, status = tracking(frames, w, cw, allow_multi=(mode == "multi"))
    plan["tracking"] = dict(status=status, samples=len(frames), points=len(path),
                            direction=track_direction(path, cw),
                            points_px=[[round(t, 3), x] for t, x in path])
    if not path:
        if mode in ("auto", "multi") and status != "disabled" and plan["mode"] != "pad":
            from .render.effects import crop_plan
            plan.update(crop_plan(w, h, dw, dh, "pad"))
        return plan
    # sendcmd keeps command length bounded on Windows, even for a long talk.
    commands = []
    for (start, x), (end, next_x) in zip(path, path[1:]):
        if x != next_x:
            expression = f"{x}+({next_x-x})*clip((t-{start:.6f})/{end-start:.6f},0,1)"
            commands.append(f"{start:.6f} crop x '{expression}';")
    prefix = ""
    if commands:
        (directory / "track.txt").write_text("\n".join(commands), encoding="ascii")
        prefix = "sendcmd=f=track.txt,"
    x = path[0][1]
    plan.update(mode="crop", crop=[x, 0, cw, h], subject_kept=True,
                subject_box_px=None,
                filter=f"{prefix}crop={cw}:{h}:{x}:0,scale={dw}:{dh},setsar=1,format=yuv420p")
    return plan


CARD_ANCHORS = {"top": (0.50, 0.16), "left": (0.24, 0.30), "right": (0.76, 0.30),
                "left_low": (0.24, 0.55), "right_low": (0.76, 0.55)}
CARD_SUBTITLE_BAND = 0.72  # 归一化：底部字幕/安全区，卡片不压字幕


def card_placement(frames, width, height, card_w, card_h, *, preferred=None,
                   faces=None):
    """16 协作：给静态总结卡选一个不压人脸、不压字幕的锚点。

    frames 为 detect() 的归一化时序盒（或 faces 直接传一组归一化盒）。
    返回 {"status": placed|no_faces|fallback|insufficient, "position", "x", "y"}。
    - 无检测数据（检测失败/关闭）→ status=fallback，回退 preferred 或顶部，绝不猜位；
    - 候选位（top/left/right 及下半侧位）都被人脸或字幕区挡住 →
      status=insufficient，由调用方提示「改位或关闭」。
    """
    if faces is None:
        faces = [box for sample in (frames or []) for box in sample]
    if not faces:
        name = preferred if preferred in CARD_ANCHORS else "top"
        x, y = CARD_ANCHORS[name]
        return dict(status="fallback", position=name, x=int(x * width), y=int(y * height))
    order = ([preferred] if preferred in CARD_ANCHORS else []) + \
            [n for n in CARD_ANCHORS if n != preferred]
    for name in order:
        cx, cy = CARD_ANCHORS[name]
        left, top = cx * width - card_w / 2, cy * height - card_h / 2
        right, bottom = left + card_w, top + card_h
        if left < 0 or top < 0 or right > width or bottom > height * CARD_SUBTITLE_BAND:
            continue
        if all(right < (fx0 - .04) * width or left > (fx2 + .04) * width or
               bottom < (fy1 - .04) * height or top > (fy3 + .04) * height
               for fx0, fy1, fx2, fy3 in faces):
            return dict(status="placed", position=name, x=int(cx * width), y=int(cy * height))
    return dict(status="insufficient", position=None, x=None, y=None)


def avoid_faces(video, asset, info, directory):
    """Use the fitted video's coordinate system. Move both layers for the whole cue."""
    if asset.suffix.lower() != ".ass":
        return asset, dict(status="unsupported")
    import pysubs2
    subs = pysubs2.load(str(asset), encoding="utf-8")
    if "RoleA" not in subs.styles:
        return asset, dict(status="custom_style")
    frames, status = detect(video, info["width"], info["height"])
    report = dict(status=status, samples=len(frames), moved=0, unresolved=0)
    if status != "detected":
        return asset, report
    height = int(subs.info["PlayResY"])
    style = subs.styles["RoleA"]
    tags = {(e.start, e.end): (e, e.marginv) for e in subs if e.style == "RoleATag"}
    margins = {(e.start, e.end): e.marginv or style.marginv for e in subs if e.style == "RoleA"}
    for event in subs:
        if event.style not in {"RoleA", "RoleAShadow"} or event.is_comment or r"\pos(" in event.text:
            continue
        first = max(0, int(event.start * SAMPLES / 1000) - 1)
        last = math.ceil(event.end * SAMPLES / 1000) + 1
        bands = [(top * height - height*.04, bottom * height + height*.04)
                 for frame in frames[first:last] for _, top, _, bottom in frame]
        size = math.ceil(style.fontsize * 1.4 * (event.text.count(r"\N") + 1))
        tag = tags.get((event.start, event.end))
        margin = margins.get((event.start, event.end), style.marginv)
        if tag:
            tag_height = .34 if r"\p1" in tag[0].text else 1.2
            size = max(size, tag[1] - margin + math.ceil(style.fontsize * tag_height))
        def clear(bottom):
            return all(bottom <= lo or bottom - size >= hi for lo, hi in bands)
        if clear(height - margin):
            continue
        candidates = [int(lo) for lo, _ in bands if lo >= height*.10 + size]
        if tag:
            # Close-ups may leave no usable area above the face. Keep the group
            # inside the lower safe area, including its background padding.
            candidates.extend([height - style.marginv, int(height * .92 - style.fontsize * .2)])
        y = max((v for v in candidates if clear(v)), default=None)
        if y is None:
            report["unresolved"] += int(event.style == "RoleA")
        else:
            event.marginv = height - y + subs.styles[event.style].marginv - style.marginv
            report["moved"] += int(event.style == "RoleA")
            if tag and event.style == "RoleA":
                shift = height - y - margin
                tag[0].marginv += shift
                report.setdefault("layout_shift_up", {})[str(event.start)] = shift
    if report["moved"]:
        asset = directory / "face_safe.ass"
        subs.save(str(asset), encoding="utf-8")
    return asset, report
