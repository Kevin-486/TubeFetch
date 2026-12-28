# Third-Party Notices

TubeFetch 的图形界面与核心 Python 代码为本项目原创（MIT，见 `LICENSE`）。以下组件随程序一同分发或由程序调用；它们的版权与许可归各自作者所有。

## 运行时与工具

| 组件 | 版本 | 许可 | 位置 / 许可文本 |
| --- | --- | --- | --- |
| Python（便携运行时） | 3.14.0 | Python Software Foundation License 2.0 | `runtime/python/`；`runtime/python/LICENSE.txt` |
| Node.js | 22.24.0 win-x64 | MIT 及随附第三方许可 | `runtime/node/node.exe`；`runtime/node/LICENSE.txt` |
| FFmpeg / ffprobe | n5.1.2-39-g2953c6381a-20230228（i686，启用 GPL/version3） | GPL-3.0（本构建启用了 `--enable-gpl --enable-version3`） | `runtime/ffmpeg/`；`runtime/ffmpeg/GPL-3.0.txt` |
| bgutil-ytdlp-pot-provider server | 2.0.2 | GPL-3.0-only | `runtime/bgutil-server/`；`runtime/bgutil-server/LICENSE` |

说明：

- **FFmpeg**：二进制取自本机 CR TubeGet 安装目录中的 `ffmpeg` 子目录并原样复制。上游项目：<https://ffmpeg.org/>；源码与构建说明：<https://ffmpeg.org/download.html>。本构建的发布者启用了 GPL/version 3 选项，因此适用 GPL-3.0；许可全文位于 `runtime/ffmpeg/GPL-3.0.txt`。
- **Node.js**：来源 <https://nodejs.org/dist/v22.24.0/>（`node-v22.24.0-win-x64`）。Node.js 自身采用 MIT 许可，其二进制中捆绑的第三方组件许可见 `runtime/node/LICENSE.txt`。
- **bgutil PO Token 服务**：Python 侧插件来自 PyPI 包 `bgutil-ytdlp-pot-provider==2.0.2`；HTTP server 由同名源码 tarball 2.0.2 构建（`npm ci --ignore-scripts` + `npx tsc`，并补入 node-canvas 3.2.3 的 N-API 预编译二进制）。项目：<https://github.com/Brainicism/bgutil-ytdlp-pot-provider>。server 的 `node_modules` 中包含 express、jsdom、canvas、youtubei.js、axios、proxy-agent、commander 等及其传递依赖，各包许可文本位于 `runtime/bgutil-server/node_modules/` 对应包目录内。

## Python 依赖（`runtime/pydeps`）

| 包 | 版本 | 许可 |
| --- | --- | --- |
| yt-dlp | 2026.12.12 | Unlicense |
| yt-dlp-ejs | 0.9.0 | Unlicense AND MIT AND ISC |
| bgutil-ytdlp-pot-provider | 2.0.2 | GPL-3.0-only（server，见上） |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.8.1 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| charset-normalizer | 3.5.3 | MIT |
| websockets | 17.4 | BSD-3-Clause |
| Pillow | 13.0.0 | MIT-CMU |
| curl-cffi | 0.17.1 | MIT |
| cffi | 2.1.1 | MIT-0 |
| pycparser | 3.12 | BSD-3-Clause |
| brotli | 1.2.1 | MIT |
| mutagen | 1.48.1 | GPL-2.0-or-later |
| pycryptodomex | 3.24.2 | BSD（另含 Public Domain 部分） |

各包的完整许可文本随 wheel 安装保留在 `runtime/pydeps/*.dist-info/` 下（例如 `licenses/`、`LICENSE*` 文件）。项目主页与源码地址可通过各包元数据或 PyPI 查询。

## 说明

- TubeFetch 与 CR TubeGet、Google、YouTube 均无关联，也未使用或破解 CR TubeGet 的注册机制与程序代码。
- 随附的 bgutil server 与 FFmpeg 含 GPL-3.0 组件；若再分发包含这些运行时的完整文件夹，请一并保留本文件、相关 LICENSE 文件并遵守 GPL 的源码提供等义务。
- 使用本工具下载内容时，请确保你拥有相应权利或授权，并遵守目标网站的服务条款。
