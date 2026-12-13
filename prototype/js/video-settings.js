// Keep controls mounted while saving so focus and in-flight switch motion survive.
let videoWrites = Promise.resolve();
const pendingVideoChanges = [];

function videoSettingsSection(video, monitored) {
  const control = (key, label, hint, choices) => {
    const attrs = `data-video-pref="${key}" aria-label="${label}"`;
    const value = video[key];
    return row(label, hint, choices ?
      `<select class="btn" ${attrs} onchange="changeVideoSetting(this)">${choices.map(([id, name]) =>
        `<option value="${id}" ${id === value ? "selected" : ""}>${name}</option>`).join("")}</select>` :
      `<button class="switch${value ? " on" : ""}" role="switch" ${attrs} aria-checked="${value}"
        ${key === "clear_read_videos" && !video.video_cache_days ? "disabled" : ""}
        onclick="changeVideoSetting(this)"><i></i></button>`);
  };
  return `<section class="sgroup" id="video-settings"><h3>播放与缓存</h3>
    ${control("playback_mode", "默认播放方式", "在线播放使用平台播放器，本地播放需要已下载的视频。", [["online", "在线播放"], ["local", "本地播放"]])}
    ${control("auto_transcribe", "投递视频时自动转写", "投递视频后，自动获取字幕或在本机生成文稿。")}
    ${row("监测视频时自动转写", "仅为监测博主之后发布的视频生成文稿。", `
      <button class="switch${monitored ? " on" : ""}" role="switch" aria-label="监测视频时自动转写"
        aria-checked="${Boolean(monitored)}" onclick="saveMonitorTranscription(this)"><i></i></button>`)}
    ${control("auto_download", "自动下载", "投递或新收藏视频时，将允许下载的原片保存到本机。")}
    ${control("video_cache_days", "视频缓存期限", "清理缓存时保留文稿、链接和笔记。", [1, 3, 7, 15, 30, 0].map(n => [n, n ? n + " 天" : "永不清理"]))}
    ${control("clear_read_videos", "自动清理已读视频", "自动下载的视频标为已读 24 小时后清理。选择「永不清理」时停用。")}
    ${row("视频缓存占用", '<output id="video-cache-size" role="status">正在计算…</output>', `
      <button class="btn sm" type="button" id="video-cache-refresh" aria-label="刷新缓存占用" title="刷新缓存占用"
        onclick="refreshVideoCache()">${ic("refresh")}</button>
      <button class="btn" type="button" id="video-cache-clear" aria-describedby="video-cache-size" aria-expanded="false"
        aria-label="清理缓存" onclick="confirmAction(event,this,'清理缓存',clearVideoCache)" disabled>清理缓存</button>`)}
  </section>`;
}

function paintVideoPreferences() {
  const video = Object.assign({}, D.settings.video, ...pendingVideoChanges);
  if (!video.video_cache_days) video.clear_read_videos = false;
  document.querySelectorAll("#video-settings [data-video-pref]").forEach(el => {
    const key = el.dataset.videoPref;
    if (el.tagName === "SELECT") el.value = video[key];
    else {
      el.classList.toggle("on", video[key]);
      el.setAttribute("aria-checked", String(video[key]));
      if (key === "clear_read_videos") el.disabled = !video.video_cache_days;
    }
  });
}

function changeVideoSetting(el) {
  if (el.disabled) return;
  const key = el.dataset.videoPref;
  const value = el.tagName === "BUTTON" ? el.getAttribute("aria-checked") !== "true" :
    key === "video_cache_days" ? Number(el.value) : el.value;
  const change = { [key]: value };
  if (key === "video_cache_days" && value === 0) change.clear_read_videos = false;
  if ("video_cache_days" in change || "clear_read_videos" in change) disableVideoClear();
  pendingVideoChanges.push(change);
  paintVideoPreferences();
  videoWrites = videoWrites.then(async () => {
    try {
      D.settings.video = await request("/settings/video", "PUT", change);
    } catch (error) {
      toast("视频设置未保存，" + error.message);
    } finally {
      pendingVideoChanges.shift();
      paintVideoPreferences();
      if ("video_cache_days" in change || "clear_read_videos" in change) refreshVideoCache();
    }
  });
}

function videoCacheSize(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (bytes >= 1000 && i < units.length - 1) { bytes /= 1000; i++; }
  return Number(bytes.toFixed(1)) + " " + units[i];
}

let videoCacheRevision = 0;
let clearingVideoCache = false;

function disableVideoClear() {
  videoCacheRevision++;
  const button = document.getElementById("video-cache-clear");
  if (!button) return;
  if (activeConfirm?.button === button) cancelConfirm();
  button.disabled = true;
}

async function refreshVideoCache() {
  const output = document.getElementById("video-cache-size");
  if (!output || clearingVideoCache) return;
  disableVideoClear();
  const revision = videoCacheRevision;
  const retry = document.getElementById("video-cache-refresh");
  retry.disabled = true;
  try {
    const { bytes, clearable_bytes: available } = await request("/videos/cache");
    if (!output.isConnected || revision !== videoCacheRevision) return;
    if (![bytes, available].every(Number.isSafeInteger) || available < 0 || available > bytes) throw new Error();
    const canClear = available > 0 && D.settings.video.video_cache_days !== 0;
    output.textContent = "已占用 " + videoCacheSize(bytes) + (canClear ?
      "，可清理 " + videoCacheSize(available) + "。跳过使用中和受保护的视频。" :
      bytes ? "，暂无可清理的视频。" : "，暂无视频缓存。");
    document.getElementById("video-cache-clear").disabled = !canClear ||
      pendingVideoChanges.some(change => "video_cache_days" in change || "clear_read_videos" in change);
  } catch {
    if (revision === videoCacheRevision) output.textContent = "暂时无法读取缓存占用，请刷新重试。";
  } finally {
    retry.disabled = false;
  }
}

async function clearVideoCache() {
  if (clearingVideoCache) return;
  clearingVideoCache = true;
  disableVideoClear();
  document.getElementById("video-cache-size").textContent = "正在清理视频缓存…";
  try {
    const { cleared_bytes: cleared } = await request("/videos/cache/clear", "POST");
    if (!Number.isSafeInteger(cleared) || cleared < 0) throw new Error();
    toast(cleared ? "已清理 " + videoCacheSize(cleared) + " 视频缓存" : "暂无可清理的视频缓存");
  } catch {
    toast("无法确认清理结果，请查看最新缓存占用。");
  } finally {
    clearingVideoCache = false;
    await refreshVideoCache();
  }
}
