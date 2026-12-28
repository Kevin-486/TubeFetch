# TubeFetch · 本地视频下载器

TubeFetch 是一个独立的 Windows 桌面视频下载工具，为本机 CR TubeGet 的替代方案而编写。它不修改、不破解 CR TubeGet 的注册逻辑，而是直接基于开源引擎 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 实现下载、转码、字幕、登录会话与反机器人链路。
完整运行包会连同 Python 运行时、Node.js、FFmpeg、yt-dlp 及 PO Token 服务一起打包，**无需另外安装 Python、Node.js 或 ffmpeg**。

> **GitHub 仓库说明**：本仓库只提交源码、文档和启动器。`runtime/`（Python / Node.js / FFmpeg / 依赖服务）、`data/`（Cookie、浏览器资料、日志等本机数据）和 `downloads/`（已下载视频）已通过 `.gitignore` 排除，不会进入 Git。如果要直接双击运行，请将包含 `runtime/` 的完整目录压缩后上传到 GitHub Releases；不要将 `runtime/`、`data/` 或 `downloads/` 提交到仓库。从源码运行见文末「开发说明」。

![下载任务页面](docs/screenshot-downloads.png)

## 快速开始

以下步骤适用于包含 `runtime/` 的完整运行包。

1. 将整个 `TubeFetch` 文件夹放在任意目录（路径可含中文和空格）。
2. 双击 **`TubeFetch.exe`**（桌面上也有 `TubeFetch` 快捷方式）启动。不会弹出黑色控制台窗口。
   - `TubeFetch.vbs` / `TubeFetch.cmd` 保留为备用启动方式。
   - 如果启动失败并想看到具体报错，请运行 `TubeFetch-debug.cmd`。
3. 第一次启动会看到黄色提示：尚未设置 YouTube 登录会话。建议按下面步骤登录一次。
4. 复制视频链接，点击「+ 粘贴 URL」；解析完成后点击「开始下载」。

首次启动时 PO Token 服务需要数秒初始化，侧栏会从「正在启动」变为绿色「运行中」。

> 要求：Windows 10/11 64 位。登录浏览器会优先使用本机已安装的 Google Chrome，其次 Microsoft Edge。

## 建议先做：保存登录会话

未登录状态下，YouTube 更容易要求「登录以确认你不是机器人」。TubeFetch 提供两种会话方式：

### 方式 A：应用内登录浏览器（推荐）

1. 打开「设置」→「登录与反机器人」→ 点击「打开登录浏览器」。
2. 在自动弹出的 Chrome/Edge 窗口中登录你的 YouTube/Google 账号。
3. 回到 TubeFetch，点击「保存登录会话」。程序会通过本机调试端口导出登录 Cookie 到 `data/cookies.txt`。
4. 浏览器可以保持打开；程序每次下载前会在需要时自动同步会话。用完后手动关闭该浏览器窗口即可。

该浏览器使用程序自己的配置目录 `data/browser-profile`，不会使用或改动你日常的浏览器资料。之后再次点击「打开登录浏览器」会复用这个已登录的会话。

> 兼容模式说明：在少数电脑/启动环境下，Chrome 或 Edge 的普通沙盒模式会启动后立即退出，或虽然进程存在但页面一直空白。TubeFetch 会先尝试正常模式并检测页面是否真的可以渲染；如果失败，会自动改用该浏览器的「兼容模式」（关闭浏览器沙盒）打开登录窗口，并在弹窗中提示。兼容模式下浏览器顶部可能出现「不受支持的命令行标记：--no-sandbox」提示条，这是预期现象。请只在这个专用窗口里登录 YouTube，保存登录会话后关闭它，不要用它浏览其他网站。

### 方式 B：导入 cookies.txt

如果你已经从自己的浏览器导出 Netscape 格式的 `cookies.txt`，可在设置页点击「导入 Cookies」。Chrome 新版 App-Bound 加密常常导致 yt-dlp 直接读取浏览器数据库失败，因此不推荐把「从本机 Chrome 直接读取」作为唯一方案；应用内登录浏览器或导入文件更可靠。

