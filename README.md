# SoundExtractor · 声屿

从 B 站视频或本地视频中提取音轨，保存为 MP3、M4A、WAV、FLAC、Opus，或保留原始音轨。

程序在本机运行，通过浏览器操作。使用 Python、FastAPI、yt-dlp 和 FFmpeg，前端为原生 HTML / CSS / JavaScript，无需 Node.js 构建，也无需上传视频到第三方转换服务。

## 功能

- **B 站链接提取**：接受完整 BV 视频链接或 BV 号，兼容 `/zh-Hans/`、`/zh-Hant/`、`/en/` 语言前缀，保留 `p` 分 P 参数并移除追踪参数。
- **本地视频提取**：点击选择或拖入视频，支持 MP4、MKV、MOV、AVI、WebM、M4V、FLV、TS、MTS、M2TS、MPEG、MPG、WMV、3GP，单文件默认最大 2 GB。
- **多格式导出**：一次选择多种格式，每种输出都直接从同一源音轨生成。
- **音轨与音质设置**：支持指定本地视频音轨，以及高音质 / 标准两档有损编码设置。
- **任务管理**：后台串行处理，最多排队 8 个未完成任务，支持阶段进度、取消、历史记录、试听和下载。
- **结果检查与清理**：输出通过 ffprobe 检查后才显示；失败或取消时清理临时文件与部分输出。历史和结果默认保留 7 天。

## 快速开始（Windows）

要求 **Windows 10 / 11 x64、Python 3.11 或更新版本**，并确保命令行中的 `python` 可用。首次安装需要联网。

### 1. 获取代码

```powershell
git clone https://github.com/FantastiqueFrank/SoundExtractor.git
cd SoundExtractor
```

也可以在仓库页面选择 **Code → Download ZIP**，解压后在项目目录打开 PowerShell。

### 2. 安装依赖

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

