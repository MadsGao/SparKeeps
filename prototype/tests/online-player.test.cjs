const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

const window = {};
const document = { createElement(tag) {
  assert.equal(tag, "iframe");
  return { style: {}, remove() { this.removed = true; } };
} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../js/online-player.js"), "utf8"), { window, document, URL });
const { describe, mount } = window.onlinePlayer;

test("Bilibili supports an initial second and part, never claims live control", () => {
  const video = { platform: "bilibili", url: "https://www.bilibili.com/video/BV1B7411m7LV?p=3&token=secret" };
  const host = { replaceChildren(node) { this.frame = node; } };
  const player = mount(host, video, { start: 35.4 });
  assert.equal(host.frame.src, "https://player.bilibili.com/player.html?bvid=BV1B7411m7LV&p=3&t=35&autoplay=0");
  assert.equal(host.frame.referrerPolicy, "no-referrer");
  assert.equal(player.capabilities.start, true);
  assert.equal(player.capabilities.seek, false);
  assert.equal(player.capabilities.progress, false);
  assert.equal(player.seek(123), false);
  const first = host.frame;
  mount(host, video, { start: 90 });
  player.destroy();
  assert.ok(first.removed && !host.frame.removed);
  assert.match(host.frame.src, /t=90/);
  assert.match(describe({ platform: "bilibili", external_id: "av123" }, {start: Infinity}).src, /aid=123&autoplay=0$/);
});

test("Douyin preserves string IDs, has no start or progress protocol", () => {
  const item = { platform: "douyin", external_id: "7356906132482428172" };
  const embed = describe(item, { start: 6 });
  assert.equal(embed.src, "https://open.douyin.com/player/video?vid=7356906132482428172&autoplay=0");
  assert.ok(Object.values(embed.capabilities).every(value => !value));
  for (const bad of [null, { ...item, platform: "tiktok" }, { ...item, external_id: Number(item.external_id) },
    { platform: "douyin", url: "https://evildouyin.com/video/" + item.external_id },
    { ...item, external_id: item.external_id + "&autoplay=1" }]) assert.equal(mount(null, bad), null);
});

test("synced identifiers fall back to canonical official video URLs", () => {
  const external_id = "8d34eceb-d5bd-47df-a130-685e53eec64c";
  const url = "https://www.bilibili.com/video/BV1B7411m7LV?p=3&token=hidden";
  assert.equal(describe({platform: "bilibili", external_id, url}).src,
    "https://player.bilibili.com/player.html?bvid=BV1B7411m7LV&p=3&autoplay=0");
  const path = "/video/7356906132482428172";
  assert.equal(describe({platform: "douyin", external_id, url: "https://www.douyin.com" + path}).src,
    "https://open.douyin.com/player/video?vid=7356906132482428172&autoplay=0");
  for (const host of ["http://www.douyin.com", "https://notdouyin.com", "https://user@douyin.com"]) {
    assert.equal(describe({platform: "douyin", external_id, url: host + path}), null);
  }
});

test("video metadata overrides poster shape, only embedded Douyin adds its controls", () => {
  const { dimensions } = window.onlinePlayer;
  const item = { platform: "douyin", cover_width: 330, cover_height: 441 };
  assert.equal(dimensions(item, false).ratio, 9/16);
  assert.equal(dimensions({platform:"bilibili"}).ratio, 16/9);
  Object.assign(item, { video_width: 3840, video_height: 2160 });
  assert.equal(dimensions(item).ratio, 896 / 539);
  assert.equal(dimensions(item, false).ratio, 16/9);
  assert.equal(dimensions({...item, video_height: 0}, false).ratio, 9/16);
});

test("embedded Douyin keeps its fixed control canvas across source aspect ratios", () => {
  const { dimensions } = window.onlinePlayer;
  const embedded = { platform: "douyin", video_width: 1440, video_height: 1080 };
  const canvas = 896 / 539;
  assert.equal(dimensions(embedded, true).ratio, canvas);
  assert.equal(dimensions({ ...embedded, video_width: 1080, video_height: 1920 }, true).ratio, canvas);
  assert.equal(dimensions({ ...embedded, video_width: 2560, video_height: 1440 }, true).ratio, canvas);
  assert.equal(dimensions(embedded, false).ratio, 4 / 3);
  assert.equal(dimensions({ ...embedded, video_width: 1080, video_height: 1920 }, false).ratio, 9 / 16);
});

test("Douyin scales its original frame on host resize and disconnects on destroy", () => {
  let observe, disconnected = false;
  class ResizeObserver {
    constructor(fn) { observe = fn; }
    observe() {}
    disconnect() { disconnected = true; }
  }
  const env = { window: {}, document, URL, ResizeObserver };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../js/online-player.js"), "utf8"), env);
  const host = {clientWidth: 448, replaceChildren(node) { this.frame = node; }};
  const item = {platform:"douyin",external_id:"7356906132482428172",video_width:1280,video_height:720};
  const adapter = env.window.onlinePlayer.mount(host,item);
  const frame = host.frame;
  assert.equal(frame.style.transform, "scale(0.5)");
  assert.equal(frame.style.height, "539px");
  observe([{contentRect:{width:224}}]);
  assert.equal(frame.style.transform, "scale(0.25)");
  adapter.resize({...item,video_width:720,video_height:1280});
  assert.equal(frame.style.height, "539px");
  assert.equal(host.frame, frame);
  adapter.destroy();
  assert.ok(disconnected && frame.removed);
});

test("location prefers a supported seek, leaves unsupported frames alone", () => {
  const { locate } = window.onlinePlayer;
  const live = { capabilities: { seek: true }, seek(t) { this.time = t; }, restart() { assert.fail(); } };
  assert.equal(locate(live, 8.25), "seek");
  assert.equal(live.time, 8.25);
  for (const time of [-1, Infinity, NaN, null]) assert.equal(locate(live, time), false);
  assert.equal(locate({ capabilities: { seek: false }, seek() { assert.fail(); } }, 12), false);
});

test("only the final Bilibili request replaces the frame, zero resets, close cancels", () => {
  const pending = new Map(), frames = [];
  const host = { replaceChildren(f) { f.parentNode = this; frames.push(f); } };
  const frame = () => ({
    style: {}, setAttribute(k,v) { this[k]=v; },
    cloneNode() { return {...this}; },
    replaceWith(f) { this.remove(); host.replaceChildren(f); },
    remove() { this.parentNode = null; }
  });
  const context = { window:{}, document:{createElement:frame}, URL,
    setTimeout(fn) { pending.set(fn, fn); return fn; }, clearTimeout(fn) { pending.delete(fn); } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../js/online-player.js"), "utf8"), context);
  const { mount, locate } = context.window.onlinePlayer;
  const handle = mount(host, { platform:"bilibili", url:"https://www.bilibili.com/video/BV1B7411m7LV?p=2&secret=private" });
  for (const t of [1, 5, 28.7]) assert.equal(locate(handle,t),"restart");
  assert.equal(pending.size,1);
  [...pending.keys()][0]();
  assert.equal(frames.length,2);
  assert.equal(frames[0].parentNode,null);
  assert.equal(frames[1].src,"https://player.bilibili.com/player.html?bvid=BV1B7411m7LV&p=2&autoplay=1&t=28");
  assert.equal(frames[1].referrerPolicy,"no-referrer");
  locate(handle,0);
  [...pending.keys()][0]();
  assert.equal(new URL(frames[2].src).searchParams.get("t"),"0");
  locate(handle,32);
  handle.destroy();
  assert.equal(pending.size,0);
  assert.equal(locate(handle,8),false);
});


test("the desktop sets the official embed policy before assigning src", () => {
  class ResizeObserver {
    observe() {}
    disconnect() {}
  }
  const desktopWindow = { webkit: { messageHandlers: { desktopUpdates: {} } } };
  const frameDocument = { createElement() {
    return {
      style: {},
      set src(value) {
        assert.equal(this.referrerPolicy, "strict-origin-when-cross-origin");
        this.url = new URL(value);
      },
    };
  } };
  const source = fs.readFileSync(path.join(__dirname, "../js/online-player.js"), "utf8");
  vm.runInNewContext(source, { window: desktopWindow, document: frameDocument, URL, ResizeObserver });
  const host = { clientWidth: 896, replaceChildren(frame) { this.frame = frame; } };
  for (const [platform, external_id, domain] of [
    ["douyin", "7714746727739264282", "open.douyin.com"],
    ["bilibili", "BV1Zs411876q", "player.bilibili.com"],
  ]) {
    desktopWindow.onlinePlayer.mount(host, { platform, external_id });
    assert.equal(host.frame.url.hostname, domain);
    assert.equal(host.frame.url.protocol, "https:");
  }
  assert.equal(desktopWindow.onlinePlayer.mount(host, { platform: "x", external_id: "123" }), null);
});

test("an explicit play request opts into autoplay and preserves the public fallback", () => {
  const host = { replaceChildren(node) { this.frame = node; } };
  const item = {
    platform: "bilibili",
    url: "https://www.bilibili.com/video/BV1B7411m7LV?p=3&token=secret",
  };
  mount(host, item, { autoplay: true, start: 12 });
  assert.equal(host.frame.allow, "autoplay; fullscreen");
  assert.equal(new URL(host.frame.src).searchParams.get("autoplay"), "1");
  assert.equal(describe(item).original, "https://www.bilibili.com/video/BV1B7411m7LV?p=3");
  assert.equal(window.onlinePlayer.stageRatio, 896 / 539);
});
