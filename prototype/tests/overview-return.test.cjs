const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const app = fs.readFileSync(require.resolve("../js/app.js"), "utf8");

function returnFromWork(hash, origin = "overview", arg) {
  const noop = () => {};
  let focused = false, y = 0;
  const link = { focus(options) { focused = options.preventScroll; } };
  const card = { getBoundingClientRect: () => ({ top: 603 - y }), querySelector: () => link };
  const body = {};
  const context = vm.createContext({
    URL, location: {hash}, history: {}, window: {addEventListener: noop},
    document: {body, activeElement: body, addEventListener: noop, documentElement: {style:{removeProperty:noop}}},
    mountLibraryNote: noop, renderTodayBar: noop, mountSubscriptions: noop,
    setInterval: noop, run: noop, readerTurn: null, workRound: null, reduced: true,
    interruptReaderMotion: noop, stopReading: noop, closeDrawer: noop, R: {}, drawerState: {},
    $: key => key === "#selBar" ? {} : key.startsWith("[data-feed-id") ? card : null,
    positionSubscriptionViewport: noop, startReaderMotion: noop,
    scrollY: 0, scrollTo: noop, scrollBy: (_,dy) => { y += dy; },
    origin, arg
  });
  vm.runInContext(app, context);
  // Retain the real hashchange and position recovery code, stubbing page construction only.
  vm.runInContext(`
    route = {name:"research",arg:"w102"};
    returnPosition = {name:origin,arg,selector:'[data-feed-id="w102"]',link:"a",top:183,y:420};
    render = () => {route = {name:origin,arg}};
    navigate({oldURL:"http://localhost/#/research/w102?from=overview"});
  `, context);
  return {y,focused};
}

test("default root and explicit overview both restore the work and its focus", () => {
  for (const hash of ["", "#/", "#/overview", "#/overview?source=test"]) {
    assert.deepEqual(returnFromWork(hash), {y:420,focused:true}, hash);
  }
});

test("leaving for another destination does not restore the previous list", () => {
  for (const hash of ["#/today", "#/settings", "#/unknown", "#/overview/other"]) {
    assert.deepEqual(returnFromWork(hash), {y:0,focused:false}, hash);
  }
  assert.deepEqual(returnFromWork("", "favorites", "ideas"), {y:0,focused:false});
  assert.deepEqual(returnFromWork("#/favorites", "favorites", "ideas"), {y:0,focused:false});
  assert.deepEqual(returnFromWork("#/favorites/ideas", "favorites", "ideas"), {y:420,focused:true});
});

test("overview redraw never clamps the live scroll while mounting an empty shell", () => {
  for (const hash of ["", "#/overview"]) {
    for (const y of [420, 520]) {
      const view = {style: {minHeight: ""}, offsetHeight: 1454};
      const ctx = {location: {hash}, route: {name: "overview"}, ALIAS: {}, ROUTES: {overview: true},
        $: key => key === "#view" && view, scrollY: y,
        renderRoute() {
          // WebKit clamps synchronously at the first layout read, before
          // the mounted sections bring the document back to its full height.
          const height = Math.max(860, parseFloat(view.style.minHeight) || 0);
          ctx.scrollY = Math.min(ctx.scrollY, height - 860);
        }};
      vm.runInNewContext(app.slice(app.indexOf("function routeParts"), app.indexOf("function renderRoute")) + "render(false)", ctx);
      assert.equal(ctx.scrollY, y);
      assert.equal(view.style.minHeight, "");
    }
  }
});
