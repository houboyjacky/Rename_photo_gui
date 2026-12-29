const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../src/web/app.js"), "utf8");

function loadBridge() {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) {
      elements.set(id, {
        children: [], attrs: new Map(), dataset: {}, hidden: true,
        value: "", checked: false, scrollTop: 0, clientHeight: 100,
        get textContent() { return this.children.join(""); },
        set textContent(value) { this.children = value ? [value] : []; },
        get scrollHeight() { return this.textContent.length; },
        get firstChild() {
          return { length: this.children[0].length, remove: () => this.children.shift() };
        },
        append(value) { this.children.push(value); },
        removeAttribute(name) { this.attrs.delete(name); },
        setAttribute(name, value) { this.attrs.set(name, value); },
        hasAttribute(name) { return this.attrs.has(name); },
        addEventListener(name, action) { this[name] = action; },
        querySelectorAll() { return []; },
        focus() { this.focused = !get("inputs").disabled; },
      });
    }
    return elements.get(id);
  };
  const actions = [];
  const window = { webkit: { messageHandlers: { renamer: { postMessage({action}) { actions.push(action); } } } } };
  vm.runInNewContext(script, {
    window,
    document: { getElementById: get, createTextNode: text => text },
  });
  return { receive: window.receiveNative, get, actions };
}

test("field is enabled and focused after a native validation error", () => {
  const { receive, get } = loadBridge();
  receive([{ type: "ready", available: true }]);
  get("settings").submit({ preventDefault() {}, submitter: get("run") });
  assert.equal(get("inputs").disabled, true);
  receive([{ type: "error", field: "source", text: "請輸入有效的資料夾路徑。" }]);
  assert.equal(get("source").attrs.get("aria-invalid"), "true");
  assert.equal(get("source").focused, true);
  assert.equal(get("run").disabled, false);
});

test("long logs are capped while preserving the most recent entries", () => {
  const { receive, get } = loadBridge();
  receive([{ type: "started", source: "source", output: "" }]);
  for (let index = 0; index < 200; index++) {
    receive([{ type: "log", text: String(index).padEnd(4000, ".") }]);
  }
  const log = get("log").textContent;
  assert.ok(log.length <= 500000);
  assert.ok(log.includes("199....."));
  assert.ok(!log.includes("\n1....."));
  assert.equal(get("log-limit").hidden, false);
  receive([{ type: "started", source: "source", output: "" }]);
  assert.equal(get("log").textContent, "");
  assert.equal(get("log-limit").hidden, true);
});

test("repeat submissions cannot start a second job before completion", () => {
  const { receive, get, actions } = loadBridge();
  receive([{ type: "ready", available: true }]);
  const submit = submitter => get("settings").submit({ preventDefault() {}, submitter });
  const run = get("run");
  for (let i = 0; i < 100; i++) submit(run);
  assert.deepEqual(actions, ["ready", "start"]);
  receive([{ type: "started", source: "album", output: "" }]);
  submit(null);
  assert.deepEqual(actions, ["ready", "start"]);
  submit(run);
  receive([{ type: "stopping" }]);
  submit(run);
  assert.deepEqual(actions, ["ready", "start", "stop"]);
  receive([{ type: "finished", stopped: true, stats: { success: 1, failed: 0, skipped: 0 } }]);
  assert.equal(get("inputs").disabled, false);
  submit(run);
  assert.deepEqual(actions, ["ready", "start", "stop", "start"]);
});
