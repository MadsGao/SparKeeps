const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const events = { addEventListener() {} };
const ui = vm.createContext({ document: events, window: events, matchMedia: () => events });
for (const file of ["icons", "ui", "shell"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../js", file + ".js"), "utf8"), ui);
}
const jobs = (kind, count) => Array.from({length: count}, () => ({kind, state:"waiting", error_code:"COMPONENT_CAPTURE"}));
const summary = (...groups) => ui.captureSummary(groups.flat().filter(ui.captureWaits)).text;

test("浏览器组件等待数量按类型拆分，忽略非组件等待及运行中任务", () => {
  assert.equal(summary(jobs("submit", 26), jobs("monitor", 6)),
    "26 条链接已保存，另有 6 个博主监测任务等待处理。");
  assert.equal(summary(jobs("submit", 2)), "2 条链接已保存。");
  assert.equal(summary(jobs("monitor", 3)), "3 个博主监测任务等待处理。");
  assert.equal(summary(jobs("submit", 1), jobs("metrics", 2), jobs("monitor", 1), jobs("other", 2),
    {kind:"login",state:"waiting",error_code:"COMPONENT_DRIVER"},
    {kind:"monitor",state:"running",error_code:"COMPONENT_CAPTURE"},
    {kind:"monitor",state:"waiting",error_code:"LOGIN_REQUIRED"}),
    "1 条链接已保存，另有 2 个创作数据更新任务、1 个博主监测任务、2 个其他任务、1 个账号登录任务等待处理。");
  assert.equal(summary(), "");
});

test("仅无作者的待补全作品省去头像和分隔符，平台与时间仍可见", () => {
  for (const name of ["", "  ", null]) {
    const html = ui.workSource({link_pending:1, ago:"10:55"}, {pf:"抖音", name});
    assert.match(html, /aria-label="抖音"/);
    assert.match(html, /<time>10:55<\/time>/);
    assert.doesNotMatch(html, /class="avatar"|class="sep"|<span><\/span>/);
  }
  for (const [link_pending, name] of [[0, "作者"], [0, ""], [1, "作者"]]) {
    ui.creator = {name, pf:"抖音", hue:210};
    assert.equal(ui.workSource({link_pending, ago:"10:55"}, ui.creator),
      vm.runInContext('avatar(creator) + src(creator, "10:55")', ui));
  }
});

test("信息已获取时，封面和文稿分别反映真实状态，原片按需加载", () => {
  const source = fs.readFileSync(path.join(__dirname, "../js/overlays.js"), "utf8");
  const scope = vm.createContext({esc: value => value, jobState: {waiting: "等待处理", failed: "失败"}});
  vm.runInContext(source.slice(source.indexOf("function intakeStep"), source.indexOf("async function runIntake")) +
    source.slice(source.indexOf("function captureSteps"), source.indexOf("async function watchIntake")), scope);
  const html = scope.captureSteps({info:{state:"done"},cover:{state:"failed"},transcript:{state:"waiting"},video:{state:"missing"}});
  assert.match(html, /封面<\/b><span>失败/);
  assert.match(html, /文稿<\/b><span>等待处理/);
  assert.match(html, /原片<\/b><span>按需加载/);
  assert.doesNotMatch(html, /已缓存|本地转写/);
  const owned = scope.captureSteps({info:{state:"done"},cover:{state:"done"},
    transcript:{state:"done",engine:"mlx-whisper"},video:{state:"missing"}}, "douyin");
  assert.match(owned, /文稿<\/b><span>本地转写/);
  assert.match(owned, /原片<\/b><span>未保存/);
});

test("平台拒绝、限流与组件校验单独说明", () => {
  for (const [error_code, label] of [["PLATFORM_DENIED", "平台拒绝读取"],
    ["PLATFORM_RATE_LIMIT", "访问过于频繁"], ["COMPONENT_MISSING", "缺少采集浏览器或驱动"],
    ["COMPONENT_CAPTURE_DAMAGED", "采集组件需要重新安装"], ["COMPONENT_SIGNATURE", "组件未通过安全校验"]]) {
    assert.equal(ui.taskLabel({error_code}), label);
  }
});

test("普通投递只发送链接，不显示逐条授权", async () => {
  const source = fs.readFileSync(path.join(__dirname, "../js/overlays.js"), "utf8");
  const sheet = { isConnected: false };
  let html, sent;
  const scope = vm.createContext({
    $: selector => selector === ".sheet" ? sheet : { value: "分享 https://www.douyin.com/video/123", focus() {} },
    openOverlay: markup => { html = markup; return sheet; },
    esc: v => v, ic: () => "", pfIcon: () => "", setTimeout: () => {},
    request: async (path, method, body) => { sent = [path, method, JSON.stringify(body)]; },
    run: fn => fn(), refreshActiveJobs() {}, loadLibrary() {}, route: {name: "research"}
  });
  vm.runInContext(source.slice(source.indexOf("function intakeLink"), source.indexOf("function captureSteps")), scope);
  scope.openIntake();
  assert.doesNotMatch(html, /checkbox|授权/);
  await scope.runIntake();
  assert.deepEqual(sent, ["/contents", "POST", JSON.stringify({url:"https://www.douyin.com/video/123"})]);
});

test("详情使用转写阶段，不把缺失或 AI 任务当作运行中", () => {
  const state = (state, extra={}) => ui.transcriptStatus({id:"item", jobs:[{kind:"analyze",state:"running"}],
    capture:{transcript:{state,...extra}}});
  assert.match(state("off"), /生成完整文稿/);
  assert.match(state("missing"), /尚未安排转写/);
  assert.doesNotMatch(state("missing"), /button|排队中|正在/);
  assert.match(state("queued"), /文稿排队中/);
  assert.match(state("running",{step:"查找平台字幕"}), /查找平台字幕/);
  assert.match(state("failed",{id:"job",error:"解码失败"}), /解码失败.*retryJob\('job'\)/);
  assert.match(state("waiting",{error_code:"ASR_NOT_CONFIGURED"}), /启用本地转写/);
  const blocked = state("failed",{id:"old",error_code:"DOWNLOAD_RESTRICTED",error:"平台未允许下载"});
  assert.match(blocked,/重试转写/);
  assert.doesNotMatch(blocked,/平台未允许下载|生成完整文稿/);
  const denied = ui.transcriptStatus({id:"item", capture:{transcript:{kind:"process",state:"failed",
    id:"job",error_code:"PLATFORM_DENIED",error:"平台返回 HTTP 403"}}});
  assert.match(denied, /前往任务中心/);
  assert.match(denied, /平台暂时拒绝读取/);
});

test("缺失、完整性损坏、签名失败和正常下载等待分别提示", () => {
  const src = fs.readFileSync(path.join(__dirname, "../js/task-center.js"), "utf8");
  vm.runInContext(src.slice(src.indexOf("function taskFailure"),src.indexOf("\n}",src.indexOf("function taskFailure"))+2),ui);
  const reason = (error_code, state="failed") => ui.taskFailure({error_code,state,kind:"submit"})[0];
  assert.match(reason("COMPONENT_MISSING"), /缺少/);
  assert.match(reason("COMPONENT_SIGNATURE"), /安全校验/);
  assert.match(reason("COMPONENT_CAPTURE_DAMAGED","waiting"), /完整性校验/);
  assert.match(reason("COMPONENT_CAPTURE","waiting"), /安装后会自动继续/);
});
