"""Noninteractive command adapter; no License or optional AI-service setup."""

import json
from ..pipeline import GenerateOptions, generate, load_adapters


def run_generate(video, output_dir="results", trim_silence=False, template=None,
                 adapters=None, model_name="paraformer-zh", mode="quick", auto_apply=False,
                 target_orientation=None, fit_mode="off", hotword="", font="", preset=None,
                 local_review=False, hide_fillers=False, line_mode="double",
                 reference_file=""):
    def progress(event):
        print(f"[{event['stage']}] {event['message']}", flush=True)
    options = GenerateOptions(video=video, output_dir=output_dir,
                              trim_silence=trim_silence, template=template, model_name=model_name,
                              mode=mode, auto_apply=auto_apply,
                              target_orientation=target_orientation, fit_mode=fit_mode,
                              hotword=hotword, reference_file=reference_file or "",
                              font=font, preset=preset, local_review=local_review,
                              hide_fillers=hide_fillers, line_mode=line_mode)
    result = generate(options, adapters=load_adapters(adapters), on_event=progress)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result
