from pathlib import Path
import sys

from videocut import runtime, transcribe


def test_relocated_frozen_package_finds_its_own_tools_and_model(tmp_path, monkeypatch):
    root = tmp_path / "中文 移动目录"
    (root / "bin").mkdir(parents=True)
    model = root / "models" / "paraformer-zh"
    model.mkdir(parents=True)
    for name in ("config.yaml", "model.pt"):
        (model / name).touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(root / "kuaijian.exe"))
    monkeypatch.setenv("PATH", "")
    monkeypatch.chdir(tmp_path)
    runtime.prepare_runtime()
    runtime.prepare_runtime()
    import os
    assert os.environ["PATH"].split(os.pathsep).count(str(root / "bin")) == 1
    assert Path(transcribe.resolve_model_name("paraformer-zh")) == model
