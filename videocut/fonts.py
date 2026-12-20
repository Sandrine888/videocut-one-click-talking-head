"""Local commercial-font library management and metadata.

The library is intentionally kept outside the source tree for the "项目文件"
source layout so the user can replace a 650 MB font pack without making the
Git working tree enormous.  The package license/source files are extracted
alongside the fonts and every family records its local license files.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import threading
import zipfile

from .runtime import application_root

SCHEMA_VERSION = 1
LIBRARY_NAME = "字体素材库"
MANIFEST_NAME = "font_manifest.json"
ARCHIVE_NAME = "商用字体素材包2026.zip"
FONT_SUFFIXES = {".ttf", ".otf", ".ttc", ".otc"}
_IMPORT_LOCK = threading.Lock()
_CJK_SAMPLE = "实践队走访了社区随后整理访谈记录"


def font_library_root():
    """New commercial-font asset directory beside the project or source tree."""
    configured = os.environ.get("VIDEOCUT_FONT_LIBRARY")
    if configured:
        return Path(configured).expanduser().resolve()
    root = application_root()
    if root.name == "项目文件":
        return (root.parent / LIBRARY_NAME).resolve()
    return (root / LIBRARY_NAME).resolve()


def find_archive():
    """Locate the known local archive without downloading anything."""
    configured = os.environ.get("VIDEOCUT_FONT_ARCHIVE")
    candidates = [
        Path(configured).expanduser() if configured else None,
        font_library_root().parent / ARCHIVE_NAME,
        application_root().parent / ARCHIVE_NAME,
        application_root() / ARCHIVE_NAME,
        Path.cwd() / ARCHIVE_NAME,
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate.resolve()
    return None


def _safe_member(info):
    raw = info.filename.replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("字体包包含绝对路径，已拒绝导入。")
    member = PurePosixPath(raw)
    if any(part == ".." for part in member.parts):
        raise ValueError("字体包包含越界路径，已拒绝导入。")
    # Symbolic links in ZIPs could point outside the target directory.
    mode = (info.external_attr >> 16) & 0o170000
    if mode == 0o120000:
        raise ValueError("字体包包含符号链接，已拒绝导入。")
    return member


def _archive_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_archive(archive, destination, *, force=False, max_files=6000,
                     max_bytes=4 * 1024 ** 3):
    archive, destination = Path(archive), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.infolist()
        if len(members) > max_files:
            raise ValueError("字体包文件数过多。")
        tops = set()
        total = 0
        for info in members:
            member = _safe_member(info)
            if member.parts:
                tops.add(member.parts[0])
            if not info.is_dir():
                total += max(0, int(info.file_size))
        if total > max_bytes:
            raise ValueError("字体包解压后体积过大。")
        if force:
            for top in tops:
                candidate = destination / top
                if candidate.exists() and candidate.resolve().is_relative_to(destination.resolve()):
                    if candidate.is_dir():
                        shutil.rmtree(candidate)
                    else:
                        candidate.unlink()
        for info in members:
            member = _safe_member(info)
            target = destination.joinpath(*member.parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError("字体包目标路径越界，已拒绝导入。")
            if target.exists() and target.stat().st_size == info.file_size and not force:
                continue
            with bundle.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
    return sorted(tops)


def _name(font, name_ids):
    table = font.get("name")
    if table is None:
        return ""
    for name_id in name_ids:
        # Prefer the English Windows record; then any readable record.
        for record in table.names:
            if record.nameID != name_id:
                continue
            if record.platformID == 3 and record.langID == 0x409:
                try:
                    value = record.toUnicode().strip()
                except Exception:
                    value = ""
                if value:
                    return value
        for record in table.names:
            if record.nameID != name_id:
                continue
            try:
                value = record.toUnicode().strip()
            except Exception:
                continue
            if value:
                return value
    return ""


def _weight_from_style(style):
    lowered = str(style or "").lower()
    for needle, weight in (
        ("thin", 100), ("extralight", 200), ("ultralight", 200), ("light", 300),
        ("medium", 500), ("semibold", 600), ("demibold", 600), ("extrabold", 800),
        ("ultrabold", 800), ("black", 900), ("heavy", 900), ("bold", 700),
    ):
        if needle in lowered:
            return weight
    return 400


def read_font_metadata(path):
    """Read the few OpenType fields needed for a stable font selection entry."""
    from fontTools.ttLib import TTFont

    font = TTFont(str(path), lazy=True, fontNumber=0)
    try:
        family = _name(font, (16, 1, 21))
        # Windows' libass DirectWrite provider matches the GDI family name
        # (nameID 1), which for many CJK fonts includes the weight suffix.
        # Keep it separately from the typographic family used for grouping.
        gdi_family = _name(font, (1, 21)) or family
        style = _name(font, (17, 2, 22)) or "Regular"
        full_name = _name(font, (4,)) or family
        weight = _weight_from_style(style)
        italic = bool(style and "italic" in style.lower())
        os2 = font.get("OS/2")
        if os2 is not None:
            try:
                weight = int(os2.usWeightClass)
            except Exception:
                pass
            try:
                italic = italic or bool(int(os2.fsSelection) & 1)
            except Exception:
                pass
        variable = False
        if "fvar" in font:
            variable = True
        has_cjk = False
        cmap = font.getBestCmap() or {}
        has_cjk = all(ord(char) in cmap for char in _CJK_SAMPLE)
        return dict(family=family or path.stem, gdi_family=gdi_family or path.stem,
                    style=style, full_name=full_name,
                    weight=int(weight), italic=bool(italic), variable=bool(variable),
                    has_cjk=bool(has_cjk), file=path)
    finally:
        font.close()


def _path_context(relative):
    parts = relative.parts
    category = "其他"
    folder = relative.parent.name
    for index, part in enumerate(parts[:-1]):
        if re.match(r"^\d{2}_", part):
            category = part
            if index + 1 < len(parts) - 1:
                folder = parts[index + 1]
            break
    return category, folder


def build_manifest(library=None, source=None, archive_sha256=None):
    """Scan the library and group every face by real font family name."""
    library = Path(library or font_library_root()).resolve()
    groups = {}
    for path in sorted(library.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in FONT_SUFFIXES:
            continue
        if any(part.startswith(".git") for part in path.relative_to(library).parts):
            continue
        relative = path.relative_to(library)
        category, folder = _path_context(relative)
        try:
            meta = read_font_metadata(path)
        except Exception as exc:
            # Keep the import usable even if a single face is damaged.
            meta = dict(family=path.stem, gdi_family=path.stem, style="Regular",
                        full_name=path.stem, weight=400, italic=False,
                        variable=False, has_cjk=False, error=str(exc))
        family = str(meta.pop("family"))
        key = family.strip()
        group = groups.setdefault(key, dict(family=family, category=category,
                                            labels={}, faces=[], licenses=[]))
        group["labels"][folder] = group["labels"].get(folder, 0) + 1
        meta["file"] = relative.as_posix()
        meta["folder"] = folder
        group["faces"].append(meta)
        for child in path.parent.iterdir():
            if child.is_file() and child.suffix.lower() in {".txt", ".md"}:
                lower = child.name.lower()
                if "授权" in child.name or "license" in lower or lower.startswith("ofl"):
                    group["licenses"].append(child.relative_to(library).as_posix())
    families = []
    for family, group in groups.items():
        folder = max(group["labels"], key=group["labels"].get)
        # Some folders contain more than one typographic family.  Keep the
        # folder label primary and disambiguate only when that is necessary.
        same_folder = [other for other in groups.values()
                       if max(other["labels"], key=other["labels"].get) == folder]
        label = folder if len(same_folder) == 1 else f"{folder} · {family}"
        faces = sorted(group["faces"], key=lambda item: (
            1 if item.get("italic") else 0, abs(int(item.get("weight", 400)) - 500),
            item["file"]))
        for index, face in enumerate(faces, 1):
            face["face_id"] = f"f{index:02d}"
        families.append(dict(
            id=hashlib.sha1(family.encode("utf-8")).hexdigest()[:12],
            family=family, label=label, category=group["category"],
            # libass' Windows DirectWrite provider can resolve the full face
            # name even when nameID 1 collides between weights (some CJK
            # commercial fonts ship a wrong family record for bold faces).
            ass_family=(faces[0].get("full_name") or faces[0].get("gdi_family")
                        if faces else family),
            faces=faces, license_files=sorted(set(group["licenses"])),
            has_cjk=any(face.get("has_cjk") for face in faces),
        ))
    order = {"01_黑体": 0, "02_宋体楷体": 1, "03_展示手写": 2, "04_英文": 3}
    families.sort(key=lambda item: (order.get(item["category"], 9), item["label"].lower(),
                                    item["family"].lower()))
    manifest = dict(
        schema_version=SCHEMA_VERSION, generated_at=datetime.now(timezone.utc).isoformat(),
        library=str(library), family_count=len(families),
        face_count=sum(len(item["faces"]) for item in families),
        families=families,
        source=source or {},
        guidance="字体仅用于本机出片与预览；请保留各级授权文件。素材包内厂商字体以其官方协议为准。",
    )
    if archive_sha256:
        manifest["source"] = dict(manifest["source"], sha256=archive_sha256)
    manifest_path = library / MANIFEST_NAME
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    os.replace(temporary, manifest_path)
    return manifest


def load_manifest(library=None, *, refresh=False):
    library = Path(library or font_library_root()).resolve()
    path = library / MANIFEST_NAME
    if path.is_file() and not refresh:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest.get("schema_version") == SCHEMA_VERSION:
                return manifest
        except (OSError, ValueError):
            pass
    return build_manifest(library)


def _has_font_files(library):
    return Path(library).is_dir() and any(
        path.is_file() and path.suffix.lower() in FONT_SUFFIXES
        for path in Path(library).rglob("*"))


def import_font_archive(archive=None, *, force=False, target=None):
    """Extract a local ZIP and refresh the family manifest; never downloads."""
    library = Path(target or font_library_root()).resolve()
    archive = Path(archive).resolve() if archive else find_archive()
    if archive is None or not archive.is_file():
        raise FileNotFoundError("未找到字体素材包 ZIP（可设置 VIDEOCUT_FONT_ARCHIVE）。")
    if archive.suffix.lower() != ".zip":
        raise ValueError("字体素材包必须是 ZIP 文件。")
    with _IMPORT_LOCK:
        library.mkdir(parents=True, exist_ok=True)
        if not _has_font_files(library) or force:
            existing = _extract_archive(archive, library, force=force)
        else:
            existing = []
        sha = _archive_sha256(archive)
        manifest = build_manifest(
            library, source=dict(archive=str(archive), imported_at=datetime.now(timezone.utc).isoformat(),
                                 tops=existing), archive_sha256=sha)
    return manifest


def list_families(*, auto_import=False, refresh=False):
    library = font_library_root()
    manifest = None
    if auto_import and not _has_font_files(library) and find_archive() is not None:
        try:
            manifest = import_font_archive()
        except Exception:
            manifest = None
    if manifest is None:
        if _has_font_files(library):
            manifest = load_manifest(library, refresh=refresh)
        else:
            manifest = dict(schema_version=SCHEMA_VERSION, library=str(library),
                            family_count=0, face_count=0, families=[],
                            archive=str(find_archive()) if find_archive() else None,
                            guidance="尚未导入字体包。")
    payload = dict(manifest)
    payload["archive"] = str(find_archive()) if find_archive() else None
    payload["imported"] = bool(payload.get("families"))
    return payload


def family_entry(family_id):
    for item in list_families().get("families", []):
        if item.get("id") == family_id:
            return item
    raise KeyError("字体家族不存在。")


def face_path(family_id, face_id):
    entry = family_entry(str(family_id))
    for face in entry.get("faces", []):
        if face.get("face_id") == str(face_id):
            path = (Path(list_families()["library"]) / face["file"]).resolve()
            if path.is_file():
                return path
            raise FileNotFoundError("字体文件已被移动，请重新导入字体包。")
    raise KeyError("字体字形不存在。")


def entry_for_family(family):
    """Return the management entry for an exact family name, if imported."""
    wanted = str(family or "").strip().casefold()
    if not wanted:
        return None
    for entry in list_families().get("families", []):
        if str(entry.get("family", "")).strip().casefold() == wanted:
            return entry
    return None


def resolve_font_choice(value, weight=500):
    """Resolve a UI 'pack:<id>', label/family or GDI face name to a real face.

    libass' Windows provider matches nameID 1 (GDI family), not necessarily
    the typographic family shown in the picker.  This returns the face (and its
    all-family files for libass) so the renderer can use a name libass resolves.
    Returns None for ordinary system-font names.
    """
    raw = str(value or "").strip()
    if not raw:
        return None
    manifest = list_families()
    entries = manifest.get("families", [])
    wanted = raw[5:] if raw.lower().startswith("pack:") else raw
    wanted_folded = wanted.casefold()
    entry = None
    for item in entries:
        names = {str(item.get("id", "")), str(item.get("family", "")),
                 str(item.get("label", "")), str(item.get("ass_family", ""))}
        names.update(str(face.get("gdi_family", "")) for face in item.get("faces", []))
        if any(wanted == name or wanted_folded == name.casefold() for name in names if name):
            entry = item
            break
    if entry is None:
        return None
    target = max(1, min(900, int(weight or 500)))
    faces = entry.get("faces", [])
    if not faces:
        return None
    face = min(faces, key=lambda item: (
        1 if item.get("italic") else 0,
        abs(int(item.get("weight", 400)) - target),
        item.get("file", ""),
    ))
    library = Path(manifest.get("library", font_library_root()))
    files = [(library / item["file"]).resolve() for item in faces
             if (library / item["file"]).is_file()]
    return dict(entry=entry, face=face, choice=raw, files=files,
                ass_font=(face.get("full_name") or face.get("gdi_family")
                          or face.get("family") or entry["family"]),
                weight=int(face.get("weight", target)))


def files_for_family(family):
    """Return absolute local files for a selected family, else an empty list."""
    if not family:
        return []
    wanted = str(family).strip().casefold()
    for entry in list_families().get("families", []):
        if str(entry.get("family", "")).strip().casefold() == wanted:
            library = Path(list_families()["library"])
            return [(library / face["file"]).resolve() for face in entry.get("faces", [])
                    if (library / face["file"]).is_file()]
    return []


def __main__(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Import and list the commercial fonts library.")
    parser.add_argument("command", choices=["import", "list"], nargs="?", default="import")
    parser.add_argument("archive", nargs="?", help="ZIP archive path")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "import":
        result = import_font_archive(args.archive, force=args.force)
        print(f"已导入 {result['family_count']} 个字体家族 / {result['face_count']} 个字体文件")
        print(f"目录：{result['library']}")
    else:
        result = list_families()
        for item in result.get("families", []):
            print(f"{item['category']}\t{item['label']}\t{item['family']}"
                  f"\t{'中文' if item.get('has_cjk') else '拉丁'} \t{len(item['faces'])} 字重")


if __name__ == "__main__":
    __main__()