> 隐私提示：`data/cookies.txt` 和 `data/browser-profile` 是明文保存在本机的登录凭据，请不要发给别人。它们只在配合本机 yt-dlp 与本地 PO Token 服务时使用，TubeFetch 不会上传到第三方服务器。

## 主要功能

| 功能 | 说明 |
| --- | --- |
| 单条 / 批量下载 | 支持一次粘贴多条链接，队列自动去重 |
| 播放列表 | 识别 playlist / channel 链接，询问是否展开；也可在设置中开启「下载整个播放列表」 |
| 画质与封装 | 最高 1080p（也可选 144p–4K/8K）；MP4 / MKV / 自动封装；优先 H.264 + AAC，兼容性更好 |
| 纯音频 | 导出 MP3 / M4A / FLAC / WAV / Opus，可选 128/192/256/320 kbps（无损格式忽略码率） |
| 字幕 | 可下载人工字幕、自动生成字幕，支持嵌入字幕和多语言列表；字幕接口 429 时会自动关闭字幕并继续下载视频 |
| 封面与元数据 | 保存封面、嵌入封面、写入标题/简介/章节等元数据 |
| 下载队列 | 同时下载数量、暂停/继续、失败重试、移除；默认同时只下载 1 个任务 |
| 任务控制 | 单条解析后可以改画质、封装、音频格式后再开始；批量任务将自动开始（可在设置关闭） |
| 剪贴板监视 | 可选自动识别剪贴板中的视频链接 |
| 格式转换 | 使用内置 ffmpeg 转为 MP3、M4A、WAV、FLAC、MP4(H.264)、MKV、WebM(VP9) 或 GIF |
| 其他 | 限速、重试次数、请求间隔、代理、状态栏提示、打开文件/文件夹、下载记录 |

![已完成页面](docs/screenshot-completed.png)
![设置页面](docs/screenshot-settings.png)
![格式转换页面](docs/screenshot-convert.png)

## 减少 YouTube 人机验证的做法

TubeFetch 采用的处理方式与专业下载器一致，**不伪造验证结果，也不保证任何时间都能绕过 YouTube 的检查**：

- **登录 Cookie**：下载时携带保存的会话（`--cookies`），让请求对应真实登录用户。
- **PO Token**：内置 bgutil-ytdlp-pot-provider 服务，下载前为本机请求生成 YouTube PO Token，并注入 yt-dlp。
- **JavaScript 挑战求解**：使用内置 Node.js + yt-dlp-ejs 处理 YouTube 的 JS 播放器挑战。
- **低并发与限速**：默认同时下载 1 个任务、请求间隔 1.5 秒、有限次重试；遇到 429 或临时失败不会高频重试。
- **支持代理**：设置中可留空（跟随系统/环境变量）、填 `direct` 直连，或填 `http://127.0.0.1:7890` 等代理地址。

仍然可能遇到的限制：

- YouTube 的机器人检查策略随时变化，某些 IP、账号、视频或时间点仍可能要求验证码或登录。遇到时请先确认登录会话有效、降低并发、等待一段时间再试；如果本机到 YouTube 必须走代理，请把代理地址填入设置。
- 如果 YouTube 要求验证，可先在登录浏览器中正常观看目标视频、通过验证，再回到 TubeFetch 重试。
- 字幕、播放列表和部分站点接口可能单独限流（HTTP 429）。字幕失败时 TubeFetch 会自动降级为只下载视频。
- 请不要用本工具批量抓取或分发没有版权/授权的内容；请遵守 YouTube 服务条款和当地法律。

在本次开发测试中，程序已实际完成：YouTube 元数据解析、字幕下载、带 PO Token 的视频下载、暂停/继续、字幕 429 降级重试、格式转换以及打包运行时启动。实际效果仍会随 YouTube 端变化。

