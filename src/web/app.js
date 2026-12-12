"use strict";

const byId = id => document.getElementById(id);
const form = byId("settings");
const source = byId("source");
const output = byId("output");
const convert = byId("convert");
const dryRun = byId("dryRun");
const inputs = byId("inputs");
const run = byId("run");
const status = byId("status");
const phase = byId("phase");
const progress = byId("progress");
const result = byId("result");
const log = byId("log");
const logLimit = byId("log-limit");
const error = byId("error");
const overlay = byId("drop-overlay");
const maxLogCharacters = 500000;
let logCharacters = 0;
let available = false;
let jobState = "idle";

function post(action, fields = {}) {
  window.webkit.messageHandlers.renamer.postMessage({ action, ...fields });
}

function clearError() {
  error.hidden = true;
  source.removeAttribute("aria-invalid");
  output.removeAttribute("aria-invalid");
}

function showError(text, field) {
  clearError();
  error.textContent = text;
  error.hidden = false;
  if (field) {
    const input = byId(field);
    input.setAttribute("aria-invalid", "true");
    input.focus();
  } else {
    error.focus();
  }
}

function refreshControls() {
  inputs.disabled = jobState !== "idle";
  run.disabled = !available || ["pending", "stopping"].includes(jobState);
  run.dataset.running = String(["running", "stopping"].includes(jobState));
  run.textContent = {
    idle: dryRun.checked ? "開始模擬" : "開始執行",
    pending: "準備中…",
    running: "停止執行",
    stopping: "正在停止…",
  }[jobState];
  byId("resolution").disabled = !convert.checked;
  byId("quality").disabled = !convert.checked;
  byId("action-hint").textContent = dryRun.checked ?
    "只預覽結果，不變更檔案。" : "先用模擬執行預覽檔名。";
}

function targetField({ x, y }) {
  return document.elementFromPoint(x, y)?.closest("[data-field]")?.dataset.field ||
    (source.value.trim() ? "output" : "source");
}

function appendLog(lines) {
  if (!lines.length) return;
  if (!logCharacters) log.textContent = "";
  const follow = log.scrollHeight - log.clientHeight - log.scrollTop < 12;
  const message = lines.join("\n") + "\n";
  const recent = message.slice(-maxLogCharacters);
  log.append(document.createTextNode(recent));
  logCharacters += recent.length;
  if (recent.length < message.length) logLimit.hidden = false;
  while (logCharacters > maxLogCharacters) {
    const oldest = log.firstChild;
    logCharacters -= oldest.length;
    oldest.remove();
    logLimit.hidden = false;
  }
  if (follow) log.scrollTop = log.scrollHeight;
}

function finish(event) {
  jobState = "idle";
  phase.textContent = event.stopped ? "已停止" : event.stats.failed ? "完成（有失敗）" : "已完成";
  status.textContent = event.stopped ? "已停止，完成的檔案已保留。" :
    event.dryRun ? "模擬執行完成，檔案未變更。" : "處理完成";
  if (!event.stopped) progress.value = 1;
  else if (!progress.hasAttribute("value")) progress.value = 0;
  const { success, skipped, converted, failed } = event.stats;
  const conversion = event.convert ? ` · 轉檔 ${converted}` : "";
  result.textContent = `${event.dryRun ? "預計更名／搬移" : "更名／搬移"} ${success}${conversion} · 跳過 ${skipped} · 失敗 ${failed}`;
  result.hidden = false;
  refreshControls();
}

window.receiveNative = events => {
  const lines = [];
  for (const event of events) {
    switch (event.type) {
      case "ready":
        available = event.available;
        if (!available) showError("找不到 ExifTool，無法開始處理。");
        refreshControls();
        break;
      case "path":
        byId(event.field).value = event.path;
        clearError();
        break;
      case "drag": {
        if (jobState !== "idle") break;
        const field = targetField(event);
        byId("drop-message").textContent = field === "source" ?
          "放開以設定來源資料夾" : "放開以設定輸出資料夾";
        overlay.hidden = false;
        break;
      }
      case "dragExit":
        overlay.hidden = true;
        break;
      case "drop":
        overlay.hidden = true;
        if (jobState !== "idle") break;
        byId(targetField(event)).value = event.path;
        clearError();
        break;
      case "started":
        jobState = "running";
        source.value = event.source;
        output.value = event.output;
        phase.textContent = dryRun.checked ? "模擬中" : "處理中";
        status.textContent = "準備處理…";
        progress.removeAttribute("value");
        overlay.hidden = true;
        result.hidden = true;
        log.textContent = "";
        logCharacters = 0;
        logLimit.hidden = true;
        refreshControls();
        run.focus();
        break;
      case "progress":
        if (event.total > 0) progress.value = Math.min(1, event.current / event.total);
        else progress.removeAttribute("value");
        if (jobState !== "stopping") status.textContent = event.text;
        break;
      case "log":
        lines.push(event.text);
        break;
      case "stopping":
        jobState = "stopping";
        phase.textContent = "停止中";
        status.textContent = "等待目前的檔案處理結束…";
        refreshControls();
        break;
      case "finished":
        finish(event);
        break;
      case "failed":
        jobState = "idle";
        phase.textContent = "失敗";
        status.textContent = "處理失敗";
        if (!progress.hasAttribute("value")) progress.value = 0;
        refreshControls();
        showError(event.text);
        break;
      case "error":
        if (jobState === "pending") jobState = "idle";
        refreshControls();
        showError(event.text, event.field);
        break;
    }
  }
  appendLog(lines);
};

form.addEventListener("submit", event => {
  event.preventDefault();
  if (jobState === "running") {
    // Keyboard submission on a running job is only for the visible Stop action.
    if (event.submitter === run) post("stop");
    return;
  }
  if (jobState !== "idle" || !available) return;
  clearError();
  post("start", {
    source: source.value, output: output.value, recursive: byId("recursive").checked,
    dryRun: dryRun.checked, convert: convert.checked,
    resolution: Number(byId("resolution").value), quality: Number(byId("quality").value),
  });
  jobState = "pending";
  refreshControls();
});

for (const input of [source, output]) input.addEventListener("input", clearError);
for (const control of [convert, dryRun]) control.addEventListener("change", refreshControls);
for (const button of form.querySelectorAll("[data-browse]")) {
  button.addEventListener("click", () => post("browse", { field: button.dataset.browse }));
}
for (const button of form.querySelectorAll("[data-clear]")) {
  button.addEventListener("click", () => {
    const input = byId(button.dataset.clear);
    input.value = "";
    clearError();
    input.focus();
  });
}

post("ready");
