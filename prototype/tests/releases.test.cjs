const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const reader = vm.createContext({ window: { addEventListener() {} } });
vm.runInContext(fs.readFileSync(path.join(__dirname, "../js/releases.js"), "utf8"), reader);

test("bundled and remote entries share one newest-first order", () => {
  const entries = [
    { id: "bundled-dec", date: "2026-12-02" },
    { id: "bundled-nov", date: "2026-11-25" },
    { id: "remote-aug", date: "2026-08-29" },
    { id: "remote-oct", date: "2026-10-06" },
    { id: "remote-sep", date: "2026-09-21" },
  ];
  assert.deepEqual(Array.from(reader.orderReleaseNotes(entries), item => item.id),
    ["bundled-dec", "bundled-nov", "remote-oct", "remote-sep", "remote-aug"]);
});

test("sorts same-day publication times, with deterministic IDs for exact ties", () => {
  const entries = [
    { id: "b", date: "2026-10-01T18:00:00Z" },
    { id: "a", date: "2026-10-01T18:00:00Z" },
    { id: "c", date: "2026-10-01T19:00:00Z" },
    { id: "d", date: "2026-10-01" },
  ];
  for (const list of [entries, [...entries].reverse()]) {
    assert.deepEqual(Array.from(reader.orderReleaseNotes(list), item => item.id), ["c", "a", "b", "d"]);
  }
});

test("deduplicates by ID and normalized version, favoring the newest valid record", () => {
  const entries = [
    { id: "legacy-copy", version: "0.1.10", date: "2026-10-01" },
    { id: "github-1", version: " v0.1.10 ", date: "2026-11-01" },
    { id: "github-1", version: "v0.1.10", date: "2026-09-01" },
    { id: "github-other", version: "v0.1.9", date: "2026-10-11" },
  ];
  assert.deepEqual(Array.from(reader.orderReleaseNotes(entries), item => item.id), ["github-1", "github-other"]);
});

test("invalid calendar values sort last without a publication time", () => {
  for (const value of [null, 0, "", "2026-02-30", "2026-13-01", "2026-10-03T00:00:00oops", "2026-10-03T25:00:00Z"]) {
    assert.equal(reader.releaseTimestamp(value), null);
  }
  const entries = [{ id: "invalid", date: "2026-02-30" }, { id: "valid", date: "2024-02-29" }];
  const sorted = reader.orderReleaseNotes(entries);
  assert.deepEqual(Array.from(sorted, item => item.id), ["valid", "invalid"]);
  assert.equal(sorted[1].timestamp, null);
});

