import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from videocut.output.styled import burn_subtitles, read_srt
from videocut.subtitle_style import SubtitleCue, build_ass, check_layout, layout_cue, load_style, load_template, normalize_font_name, visible_count


class SubtitleStyleTests(unittest.TestCase):
    def setUp(self):
        self.vertical = load_style(720, 1280)
        self.horizontal = load_style(1280, 720)
        self.cue = SubtitleCue("7", 1234, 3001, "短句")

    def test_profiles_and_short_caption(self):
        self.assertEqual((self.vertical.max_chars, self.horizontal.max_chars), (16, 24))
        self.assertEqual((self.vertical.margin_x, self.vertical.margin_y), (44, 192))
        self.assertEqual((self.horizontal.margin_x, self.horizontal.margin_y), (103, 108))
        self.assertEqual((self.vertical.fade_in_ms, self.horizontal.chapter_badge_ms), (120, 1200))
        self.assertTrue(check_layout(self.cue, ("短句",), self.vertical)["ok"])

    def test_global_margin_override_and_orientation_override(self):
        template = load_template({"side_margin_ratio": 0.10, "landscape": {"side_margin_ratio": 0.12}})
        self.assertEqual(load_style(720, 1280, template=template).margin_x, 72)
        self.assertEqual(load_style(1280, 720, template=template).margin_x, 154)

    def test_font_name_is_validated_and_applied_to_style(self):
        # A-1：随包可命中的界面字体名解析为内部字族；requested_font 保留用户原始输入
        self.assertEqual(load_style(720, 1280, font="KaiTi").font, "霞鶩文楷")
        fancy = load_style(720, 1280, font="FancyFace")
        self.assertEqual(fancy.requested_font, "FancyFace")
        self.assertEqual(normalize_font_name("  Microsoft YaHei  "), "Microsoft YaHei")
        for bad in ("KaiTi,Red", "KaiTi\nRed", "KaiTi{}", "C:/fonts/kaiti.ttf"):
            with self.subTest(font=bad):
                with self.assertRaises(ValueError):
                    normalize_font_name(bad)

    def test_manual_text_has_no_character_or_line_limit(self):
        text = "测" * 80 + "\n" + "A" * 120 + "\n第三行\n第四行"
        cue = SubtitleCue("7", 0, 1200, text)
        ass, checks = build_ass([cue], self.vertical, manual_text=True)
        self.assertTrue(checks[0]["ok"], checks[0]["issues"])
        self.assertEqual(checks[0]["lines"], text.split("\n"))
        self.assertIn("测" * 80, ass)
        self.assertIn("Dialogue:", ass)

    def test_english_line_uses_english_character_budget(self):
        cue = SubtitleCue("e", 0, 1200, "A" * 45)
        ass, checks = build_ass([cue], self.vertical, preserve_lines=True)
        self.assertTrue(checks[0]["ok"], checks[0]["issues"])
        self.assertIn("A" * 45, ass)

        long = SubtitleCue("e", 0, 1200, "A" * 46)
        _, checks = build_ass([long], self.vertical, preserve_lines=True)
        self.assertFalse(checks[0]["ok"])
        self.assertEqual(checks[0]["issues"][0]["code"], "too_many_characters")
        self.assertEqual(checks[0]["issues"][0]["limit"], 45)

    def test_checks_boundaries_with_structured_reason(self):
        for style in (self.vertical, self.horizontal):
            accepted = check_layout(self.cue, ("测" * style.max_chars,), style)
            long = check_layout(self.cue, ("测" * (style.max_chars + 1),), style)
            three = check_layout(self.cue, ("甲", "乙", "丙"), style)
            self.assertTrue(accepted["ok"])
            self.assertEqual(long["issues"][0]["code"], "too_many_characters")
            self.assertEqual(three["issues"][0]["code"], "too_many_lines")
            self.assertEqual((long["cue_id"], long["start_ms"]), ("7", 1234))

    def test_wrap_preserves_protected_tokens_and_punctuation(self):
        text = "先确认纳斯达克交易所，再看LLM处理120毫秒的数据"
        cue = SubtitleCue("1", 0, 3000, text)
        lines = layout_cue(cue, self.vertical, protected_terms=("纳斯达克交易所",))
        self.assertEqual(len(lines), 2)
        self.assertEqual("".join(lines), text)
        for atom in ("纳斯达克交易所", "LLM", "120毫秒"):
            self.assertTrue(any(atom in line for line in lines))
        self.assertFalse(lines[1].startswith("，"))
        self.assertTrue(check_layout(cue, lines, self.vertical)["ok"])

    def test_wrap_and_accent_keep_currency_amount_whole(self):
        text = "本次上市的发行价格是每股 83 美元，市场反应值得关注。"
        cue = SubtitleCue("1", 0, 3000, text)
        lines = layout_cue(cue, self.vertical)
        self.assertEqual(len(lines), 2)
        self.assertTrue(any("83 美元" in line for line in lines))
        _, checks = build_ass([cue], self.vertical, accent_terms=("83 美元",))
        self.assertEqual(checks[0]["accent"], "83 美元")

    def test_ass_uses_exact_rows_and_centisecond_rounding(self):
        cue = SubtitleCue("x", 1234, 3001, "这是一行\n这是另一行")
        ass, report = build_ass([cue], self.vertical)
        self.assertIn("WrapStyle: 2", ass)
        self.assertIn("0:00:01.23,0:00:03.00", ass)
        self.assertIn(r"这是一行\N这是另一行", ass)
        self.assertEqual(report[0]["lines"], ["这是一行", "这是另一行"])
        self.assertEqual(visible_count(" 课，A\u0301 "), 3)

    def test_unbreakable_input_reports_failure_without_truncating(self):
        cue = SubtitleCue("x", 0, 2000, "A" * 46)
        ass, report = build_ass([cue], self.vertical)
        self.assertNotIn("Dialogue:", ass)
        self.assertEqual(report[0]["lines"], [cue.text])
        self.assertFalse(report[0]["ok"])

    def test_accent_is_one_whole_term_without_changing_layout(self):
        cue = SubtitleCue("x", 0, 2000, "ASR2 和 LLM，然后 ASR")
        ass, report = build_ass([cue], self.vertical, accent_terms=("ASR", "LLM"))
        self.assertEqual(report[0]["lines"], [cue.text])
        self.assertEqual(report[0]["accent"], "ASR")
        face_event = next(line for line in ass.splitlines() if line.startswith("Dialogue: 1"))
        self.assertTrue(face_event.endswith(r"{\1c&H96DAFF&}ASR{\1c&HEEF9FF&}"))
        self.assertEqual(face_event.count(r"\1c"), 2)

    def test_source_han_enables_bold_accent_and_separate_opening_title(self):
        style = load_style(720, 1280, font="Source Han Sans SC Medium")
        cue = SubtitleCue("1", 1234, 3001, "测试 ASR 字幕")
        ass, report = build_ass(
            [cue], style, accent_terms=("ASR",), source_han=True, opening_title=r"剪辑 {样片}",
        )
        self.assertIn(r"\fnSource Han Sans SC\b700}ASR", ass)
        self.assertIn(r"\fnSource Han Sans SC Medium\b0}", ass)
        self.assertIn(r"剪辑 \{样片\}", ass)
        self.assertIn("Dialogue: 2,0:00:00.25,0:00:03.05", ass)
        self.assertIn("Dialogue: 1,0:00:01.23,0:00:03.00", ass)
        self.assertEqual(report[0]["accent"], "ASR")

    def test_source_han_rejects_missing_assets_before_burn_in(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "Missing Source Han font"):
                burn_subtitles(root / "a.mp4", root / "a.srt", root / "b.mp4", source_han_dir=root)

    def test_opening_title_rejects_invalid_text(self):
        with self.assertRaisesRegex(ValueError, "single line"):
            build_ass([], self.vertical, source_han=True, opening_title="第一行\n第二行")
        with self.assertRaisesRegex(ValueError, "requires"):
            build_ass([], self.vertical, opening_title="剪辑")

    def test_preserved_portrait_line_at_c_max_length_passes_layout(self):
        cue = SubtitleCue("7", 0, 1200, "比如说嗯，现在最火的 AI 大模型，")
        _, checks = build_ass([cue], self.vertical, preserve_lines=True)
        self.assertEqual(checks[0]["lines"], [cue.text])
        self.assertTrue(checks[0]["ok"], checks[0]["issues"])

    def test_utf8_bom_and_exact_millisecond_timing(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "example.srt"
            path.write_text("7\n00:00:01,234 --> 00:00:03,001\n短句\n", encoding="utf-8-sig")
            self.assertEqual(read_srt(path), [self.cue])
            path.write_text("7\n00:00:03,001 --> 00:00:01,234\n短句\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ends before"):
                read_srt(path)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools are required")
    def test_burn_from_unicode_path_and_keep_existing_output_on_failure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, srt, out, report = (root / name for name in ("试验 源.mp4", "字幕.srt", "成片.mp4", "结果.json"))
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x568:r=24:d=1", "-c:v", "libx264", str(source)],
                check=True, capture_output=True,
            )
            srt.write_text("1\n00:00:00,000 --> 00:00:00,900\n静态字幕\n", encoding="utf-8")
            result = burn_subtitles(source, srt, out, report_path=report)
            self.assertTrue(result["ok"])
            self.assertTrue(result["rendered"])
            self.assertGreater(out.stat().st_size, 0)
            previous = out.read_bytes()
            srt.write_text("1\n00:00:00,000 --> 00:00:00,900\n甲\n乙\n丙\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "failed layout"):
                burn_subtitles(source, srt, out, report_path=report)
            self.assertEqual(out.read_bytes(), previous)
            failed = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(failed["failed_cues"], 1)
            self.assertFalse(failed["rendered"])


class BundledFontManifestTests(unittest.TestCase):
    """A-1：随包字体清单与界面字体名→内部字族名解析（烧录端真实换字形）。"""

    def test_manifest_files_exist_and_families_unique(self):
        from videocut.subtitle_style import bundled_fonts
        fonts = bundled_fonts()
        self.assertGreaterEqual(len(fonts), 6)
        directory = Path(__file__).resolve().parent.parent / "videocut" / "presets" / "fonts"
        seen = set()
        for entry in fonts:
            self.assertTrue((directory / entry["file"]).is_file(), entry["file"])
            self.assertTrue(entry["family"])
            self.assertTrue(entry.get("license"))
            seen.add((entry["family"], entry.get("weight")))
        self.assertEqual(len(seen), len(fonts))

    def test_common_names_resolve_to_bundled_families(self):
        from videocut.subtitle_style import resolve_bundled_font
        cases = {
            "宋体": "Source Han Serif SC", "SimSun": "Source Han Serif SC",
            "楷体": "霞鶩文楷", "STKaiti": "霞鶩文楷", "霞鹜文楷": "霞鶩文楷",
            "圆体": "猫啃珠圆体", "幼圆": "猫啃珠圆体",
            "黑体": "Source Han Sans SC", "微软雅黑": "Source Han Sans SC",
            "Microsoft YaHei": "Source Han Sans SC",
            "得意黑": "Smiley Sans", "MiSans": "MiSans",
        }
        for name, family in cases.items():
            self.assertEqual(resolve_bundled_font(name), family, name)

    def test_unknown_and_empty_pass_through(self):
        from videocut.subtitle_style import resolve_bundled_font
        self.assertEqual(resolve_bundled_font("Arial"), "Arial")
        self.assertEqual(resolve_bundled_font(""), "")
        self.assertIsNone(resolve_bundled_font(None) or None)
        with self.assertRaises(ValueError):
            resolve_bundled_font("C:/fonts/x.ttf")

    def test_load_style_uses_resolved_family(self):
        style = load_style(960, 544, font="宋体")
        self.assertEqual(style.font, "Source Han Serif SC")
        ass, _ = build_ass([SubtitleCue("1", 0, 900, "测试")], style)
        self.assertIn("Style: RoleA,Source Han Serif SC,", ass)

