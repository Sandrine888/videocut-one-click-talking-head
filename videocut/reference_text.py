"""Reference-script loading and pronunciation-first display reconciliation.

The uploaded script is a hint, not a replacement for the voice.  Alignment is
done on toneless Chinese syllables (and case-insensitive Latin letters).  A
run of at least two matching syllables uses the script's spelling; all other
text—insertions, deletions and different pronunciations—stays with the voice
recognition result.  No timing or character count is changed by this module.
"""

from __future__ import annotations

import codecs
import hashlib
import re
import unicodedata
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import NamedTuple

MAX_REFERENCE_CHARS = 50000
MAX_REFERENCE_BYTES = 2 * 1024 * 1024
REFERENCE_SUFFIXES = {".txt", ".md", ".srt", ".vtt"}

_SRT_TIME = re.compile(
    r"^\s*(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{3}\s*-->\s*"
    r"(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{3}(?:\s+.*)?$"
)
_TIMECODE_IN_TEXT = re.compile(r"(?:\d{1,2}:)?\d{2}:\d{2}[,.]\d{3}\s*-->")
_TAG = re.compile(r"<[^>]+>")
_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


class ReferenceContent(NamedTuple):
    index: int
    char: str
    key: str


def sanitize_reference_name(name, default="参考文稿.txt"):
    """Keep a display name only, never a client filesystem path."""
    raw = str(name or "").replace("\\", "/").split("/")[-1].strip()
    raw = "".join(ch for ch in raw if ch >= " " and ch != "\x7f")
    return (raw[:200] or default)


def decode_reference_bytes(data):
    """Decode a Chinese text attachment without assuming UTF-8."""
    data = bytes(data or b"")
    if not data:
        raise ValueError("参考文稿为空。")
    if len(data) > MAX_REFERENCE_BYTES:
        raise ValueError("参考文稿文件不能超过 2 MB。")
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig")
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16")
    if b"\x00" in data[:512]:
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("参考文稿编码无法识别，请另存为 UTF-8 或 GB18030 后重试。")


def clean_reference_text(text):
    """Normalize line endings, strip SRT/VTT furniture and control chars."""
    text = str(text or "")
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        ch for ch in text
        if ch in "\n\t" or (ord(ch) >= 32 and ch != "\x7f")
    )
    subtitle_like = (
        bool(_TIMECODE_IN_TEXT.search(text))
        or text.lstrip().startswith("WEBVTT")
    )
    if subtitle_like:
        lines = []
        for line in text.splitlines():
            stripped = _TAG.sub("", line).strip()
            if not stripped:
                continue
            if stripped.upper().startswith(("WEBVTT", "NOTE", "STYLE")):
                continue
            if _SRT_TIME.match(stripped):
                continue
            if stripped.isdigit():
                continue
            lines.append(stripped)
        text = "\n".join(lines)
    text = _ZERO_WIDTH.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ValueError("参考文稿没有可用文字。")
    if len(text) > MAX_REFERENCE_CHARS:
        raise ValueError(f"参考文稿过长，最多 {MAX_REFERENCE_CHARS} 字。")
    return text


