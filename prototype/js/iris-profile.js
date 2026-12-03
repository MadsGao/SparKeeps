let irisProfile = { name: "Iris", size: "m", color: "#e989ab", shape: "std", prop: "" };
function ghostMarkup(px = null, extra = "", look = irisProfile) {
  return `<iris-ghost aria-hidden="true" look="${esc(JSON.stringify(look))}" ${px ? `px="${px}"` : ""} ${extra}></iris-ghost>`;
}
function syncIrisIdentity() {
  for (const host of $$("iris-ghost:not([lab])")) host.setAttribute("look", JSON.stringify(irisProfile));
  for (const name of $$("[data-iris-name]")) name.textContent = irisProfile.name;
  const noteButton = $(".note-assistant");
  if (noteButton) {
    noteButton.title = "问 " + irisProfile.name;
    noteButton.setAttribute("aria-label", noteButton.title);
  }
  const launcher = $("#iris-launch");
  launcher.hidden = false;
  launcher.setAttribute("aria-label", "和 " + irisProfile.name + " 聊聊");
  $("#selBar .ai").lastChild.textContent = "问 " + irisProfile.name;
  const input = $("#work-question");
  if (input) {
    input.placeholder = "跟 " + irisProfile.name + " 说点什么…";
    input.setAttribute("aria-label", input.placeholder);
    syncComposer();
  }
}
async function startIris() {
  irisProfile = await request("/iris/profile");
  $("#iris-launch").innerHTML = ghostMarkup(52);
  syncIrisIdentity();
}
async function editIrisLook() {
  const { CLIP, STATES } = await import("./iris-appearance.js?v=feab3d99a0");
  const draft = { ...irisProfile };
  const shapes = { std:"标准型", tall:"高个型", box:"方团型", wisp:"飘逸型" };
  const props = { "":"无", crown:"皇冠", sprout:"小芽", glasses:"眼镜", hat:"安全帽", phones:"耳机", cap:"棒球帽" };
  const palette = { "#a28de2":"紫", "#e989ab":"粉", "#eaa283":"橙", "#efd67a":"黄", "#90d7bd":"绿", "#88bce3":"蓝", "#acadb8":"灰" };
  function choices(key, title, items) {
    return `<fieldset><legend>${title}</legend><div class="look-choices" data-group="${key}">${Object.entries(items).map(([value,label]) =>
      `<label><input type="radio" name="${key}" value="${value}" ${draft[key] === value ? "checked" : ""}>
        <span>${key === "size" ? "" : ghostMarkup(38, "lab thumbnail", { ...draft, [key]:value })}${label}</span></label>`).join("")}</div></fieldset>`;
  }
  const options = items => Object.entries(items).map(([key,item]) => `<option value="${esc(key)}">${esc(item.n)}</option>`).join("");
  const sheet = openOverlay(`<form class="iris-editor">
    <div class="look-preview">${ghostMarkup(null, "lab")}<strong></strong></div>
    <div class="look-controls"><header><h3>助理形象</h3><button type="button" class="ibtn" aria-label="关闭" onclick="closeOverlay()">${ic("x")}</button></header>
    <label class="look-name">名字<input name="name" required maxlength="24" value="${esc(draft.name)}"></label>
    <fieldset><legend>颜色</legend><div class="look-swatches">${Object.entries(palette).map(([color,label]) =>
      `<button type="button" class="sw" style="background:${color}" data-color="${color}" aria-label="${label}色"></button>`).join("")}
      <label class="sw custom"><input type="color" aria-label="自定义颜色" name="color" value="${esc(draft.color)}"></label></div></fieldset>
    ${choices("shape","体型",shapes)}${choices("prop","配件",props)}${choices("size","对话里的大小",{s:"小",m:"中",l:"大"})}
    <details><summary>动作与表情实验室</summary><div class="look-fields">
      <label>表情<select name="pose">${options(STATES)}</select></label>
      <label>动作<select name="clip">${options(CLIP)}</select></label></div>
      <button class="btn sm" type="button" data-play>播放动作</button></details>
    <footer><button type="button" class="btn ghost" onclick="closeOverlay()">取消</button><button class="btn primary">保存形象</button></footer>
    </div></form>`, "look-sheet");
  const form = sheet.querySelector("form"), fields = form.elements;
  const preview = form.querySelector(".look-preview iris-ghost");
  fields.pose.value = "idle";
  fields.clip.value = "breathe";
  function update() {
    for (const key of ["name", "shape", "prop", "size", "color"]) draft[key] = fields[key].value.trim();
    form.querySelector(".look-preview strong").textContent = draft.name;
    preview.setAttribute("look", JSON.stringify(draft));
    preview.setAttribute("pose", fields.pose.value);
    for (const thumbnail of form.querySelectorAll("[thumbnail]")) {
      const input = thumbnail.closest("label").querySelector("input");
      thumbnail.setAttribute("look", JSON.stringify({ shape:draft.shape, prop:draft.prop, color:draft.color, [input.name]:input.value }));
    }
    for (const button of form.querySelectorAll("[data-color]")) {
      const selected = button.dataset.color === draft.color.toLowerCase();
      button.classList.toggle("on", selected);
      button.setAttribute("aria-pressed", String(selected));
    }
    fields.color.parentElement.classList.toggle("on", !palette[draft.color.toLowerCase()]);
  }
  form.oninput = update;
  form.querySelector(".look-swatches").onclick = event => {
    const button = event.target.closest("[data-color]");
    if (button) { fields.color.value = button.dataset.color; update(); }
  };
  form.querySelector("[data-play]").onclick = () => preview.playClip(fields.clip.value);
  update();
  form.onsubmit = event => {
    event.preventDefault();
    const save = form.querySelector(".primary");
    save.disabled = true;
    run(async () => {
      try {
        irisProfile = await request("/iris/profile", "PUT", { ...draft });
        if (sheet.isConnected) closeOverlay();
        syncIrisIdentity();
        if (route.name === "settings") render(false);
      } finally { save.disabled = false; }
    });
  };
}
