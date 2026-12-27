const test = require("node:test");
const assert = require("node:assert/strict");
const { downloadView, target, busy } = require("../js/immersive-player.js");

test("unknown total never fabricates progress, zero is measured", () => {
  for (const state of ["queued", "running", "waiting"]) {
    const job = { state, bytes: 5000000, progress: null };
    assert.ok(busy(job));
    assert.doesNotMatch(downloadView(job).label, /%/);
    assert.equal(downloadView({ ...job, total: 8000000 }).percent, 62.5);
    assert.equal(downloadView({ ...job, progress: 0 }).percent, 0);
  }
  assert.match(downloadView({ state: "waiting", error_code: "DISK_FULL" }).label, /空间不足/);
  assert.match(downloadView({ state: "failed" }).label, /重试/);
  assert.equal(downloadView({ state: "cancelled" }).icon, "download");
  assert.deepEqual(downloadView({ state: "done" }), { hidden: true });
  assert.equal(downloadView({ state: "unavailable" }).icon, "blocked");
});

test("unreadable embed remains mounted even with a queued timestamp", () => {
  for (const snapshot of [undefined, () => ({ time: 5 }), () => null]) {
    assert.equal(target({ capabilities: { progress: true }, snapshot }, 19), null);
  }
  assert.equal(target({ capabilities: { progress: false } }, 0), null);
});

test("read fresh state at handoff, preserve pause, volume, mute and rate", () => {
  const state = { time: 20, paused: true, volume: .31, muted: false, playbackRate: 1.5 };
  const embed = { capabilities: { progress: true }, snapshot: () => ({ ...state }) };
  assert.deepEqual(target(embed), state);
  state.time = 22;
  assert.deepEqual(target(embed, 0), { ...state, time: 0, paused: false });
  assert.deepEqual(target(null, null, state), state);
});

const { ReaderPlayback } = require("../js/immersive-player.js");
function reader(api) {
  return Object.assign(Object.create(ReaderPlayback.prototype), {
    item: { id: "sample" }, api, slot: { isConnected: true }, life: new AbortController(),
    job: { state: "idle" }, button: { getAttribute: () => "false" }, paint() {},
  });
}

test("duplicate starts collapse, cancellation clears pending jump, retry starts once", async () => {
  let starts = 0;
  const playback = reader({
    async start() { return { state: ++starts === 2 ? "failed" : "running" }; },
    async cancel() { return { state: "cancelled" }; },
  });
  await Promise.all([playback.action(), playback.action()]);
  assert.equal(starts, 1);
  playback.pending = 37;
  await playback.action();
  assert.equal(playback.pending, null);
  assert.equal(playback.job.state, "cancelled");
  await playback.action();
  assert.equal(playback.job.state, "failed");
  await playback.action();
  assert.equal(playback.job.state, "running");
  assert.equal(starts, 3);
});

test("detached reader ignores late completion and existing files win", async () => {
  const playback = reader({ async start() { return {state:"done", media:"clip"}; } });
  const action = playback.action();
  playback.slot.isConnected = false;
  await action;
  assert.notEqual(playback.job.state, "done");
  playback.slot.isConnected = true;
  playback.local = "clip";
  playback.job = { state: "done" };
  playback.update({ state: "failed" });
  assert.equal(playback.job.state, "done");
});

test("platform denial cannot become retry, lost clock cannot trigger handoff", () => {
  assert.equal(downloadView({state:"failed",error_code:"PLATFORM_DENIED"}).icon, "blocked");
  assert.equal(downloadView({state:"failed",error_code:"DOWNLOAD_RESTRICTED"}).icon, "refresh");
  assert.equal(target({capabilities:{progress:true},snapshot(){throw Error("detached");}}), null);
});

const { floatingRect, followOffset } = require("../js/immersive-player.js");

test("cached player reaches all four viewport edges with no download target", () => {
  for (const [w,h] of [[1268,846],[390,660],[360,760]]) {
    const a = floatingRect(-30, -60, 324, w, h, false);
    const b = floatingRect(w, h, 324, w, h, false);
    assert.equal(a.x, 0);
    assert.equal(a.y, 0);
    assert.equal(b.x + b.width, w);
    assert.equal(b.y + b.height, h);
    assert.equal(b.button, undefined);
    assert.equal(b.width * 9 / 16, b.height);
  }
});

test("download action follows its player and flips away from the viewport edge", () => {
  for (const [x,y,w,h] of [[0,0,1268,846],[1268,846,1268,846],[370,0,390,660],[30,400,360,760],[30,10,360,220]]) {
    const box = floatingRect(x,y,324,w,h,true);
    const btn = box.button;
    assert.ok(btn.x >= 0 && btn.y >= 0 && btn.x+40 <= w && btn.y+40 <= h);
    assert.ok(btn.x+40 <= box.x || btn.x >= box.x+box.width || btn.y+40 <= box.y || btn.y >= box.y+box.height);
  }
});