def read_reference_file(path, name=None):
    """Load, decode and clean a local reference text file."""
    path = Path(path)
    if not path.is_file():
        raise ValueError("找不到参考文稿文件。")
    data = path.read_bytes()
    text = clean_reference_text(decode_reference_bytes(data))
    return dict(
        text=text,
        name=sanitize_reference_name(name or path.name),
        chars=len(text),
        digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def load_reference_bytes(data, name):
    """Load a web/API attachment and return its cleaned text and metadata."""
    text = clean_reference_text(decode_reference_bytes(data))
    return dict(
        text=text,
        name=sanitize_reference_name(name),
        chars=len(text),
        digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _particle_positions(text):
    """Indices where jieba tags 的/地/得 as particles (pronounced de)."""
    try:
        import jieba
        import jieba.posseg as posseg
        jieba.setLogLevel(60)
        positions = set()
        offset = 0
        for token in posseg.cut(text, HMM=True):
            if token.flag in {"uj", "uv", "ud"} and token.word in {"的", "地", "得"}:
                positions.add(offset)
            offset += len(token.word)
        return positions if offset == len(text) else set()
    except Exception:
        return set()


def _content_units(text):
    """Return non-punctuation characters with toneless, script-safe keys."""
    particles = _particle_positions(text)
    try:
        from pypinyin import Style, lazy_pinyin
        syllables = lazy_pinyin(
            text, style=Style.NORMAL, errors=lambda chars: list(chars))
        if len(syllables) != len(text):
            syllables = []
            for char in text:
                if not _HAN.match(char):
                    syllables.append(char)
                    continue
                try:
                    syllables.append(lazy_pinyin(char, style=Style.NORMAL)[0])
                except Exception:
                    syllables.append(char)
    except Exception:
        syllables = list(text)
    units = []
    for index, (char, syllable) in enumerate(zip(text, syllables)):
        if index in particles:
            syllable = "de"
        if _HAN.match(char):
            key = "h:" + str(syllable).lower()
        elif char.isalnum():
            key = "a:" + unicodedata.normalize("NFKC", char).lower()
        else:
            continue
        units.append(ReferenceContent(index, char, key))
    return units


def _opcodes(ref_keys, asr_keys):
    """Optimal edit opcodes, fast paths first; returns (code, r0, r1, a0, a1)."""
    try:
        from rapidfuzz.distance import Levenshtein
        return [
            (op.tag, op.src_start, op.src_end, op.dest_start, op.dest_end)
            for op in Levenshtein.opcodes(ref_keys, asr_keys)
        ], "rapidfuzz"
    except Exception:
        matcher = SequenceMatcher(None, ref_keys, asr_keys, autojunk=False)
        operations = []
        ref_pos = asr_pos = 0
        for block in matcher.get_matching_blocks():
            if not block.size:
                break
            if ref_pos < block.a or asr_pos < block.b:
                if ref_pos < block.a and asr_pos < block.b:
                    tag = "replace"
                elif asr_pos < block.b:
                    tag = "insert"
                else:
                    tag = "delete"
                operations.append((tag, ref_pos, block.a, asr_pos, block.b))
            operations.append(("equal", block.a, block.a + block.size,
                               block.b, block.b + block.size))
            ref_pos = block.a + block.size
            asr_pos = block.b + block.size
        if ref_pos < len(ref_keys) or asr_pos < len(asr_keys):
            if ref_pos < len(ref_keys) and asr_pos < len(asr_keys):
                tag = "replace"
            elif asr_pos < len(asr_keys):
                tag = "insert"
            else:
                tag = "delete"
            operations.append((tag, ref_pos, len(ref_keys), asr_pos, len(asr_keys)))
        return operations, "difflib"


def apply_reference_text(chars, reference_text, *, max_differences=400, name=""):
    """Correct pronunciation-equal display spans; leave all else to the voice.

    Returns the new character list and an auditable alignment report.  The
    report's ``voice_differences`` are exactly the spans whose pronunciation,
    presence or order differs from the script; those spans are not changed.
    """
    chars = list(chars or [])
    ref_units = _content_units(str(reference_text or ""))
    asr_units = _content_units("".join(char.char for char in chars))
    report = dict(
        schema_version=1,
        reference_name=sanitize_reference_name(name) if name else "",
        reference_chars=len(ref_units),
        asr_chars=len(asr_units),
        matched_reference_chars=0,
        matched_asr_chars=0,
        matched_ratio=0.0,
        homophone_corrections=[],
        voice_differences=[],
        differences_truncated=False,
        skipped_single_character_matches=[],
        skipped_single_character_matches_truncated=False,
        counts=dict(
            homophone_corrections=0,
            homophone_chars=0,
            voice_differences=0,
            voice_only=0,
            text_only=0,
            different=0,
            skipped_single_character_matches=0,
        ),
        aligner="",
        note=("先按人声识别；只有不少于连续两个音节的同音对齐片段采用参考文稿写法。"
              "文稿多字、少字、换词或读音不同之处均保留人声识别结果，且不改变时间轴。"),
    )
    if not ref_units or not asr_units:
        return chars, report

    ref_keys = [unit.key for unit in ref_units]
    asr_keys = [unit.key for unit in asr_units]
    operations, aligner = _opcodes(ref_keys, asr_keys)
    report["aligner"] = aligner
    matched = sum(
        ref_end - ref_start
        for code, ref_start, ref_end, _asr_start, _asr_end in operations
        if code == "equal"
    )
    report["matched_reference_chars"] = matched
    report["matched_asr_chars"] = matched
    report["matched_ratio"] = round(matched / max(1, len(asr_units)), 4)

    output = list(chars)
    corrections = []
    skipped = []
    skipped_total = 0
    changed_chars = 0
    for code, ref_start, ref_end, asr_start, asr_end in operations:
        if code != "equal":
            continue
        length = ref_end - ref_start
        if length < 2:
            if length == 1 and ref_units[ref_start].char != asr_units[asr_start].char:
                ref_unit = ref_units[ref_start]
                asr_unit = asr_units[asr_start]
                skipped_total += 1
                if len(skipped) < max_differences:
                    skipped.append(dict(
                        reference=ref_unit.char,
                        voice=asr_unit.char,
                        char_from=asr_unit.index,
                        char_to=asr_unit.index + 1,
                        start=round(float(chars[asr_unit.index].start), 3),
                        end=round(float(chars[asr_unit.index].end), 3),
                    ))
            continue
        cursor = 0
        while cursor < length:
            if ref_units[ref_start + cursor].char == asr_units[asr_start + cursor].char:
                cursor += 1
                continue
            group_start = cursor
            cursor += 1
            while cursor < length and (
                ref_units[ref_start + cursor].char != asr_units[asr_start + cursor].char
                and asr_units[asr_start + cursor].index
                == asr_units[asr_start + cursor - 1].index + 1
                and ref_units[ref_start + cursor].index
                == ref_units[ref_start + cursor - 1].index + 1
            ):
                cursor += 1
            group_end = cursor
            ref_group = ref_units[ref_start + group_start:ref_start + group_end]
            asr_group = asr_units[asr_start + group_start:asr_start + group_end]
            before = "".join(unit.char for unit in asr_group)
            after = "".join(unit.char for unit in ref_group)
            corrections.append(dict(
                before=before,
                after=after,
                char_from=asr_group[0].index,
                char_to=asr_group[-1].index + 1,
                start=round(float(chars[asr_group[0].index].start), 3),
                end=round(float(chars[asr_group[-1].index].end), 3),
                reason="参考文稿同音校写；仅改显示字，原始转写/时间轴不变",
            ))
            for offset, (ref_unit, asr_unit) in enumerate(zip(ref_group, asr_group)):
                output[asr_unit.index] = replace(output[asr_unit.index], char=ref_unit.char)
                changed_chars += 1

    differences = []
    for code, ref_start, ref_end, asr_start, asr_end in operations:
        if code == "equal":
            continue
        ref_text = "".join(unit.char for unit in ref_units[ref_start:ref_end])
        voice_text = "".join(unit.char for unit in asr_units[asr_start:asr_end])
        if not ref_text and not voice_text:
            continue
        if voice_text and ref_text:
            kind = "different"
        elif voice_text:
            kind = "voice_only"
        else:
            kind = "text_only"
        if voice_text:
            start = round(float(chars[asr_units[asr_start].index].start), 3)
            end = round(float(chars[asr_units[asr_end - 1].index].end), 3)
        else:
            # A script-only fragment has no audio interval; locate it between
            # the surrounding voice characters rather than inventing duration.
            boundary = asr_start
            previous = asr_units[boundary - 1] if boundary > 0 else None
            following = asr_units[boundary] if boundary < len(asr_units) else None
            start = round(float(chars[previous.index].end), 3) if previous else 0.0
            end = round(float(chars[following.index].start), 3) if following else start
            if end < start:
                end = start
        differences.append(dict(
            kind=kind,
            reference=ref_text,
            voice=voice_text,
            start=start,
            end=end,
        ))

    report["homophone_corrections"] = corrections
    report["skipped_single_character_matches"] = skipped
    report["skipped_single_character_matches_truncated"] = skipped_total > len(skipped)
    report["voice_differences"] = differences[:max_differences]
    report["differences_truncated"] = len(differences) > max_differences
    counts = report["counts"]
    counts["homophone_corrections"] = len(corrections)
    counts["homophone_chars"] = changed_chars
    counts["voice_differences"] = len(differences)
    counts["voice_only"] = sum(1 for item in differences if item["kind"] == "voice_only")
    counts["text_only"] = sum(1 for item in differences if item["kind"] == "text_only")
    counts["different"] = sum(1 for item in differences if item["kind"] == "different")
    counts["skipped_single_character_matches"] = skipped_total
    return output, report
