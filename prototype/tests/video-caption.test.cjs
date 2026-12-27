const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync(require.resolve("../js/data.js"), "utf8");
const ui = fs.readFileSync(require.resolve("../js/ui.js"), "utf8");
const read = (start, end, file) => file.slice(file.indexOf(start), file.indexOf(end, file.indexOf(start)));
const context = vm.createContext({ D: { contents: [] } });
vm.runInContext(read("const compactText", "function previewDisclosure", ui) +
  read("function workTitle", "\n}", ui) + "\n}\n" +
  read("function videoCaption", "function normalize(", source), context);
const caption = context.videoCaption;

test("an exact title prefix never certifies shared text as a caption", () => {
  const title = "标题", body = title + "\n转写开头#保留";
  for (const cloud_member of [0, 1]) for (const includeTitle of [true,false]) {
    for (const row of [{body}, {post_body:body}, {body,caption_body:"标题 转写开头"}]) {
      assert.equal(caption({...row,title,cloud_member},includeTitle),"");
    }
  }
});

test("dedicated capture descriptions keep the original question in every view", () => {
  const title = "标题", description = "标题 原文问题？";
  for (const row of [{description},{post_description:description}]) {
    const f = {...row,title,body:"标题 转写",light:{summary:"摘要",tags:["分析问题？"]}};
    assert.equal(caption(f),"原文问题？");
    assert.equal(caption(f,true),description);
  }
  assert.equal(caption({title,description:title}),"");
});

test("summary projections, unknown web deliveries and derived tracks stay out", () => {
  const title = "标题", description = "派生 文本";
  for (const row of [{description_is_summary:true},{web_delivery:1},
    ...["summary","polished","transcript"].map(key=>({light:{[key]:"派生文本"}}))]) {
    assert.equal(caption({title,description,cloud_member:1,...row}),"");
  }
  assert.equal(caption({title,description,web_delivery:1,description_is_summary:false}),description);
});

test("only a linked saved description can caption a cloud subscription", () => {
  context.D.contents = [{id:"saved",post_description:"原简介"}];
  const f={title:"标题",cloudFeedId:"feed",description:"摘要"};
  assert.equal(caption({...f,id:"remote"}),"");
  assert.equal(caption({...f,id:"saved"}),"原简介");
});

test("legacy work metadata cannot replace personal tags or leak into the reader", () => {
  const cloud = fs.readFileSync(require.resolve("../js/cloud-light.js"), "utf8");
  const m = {tags:["分析问题？"],transcript:"文稿", summary:"摘要"};
  const ctx = vm.createContext({meta:()=>m,image:()=>null,publicLink:()=>null,esc:x=>x});
  vm.runInContext(read("function work(row)", "function overviewWork",cloud) +
    read("function detail(f)", "// The bridge",cloud),ctx);
  assert.deepEqual(ctx.work({id:"p",tags:["自建"]}).tags,["自建"]);
  const rendered = ctx.detail({id:"p"});
  assert.ok(!rendered.includes("分析问题？") && rendered.includes("文稿") && rendered.includes("摘要"));
  assert.deepEqual(m.tags,["分析问题？"]);
});

test("a long source title survives heading shortening without trusting the body",()=>{
  const title="第89集 | 创作如何继续？ "+"明确原文".repeat(15);
  const f={title,cloud_member:1,body:title+" 同标题转写",post_body:"AI 文本"};
  assert.equal(caption(f),"明确原文".repeat(15));
  assert.equal(caption(f,true),"");
  assert.equal(caption({...f,light:{transcript:title}}),"");
  assert.equal(caption({...f,title:"标题",body:"标题 原简介#话题"}),"");
  assert.equal(caption({...f,title:"企业案例分析标题 这段作者补充".repeat(6)}).startsWith("这段作者补充"),true);
});
