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
