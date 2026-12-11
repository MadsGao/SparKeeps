# 第一批修复（A）复验记录

基线：`origin/main` 与起始提交均为 `55835c61da6e29b82f2576ed531883f6120193af`，开始时隔离 worktree 无未提交改动。

## 逐项复验

1. 在有 AI 整理稿的视频详情中，选择包含 `#` 标题的一段文字，点“高亮”和“记一笔”，刷新后检查高亮和笔记定位。整理稿段落下方不再显示“定位原片”；清除选区后点击标题或段落，应跳到对应视频时间。
2. 在已有文稿但未缓存视频的详情页点击文稿。若获取原片需要组件，应只显示“播放原片需要采集组件”的说明，不自动弹安装框；随后点击视频播放按钮，真正需要组件时应出现安装框。原文稿始终可读。未在真实平台账号上实测此链路。
3. 模型位置由 `desktop/service.sh` 的 `LGK_DATA` 决定，默认是 `~/Library/Application Support/灵感库/data`，也可由同级 `data-directory` 指针指定。模型位于该数据目录的 `models/<型号>/`；`speech.installed` 检查权重文件大小及 `config.json`，`verified_model` 还要求设置中的模型名、ASR 组件、Apple Silicon 与 ffmpeg 可用。普通删除 `.app` 不涉及独立的 Application Support 目录；如果用户手动清掉该目录、变更数据指针或重装版缺组件，则无法复用。隔离测试在临时目录模拟删除和重建 `.app`，保留数据目录后通过检测；真实用户设备上的卸载及 GitHub 重装未执行。
4. 设置页“获取模型”向本地 `/settings/llm/models` 发请求；后端以当前连接请求网关 `GET /models`，仅保留响应 `data` 中有字符串 `id` 的条目，没有 `codex-auto review` 白名单。模拟响应含两个模型时，两者都保留。因此“只显示一个”仍可能来自网关响应、分页或账号可用性，不能从源码判定。需要 Ivy 在烧麦自己的账号下只报告可用模型最大档位，不提供凭据，不调用该账号；本批不猜测修改模型列表。
5. 博主页已加载但没有作品时显示中性“暂无新作品”；加载中显示“正在读取”；只有 `creator.error` 进入红色错误样式。
6. 在正常段落、`#` 标题、靠右段落和窄阅读容器分别选字，浮层应在可用空间内显示；右侧不足时优先放左侧，容器比浮层窄时限制在视口内。

## 本地检查

- [修改前界面样例](batch-1-images/before.png) / [修改后界面样例](batch-1-images/after.png)：使用本 worktree 的隔离本地服务和模拟整理稿数据渲染；“前”图在 DOM 中恢复旧标题属性和时间定位按钮以作对照，不是线上截图。
- Orca 浏览器实测浮层定位：桌面宽 1425 时，右边缘样例浮层范围 1146–1372；移动宽 390 时，右边缘范围 116–342，正常选区范围 92–318，均未出视口。此项为隔离页面上的定位函数验证，未在真实视频上点选。
- Orca 浏览器用模拟 `COMPONENT_CAPTURE` 等待任务调用实际 `followJob`：文稿跳转选项下弹框调用数 0，结束说明为“播放原片需要采集组件”；默认选项下组件恢复函数调用数 1。此项验证前端分流，未下载组件。
- `node --check`：`research.js`、`notes.js`、`data.js`、`posts.js` 通过。
- `PYTHONPATH=backend uv run --locked pytest backend/tests/test_batch1_diagnostics.py -q`：2 项通过，均用模拟/临时目录，不触碰真实模型或账号。
- 同一 `.venv`、同一 Python 3.12.12 环境分别运行 `origin/main` 的 `/tmp` 归档与本 PR head；各自设置独立 `LGK_DATA`。基线完整后端测试 **34 通过、4 失败**，PR head **36 通过、4 失败**（多出的 2 项为本批诊断测试）。失败名称与异常逐项相同：
  - `test_monitor_history_and_new_work`：模拟 `creator_posts` 返回 2 项，当前监控实现解包 4 项，`ValueError`。
  - `test_reading_progress_history_and_cache`：接口多返回 `manual_pending: 0`，测试期望旧的 4 字段对象，`AssertionError`。
  - `test_monitor_transcription_preference_and_share_reuse`：与首项相同的 `creator_posts` 2/4 项不匹配，`ValueError`。
  - `test_douyin_creator_share_text`：模拟 `expand` 不接受当前调用的 `creator_link` 参数，`TypeError`。
  这证明四项并非本 PR 引入；它们仍是仓库的测试缺口，不能据此宣称完整测试通过。本批未修改相关监控、阅读或平台实现。

共享影响：`followJob` 增加一个可选的组件提示开关，默认仍提示，只有文稿触发的视频定位关闭自动弹框；`positionNoteBar` 是所有作品选区共用定位函数，应复验图文和普通文章选区。未启动其他批次实现。
