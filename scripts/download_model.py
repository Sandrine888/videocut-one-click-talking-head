# -*- coding: utf-8 -*-
"""下载 FunASR 的 paraformer-zh 到项目 models/paraformer-zh。

供 scripts/setup_runtime.ps1 调用；也可单独运行：
    venv_build\\Scripts\\python.exe scripts\\download_model.py
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "models" / "paraformer-zh"
MODEL = "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"


def main() -> int:
    if (TARGET / "model.pt").is_file() and (TARGET / "config.yaml").is_file():
        print(f"模型已存在，跳过下载：{TARGET}")
        return 0
    try:
        from modelscope import snapshot_download
    except Exception as exc:
        print(f"缺少 modelscope，请先安装项目依赖：{exc}", file=sys.stderr)
        return 1
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    print(f"开始下载 {MODEL} -> {TARGET}（约 1 GB）")
    snapshot_download(MODEL, local_dir=str(TARGET))
    if not (TARGET / "model.pt").is_file():
        print("下载后未找到 model.pt，请检查网络或手动复制模型。", file=sys.stderr)
        return 1
    print(f"模型已就绪：{TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
