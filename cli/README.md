# SparKeeps 本地 CLI 1.0

## 从桌面连接本机助手

在 SparKeeps 的设置中打开 Agent，点击「复制接入说明」，将整段说明粘贴给能在这台 Mac 上运行本机命令的可信助手。无需安装 CLI 或 Skill、勾选权限或再次确认配对。说明含一次性授权码，最多五分钟有效，重新复制会让上一次未使用的授权失效。不要转发、截图或长期保存。

助手按说明执行一次命令。桌面服务提供当前端口、Python 解释器和 CLI 的绝对路径，生产构建使用随包 Python，开发预览使用启动服务的解释器。命令以 `-I -B` 运行，通过标准输入提交一次码。CLI 向本机交换授权，只将长期令牌存入 macOS 钥匙串。无需修改 PATH、安装扩展或把令牌发给助手。

- 成功时，助手读取 `data.skill_path` 指向的随包手册，将 `data.command` 作为命令前缀，追加 `ping` 验证连接。后续直接追加查询或操作命令。前缀包含该端口和随机连接标识，请仅在本助手的私有上下文保留，不跨助手复用。即使同名，每次配对也单独存储。共享 macOS 用户的应用仍受同一系统账户及钥匙串访问规则约束。
- 新配对默认授予 `read`、`cli_write`、`cli_refresh` 和 `cli_submit`。可查询、管理收藏与笔记、刷新粉丝数据，通过 CLI 投递单条链接并查看自己提交的回执。旧连接权限不变。新权限不开放 MCP 投递、写入分析或手动触发处理。投递后沿用桌面自动下载、转写和处理设置，可能联网或产生费用。写操作仍走预览和确认，不能自行批量覆盖或删除。
- 在桌面设置点「断开」可撤销该连接。服务会拒绝后续调用，其他连接不受影响。撤销不会清理助手端已失效的钥匙串条目。切换资料库、端口改变、移动应用或助手没有保留前缀时，先核对原连接，必要时断开并重新复制。
- `PAIR_DENIED` 表示本次换码未获准。遇到 `KEYCHAIN_UNAVAILABLE` 或 `KEYCHAIN_SAVE_FAILED`，请检查本机钥匙串和助手的运行权限，避免改用明文保存。若连接失败但桌面已有授权记录，先断开该记录。纯云端助手或不能运行本机工具的客户端无法使用此方式。

## 可选的手动安装与旧连接

下列命令仅供开发或已有令牌的客户端使用。单独安装的脚本通过 `/usr/bin/env python3` 启动，要求调用方 PATH 中有 Python 3.10+。原有令牌调用仅依赖标准库。配对使用随包 CLI 及其 macOS Keyring 依赖。

```sh
command -v python3
/usr/bin/env python3 -c 'import sys; print(sys.executable, sys.version); sys.exit(sys.version_info < (3, 10))'
```

第二条命令退出码为 0 表示版本满足要求。如果路径或版本不符，请调整调用方的 PATH 后重新检查。即使旧版本能运行 `doctor`，也不能据此确认完整兼容。

**开发目录安装**　在完整源码的 `app/` 目录中执行下列命令之一。脚本通过 PATH 中的 python3 调用 `backend/lgk/cli_install.py`，读取源码目录的 cli 和 skills 资源，使用当前 shell 的 HOME。手动安装和本地检测无需启动桌面服务。隔离验证时先确认该 shell 的 HOME 已指向临时目录。

```sh
sh cli/install.sh cli     # 仅 CLI
sh cli/install.sh skill   # 仅官方 Skill
sh cli/install.sh         # 同时安装两项
```

CLI 位于 `~/.local/bin/sparkeeps`，Skill 位于 `~/.agents/skills/sparkeeps/SKILL.md`。所选目标已存在时停止，不覆盖已有文件。若已安装一项，可单独安装另一项。卸载时仅移除本次安装的文件，并在桌面设置吊销不用的令牌。

在安装所用的 HOME 下运行 `~/.local/bin/sparkeeps doctor`，查看 `data.version`、`data.installed` 和 `data.skill_installed`。它只检查命令可执行性和 Skill 文件是否存在。它不能证明 Agent 已加载 Skill 或有权访问资料库。

已有连接保留原权限。使用旧令牌时，可在终端运行 `~/.local/bin/sparkeeps ping --port 19661` 并隐藏输入令牌。19661 为隔离预览示例，默认端口 8765。自动化可用 `--token-fd` 或 `SPARKEEPS_TOKEN_FD` 指定只读管道的描述符编号。新配对不读取这些旧凭据，不要把令牌写入参数、环境变量、聊天、脚本或 Skill。

CLI 写操作一律先预览，确认对象、数量、费用后原样重发并追加 --confirm 和预览码。码仅供同一桌面服务进程、资料库和授权使用，五分钟内一次有效。确认是防误操作机制，持有相应授权的客户端本身也能确认。未提供删除命令。

## 查询与修改

