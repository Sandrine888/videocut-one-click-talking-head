(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CueTime = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  const MAX_MANUAL_DELTA = 10;
  const MIN_CUE_DURATION = 0.2;
  const EPS = 1e-6;

  function formatTenth(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number < 0) return "00:00.0";
    const tenths = Math.round(number * 10);
    const minutes = Math.floor(tenths / 600);
    const seconds = ((tenths % 600) / 10).toFixed(1).padStart(4, "0");
    return String(minutes).padStart(2, "0") + ":" + seconds;
  }

  function formatSecondsTenth(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number < 0) return "0.0";
    return (Math.round(number * 10) / 10).toFixed(1);
  }

  function parseInput(raw) {
    let text = String(raw == null ? "" : raw).trim();
    text = text.replace(/[秒sS]$/, "").trim();
    if (!text) return NaN;
    text = text.replaceAll("：", ":").replaceAll("。", ".");
    if (/^\d+(?:\.\d+)?$/.test(text)) return Number(text);
    let match = text.match(/^(\d+):(\d{1,2}(?:\.\d+)?)$/);
    if (match) {
      const seconds = Number(match[2]);
      if (seconds >= 60) return NaN;
      return Number(match[1]) * 60 + seconds;
    }
    match = text.match(/^(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$/);
    if (match) {
      const minutes = Number(match[2]);
      const seconds = Number(match[3]);
      if (minutes >= 60 || seconds >= 60) return NaN;
      return Number(match[1]) * 3600 + minutes * 60 + seconds;
    }
    return NaN;
  }

  function validateChange(values) {
    const {
      oldStart,
      oldEnd,
      newStart,
      newEnd,
      duration,
      prevEnd = 0,
      nextStart = duration,
    } = values || {};
    const finite = [
      oldStart,
      oldEnd,
      newStart,
      newEnd,
      duration,
      prevEnd,
      nextStart,
    ].every(Number.isFinite);
    if (!finite) return { ok: false, error: "请输入有效时间（秒数或 00:00.0）。" };
    if (Math.abs(newStart - oldStart) > MAX_MANUAL_DELTA + EPS)
      return { ok: false, error: "起点单次手动修改需在 10 秒以内。" };
    if (Math.abs(newEnd - oldEnd) > MAX_MANUAL_DELTA + EPS)
      return { ok: false, error: "终点单次手动修改需在 10 秒以内。" };
    if (newStart < -EPS || newEnd > duration + EPS)
      return { ok: false, error: "时间不能超出视频范围。" };
    if (newStart < prevEnd - EPS)
      return { ok: false, error: "起点不能早于上一条字幕的终点。" };
    if (newEnd > nextStart + EPS)
      return { ok: false, error: "终点不能晚于下一条字幕的起点。" };
    if (newEnd < newStart + MIN_CUE_DURATION - EPS)
      return { ok: false, error: "起点与终点至少间隔 0.2 秒。" };
    const round = (value) => Math.round(value * 1000) / 1000;
    return { ok: true, start: round(newStart), end: round(newEnd) };
  }

  function splitAtCursor(raw, cursor) {
    const text = String(raw == null ? "" : raw);
    const index = Number(cursor);
    if (!Number.isInteger(index) || index <= 0 || index >= text.length) return null;
    const before = text.slice(0, index).trim();
    const after = text.slice(index).trim();
    if (!before || !after) return null;
    return {
      before,
      after,
      ratio: before.length / (before.length + after.length),
    };
  }

  function stripSentencePeriods(raw) {
    return String(raw == null ? "" : raw)
      .split("\n")
      .map((line) =>
        line
          .replace(/[。．｡]/g, "")
          .replace(/\.+(?=\s*$)/, ""),
      )
      .join("\n");
  }

  return {
    formatTenth,
    formatSecondsTenth,
    parseInput,
    validateChange,
    splitAtCursor,
    stripSentencePeriods,
    MAX_MANUAL_DELTA,
  };
});
