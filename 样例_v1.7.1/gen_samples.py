# -*- coding: utf-8 -*-
"""D v1.7.1 返修样例复现脚本（核验清单 #6）。

在仓库根目录运行：
    python "样例_v1.7.1/gen_samples.py" [--src 原片.mp4]
依赖本机 ffmpeg（含 libass）与 opencv（跟拍样例）；缺 opencv 时跟拍样例
自动演示安全回退（pad），其余样例不受影响。所有产物在 样例_v1.7.1/ 下，
文件名与 README 对照表一致。片段均为 4–6s、crf 23，仅用于观感对账。
"""
import argparse
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONTS = str((Path(__file__).resolve().parent.parent / "videocut" / "presets" / "fonts").as_posix())


def run(cmd, env=None):
    print("+", " ".join(str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=HERE, env=env,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if r.returncode:
        raise SystemExit(f"命令失败: {r.stderr[-800:]}")


def burn(video, ass, out, extra=None):
    from videocut.media import with_bundled_fonts
    vf = with_bundled_fonts(f"ass={ass}")
    run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vf", vf, *(extra or []),
         "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-an", out])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(HERE.parent / "微信视频2026-11-26_231213_886.mp4"))
    args = ap.parse_args()
    src = Path(args.src)
    if not src.is_file():
        raise SystemExit(f"找不到原片素材: {src}")

    from videocut.render import effects as fx
    from videocut.studio import summary_cards
    from videocut.framing import detect, tracking

    reports = {}

    # ---------- 素材：6s 原片摘录 + 6s 模拟主体横移动片 ----------
    run(["ffmpeg", "-y", "-v", "error", "-ss", 24, "-t", 6, "-i", src,
         "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-an", "src_clip.mp4"])
    run(["ffmpeg", "-y", "-v", "error", "-i", "src_clip.mp4", "-vf",
         "crop=980:720:'300*t/6':'0'", "-c:v", "libx264", "-preset", "fast",
         "-crf", "23", "mover.mp4"])  # 取景框右移：人物相对画面向左移动

    # ---------- 场景 A：单人移动 —— 跟拍开/关对照（B 只透传 fit_mode） ----------
    reports["mover_tracked"] = fx.fit_video(str(HERE / "mover.mp4"), str(HERE / "mover_pad.mp4"), "portrait", "auto")
    os.environ["VIDEOCUT_FACES"] = "off"
    reports["mover_noface"] = fx.fit_video(str(HERE / "mover.mp4"), str(HERE / "mover_noface.mp4"), "portrait", "auto")
    del os.environ["VIDEOCUT_FACES"]

    # ---------- 场景 B：字幕 + 金句上浮（单组淡入，2.6–5.4s 处可见） ----------
    segs = [dict(index=1, start=0.0, end=2.4, text="我们走访了十二个社区。"),
            dict(index=2, start=2.6, end=5.4, text="坚持就是胜利。", quote=True)]
    for tag, tpl in (("on", {"effects": {"quote_ms": 150}}), ("off", {})):
        fx.render_ass(segs, template=tpl, out_path=HERE / f"quote_{tag}.ass")
        burn("src_clip.mp4", f"quote_{tag}.ass", f"quote_{tag}.mp4")
    import pysubs2
    evs = pysubs2.load(str(HERE / "quote_on.ass")).events
    reports["quote"] = dict(fad_count_on_quote=sum(e.text.count("\\fad") for e in evs if e.style == "Default"),
                            move_tags=[e.text[:80] for e in evs if "\\move" in e.text])

    # ---------- 场景 C：总结卡滑入 vs 静态（真实渲染位移见单测） ----------
    base = fx.render_ass([dict(index=1, start=0.0, end=2.4, text="先说第一段。")],
                         out_path=HERE / "card_base.ass")
    slide = summary_cards(base, [dict(text="已讲重点：走访十二社区", start=2.6,
                                      duration_ms=2600)], HERE, anim_ms=300)
    reports["card"] = dict(slide_meta=slide["meta"])
    burn("src_clip.mp4", "summaries.ass", "card_slide.mp4")
    (HERE / "static").mkdir(exist_ok=True)
    st = summary_cards(base, [dict(text="已讲重点：走访十二社区", start=2.6,
                                   duration_ms=2600)], HERE / "static", anim_ms=0)
    reports["card"]["static_meta"] = st["meta"]
    burn("src_clip.mp4", "static/summaries.ass", "card_static.mp4")

    # ---------- 场景 D：多人交叉 —— 身份锁定跟拍 / 回退 ----------
    # 同一张脸复制两份左右对穿，模拟两人交叉走位
    run(["ffmpeg", "-y", "-v", "error", "-i", "src_clip.mp4", "-filter_complex",
         "[0:v]crop=320:440:510:60,setpts=PTS[A];[0:v]crop=320:440:510:60,setpts=PTS[B];"
         "color=black:s=1280x720:r=30:d=6[bg];[bg][A]overlay=x=200:y=120[t1];"
         "[t1][B]overlay=x='if(lt(t,3),760-186*t,200)':y=120:shortest=1,format=yuv420p",
         "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-an", "duet_cross.mp4"])
    frames, status = detect(str(HERE / "duet_cross.mp4"), 1280, 720)
    path, tstatus = tracking(frames, 1280, 405, allow_multi=True)
    reports["duet"] = dict(detect=status, track=tstatus, points=len(path),
                           xs=[x for _, x in path])
    reports["duet_fit"] = fx.fit_video(str(HERE / "duet_cross.mp4"), str(HERE / "duet_multi.mp4"), "portrait", "multi")

    # ---------- 场景 E：方向可选的推入/遮罩转场 ----------
    for i, ss in enumerate((24, 28, 32)):
        run(["ffmpeg", "-y", "-v", "error", "-ss", ss, "-t", 2.6, "-i", src,
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
             "-c:v", "libx264", "-preset", "fast", "-crf", "23",
             "-c:a", "aac", f"seg{i}.mp4"])
    for mode in ("push", "wipe"):
        for direction in ("left", "right"):
            res = fx.apply_transitions([str(HERE / f"seg{i}.mp4") for i in range(3)],
                                       HERE / f"transition_{mode}_{direction}.mp4",
                                       mode=mode, fade_ms=300, direction=direction)
            reports[f"transition_{mode}_{direction}"] = res["plan"]
            reports[f"transition_{mode}_{direction}"]["duration"] = res["duration"]

    (HERE / "reports.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("完成，报告见 reports.json")


if __name__ == "__main__":
    main()
