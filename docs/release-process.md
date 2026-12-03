# SparKeeps 发布

源码、主页和更新清单都在公开仓库 MadsGao/SparKeeps。桌面端代码采用 AGPL-3.0-only，版本说明使用 GitHub Release 正文。

## 构建

- 用 uv sync 准备 Python 环境，并按 start.sh 准备 Chromium。
- 从 Sparkle 官方 Release 取 2.10.1 的 Sparkle-2.10.1.tar.xz，解到 dist/sparkle-2.10.1。
- 用 Sparkle generate_keys 的 --account com.madsgao.lingganku 建立专用签名身份。通过 Keychain 保管私钥，将独立恢复备份保存在受保护的位置。
- 执行 `SPARKEEPS_PUBLIC_BUILD=1 sh desktop/build.sh`。公开包使用 CPython 3.12、锁定的基础依赖和独立构建的 FFmpeg。构建 7 的三个功能归档输出至 dist/light-7；将同一次构建的归档、DMG 和校验文件一起上传 v0.1.2，应用内清单绑定其 SHA-256。测试源可以在隔离服务中用 LGK_COMPONENT_MANIFEST 和 LGK_COMPONENT_ROOT 指定不同清单及安装目录。基础包及组件最低 macOS 13.5。
- 用 `sh release-tools/package_dmg.sh APP DMG` 生成并校验映像。公开资产包括 DMG、校验文件、FFmpeg 对应源码归档，以及含实际编译命令的 desktop/build_release_ffmpeg.sh。
- 发 Release 时，先将对应桌面源码提交到公开仓库，并用同一提交创建版本标签。上传前核查第三方版权、应用素材及 FFmpeg 对应源码。私钥、本地数据、浏览器账号、模型缓存和开发历史留在开发环境。

## 更新验收和发布

先在独立测试 feed 上用两个递增构建验证。设置 SPARKEEPS_TEST_FEED 会切换到独立应用标识、18765 服务端口及 SparKeeps Update Test 数据目录。SPARKEEPS_TEST_BUILD 可覆盖构建号。

新设备首次安装、真实视频转写和完整升级通过后，上传公开 Release 资产及说明。检查下载链接后运行 release-tools/create_appcast.py，把生成的 appcast.xml 更新到公开仓库 main。不要用测试包替换公开资产。

## Windows 预约

Worker 代码在 release-tools/windows-waitlist。创建专用 D1、执行 schema.sql，把数据库绑定为 WAITLIST，再部署 Worker。用测试地址验收后，在公开页面挂上表单地址。邮箱只在 D1 中读取和管理，首轮适配的参考人数为 3–5 位已经明确愿意实机测试的用户。
