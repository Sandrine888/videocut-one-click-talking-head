import zipfile
from pathlib import Path

import pytest

from videocut import fonts


def _source_font():
    return Path(fonts.application_root()) / "videocut" / "presets" / "fonts" / "SourceHanSansSC-Medium.otf"


def test_font_archive_imports_into_separate_library_and_resolves_libass_name(tmp_path, monkeypatch):
    library = tmp_path / "字体素材库"
    monkeypatch.setenv("VIDEOCUT_FONT_LIBRARY", str(library))
    archive = tmp_path / "商用字体素材包2026.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(_source_font(), "商用字体素材包2026/01_黑体/思源黑体SC SourceHanSansSC/SourceHanSansSC-Medium.otf")
        bundle.writestr("商用字体素材包2026/01_黑体/思源黑体SC SourceHanSansSC/授权-OFL.txt", "SIL OFL 1.1")
    manifest = fonts.import_font_archive(archive)
    assert manifest["library"] == str(library.resolve())
    assert manifest["family_count"] == 1 and manifest["face_count"] == 1
    entry = fonts.list_families()["families"][0]
    assert entry["family"] == "Source Han Sans SC"
    assert entry["has_cjk"] is True
    assert entry["faces"][0]["full_name"] == "Source Han Sans SC Medium"
    assert entry["license_files"]
    resolved = fonts.resolve_font_choice("pack:" + entry["id"], 500)
    assert resolved["ass_font"] == "Source Han Sans SC Medium"
    assert resolved["files"] and resolved["files"][0].is_file()
    assert fonts.face_path(entry["id"], entry["faces"][0]["face_id"]).is_file()


def test_font_archive_rejects_path_traversal(tmp_path, monkeypatch):
    library = tmp_path / "library"
    monkeypatch.setenv("VIDEOCUT_FONT_LIBRARY", str(library))
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../escaped.ttf", b"not a font")
    with pytest.raises(ValueError, match="越界"):
        fonts.import_font_archive(archive)
    assert not (tmp_path / "escaped.ttf").exists()
