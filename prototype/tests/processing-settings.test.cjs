const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");
const source = file => readFileSync(require("node:path").join(__dirname, "..", file), "utf8");

test("the settings picker only inspects active document routes", async () => {
  const paths = [];
  const context = vm.createContext({
    $: () => null,
    request: async path => {
      paths.push(path);
      if (path === "/settings/model-routes") return { routes: {
        legacy: { source: "claude" }, polish: { source: "codex" }, analysis: { source: "codex" }
      }};
      if (path === "/settings/engines") return ["codex", "claude"].map(id => ({id, found:true}));
      return { models: [] };
    }
  });
  vm.runInContext(source("js/model-settings.js"), context);
  await context.inspectModelTools();
  assert.deepEqual(paths, ["/settings/model-routes", "/settings/engines", "/settings/engines/codex/models"]);
});

test("connection test releases the button on failure", async () => {
  const context = vm.createContext({
    request: async (path, method, body) => {
      assert.equal(path, "/settings/engines/codex/test");
      assert.equal(method, "POST");
      assert.equal(body.model, "example");
      return { ok: false };
    }
  });
  vm.runInContext(source("js/model-settings.js"), context);
  const button = {closest: () => ({querySelectorAll: () => [{value:"codex"}, {value:"example"}]})};
  await assert.rejects(context.testEngine(button), /未通过/);
  assert.equal(button.disabled, false);
});

test("existing permissions reflect the stored list, including previous submit grants", () => {
  const context = vm.createContext({
    document: {addEventListener() {}}, esc: String, ic: String, dateText: String,
    D: {agents: [{name:"legacy", scopes:'["submit","read"]'}, {name:"reader", scopes:["read"]}, {name:"paired", scopes:["cli_submit"]}]}
  });
  vm.runInContext(source("js/agent.js"), context);
  const html = context.connectedAgentRows();
  assert.equal(html.match(/投递链接与查询回执/g).length, 1);
  assert.equal(html.match(/通过 CLI 投递链接并查看自己的回执/g).length, 1);
  assert.equal(html.match(/读取文稿、灵感和整体数据/g).length, 2);
});

test("CLI history distinguishes previews, successes and denied calls", () => {
  const context = vm.createContext({document: {addEventListener() {}}});
  vm.runInContext(source("js/agent.js"), context);
  assert.equal(context.agentCallLabel("cli.stats followers.ok"), "查询粉丝数据 · 成功");
  assert.equal(context.agentCallLabel("cli.submit.denied"), "投递链接 · 已拒绝");
  assert.equal(context.agentCallLabel("cli.favorite.preview"), "修改收藏 · 已预览，等待确认");
  assert.equal(context.agentCallLabel("cli.refresh.failed"), "刷新粉丝数据 · 失败");
  assert.equal(context.agentCallLabel("lgk_ping"), "检查连接");
});

function pairing(writeText, overrides={}) {
  const requests = [];
  const context = vm.createContext({
    document:{addEventListener(){}}, $:()=>null, clearTimeout,
    navigator:{clipboard:{writeText}}, ...overrides,
    request: async (path, method, body) => {
      requests.push([path,method,JSON.stringify(body)]);
      if (method === "DELETE") return {ok:true};
      return {instructions:"temporary",pairing_id:"qa",expires_at:Date.now()/1000+300};
    }
  });
  vm.runInContext(source("js/agent.js"),context);
  return {requests,context,read:expression=>vm.runInContext(expression,context)};
}

test("copy starts only one authorization and requires a matching ping",async()=>{
  const copies=[];
  const {requests,context,read}=pairing(async text=>copies.push(text));
  await Promise.all([context.copyPairingInstructions(),context.copyPairingInstructions()]);
  assert.deepEqual(requests,[["/cli/pairing","POST","{}"]]);
  assert.deepEqual(copies,["temporary"]);
  assert.doesNotMatch(read("pairMessage"),/已连接|temporary/);
  const state={agents:[{id:"qa",name:"助手"}],calls:[{agent_id:"other",tool:"cli.ping.ok"}]};
  context.checkPairing(state);
  assert.match(read("pairMessage"),/等待/);
  state.calls[0].agent_id="qa";
  context.checkPairing(state);
  assert.match(read("pairMessage"),/已连接/);
  state.agents[0].revoked=1;
  context.checkPairing(state);
  assert.match(read("pairMessage"),/已断开/);
});

test("clipboard denial cancels the ticket, including early WebKit rejection",async()=>{
  const deny=async()=>{throw Error("denied")};
  for (const overrides of [{},{ClipboardItem:class {},Blob,navigator:{clipboard:{write:deny}}}]) {
    const {requests,context,read}=pairing(deny,overrides);
    await context.copyPairingInstructions();
    assert.deepEqual(requests[1],["/cli/pairing/qa","DELETE",undefined]);
    assert.match(read("pairMessage"),/撤销/);
    assert.equal(read("pendingPair"),null);
  }
});

test("expired authorization can be copied again",async()=>{
  const {context,requests,read}=pairing(async()=>{});
  await context.copyPairingInstructions();
  read("pendingPair.expires=0");
  context.checkPairing({agents:[]});
  assert.match(read("pairMessage"),/过期/);
  await context.copyPairingInstructions();
  assert.equal(requests.length,2);
  assert.match(read("pairMessage"),/已复制/);
});