以下命令均追加在 `data.command` 后。表中也列出了仅旧授权或其他权限可用的命令。成功输出 ok 和 data，失败退出非零。列表用 --offset 和 --limit（1 至 100），按 next_offset 续读。权限不足检查设置，冲突后重读并重新预览，结果未知时先查状态，避免重复提交。

| 用途 | 命令 | 权限 |
|---|---|---|
| 收藏、作品、全文检索 | saved、works、search --query 关键词 | read |
| 作品、文稿、摘要、核心观点 | content、transcript、summary 加 --id 作品ID | read |
| 观点、留言笔记、标注 | ideas、notes、highlights 可按 --id 作品ID 筛选 | read |
| 标签、博主、任务 | tags、creators、tasks，后两者可加 --id | read |
| 数据中心 | overview --days 7 或 30、stats followers --history | read |
| 主动刷新 | stats followers --platform douyin --account 账号ID --refresh | read 和 cli_refresh |
| 新链接入库及本人回执 | submit --text-stdin、receipt --id 回执ID | 新配对 cli_submit 或原有 submit |
| 收藏已有作品、手动转写 | favorite 或 process 加 --id 作品ID，批量重复 --target 作品ID，最多 50 件 | cli_write 或 cli_process |
| 新增观点、标注、留言 | idea、highlight、comment 加 --text-stdin，前两项用作品 ID，标注另需 --quote，留言用观点 ID | cli_write |
| 新建标签、替换标签 | tag --text-stdin、set-tags --id 观点ID --tag 名称，可重复 --tag | cli_write |
| 文稿任务 | document --id 作品ID --text-stdin，输入 edited、overview、translation 或 edited_zh | cli_process |

--text-stdin 从标准输入读正文。旧式管道授权需使用独立的令牌描述符。收藏可能按现有设置自动下载。投递、处理、刷新等可能联网或产生费用。授权前说明影响，操作后按任务 ID 查看终态。确认投递后，使用 `data.job_id` 作为回执 ID 查询 `receipt`。返回回执表示链接已保存，采集失败或等待组件时可查看 state 和 error_code，不要重复投递。

粉丝平台为 bilibili、douyin、xhs、youtube、x。只查当前资料库每个平台当前连接的本人账号，X 取 user_id。缺失用 null，零仅表示平台明确返回 0。captured_at 和 previous_at 是 Unix 秒，growth 比较相邻成功样本。--history 返回每个平台独立的 history_next，跨页时指定平台和账号。首次读取兼容仍存在的 7 天、30 天和 X 快照，无法补齐升级前已覆盖的历史。CLI 刷新只写粉丝历史，不改变其他指标或整份看板时间。刷新入队不代表采集成功，失败查 tasks 的 error_code，重新读取最近成功值。身份不符、切号或撤权应重新检查授权。

## MCP 迁移对照

| MCP 工具 | CLI 替代 | 差异 |
|---|---|---|
| lgk_ping | ping | 返回版本及权限 |
| submit_content | submit --text-stdin | 仅直接投递 URL，未提供备注与浏览器采集参数 |
| get_job_status | receipt --id 回执ID | 只查本令牌回执，未展开旧任务和完整处理链 |
| search_inspirations | search --query 关键词 | 沿用业务搜索上限，最多 80 条命中及 35 条独立观点，再分页 |
| get_content | content、ideas、highlights、notes | 按字段拆分，不返回媒体地址、来源、完整聊天和原始任务载荷 |
| get_own_overview | overview --days 7 | 返回精简指标，粉丝历史另用 stats followers |
| add_agent_analysis | analysis --id 作品ID --text-stdin，可加 --suggest | 预览确认后写入，建议仍走审批 |
| get_approval_status | approval --id 审批ID | 仅当前 Agent 的审批 |

先保留原 MCP 配置，逐客户端验证 CLI 可执行路径、Skill 发现、安全传递令牌、切换账号和撤权。核对上述差异与分页，再对隔离样本验证写入、失败及审批。Muse、其他客户端、实际平台和正式安装均需单独验收。本次保留 MCP，未通过集成验收前继续允许原客户端使用原入口，不自动迁移凭据。


## 尚待集成

- `desktop/build.sh` 已将 `cli/sparkeeps` 和 `skills/sparkeeps/SKILL.md` 纳入构建复制步骤，目标为 `Contents/Resources/project/` 下的同名相对路径。缺少资源时桌面端返回 `install_supported=false`。已在模拟包目录和临时 HOME 验证资源复制、安装、版本回读及 Skill 格式，尚未验证正式构建、签名和正式安装。
- 临时 HOME 和模拟钥匙串下已验证随包命令、首次连接、查询、同名助手隔离与断开。未验证真实系统钥匙串的访问提示、Muse 等宿主执行并持久保留命令前缀，或客户端自动加载手册。
- 博主仅可查，任务支持查询和发起处理，未提供订阅变更、重试或取消。当前批量仅支持收藏与转写。尚无全量无上限搜索、细粒度资料范围授权或跨设备 CLI。
