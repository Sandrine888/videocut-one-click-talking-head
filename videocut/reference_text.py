"""Reference-script loading (Word/PDF/text) and pronunciation-first reconciliation.

The uploaded script is a hint, not a replacement for the voice.  Word, PDF,
RTF, ODT, PPTX, XLSX, HTML, images and plain-text documents are first reduced
to text (scanned PDFs and images use local RapidOCR).  Alignment is then done
on toneless Chinese syllables (and case-insensitive Latin letters).  A run of
at least two matching syllables uses the script's spelling; all other
text—insertions, deletions and different pronunciations—stays with the voice
recognition result.  No timing or character count is changed by this module.
"""

from __future__ import annotations

import codecs
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
import zipfile
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from xml.etree.ElementTree import ParseError, fromstring

MAX_REFERENCE_CHARS = 50000
MAX_REFERENCE_BYTES = 20 * 1024 * 1024

_TEXT_SUFFIXES = {
    ".txt", ".text", ".md", ".markdown", ".srt", ".vtt", ".csv", ".tsv",
    ".json", ".xml", ".yaml", ".yml", ".log", ".ini", ".conf",
}
_HTML_SUFFIXES = {".html", ".htm", ".xhtml"}
_WORD_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm"}
_WORD_LEGACY_SUFFIXES = {".doc", ".dot", ".wps", ".wpt"}
_PDF_SUFFIXES = {".pdf"}
_PPTX_SUFFIXES = {".pptx", ".pptm"}
_XLSX_SUFFIXES = {".xlsx", ".xlsm"}
_ODT_SUFFIXES = {".odt", ".ott"}
_RTF_SUFFIXES = {".rtf"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
_OTHER_LEGACY_OFFICE = {".xls", ".xlt", ".et", ".ppt", ".pps", ".pot", ".dps",
                        ".pages", ".numbers", ".key"}
REFERENCE_SUFFIXES = (
    _TEXT_SUFFIXES | _HTML_SUFFIXES | _WORD_SUFFIXES | _WORD_LEGACY_SUFFIXES
    | _PDF_SUFFIXES | _PPTX_SUFFIXES | _XLSX_SUFFIXES | _ODT_SUFFIXES
    | _RTF_SUFFIXES | _IMAGE_SUFFIXES | _OTHER_LEGACY_OFFICE
)
_OCR_LOCK = threading.Lock()
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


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
        raise ValueError("参考文稿文件不能超过 20 MB。")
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
        source_lines = text.splitlines()
        skip_block = False
        for index, line in enumerate(source_lines):
            stripped = _TAG.sub("", line).strip()
            if not stripped:
                skip_block = False
                continue
            if skip_block:
                continue
            if re.match(r"^(NOTE|STYLE|REGION)(?:\s|$)", stripped, flags=re.I):
                skip_block = True
                continue
            if stripped.upper().startswith("WEBVTT"):
                continue
            if _SRT_TIME.match(stripped):
                continue
            if stripped.isdigit() and index + 1 < len(source_lines) and _SRT_TIME.match(source_lines[index + 1].strip()):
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


def _meaningful_chars(text):
    return sum(1 for char in text if _HAN.match(char) or char.isalnum())


def _looks_like_text(text):
    sample = text[:12000]
    if not sample:
        return False
    if any((ord(char) < 32 and char not in "\n\r\t") or char == "\x7f"
           for char in sample):
        return False
    printable = sum(1 for char in sample
                    if char in "\n\r\t" or char.isprintable())
    return printable / len(sample) >= 0.92


def _looks_like_html(text):
    return bool(re.match(
        r"\s*<(?:!doctype\s+html|html|head|body|p|div|table|h[1-6])\b",
        text[:4000], re.I))


def _decode_text_or_none(data):
    try:
        return decode_reference_bytes(data)
    except (ValueError, UnicodeError):
        return None


def _zip_document_kind(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "content.xml" in names and "META-INF/manifest.xml" in names:
                return "odt"
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return None
    return None


def _image_magic(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"BM"):
        return "bmp"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _magic_kind(data):
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.lstrip().startswith(b"{\\rtf"):
        return "rtf"
    if data.startswith(_OLE_MAGIC):
        return "ole"
    if data[:2] == b"PK":
        return _zip_document_kind(data) or "zip"
    if _image_magic(data):
        return "image"
    return None


def _suffix_kind(suffix):
    if suffix in _PDF_SUFFIXES:
        return "pdf"
    if suffix in _RTF_SUFFIXES:
        return "rtf"
    if suffix in _WORD_SUFFIXES:
        return "docx"
    if suffix in _PPTX_SUFFIXES:
        return "pptx"
    if suffix in _XLSX_SUFFIXES:
        return "xlsx"
    if suffix in _ODT_SUFFIXES:
        return "odt"
    if suffix in _IMAGE_SUFFIXES:
        return "image"
    if suffix in _WORD_LEGACY_SUFFIXES or suffix in _OTHER_LEGACY_OFFICE:
        return "legacy"
    if suffix in _HTML_SUFFIXES:
        return "html"
    return None


class _HTMLTextParser(HTMLParser):
    _BLOCK = {
        "p", "div", "br", "li", "tr", "td", "th", "table", "ul", "ol",
        "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
        "header", "footer", "blockquote", "pre", "hr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
            return
        if not self.hidden and tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.hidden = max(0, self.hidden - 1)
            return
        if not self.hidden and tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _extract_html_text(text):
    parser = _HTMLTextParser()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts)


def _extract_rtf_text(data):
    try:
        from striprtf.striprtf import rtf_to_text
    except ImportError as exc:
        raise ValueError("RTF 解析依赖 striprtf 未安装，请重新安装项目依赖。") from exc
    try:
        return rtf_to_text(data.decode("latin-1"), errors="ignore")
    except Exception as exc:
        raise ValueError("RTF 文档无法读取。") from exc


def _extract_docx_text(data):
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise ValueError("Word 文档解析依赖 python-docx 未安装，请重新安装项目依赖。") from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("Word 文档无法读取，可能已加密或损坏。") from exc
    parts = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            parts.append(Paragraph(child, document).text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            for row in table.rows:
                parts.append("\t".join(
                    cell.text.replace("\n", " ").strip() for cell in row.cells))
    parts.extend(_docx_textbox_texts(data))
    return "\n".join(parts)


def _docx_textbox_texts(data):
    """Read text boxes that python-docx does not expose.

    Word stores the same text box once in mc:Choice and once in mc:Fallback;
    skip the fallback and nested boxes so the script text is not duplicated.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            root = fromstring(archive.read("word/document.xml"))
    except (KeyError, zipfile.BadZipFile, ParseError, OSError):
        return []
    parent = {child: node for node in root.iter() for child in node}
    parts = []
    for box in root.iter(_W + "txbxContent"):
        ancestor = box
        skip = False
        while ancestor in parent:
            ancestor = parent[ancestor]
            if ancestor.tag == _MC + "Fallback" or ancestor.tag == _W + "txbxContent":
                skip = True
                break
        if skip:
            continue
        chunks = []

        def walk(element):
            if element.tag == _MC + "Fallback":
                return
            if element.tag == _W + "t":
                chunks.append(element.text or "")
            elif element.tag == _W + "tab":
                chunks.append("\t")
            elif element.tag in {_W + "br", _W + "cr"}:
                chunks.append("\n")
            for child in element:
                walk(child)
            if element.tag == _W + "p":
                chunks.append("\n")

        walk(box)
        value = "".join(chunks).strip()
        if value:
            parts.append(value)
    return parts


@lru_cache(maxsize=1)
def _ocr_engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise ValueError(
            "扫描文字识别依赖 rapidocr_onnxruntime 未安装，请重新安装项目依赖。") from exc
    return RapidOCR()


def _ocr_image(image):
    engine = _ocr_engine()
    with _OCR_LOCK:
        result, _elapsed = engine(image)
    if not result:
        return ""
    lines = []
    for item in result:
        try:
            box = item[0]
            text = str(item[1]).strip()
            score = float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not text or score < 0.5:
            continue
        try:
            key = (min(point[1] for point in box), min(point[0] for point in box))
        except (TypeError, ValueError, IndexError):
            key = (0, 0)
        lines.append((key, text))
    lines.sort(key=lambda row: row[0])
    return "\n".join(text for _key, text in lines)


def _ocr_pdf_pages(data, indexes=None):
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ValueError(
            "PDF 渲染依赖 pypdfium2 未安装，请重新安装项目依赖。") from exc
    try:
        document = pdfium.PdfDocument(data)
    except Exception as exc:
        raise ValueError("PDF 无法渲染为图片，可能已加密或损坏。") from exc
    try:
        if indexes is None:
            indexes = range(len(document))
        pages = []
        for index in indexes:
            page = document[index]
            bitmap = page.render(scale=2.0)
            pages.append(_ocr_image(bitmap.to_pil()))
        return pages
    finally:
        document.close()


def _extract_image_text(data):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("图片解析依赖 Pillow 未安装，请重新安装项目依赖。") from exc
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:
        raise ValueError("图片无法读取，可能已损坏。") from exc
    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.split()[-1])
        image = background
    elif image.mode not in {"RGB", "L"}:
        image = image.convert("RGB")
    text = _ocr_image(image)
    if not _meaningful_chars(text):
        raise ValueError("图片中没有识别到可用文字。")
    return text, "image-ocr"


def _extract_pdf_text(data):
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF 解析依赖 pypdf 未安装，请重新安装项目依赖。") from exc
    page_texts = []
    reader_error = ""
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception as exc:
                raise ValueError("PDF 已加密，无法读取。") from exc
        for page in reader.pages:
            try:
                page_texts.append(page.extract_text() or "")
            except Exception as exc:
                reader_error = str(exc)
                page_texts.append("")
    except ValueError:
        raise
    except Exception as exc:
        reader_error = str(exc)
        page_texts = []
    ocr_error = ""
    used_ocr = False
    low_pages = [index for index, value in enumerate(page_texts)
                 if _meaningful_chars(value) < 10]
    if low_pages:
        try:
            for index, ocr_text in zip(low_pages,
                                       _ocr_pdf_pages(data, low_pages)):
                if _meaningful_chars(ocr_text) > _meaningful_chars(page_texts[index]):
                    page_texts[index] = ocr_text
                    used_ocr = True
        except Exception as exc:
            ocr_error = str(exc)
    if not page_texts:
        try:
            texts = _ocr_pdf_pages(data)
            if texts:
                page_texts = texts
                used_ocr = any(_meaningful_chars(value) for value in texts)
        except Exception as exc:
            ocr_error = ocr_error or str(exc)
    text = "\n".join(page_texts)
    if _meaningful_chars(text):
        return text, ("pdf-ocr" if used_ocr else "pdf")
    detail = "；".join(value for value in (reader_error, ocr_error) if value)
    raise ValueError(
        "PDF 没有可提取的文字；可能是扫描版且 OCR 未识别到内容"
        "（也可能是加密或损坏文档）。" + (("；" + detail) if detail else ""))


def _extract_odt_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            root = fromstring(archive.read("content.xml"))
    except (KeyError, zipfile.BadZipFile, ParseError, OSError) as exc:
        raise ValueError("ODT 文档无法读取。") from exc
    parts = []

    def walk(element):
        local = element.tag.rsplit("}", 1)[-1]
        if local in {"annotation", "annotation-end"}:
            return
        if local == "tab":
            parts.append("\t")
        elif local in {"line-break", "br"}:
            parts.append("\n")
        if element.text:
            parts.append(element.text)
        for child in element:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if local in {"p", "h"}:
            parts.append("\n")

    walk(root)
    return "".join(parts)


def _extract_pptx_text(data):
    try:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
    except ImportError as exc:
        raise ValueError("PPTX 解析依赖 python-pptx 未安装，请重新安装项目依赖。") from exc
    try:
        presentation = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("PPTX 文档无法读取，可能已加密或损坏。") from exc

    def shape_texts(shapes):
        for shape in shapes:
            if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.GROUP:
                yield from shape_texts(shape.shapes)
                continue
            if getattr(shape, "has_text_frame", False):
                value = shape.text_frame.text.strip()
                if value:
                    yield value
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    yield "\t".join(cell.text.strip() for cell in row.cells)

    parts = []
    for slide in presentation.slides:
        slide_parts = list(shape_texts(slide.shapes))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                slide_parts.append(notes)
        if slide_parts:
            parts.append("\n".join(slide_parts))
    return "\n".join(parts)


def _extract_xlsx_text(data):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("XLSX 解析依赖 openpyxl 未安装，请重新安装项目依赖。") from exc
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("XLSX 文档无法读取，可能已加密或损坏。") from exc
    parts = []
    try:
        for worksheet in workbook.worksheets:
            for row in worksheet.iter_rows(values_only=True):
                values = [str(value).strip() for value in row
                          if value is not None and str(value).strip()]
                if values:
                    parts.append("\t".join(values))
    finally:
        workbook.close()
    return "\n".join(parts)


@lru_cache(maxsize=1)
def _word_available():
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application")
        winreg.CloseKey(key)
        return True
    except OSError:
        return False


def _powershell_executable():
    return shutil.which("powershell.exe") or shutil.which("powershell")


def _word_automation_pids():
    """Return hidden Word automation instances, excluding the user's normal Word."""
    powershell = _powershell_executable()
    if sys.platform != "win32" or not powershell:
        return set()
    command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "Get-CimInstance Win32_Process -Filter \"Name='WINWORD.EXE'\" | "
        "Where-Object { $_.CommandLine -match '/Automation' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-Command", command],
            capture_output=True, timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        return set()
    pids = set()
    for token in result.stdout.decode("utf-8", errors="ignore").split():
        if token.isdigit():
            pids.add(int(token))
    return pids


def _stop_new_word_automations(before):
    if sys.platform != "win32":
        return
    for pid in sorted(_word_automation_pids() - set(before)):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, timeout=15)
        except (subprocess.TimeoutExpired, OSError):
            pass


def _extract_with_word(data, suffix, timeout=60):
    if sys.platform != "win32" or not _word_available():
        raise ValueError("本机未安装可用的 Microsoft Word，无法转换旧版 Word 文档。")
    powershell = _powershell_executable()
    if not powershell:
        raise ValueError("找不到 Windows PowerShell，无法通过 Word 转换文档。")
    suffix = suffix if suffix.startswith(".") else ("." + suffix if suffix else ".doc")
    with tempfile.TemporaryDirectory(prefix="videocut_ref_") as tmp:
        directory = Path(tmp)
        source = directory / ("source" + suffix)
        target = directory / "converted.txt"
        source.write_bytes(data)
        script = directory / "convert.ps1"
        script.write_text(
            "$ErrorActionPreference = 'Stop'\n"
            "$word = $null\n"
            "$doc = $null\n"
            "$code = 0\n"
            "try {\n"
            "  $word = New-Object -ComObject Word.Application\n"
            "  $word.Visible = $false\n"
            "  $word.DisplayAlerts = 0\n"
            "  try { $word.AutomationSecurity = 3 } catch {}\n"
            "  try { $word.Options.ConfirmConversions = $false } catch {}\n"
            "  $doc = $word.Documents.Open($env:VIDEOCUT_REF_SOURCE)\n"
            "  $doc.SaveAs2($env:VIDEOCUT_REF_TARGET, 7)\n"
            "  $doc.Close($false)\n"
            "  $doc = $null\n"
            "} catch {\n"
            "  $code = 1\n"
            "  [Console]::Error.WriteLine($_.Exception.Message)\n"
            "} finally {\n"
            "  if ($doc) { try { $doc.Close($false) } catch {} }\n"
            "  if ($word) { try { $word.Quit() } catch {} }\n"
            "}\n"
            "exit $code\n",
            encoding="ascii",
        )
        env = dict(os.environ,
                   VIDEOCUT_REF_SOURCE=str(source),
                   VIDEOCUT_REF_TARGET=str(target))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        before = _word_automation_pids()
        try:
            try:
                process = subprocess.run(
                    [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", str(script)],
                    capture_output=True, timeout=timeout, env=env, creationflags=flags)
            except subprocess.TimeoutExpired as exc:
                raise ValueError(
                    f"Microsoft Word 转换超时（{timeout} 秒），请稍后重试或另存为 docx/pdf/txt。"
                ) from exc
            if not target.is_file() or not target.stat().st_size:
                detail = process.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError("Microsoft Word 转换失败。" + (detail[-240:] if detail else ""))
            return decode_reference_bytes(target.read_bytes())
        finally:
            _stop_new_word_automations(before)


@lru_cache(maxsize=1)
def _libreoffice_path():
    candidates = [shutil.which("soffice"), shutil.which("libreoffice")]
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_name)
        if base:
            candidates.extend([
                str(Path(base) / "LibreOffice" / "program" / "soffice.exe"),
                str(Path(base) / "LibreOffice" / "program" / "soffice.com"),
            ])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return ""


def _extract_with_libreoffice(data, suffix):
    executable = _libreoffice_path()
    if not executable:
        raise ValueError("本机未安装 LibreOffice，无法转换该文档格式。")
    safe_suffix = suffix if suffix.startswith(".") else ("." + suffix if suffix else ".bin")
    with tempfile.TemporaryDirectory(prefix="videocut_ref_lo_") as tmp:
        directory = Path(tmp)
        source = directory / ("source" + safe_suffix)
        source.write_bytes(data)
        profile = directory / "profile"
        profile.mkdir()
        common = [
            executable, "--headless", "--nologo", "--nodefault",
            "--nolockcheck", "--nofirststartwizard",
            "-env:UserInstallation=" + profile.resolve().as_uri(),
            "--outdir", str(directory),
        ]
        attempts = [
            common + ["--convert-to", "txt:Text (encoded):UTF8", str(source)],
            common + ["--convert-to", "txt", str(source)],
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        detail = ""
        for command in attempts:
            try:
                process = subprocess.run(
                    command, capture_output=True, timeout=120,
                    creationflags=flags)
            except subprocess.TimeoutExpired as exc:
                detail = "转换超时"
                continue
            output = directory / (source.stem + ".txt")
            if output.is_file() and output.stat().st_size:
                return decode_reference_bytes(output.read_bytes())
            detail = process.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError("LibreOffice 转换失败。" + (detail[-240:] if detail else ""))


def _extract_with_antiword(data):
    executable = shutil.which("antiword")
    if not executable:
        raise ValueError("本机未安装 antiword。")
    with tempfile.TemporaryDirectory(prefix="videocut_ref_aw_") as tmp:
        source = Path(tmp) / "source.doc"
        source.write_bytes(data)
        process = subprocess.run(
            [executable, str(source)], capture_output=True, timeout=60)
    if process.returncode != 0 or not process.stdout:
        raise ValueError("antiword 转换失败。")
    return decode_reference_bytes(process.stdout)


def _extract_legacy_office(data, suffix):
    word_like = suffix in _WORD_LEGACY_SUFFIXES or suffix not in (
        _OTHER_LEGACY_OFFICE | _PDF_SUFFIXES | _RTF_SUFFIXES | _PPTX_SUFFIXES
        | _XLSX_SUFFIXES | _ODT_SUFFIXES | _HTML_SUFFIXES | _TEXT_SUFFIXES
        | _IMAGE_SUFFIXES
    )
    errors = []
    if word_like and _word_available():
        try:
            return _extract_with_word(data, suffix), "word"
        except Exception as exc:
            errors.append(str(exc))
    if suffix in (".doc", ".dot"):
        try:
            return _extract_with_antiword(data), "antiword"
        except Exception as exc:
            errors.append(str(exc))
    if _libreoffice_path():
        try:
            return _extract_with_libreoffice(data, suffix), "libreoffice"
        except Exception as exc:
            errors.append(str(exc))
    detail = ("；" + "；".join(errors[-2:])) if errors else ""
    raise ValueError(
        "旧版/其他格式需要本机 Microsoft Word 或 LibreOffice 转换。"
        "请安装其中一个，或另存为 docx/pdf/txt。" + detail)


def _extract_document_by_kind(data, kind, suffix):
    if kind == "pdf":
        return _extract_pdf_text(data)
    if kind == "rtf":
        return _extract_rtf_text(data), "rtf"
    if kind == "docx":
        return _extract_docx_text(data), "docx"
    if kind == "pptx":
        return _extract_pptx_text(data), "pptx"
    if kind == "xlsx":
        return _extract_xlsx_text(data), "xlsx"
    if kind == "odt":
        return _extract_odt_text(data), "odt"
    if kind == "image":
        return _extract_image_text(data)
    if kind == "html":
        decoded = _decode_text_or_none(data)
        if decoded is None:
            raise ValueError("HTML 文档编码无法识别。")
        return _extract_html_text(decoded), "html"
    if kind in {"legacy", "ole", "zip"}:
        return _extract_legacy_office(data, suffix)
    raise ValueError("无法识别参考文稿的文件格式。")


def extract_reference_text(data, name):
    """Extract text from an uploaded reference document and return (text, format)."""
    data = bytes(data or b"")
    if not data:
        raise ValueError("参考文稿为空。")
    if len(data) > MAX_REFERENCE_BYTES:
        raise ValueError("参考文稿文件不能超过 20 MB。")
    suffix = Path(sanitize_reference_name(name)).suffix.lower()
    kind = _magic_kind(data)
    if kind:
        if kind == "zip" and suffix in (_WORD_LEGACY_SUFFIXES | _OTHER_LEGACY_OFFICE):
            return _extract_legacy_office(data, suffix)
        text, used = _extract_document_by_kind(data, kind, suffix)
        if _meaningful_chars(text):
            return text, used
        raise ValueError("文档中没有可提取的文字。")
    decoded = _decode_text_or_none(data)
    if decoded is not None and _looks_like_text(decoded):
        if suffix in _HTML_SUFFIXES or _looks_like_html(decoded):
            text = _extract_html_text(decoded)
            if _meaningful_chars(text):
                return text, "html"
        return decoded, "text"
    suffix_kind = _suffix_kind(suffix)
    if suffix_kind:
        return _extract_document_by_kind(data, suffix_kind, suffix)
    raise ValueError(
        "无法从该文件提取文字。支持 Word、PDF、图片（PNG/JPG等）、RTF、ODT、"
        "PPTX、XLSX、HTML 和常见文本；旧版 .doc/.wps/.xls/.ppt 需要本机 Word 或 "
        "LibreOffice。")


def read_reference_file(path, name=None):
    """Load a local reference document and return cleaned text and metadata."""
    path = Path(path)
    if not path.is_file():
        raise ValueError("找不到参考文稿文件。")
    if path.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("参考文稿文件不能超过 20 MB。")
    data = path.read_bytes()
    extracted, used_format = extract_reference_text(data, name or path.name)
    text = clean_reference_text(extracted)
    return dict(
        text=text,
        name=sanitize_reference_name(name or path.name),
        chars=len(text),
        digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        format=used_format,
    )


def load_reference_bytes(data, name):
    """Load a web/API attachment and return cleaned text and metadata."""
    extracted, used_format = extract_reference_text(data, name)
    text = clean_reference_text(extracted)
    return dict(
        text=text,
        name=sanitize_reference_name(name),
        chars=len(text),
        digest=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        format=used_format,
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
    tone_differences = []
    def tones(text):
        from pypinyin import Style, lazy_pinyin
        return tuple(lazy_pinyin(text, style=Style.TONE3, errors=lambda value: list(value)))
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
            # Toneless matching is useful for ASR names, but 买/卖 and other
            # ordinary tone contrasts can reverse meaning. Do not let a script
            # silently overrule them without direct name/product context.
            voice_text = "".join(char.char for char in chars)
            left = voice_text[max(0, asr_group[0].index - 12):asr_group[0].index]
            right = voice_text[asr_group[-1].index + 1:asr_group[-1].index + 13]
            naming = len(before) >= 2 and (left.endswith(("使用", "打开", "下载", "启动", "安装", "叫做", "名为")) or right.startswith(("剪辑", "软件", "工具", "平台", "客户端", "版本")))
            particles = all(a.char in "的地得" and b.char in "的地得" for a, b in zip(asr_group, ref_group))
            if all(_HAN.fullmatch(ch) for ch in before + after) and not particles and not naming and tones(before) != tones(after):
                tone_differences.append(dict(kind="different", reference=after, voice=before,
                    start=round(float(chars[asr_group[0].index].start), 3),
                    end=round(float(chars[asr_group[-1].index].end), 3),
                    reason="声调不同，保留原声识别文字供复核", requires_review=True))
                continue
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

    differences = list(tone_differences)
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
