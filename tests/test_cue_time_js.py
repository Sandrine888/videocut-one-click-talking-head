"""Pure JS helpers for manual cue timing (run with Node when available)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
HELPER = Path(__file__).parents[1] / "videocut" / "webui" / "cue_time.js"


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_cue_time_helpers():
    script = r"""
const assert = require("node:assert/strict");
const CueTime = require(process.env.CUE_TIME_JS);

assert.equal(CueTime.formatTenth(0), "00:00.0");
assert.equal(CueTime.formatTenth(4.255), "00:04.3");
assert.equal(CueTime.formatTenth(59.96), "01:00.0");
assert.equal(CueTime.formatTenth(61.24), "01:01.2");
assert.equal(CueTime.formatSecondsTenth(267), "267.0");
assert.equal(CueTime.formatSecondsTenth(4.255), "4.3");
assert.equal(CueTime.formatSecondsTenth(59.96), "60.0");

assert.equal(CueTime.parseInput("1.25"), 1.25);
assert.equal(CueTime.parseInput("00:01.2"), 1.2);
assert.equal(CueTime.parseInput("1:02.5"), 62.5);
assert.equal(CueTime.parseInput("1.25s"), 1.25);
assert.equal(CueTime.parseInput("00:01:02.3"), 62.3);
assert.ok(Number.isNaN(CueTime.parseInput("")));
assert.ok(Number.isNaN(CueTime.parseInput("abc")));
assert.ok(Number.isNaN(CueTime.parseInput("00:61.0")));

const base = {
  oldStart: 1,
  oldEnd: 4,
  newStart: 2,
  newEnd: 4,
  duration: 10,
  prevEnd: 0,
  nextStart: 8,
};
assert.equal(CueTime.validateChange(base).ok, true);
assert.equal(CueTime.validateChange({ ...base, newStart: 2.01 }).ok, true);
assert.equal(CueTime.validateChange({ ...base, newEnd: 5.01 }).ok, true);
assert.equal(
  CueTime.validateChange({ ...base, newEnd: 14.01, duration: 20, nextStart: 20 }).ok,
  true,
);
assert.equal(
  CueTime.validateChange({
    ...base,
    newStart: 101,
    newEnd: 204,
    duration: 300,
    nextStart: 300,
  }).ok,
  true,
);
assert.equal(
  CueTime.validateChange({
    ...base,
    newStart: 10.99,
    newEnd: 13.99,
    duration: 20,
    nextStart: 20,
  }).ok,
  true,
);
assert.equal(
  CueTime.validateChange({ ...base, newStart: 11, newEnd: 14, duration: 20, nextStart: 20 })
    .ok,
  true,
);
assert.equal(CueTime.validateChange({ ...base, newStart: 1.5, prevEnd: 2 }).ok, false);
assert.equal(CueTime.validateChange({ ...base, newEnd: 4.1, nextStart: 4 }).ok, false);
const short = {
  oldStart: 4,
  oldEnd: 4.3,
  newStart: 4.1,
  newEnd: 4.2,
  duration: 10,
  prevEnd: 0,
  nextStart: 8,
};
assert.equal(CueTime.validateChange(short).ok, false);

const split = CueTime.splitAtCursor("欢迎使用拾言剪辑", 4);
assert.equal(split.before, "欢迎使用");
assert.equal(split.after, "拾言剪辑");
assert.equal(split.ratio, 0.5);
assert.equal(CueTime.splitAtCursor("欢迎使用拾言剪辑", 0), null);
assert.equal(CueTime.splitAtCursor("欢迎使用拾言剪辑", 8), null);
assert.equal(CueTime.splitAtCursor("ab", 1).ratio, 0.5);
assert.equal(CueTime.splitAtCursor(" a ", 1), null);
assert.equal(CueTime.stripSentencePeriods("你好。世界。"), "你好世界");
assert.equal(CueTime.stripSentencePeriods("第一行。\n第二行."), "第一行\n第二行");
assert.equal(CueTime.stripSentencePeriods("Version 3.5."), "Version 3.5");
assert.equal(CueTime.stripSentencePeriods("Wait..."), "Wait");
assert.equal(CueTime.stripSentencePeriods("No period"), "No period");
assert.equal(CueTime.stripSentencePeriods("U.S."), "U.S");
console.log("ok");
"""
    env = dict(os.environ, CUE_TIME_JS=str(HELPER))
    result = subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True,
        timeout=30, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