安装脚本会在项目目录创建 `.venv`，安装 `requirements.txt` 中的 Python 依赖，并从 [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 下载 FFmpeg essentials 构建。脚本校验发布的 SHA256，将 FFmpeg / ffprobe 安装到 `tools/ffmpeg/`。

仓库不包含虚拟环境和 FFmpeg 二进制文件，克隆后需先完成这一步。

### 3. 启动

双击 **`start.cmd`**，或运行：

```powershell
.\start.cmd
```

程序会打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。启动窗口需要保持开启，关闭窗口或按 `Ctrl+C` 停止服务。再次启动时会复用已有服务。

## 使用方法

1. 选择 **B 站链接**，粘贴视频地址或 BV 号；或选择 **本地视频**，上传 / 拖入视频。
2. 勾选一种或多种输出格式，设置音质和音轨序号。
3. 点击 **开始提取**，等待任务完成。
4. 在历史记录中试听或下载音频。

支持的链接示例：

```text
BV1Q31dzGEYW
https://www.bilibili.com/video/BV1Q31dzGEYW
https://www.bilibili.com/zh-Hans/video/BV1Q31dzGEYW?spm_id_from=333.788.videopod.sections
https://www.bilibili.com/video/BV12axe6zEHG?p=2
```

`b23.tv` 短链接请先在浏览器中打开，再复制跳转后的完整 BV 地址。带 `p` 参数时仅处理选中的分 P，不会批量下载整个合集。

### 输出格式与音质

| 输出 | 编码 / 处理方式 | 高音质 | 标准 |
| --- | --- | --- | --- |
| 原始音轨 | 仅重新封装，不重新编码 | 保留源编码 | 保留源编码 |
| MP3 | MP3，立体声 | 320 kbps | 192 kbps |
| M4A | AAC，立体声 | 256 kbps | 160 kbps |
| WAV | PCM 16-bit，保留源声道 | 不适用 | 不适用 |
| FLAC | FLAC，保留源声道 | 不适用 | 不适用 |
| Opus | Opus，立体声 | 192 kbps | 128 kbps |

原始音轨的扩展名取决于源编码，AAC 通常保存为 M4A。提高码率、转为 WAV / FLAC 不会恢复源音频已经丢失的音质；希望保留下载到的音质时，选择“原始音轨”。

界面音轨序号从 **1** 开始，默认提取第 1 条。本地多音轨视频可指定音轨；B 站链接优先下载网站提供的最佳独立音轨，通常只有一条可选。

## 文件保存与配置

```text
data/history.sqlite3       任务记录
data/outputs/<任务ID>/     完成的音频
data/work/<任务ID>/        上传、下载和转换的临时文件
.tmp/                     安装缓存和本地验证报告
tools/ffmpeg/              本地安装的 FFmpeg / ffprobe
```

网页下载按钮按浏览器的下载设置保存文件；原始输出同时保留在 `data/outputs/`。程序会在启动、创建任务及浏览历史时清理超过 7 天的记录与结果，请及时复制需要长期保留的文件。WAV 等格式需要较多磁盘空间。

| 环境变量 | 用途 |
| --- | --- |
| `SOUND_EXTRACT_DATA` | 自定义数据目录，默认是项目下的 `data/` |
| `FFMPEG_PATH` | 指定 `ffmpeg` 可执行文件的绝对路径 |
| `FFPROBE_PATH` | 指定 `ffprobe` 可执行文件的绝对路径 |

查找 FFmpeg 时优先使用上述环境变量，其次使用 `tools/ffmpeg/`，最后查找系统 `PATH`。

## 其他系统手动运行

自动安装脚本面向 Windows。其他系统可自行安装 FFmpeg / ffprobe，并将其加入 `PATH`，然后运行：

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Windows 是目前实际验证的平台，其他系统尚未完成完整验收。

## 限制与常见问题

- **链接范围**：目前仅支持公开可访问的 B 站 BV 视频。尚未提供 Cookie 登录、会员权限处理、DRM、直播、播放列表或其他站点（包括 YouTube）的界面适配。
- **输入设置无效**：检查是否为完整 BV 链接、是否至少选择一种格式、音轨序号是否为 1–32 之间的整数。
- **403 / 风控 / 网络超时**：先确认视频可在浏览器中播放。代理也可能影响音频 CDN 下载，可检查代理设置、稍后重试，或改用有权使用的本地视频。
- **网站规则变化**：B 站解析依赖 yt-dlp，网站变化可能导致提取失败。可在虚拟环境中升级 yt-dlp 后重试，升级后的兼容性需重新验证。
- **无法启动**：先运行 `setup.ps1`，检查 Python 版本及安装输出；默认端口 `8765` 需要可用。
- **FFmpeg 下载失败**：检查网络或代理设置后重试。也可手动安装 FFmpeg / ffprobe，将二者加入系统 `PATH`，或把 `ffmpeg.exe` 和 `ffprobe.exe` 放入 `tools/ffmpeg/`；还可通过上文的环境变量指定路径。Python 依赖安装完成后，即可用 `start.cmd` 启动。
- **试听不支持**：浏览器对部分音频格式支持不同，可下载后用本地播放器打开。
- **退出与恢复**：程序退出时未完成的任务会在下次启动后标记为中断，需要重新提交。进度为阶段估计。
- **运行方式**：服务只绑定 `127.0.0.1`，仅允许本地 Host，并检查写操作来源。一个数据目录只能运行一个服务进程，请勿使用多个 uvicorn worker 或同时启动不同端口。

请仅处理有权下载、转换和使用的内容。当前提供源代码运行方式，尚未提供独立 EXE 安装包。

## 开发与测试

完成安装后运行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

测试会通过 FFmpeg 生成可控视频，覆盖六种输出和完整解码、上传、多音轨、无音轨、损坏文件、大小限制、取消、重启恢复、过期清理、URL 校验、同源边界及音频范围下载。自动化测试不依赖在线 B 站视频。

服务运行时，可主动执行真实 B 站集成验证：

```powershell
.\.venv\Scripts\python.exe scripts/verify_bilibili.py
```

该脚本会下载音轨并生成全部格式，结果保留在历史记录中。默认样例为 `BV12axe6zEHG`，按固定时长 262.72 秒检查编码、下载接口和完整解码，报告写入 `.tmp/verification/bilibili.json`。可用 `--job-id <已有任务ID>` 验证已有结果，避免重复下载；`--url` 改为其他视频时，需同步调整脚本中的固定时长断言。

2026-12-08 本机验证：24 项自动化测试通过；`BV1Q31dzGEYW` 的带语言前缀链接提取成功，六种输出均通过完整解码，音频约 174.55 秒，下载与全部转换耗时约 11.63 秒。耗时仅代表当时电脑、网络和视频。

## 项目结构

```text
sound_extract/
  app.py                   FastAPI 接口与本地请求校验
  core.py                  任务队列、链接处理、下载、转换和清理
  static/                  网页界面、样式、脚本和图标
scripts/
  install_ffmpeg.py        下载并校验 Windows FFmpeg
  verify_bilibili.py       可选的在线集成验证
tests/test_app.py          自动化测试
run.py                     本地启动入口
setup.ps1                  Windows 安装脚本
start.cmd                  Windows 双击启动入口
requirements.txt           运行依赖
requirements-dev.txt       测试依赖
```

## 依赖与参考

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)：B 站解析和音轨下载。
- [FFmpeg](https://ffmpeg.org/) / [gyan.dev Windows 构建](https://www.gyan.dev/ffmpeg/builds/)：媒体探测、提取和编码。
- [FastAPI](https://fastapi.tiangolo.com/)：本地 HTTP 接口。
- [emres/youtube2mp3](https://github.com/emres/youtube2mp3)：处理思路参考，本项目未复制其 Bash 脚本。

第三方 Python 包和 FFmpeg 构建保留各自的许可证。安装脚本会随 FFmpeg 下载其 `LICENSE`（保存于 `tools/ffmpeg/LICENSE`）；仓库不重新分发 FFmpeg 二进制文件。
