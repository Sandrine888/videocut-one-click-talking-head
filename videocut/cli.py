"""
Videocut CLI 入口

命令行界面，使用 Click 框架
"""

import click
from rich.console import Console
from rich.panel import Panel

from . import __version__
from .config import config_manager
from .runtime import prepare_runtime

# Rich 控制台用于美化输出
console = Console()


@click.group()
@click.version_option(version=__version__, prog_name="videocut")
def main():
    """
    Videocut - 智能口播视频剪辑工具

    自动识别口误，一键生成精剪视频
    """
    prepare_runtime()


@main.command()
def init():
    """首次配置（License、AI服务、输出方式）"""
    from .commands.init_cmd import run_init
    run_init()


@main.command()
@click.argument("video", type=click.Path(exists=True))
@click.option(
    "--output", "-o",
    type=click.Choice(["local", "jianying"]),
    help="输出方式（默认使用配置）"
)
@click.option(
    "--skip-ai",
    is_flag=True,
    help="跳过 AI 文案重组"
)
def cut(video: str, output: str, skip_ai: bool):
    """
    剪辑视频

    VIDEO: 视频文件路径
    """
    # 检查是否已初始化
    if not config_manager.is_initialized():
        console.print("[red]错误：请先运行 videocut init 完成初始化[/red]")
        raise SystemExit(1)

    from .commands.cut_cmd import run_cut
    run_cut(video, output, skip_ai)


@main.command()
@click.argument("video", type=click.Path(exists=True, dir_okay=False))
@click.option("--output-dir", default="results", show_default=True, type=click.Path(file_okay=False))
@click.option("--trim-silence", is_flag=True, help="仅删除经音频检测的长停顿，默认不删。")
@click.option("--template", type=click.Path(exists=True, dir_okay=False))
@click.option("--adapters", help="团队适配器 模块名:工厂函数")
@click.option("--model-name", default="paraformer-zh", show_default=True)
@click.option("--mode", type=click.Choice(["quick", "advanced"]), default="quick", show_default=True)
@click.option("--auto-apply", is_flag=True, help="在进阶模式中自动应用可定位的删减建议。")
@click.option("--target-orientation", type=click.Choice(["portrait", "landscape"]), default=None,
              help="横竖屏互转目标画幅（不填保持原画幅）。")
@click.option("--fit", "fit_mode", type=click.Choice(["off", "auto", "crop", "pad", "blurpad", "multi"]),
              default="off", show_default=True,
              help="横竖屏缩放/裁切策略（auto 优先保头肩，放不下回退黑边；blurpad 模糊背景保完整画面；multi 多人跟拍，失败回退黑边）。")
@click.option("--hotword", default="", help="本地识别热词，空格分隔专名或易错词（如 '生芽 寒溪 惜花怜草'）。")
@click.option("--reference-text-file", type=click.Path(exists=True, dir_okay=False),
              default=None, help="可选参考文稿（Word/PDF/图片/RTF/ODT/PPTX/XLSX/HTML/文本）。"
                                "文稿只校正同音写法；文稿与声音不同的地方仍以人声识别为准。")
@click.option("--font", default="", help="字幕字体名称（如 Microsoft YaHei、KaiTi）或字体包 ID（pack:…）；留空使用预设内置思源黑体。")
@click.option("--preset", default=None, help="字幕样式预设名（default/bold_short/clean_box/minimal）。")
@click.option("--local-review", is_flag=True, help="在快剪模式生成本地口误/重复待审阅建议（免 API）。")
@click.option("--hide-fillers", is_flag=True, help="字幕隐藏语气词（仅隐藏文字，原声与时长不变）。")
@click.option("--line-mode", type=click.Choice(["double", "single"]), default="double",
              show_default=True, help="字幕行模式：双行或单行接续。")
def generate(video, output_dir, trim_silence, template, adapters, model_name, mode, auto_apply,
             target_orientation, fit_mode, hotword, reference_text_file, font, preset,
             local_review, hide_fillers, line_mode):
    """一次生成字幕成片，全程不询问。"""
    from .commands.generate_cmd import run_generate
    from .pipeline import GenerationError
    try:
        run_generate(video, output_dir, trim_silence, template, adapters, model_name, mode, auto_apply,
                     target_orientation=target_orientation, fit_mode=fit_mode, hotword=hotword,
                     reference_file=reference_text_file, font=font, preset=preset,
                     local_review=local_review, hide_fillers=hide_fillers,
                     line_mode=line_mode)
    except GenerationError as exc:
        raise click.ClickException(f"{exc.stage}失败：{exc}；详细日志：{exc.task_dir}") from exc


@main.command()
@click.argument("transcript_json", type=click.Path(exists=True, dir_okay=False))
@click.option("--out", required=True, type=click.Path(dir_okay=False), help="输出 SRT 路径")
@click.option("--report", default=None, type=click.Path(dir_okay=False), help="输出校验 JSON 路径")
@click.option("--width", default=720, show_default=True, type=int)
@click.option("--height", default=1280, show_default=True, type=int)
def subtitles(transcript_json, out, report, width, height):
    """把已有 transcript.json 转成易读 SRT（不重新识别、不转码）。"""
    from .readable import render_readable_srt, transcript_from_json

    payload = render_readable_srt(
        transcript_from_json(transcript_json), out,
        width=width, height=height, report_path=report,
    )
    console.print(f"[green]✓ 已生成 {payload['cue_count']} 条字幕: {payload['srt']}[/green]")
    if not payload["validation"]["ok"]:
        console.print("[yellow]字幕规则检查有待复核项，请查看报告。[/yellow]")
        raise SystemExit(2)


@main.command()
@click.option("--port", default=8765, type=click.IntRange(0, 65535), show_default=True)
@click.option("--no-browser", is_flag=True)
@click.option("--workspace", default=".videocut-work", show_default=True, type=click.Path(file_okay=False))
@click.option("--adapters", help="团队适配器 模块名:工厂函数")
def serve(port, no_browser, workspace, adapters):
    """打开本机网页入口。关闭服务窗口后停止服务。"""
    from .web import serve as run_server
    run_server(port=port, open_browser=not no_browser, workspace=workspace, adapters_spec=adapters)


@main.command()
def config():
    """修改配置"""
    if not config_manager.is_initialized():
        console.print("[red]错误：请先运行 videocut init 完成初始化[/red]")
        raise SystemExit(1)

    from .commands.config_cmd import run_config
    run_config()


@main.command()
def status():
    """查看 License 和配置状态"""
    if not config_manager.is_initialized():
        console.print("[yellow]尚未初始化，请运行 videocut init[/yellow]")
        raise SystemExit(1)

    from .commands.status_cmd import run_status
    run_status()


if __name__ == "__main__":
    main()
