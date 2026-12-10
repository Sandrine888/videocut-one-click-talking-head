# 一键准备 Windows 运行环境：Python 3.11 venv + 项目依赖 + FunASR 模型
# 用法：在仓库根目录右键“使用 PowerShell 运行”，或：
#   powershell -ExecutionPolicy Bypass -File .\scripts\setup_runtime.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "未找到 py 启动器。请先安装 Python 3.11，并勾选 Add Python to PATH。"
}
& py -3.11 -c "import sys; print(sys.version)" | Out-Host
if ($LASTEXITCODE -ne 0) {
    throw "未找到 Python 3.11。请安装 Python 3.11（https://www.python.org/downloads/）。"
}

$venv = Join-Path $root "venv_build"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    Write-Host "创建 venv_build ..."
    & py -3.11 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "创建 venv_build 失败。" }
}

$python = Join-Path $venv "Scripts\python.exe"
Write-Host "安装项目依赖（torch/funasr 体积较大，首次可能数分钟）..."
& $python -m pip install --upgrade pip
& $python -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) {
    Write-Host "默认 PyPI 源安装失败，尝试清华镜像 ..."
    & $python -m pip install -e ".[dev]" -i https://pypi.tuna.tsinghua.edu.cn/simple
}
if ($LASTEXITCODE -ne 0) { throw "项目依赖安装失败。" }

Write-Host "准备 FunASR 模型 ..."
& $python (Join-Path $root "scripts\download_model.py")
if ($LASTEXITCODE -ne 0) { throw "模型准备失败。" }

Write-Host ""
Write-Host "环境已就绪。双击 打开口播工具.bat 启动；命令行可用："
Write-Host "  venv_build\Scripts\python.exe -m videocut.cli subtitles transcript.json --out readable.srt"