## 常见问题

**启动后侧栏一直显示「PO Token：正在启动 / 异常」？**
PO Token 服务由内置 Node.js 启动，通常需要几秒钟。可在「设置」里点击「重启 PO Token 服务」，或查看 `data/pot-server.log`。若 4416 端口被其他程序占用，服务会启动失败；关闭占用程序后重启 TubeFetch 即可。PO Token 不可用时下载仍可工作，但触发人机验证的概率会上升。

**提示「未检测到登录会话」还能下载吗？**
可以。按钮只用于提醒。大量视频建议先保存登录会话。

**点击「打开登录浏览器」后报错，或浏览器打开了但页面空白？**
TubeFetch 会自动检测浏览器是否能真正打开页面，并在普通模式失败时尝试「兼容模式」重新启动；如果两个浏览器都失败，请关闭所有使用 `data/browser-profile` 的浏览器窗口后重试，或先用「导入 Cookies」导入 Netscape 格式的 `cookies.txt`。如果只有兼容模式能成功，建议保留程序给出的提示，并仅在登录窗口中登录 YouTube。

**下载很慢或解析要等十几秒？**
解析前需要请求 YouTube 页面并启动/连接本地 PO Token 服务，通常 5–15 秒；若系统代理配置正确，程序默认会跟随系统/环境变量代理。解析完成后进度会立即开始。

**暂停后继续会从头下载吗？**
程序会保留 yt-dlp 的 `.part` 临时文件并从断点续传，具体是否完全续传取决于服务器对 Range 请求的支持。

**下载的文件在哪里？**
默认在 `downloads` 子目录，可在设置中更换。已完成页面可以打开文件、打开所在文件夹、转换格式或移除记录（移除记录不会删除磁盘文件）。

**会不会破解 CR TubeGet 的注册？**
不会，也没有修改 CR TubeGet 的任何文件。本工具是独立程序，使用 yt-dlp 提供相同的下载能力；注册授权问题请自行联系 CR TubeGet 的正规购买渠道。

**如何更新 yt-dlp？**
TubeFetch 使用 `runtime/pydeps` 中的 yt-dlp。YouTube 接口变化时，可修改 `tools/install_runtime.py` 顶部 `PACKAGES` 中的 yt-dlp / yt-dlp-ejs 版本号后运行该脚本（需联网），或自行替换该目录（保持 `runtime` 目录结构）。升级前建议备份当前 `runtime` 文件夹。

**关闭程序后为什么还有浏览器或 node 进程？**
程序关闭时会自动停止自己启动的 PO Token node 进程。应用内登录浏览器是你手动打开的独立浏览器窗口，方便下次继续使用，退出时不会强制关闭；你可以像普通浏览器一样关闭它。如发现无窗口的 node 进程，请查看 `data/pot-server.log` 并使用任务管理器结束。

## 目录结构

```text
TubeFetch/
├─ TubeFetch.exe                   主启动程序（内嵌程序图标，双击启动）
├─ TubeFetch.vbs / TubeFetch.cmd   备用启动器
├─ app.py                          Tkinter 图形界面
├─ tubefetch_core.py               配置、yt-dlp、Cookie、PO Token、队列与转码核心
├─ ui_helpers.py                   界面组件（圆角按钮、进度条、缩略图等）
├─ assets/tubefetch.ico|png        程序图标
├─ data/                           本机配置、登录会话、日志、缩略图缓存（首次运行生成；不提交）
├─ downloads/                      默认下载目录（不提交）
├─ docs/                           说明文档与截图
├─ tools/                          Cookie 导出、启动器源码、环境安装等辅助脚本
└─ runtime/                        本地运行组件（不提交；发布包附带）
   ├─ python/                      便携 Python 3.14（含 Tkinter）
   ├─ pydeps/                      yt-dlp、yt-dlp-ejs、bgutil 插件及依赖
   ├─ node/                        Node.js 22（运行 JS 挑战与 PO Token 服务）
   ├─ bgutil-server/               BGUTIL PO Token HTTP 服务
   ├─ ffmpeg/                      ffmpeg / ffprobe
   └─ yt-dlp-cache/                yt-dlp 缓存
```