test("a cue click resumes following and visible cues do not scroll", () => {
  const r = reader({});
  r.following = false;
  r.job = {state:"running"};
  r.saved = {};
  const previous = globalThis.toast, clock = globalThis.mmss;
  try {
    globalThis.toast = () => {};
    globalThis.mmss = String;
    r.jump(17.84);
    assert.equal(r.following, true);
    assert.equal(r.pending, 17.84);
  } finally {
    if (previous === undefined) delete globalThis.toast;
    else globalThis.toast = previous;
    if (clock === undefined) delete globalThis.mmss;
    else globalThis.mmss = clock;
  }
  assert.equal(followOffset({top:480,bottom:580,height:100},846),0);
  assert.equal(followOffset({top:476,bottom:1776,height:1300},844),348);
});

test("cleared deferred downloads return to idle only after a confirmed cache miss", async () => {
  const r = reader({status: async () => ({state:"done",media:"clip"}), subscribe: () => () => {}});
  r.job = {state:"done"};
  r.stayOnline = true;
  await r.syncMedia(null);
  assert.equal(r.stayOnline, true);
  r.api.status = async () => { throw Error("offline"); };
  await r.syncMedia(null);
  assert.equal(r.stayOnline, true);
  r.api.status = async () => ({state:"idle",media:null});
  await r.syncMedia(null);
  assert.equal(r.stayOnline, false);
  assert.equal(r.job.state, "idle");
  assert.ok(!downloadView(r.job).hidden);
});

test("a stale detail refresh cannot undo cancellation or hide retry", () => {
  const r = reader({});
  r.job = {state:"cancelled"};
  r.ready = () => { throw Error("unexpected handoff"); };
  r.syncMedia("old-clip");
  assert.equal(r.job.state, "cancelled");
});

test("portrait and square floating players keep intrinsic ratio and external action in bounds", () => {
  for (const ratio of [9/16, 896/1628, 1, 896/539, 2.4]) {
    for (const [w,h] of [[760,846], [1268,846], [390,620], [500,245]]) {
      for (const [x,y] of [[0,0], [w,h], [30,42]]) {
        const box = floatingRect(x,y,640,w,h,true,ratio);
        const btn = box.button;
        assert.ok(Math.abs(box.width / box.height - ratio) < 1e-6);
        assert.ok(box.x + box.width <= w && box.y + box.height <= h);
        assert.ok(btn.x >= 0 && btn.y >= 0 && btn.x+40 <= w && btn.y+40 <= h);
        assert.ok(btn.x+40 <= box.x || btn.x >= box.x+box.width || btn.y+40 <= box.y || btn.y >= box.y+box.height);
      }
    }
  }
});

const { mediaRatio, embedRatio, stageSize } = require("../js/immersive-player.js");
const baseRatio = 896 / 539;
test("poster dimensions never stand in for video or override Douyin's canvas", () => {
  const src = "https://player.bilibili.com/player.html?bvid=BV1EUykz1EF1";
  const item = { platform: "bilibili", cover_width: 438, cover_height: 330 };
  assert.equal(embedRatio(item, src), null);
  Object.assign(item, { video_width: 720, video_height: 1270 });
  assert.equal(embedRatio(item, src), 720 / 1270);
  assert.equal(embedRatio(item, src + "&p=2"), null);
  assert.equal(embedRatio({ ...item, platform: "douyin" }, src), null);
  for (const w of [NaN, Infinity, 0, -1, 65537, "1920"]) assert.equal(mediaRatio(w, 1080), null);
});

test("stage centres a decoded video and bounds manuscript travel in both directions", () => {
  for (const [w,h] of [[1190,860],[480,860],[780,510],[320,450]]) {
    const poster = stageSize(w, h, baseRatio, null);
    for (const ratio of [4/3, 9/16, 16/9, 2.39, 1/4, 8]) {
      const box = stageSize(w, h, baseRatio, ratio);
      assert.ok(Math.abs(box.width / box.height - box.ratio) < .0001);
      assert.ok(box.width <= poster.width + .001);
      assert.ok(box.height <= Math.min(h - 132, 600));
      assert.ok(Math.abs(box.height + box.reserve - poster.height) <= 48.001);
    }
  }
  assert.equal(stageSize(1190,860,baseRatio,4/3).width, 800);
  assert.equal(stageSize(1190,860,baseRatio,9/16).width, 337.5);
  assert.equal(stageSize(480,860,baseRatio,9/16).ratio, 9/16);
  assert.equal(stageSize(480,860,baseRatio,9/16,true).ratio, baseRatio);
});
