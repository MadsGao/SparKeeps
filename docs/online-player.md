# 在线播放与视频设置

## 嵌入契约

`prototype/js/online-player.js` 提供同步接口。传入单独的容器并由调用方设置高度。作品 ID 使用字符串，尤其是抖音的长整数。只构造两家官方播放器的地址，不转发原链接查询串、账号或令牌。只对用户选中的视频挂载。

```js
const settings = await request("/settings/video");
const item = {platform: "bilibili", external_id: "BV1B7411m7LV"};
const info = window.onlinePlayer.describe(item);
if (settings.playback_mode === "online" && info) {
  const player = window.onlinePlayer.mount(container, item, {start: 35});
  // 调用方保存 player，离开时调用 player.destroy()。
  // player.seek(90) 返回 false。B 站可在用户确认重新加载时再次 mount。
}
```

`describe(item, {start})` 返回 `{src, capabilities}`，`mount` 返回 `{capabilities, seek, destroy}`。无有效嵌入时两者均返回 null，调用方先销毁上个播放器并提供原站入口。即使成功挂载也要保留原站入口，无法从 iframe 加载事件判断播放成功、登录有效或内容可用。

| 平台 | start（初始秒数） | seek（播放中受控跳转） | progress（进度回传） |
| --- | --- | --- | --- |
| B 站 | true | false | false |
| 抖音 | false | false | false |

播放中提示用平台进度条或本地播放。禁止把重载当连续跳转，禁止根据墙钟推算观看进度。B 站重载会中断当前播放，默认暂停。抖音不发送起点参数。无跨域内部读取，无全局权限调整。

## 文档与样本验证

[B 站官方文档](https://player.bilibili.com/)列出初始秒数 t 和分集 p。[抖音开放平台](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/iframe-player/get-iframe-by-video)提供 vid 与 autoplay 的嵌入示例，说明非公开视频可能返回错误。上述两页均未列出受控跳转或进度订阅协议。

本次在 Orca 隔离会话、未登录、127.0.0.1:19012 页面上观察播放器画面与父页面收到的消息。B 站 BV1B7411m7LV 初始显示 00:35，静音自动播放探测时由 00:36 前进到 00:38，重新挂载显示 01:30。抖音 7356906132482428172 聚焦后按空格可见画面连续变化，额外试传 t=6 仍从片头开始。两者的适配器 seek 均返回 false，观察期间未收到连续进度消息，抖音每次加载只观察到一次字符串消息。样本播放无需登录，B 站出现去原站看更高清的提示。未登录受限内容、私密作品、付费作品、登录后画质和桌面应用 WebView 均未验证。

## 设置与联调

GET 和 PUT `/api/v1/settings/video` 返回五个顶级键。PUT 允许只传变更字段。默认 online、自动转写开、自动下载关、缓存 3 天、已读清理开。旧库保留已有 cache_days 偏好，写入时使用 video_cache_days。0 强制关闭 clear_read_videos，改回有限期限后用户可以重新开启。旧 /settings/cache 共享同一策略。前端 D.settings.video 仅在设置页加载，播放器独立读取接口。

第 1 路负责转写消费，第 3 路负责播放器入口与降级，第 4 路负责下载和动态清理。清理须以有效缓存策略为准，0 时跳过所有自动清理，已读视频按标记时间延迟 24 小时。本模块仅持久化配置，不运行任务或重算 media_expires。Ivy 联调时需核对旧库回落、现存文件到期策略、24 小时边界、手动保留与切换播放方式。

## 设置页缓存用量与清理

第 1 路确认，手动和 Agent 投递视频受 auto_transcribe 控制，仅点击收藏星标不会启动转写。监测博主后续新视频使用独立的 auto_transcribe_monitored。第 4 路提供 GET /api/v1/videos/cache 和 POST /api/v1/videos/cache/clear，分别查询和清理，返回 bytes、clearable_bytes、cleared_bytes。UI 只展示服务端统计，清理需二次确认，完成后重新读取用量。不可用时禁用清理，支持刷新。

Ivy 合并时保留第 4 路的上述两个路由和 video_downloads.py，并让旧 /settings/cache 继续与 /settings/video 共用策略。19012 使用本树页面和第 4 路接口的临时隔离组合，未改动各树的清理实现。隔离测试文件共 6 MB，清理 1 MB 后重新读取为 5 MB，手动保留和使用中的文件均保留。原空预览库已恢复。