function desktopFixture() {
  const elements = new Map();
  for (const selector of ["#desktop-update", "#update-version", "#update-status", "#update-check", "#update-auto", "#update-action"]) {
    elements.set(selector, {});
  }
  const commands = [];
  const context = vm.createContext({
    $: selector => elements.get(selector),
    window: {
      addEventListener() {},
      webkit: { messageHandlers: { desktopUpdates: { postMessage: action => commands.push(action) } } },
    },
    ideaLibrary: { draft: "", saving: false },
    drawerState: { id: "current" },
    irisScroll: new Map(),
    noteSaving: new Set(),
    postDrafts: new Map(),
    pendingNoteWrites: 0,
    hasUnsavedAnchoredNotes: () => false,
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../js/releases.js"), "utf8"), context);
  return { elements, commands, context };
}

test("native update state drives actions and preserves real progress", () => {
  const { elements, commands, context } = desktopFixture();
  const check = elements.get("#update-check");
  const auto = elements.get("#update-auto");
  const action = elements.get("#update-action");
  const display = update => context.renderDesktopUpdate({ version: "0.1.11", ...update });
  display({ busy: false });
  assert.equal(auto.checked, false);
  assert.equal(action.hidden, true);
  context.sendDesktopUpdate("check");
  context.sendDesktopUpdate("check");
  assert.equal(check.disabled, true);
  assert.deepEqual(commands, ["check"]);

  display({ busy: false, status: "发现新版", action: "download" });
  assert.equal(action.textContent, "下载更新");
  assert.equal(action.hidden, false);
  assert.deepEqual(commands, ["check"]);
  action.onclick();
  action.onclick();
  assert.deepEqual(commands, ["check", "download"]);

  const progress = "正在下载 v0.1.12 · 46%";
  display({ busy: true, status: progress, action: "" });
  assert.equal(elements.get("#update-status").textContent, progress);
  assert.equal(check.disabled, true);
  assert.equal(action.hidden, true);
  context.sendDesktopUpdate("auto-on");
  assert.deepEqual(commands, ["check", "download", "auto-on"]);
  display({ busy: false, auto: true, status: "v0.1.12 已就绪", action: "install" });
  assert.equal(auto.checked, true);
  assert.equal(action.textContent, "重启并更新");
  assert.equal(action.disabled, false);
  action.onclick();
  action.onclick();
  assert.deepEqual(commands, ["check", "download", "auto-on", "install"]);
});

test("empty or folded quick notes pass, typed and off-page notes are protected", async () => {
  const { elements, context } = desktopFixture();
  let calls = 0;
  context.request = async () => { calls++; return { ready: true, ticket: "synthetic" }; };
  for (const writing of [false, true]) {
    Object.assign(context.ideaLibrary, { draft: "  ", writing });
    assert.equal(await context.prepareDesktopUpdate(), null);
  }
  assert.equal(calls, 2);
  context.ideaLibrary.draft = "未保存";
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
  context.ideaLibrary.draft = "";
  context.irisScroll.set("previous", { draft: "上一个页面的笔记" });
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
  context.irisScroll.delete("previous");
  context.irisScroll.set("current", { draft: "已清空的旧值" });
  elements.set("#panelText", { value: "" });
  assert.equal(await context.prepareDesktopUpdate(), null);
  assert.equal(calls, 3);
});

test("unchanged edits pass, edits and in-flight writes block locally", async () => {
  const { elements, context } = desktopFixture();
  context.request = async () => ({ ready: true, ticket: "synthetic" });
  const input = { value: "已保存", defaultValue: "已保存" };
  elements.set("#overlay:not([inert]) .idea-edit textarea", input);
  assert.equal(await context.prepareDesktopUpdate(), null);
  input.value = "";
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
  input.value = input.defaultValue;
  context.pendingNoteWrites = 1;
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
  context.pendingNoteWrites = 0;
  context.hasUnsavedAnchoredNotes = () => true;
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
});

test("checks background tasks and rechecks drafts after the request", async () => {
  const { context } = desktopFixture();
  context.request = async (...args) => {
    assert.deepEqual(args, ["/desktop/prepare-restart", "POST"]);
    return { ready: false };
  };
  assert.match(await context.prepareDesktopUpdate(), /后台任务正在执行/);
  context.request = async () => { throw new Error("offline"); };
  assert.match(await context.prepareDesktopUpdate(), /无法确认后台任务状态/);
  context.request = async () => {
    context.ideaLibrary.draft = "等待时输入";
    return { ready: true, ticket: "synthetic" };
  };
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
});

test("release the restart reservation if typing resumes or installation is cancelled", async () => {
  const { context } = desktopFixture();
  const calls = [];
  context.request = async path => {
    calls.push(path);
    if (calls.length === 1) context.ideaLibrary.draft = "新的内容";
    return { ready: true, ticket: "synthetic" };
  };
  assert.match(await context.prepareDesktopUpdate(), /未保存/);
  context.ideaLibrary.draft = "";
  assert.equal(await context.prepareDesktopUpdate(), null);
  await context.cancelDesktopUpdate();
  await context.cancelDesktopUpdate();
  assert.deepEqual(calls, Array(2).fill(["/desktop/prepare-restart", "/desktop/cancel-restart?ticket=synthetic"]).flat());
});

test("a delayed ready result cannot authorize installation or cancel a later attempt", async () => {
  const { context } = desktopFixture();
  let time = 0;
  context.Date = { now: () => time };
  const calls = [];
  context.request = async path => {
    calls.push(path);
    time += calls.length === 1 ? 31000 : 0;
    return { ready: true, ticket: String(calls.length) };
  };
  assert.match(await context.prepareDesktopUpdate("old"), /过期/);
  assert.equal(await context.prepareDesktopUpdate("new"), null);
  await context.cancelDesktopUpdate("old");
  assert.equal(calls.length, 3);
  await context.cancelDesktopUpdate("new");
  assert.equal(calls.at(-1), "/desktop/cancel-restart?ticket=3");
});
