const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

function settings(request, days = 3) {
  const output = { isConnected: true }, clear = {}, refresh = {}, notices = [];
  const elements = { "video-cache-size": output, "video-cache-clear": clear, "video-cache-refresh": refresh };
  const ui = vm.createContext({
    D: { settings: { video: { video_cache_days: days } } }, activeConfirm: null,
    document: { getElementById: key => elements[key] }, request, toast: message => notices.push(message),
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../js/video-settings.js"), "utf8"), ui);
  return { ui, output, clear, refresh, notices };
}

test("Missing or malformed usage never implies empty storage or permits removal", async () => {
  for (const value of [null, {}, { bytes: 3, clearable_bytes: 4 }, { bytes: -1, clearable_bytes: 0 }]) {
    const { ui, output, clear, refresh } = settings(async () => value);
    await ui.refreshVideoCache();
    assert.match(output.textContent, /无法读取/);
    assert.ok(clear.disabled && !refresh.disabled);
  }
});

test("A stale response cannot re-enable removal after a newer protected result", async () => {
  let resolve;
  const { ui, output, clear } = settings(() => new Promise(done => { resolve = done; }));
  const first = ui.refreshVideoCache(), delayed = resolve;
  const second = ui.refreshVideoCache();
  resolve({ bytes: 3000000, clearable_bytes: 0 });
  await second;
  delayed({ bytes: 4000000, clearable_bytes: 1000000 });
  await first;
  assert.match(output.textContent, /3 MB/);
  assert.ok(clear.disabled);
});

test("Never protects cache, clear reports server result and re-reads usage", async () => {
  let bytes = 6000000;
  const calls = [];
  const { ui, output, clear, notices } = settings(async (url, method) => {
    calls.push([url, method]);
    if (method === "POST") bytes = 5000000;
    return { bytes, clearable_bytes: bytes - 5000000, cleared_bytes: 1000000 };
  }, 0);
  await ui.refreshVideoCache();
  assert.ok(clear.disabled);
  ui.D.settings.video.video_cache_days = 3;
  await ui.refreshVideoCache();
  assert.ok(!clear.disabled);
  await Promise.all([ui.clearVideoCache(), ui.clearVideoCache()]);
  assert.deepEqual(calls.slice(2), [["/videos/cache/clear", "POST"], ["/videos/cache", undefined]]);
  assert.match(notices[0], /1 MB/);
  assert.match(output.textContent, /5 MB/);
  assert.ok(clear.disabled);
});