`data/` 与 `downloads/` 保存本机的配置、登录会话、日志和已下载视频；首次启动会自动创建 `data/config.json`、日志和浏览器资料。Git 已忽略这些目录以及 `runtime/`，请勿强制添加。

## 命令行 / 开发

完整运行包内自带 Python 运行时，调试时可以直接运行；从 GitHub 克隆源码时，先按下一节准备好 `runtime/`，再使用同样命令：

```cmd
runtime\python\python.exe app.py
```

`TubeFetch.cmd` 与 `TubeFetch-debug.cmd` 使用相对路径定位运行时，因此整个文件夹可以移动。源码没有第三方 UI 框架，界面使用 Python 标准库 Tkinter；下载引擎通过 `runtime/pydeps` 中的 yt-dlp 模块调用。

### 从源码准备运行时

GitHub 仓库没有提交 `runtime/`。从源码运行需要在本机准备：

1. `runtime/python/`：Python 3.14 x64（需包含 Tkinter）。
2. `runtime/pydeps/`：用上述 Python 执行 `runtime\python\python.exe tools\install_runtime.py`，脚本会从 PyPI / 镜像下载 yt-dlp、yt-dlp-ejs、bgutil 插件及必需的 Python 依赖。
3. `runtime/node/node.exe`：Node.js 22 x64。
4. `runtime/ffmpeg/`：FFmpeg / ffprobe 可执行文件及对应 DLL。
5. `runtime/bgutil-server/`：bgutil-ytdlp-pot-provider 2.0.2 构建后的 HTTP 服务（需含 `build/main.js`、`node_modules` 和 canvas 原生模块）。

各组件的具体版本、许可与来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。准备好后运行 `runtime\python\python.exe app.py` 或双击 `TubeFetch.exe`。

主要模块职责：

- `tubefetch_core.py`：`Config` 配置读写；`Task` / `DownloadManager` 任务队列；`PotServer` 本地 PO Token 进程管理；`build_download_options()` 组装 yt-dlp 参数；Cookie 导出/检查；`convert_file()` 转码。
- `app.py`：主窗口、4 个页面（下载中/已完成/转换/设置）、解析设置对话框、事件循环和无控制台启动逻辑。
- `tools/TubeFetchLauncher.cs`：`TubeFetch.exe` 启动器的源码，负责以无控制台方式启动随附的 `runtime\python\pythonw.exe app.py`。
- 工具脚本：`tools/cdp_cookies.mjs` 从本机浏览器调试端口导出 Netscape Cookie；`tools/cdp_probe.mjs` 检测调试浏览器能否真正渲染页面；`tools/install_runtime.py` 从 PyPI 下载/更新依赖（需联网）。

## 致谢与许可

TubeFetch 使用了多个优秀开源项目：

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（Unlicense）
- [yt-dlp-ejs](https://github.com/yt-dlp/yt-dlp-ejs)（Unlicense / MIT / ISC）
- [bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)（GPL-3.0-only）
- [Node.js](https://nodejs.org/)（MIT 及其他许可）
- [FFmpeg](https://ffmpeg.org/)（本包内的构建启用了 GPL/version 3 组件）
- [Python](https://www.python.org/)（PSF License）
- 以及 requests、urllib3、websockets、Pillow、curl-cffi、brotli、mutagen、pycryptodomex 等 Python 包

详细的组件版本与许可文本位于 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 以及各运行时目录中的 LICENSE 文件。

本程序自行编写的部分可按 MIT 许可使用；随附的 bgutil PO Token 服务与 FFmpeg 构建包含 GPL-3.0 许可的组件，对外再分发时应遵守相应 GPL 条款。TubeFetch 与 CR TubeGet、YouTube 均无关联。
