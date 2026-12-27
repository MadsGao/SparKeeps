# SparKeeps 发布

源码、主页和更新清单都在公开仓库 MadsGao/SparKeeps。桌面端代码采用 AGPL-3.0-only，版本说明使用 GitHub Release 正文。

## 构建

- 从日常开发的 SparKeeps 主线构建。将 `docs/release-notes/next.md` 的待发布条目编入正式正文，保存为 `docs/release-notes/vX.Y.Z.md`。首行写该版发布日期（`YYYY-MM-DD` 或 UTC 发布时间），空一行后写 GitHub Release 的 Markdown 正文，首个标题为 `## 灵感库 X.Y.Z`，可附 `build N`。发布时把空行后的同一份正文用于对应 GitHub Release，并将已发条目从 `next.md` 移出。
- `desktop/build.sh` 按打包后的 Info.plist 版本选择正文并嵌入应用的 `prototype/index.html`。缺文件、标题版本不符、空正文、日期错误或最终资源漏带均会中止构建。测试构建覆盖 build 号时仍使用同一营销版本的正文。

- 用 uv sync 准备锁定的 Python 环境。公开构建只从 desktop/capture_components.py 指定的 Chrome for Testing 官方 HTTPS 地址下载 mac-arm64 原始 ZIP，拒绝跳转，先验证大小及 SHA-256，再用 ditto 解压，按 backend/lgk/runtime_integrity.py 的独立固定值核对目录树、架构、版本、驱动配对和签名类型。源码启动和本地构建使用同源的独立版本目录。
- 此版本浏览器只有链接器临时签名，接受依据是预先审查的官方包和目录摘要，不表示 Google 签名或 Apple 公证。发行签名必须严格通过，Node 始终单独验证。升级时先独立复核上游来源、原包、目录、身份和驱动锁，再评审固定值变更。不得从待发布的目录反推白名单。发布前复测安装、跨归档复用、损坏拒绝、隔离启动以及实际系统安全提示。
- 从 Sparkle 官方 Release 取 2.10.1 的 Sparkle-2.10.1.tar.xz，解到 dist/sparkle-2.10.1。
- 用 Sparkle generate_keys 的 --account com.madsgao.lingganku 建立专用签名身份。通过 Keychain 保管私钥，将独立恢复备份保存在受保护的位置。
- 执行 `SPARKEEPS_PUBLIC_BUILD=1 sh desktop/build.sh`。公开包使用 CPython 3.12、锁定的基础依赖和独立构建的 FFmpeg。Whisper 识别引擎随应用安装并通过应用内清单校验，模型继续按需下载或复用。浏览器和驱动归档输出至 dist/light-构建号。将同一次构建的归档、DMG 和校验文件一起上传至对应版本，应用内清单绑定其 SHA-256。测试源可以在隔离服务中用 LGK_COMPONENT_MANIFEST 和 LGK_COMPONENT_ROOT 指定不同清单及安装目录。基础包及组件最低 macOS 13.5。
- 用 `sh release-tools/package_dmg.sh APP DMG` 生成并校验映像。公开资产包括 DMG、校验文件、FFmpeg 对应源码归档，以及含实际编译命令的 desktop/build_release_ffmpeg.sh。
- 发 Release 时，先将对应桌面源码提交到公开仓库，并用同一提交创建版本标签。上传前核查第三方版权、应用素材及 FFmpeg 对应源码。私钥、本地数据、浏览器账号、模型缓存和开发历史留在开发环境。

## 更新验收和发布

先在独立测试 feed 上用两个递增构建验证。设置 SPARKEEPS_TEST_FEED 会切换到独立应用标识、18765 服务端口及 SparKeeps Update Test 数据目录。SPARKEEPS_TEST_BUILD 可覆盖构建号。

新设备首次安装、真实视频转写和完整升级通过后，上传公开 Release 资产及说明。检查下载链接后运行 release-tools/create_appcast.py，把生成的 appcast.xml 更新到公开仓库 main。不要用测试包替换公开资产。

## Windows 预约

Worker 代码在 release-tools/windows-waitlist。创建专用 D1、执行 schema.sql，把数据库绑定为 WAITLIST，再部署 Worker。用测试地址验收后，在公开页面挂上表单地址。邮箱只在 D1 中读取和管理，首轮适配的参考人数为 3–5 位已经明确愿意实机测试的用户。
