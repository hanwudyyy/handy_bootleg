# handy_bootleg · Go 版

中文 · [English](README.en.md)

给现场录像换上外部高清录音：自动对齐、无损合并、按关键帧裁剪。视频流原样复制，不重新编码。
例外只有两种：多段视频规格不同时，转换少数的那几段；或者导出时选择了[重编码](#重编码)。
没有画面时，也可以只导出声音，或配上黑场、图片做成视频。

![时间线：输出、两路视频和两个机位，下面是选段](docs/zh-timeline.png)

图中的演出和歌曲都是虚构的。

这是 `go` 分支，只有 Go 版。Python 版在 `python` 分支，命令是 `bootleg-py`，说明见[该分支](../../tree/python)。

## 与 Python 版的关系

功能、命令、参数和工程文件（`.toml`）相同，两版可以轮流打开同一个工程，用户设置也共用。
新功能先在 Python 版里实现和验证，通过后再同步到 Go 版，所以 Python 版可能暂时多出一些功能。

| 同一批素材 | Python | Go |
|---|---|---|
| `info` 查看一个文件 | 0.54 秒 | 0.03 秒 |
| `new` 对齐 5 段视频、2 段录音 | 20.0 秒 | 3.5 秒 |
| `show` 查看这个工程 | 1.0 秒 | 0.2 秒 |
| `export` 原样导出开头 5 分钟 | 29.9 秒 | 29.3 秒 |

Apple M5、外接硬盘，文件已在系统缓存中，各跑两次取较快的一次。`new` 每次都重新比对。
**导出没有变快**：时间花在 ffmpeg 和写盘上。

不同的地方：

- 不需要 Python 环境，编译后是一个 12 MB 左右的程序；对齐算法自带，不再依赖 audalign。
- 比对和测量的结果各存各的。换到另一版第一次打开工程时，要重新测量一次。
- 界面改用 [Charm](https://github.com/charmbracelet) 的组件：编辑数值和路径时弹出输入框，填错时原因写在输入框下面。对话框只能用键盘操作。

## 安装

需要 Go ≥ 1.27.5、FFmpeg（包括 `ffprobe`、`ffplay`）和 [mpv](https://mpv.io)（在 0.42 上测试）：

- **macOS**：`brew install go ffmpeg mpv`
- **Windows**：安装 Go，再运行 `winget install Gyan.FFmpeg shinchiro.mpv`，然后新开一个终端，确认能运行 `ffmpeg` 和 `mpv`；不能的话，把它们所在的文件夹加入 `PATH`

在项目目录下：

```bash
go install ./cmd/bootleg
```

程序装在 `~/go/bin/bootleg`（Windows 是 `%USERPROFILE%\go\bin\bootleg.exe`，Go 的安装程序会把它加入 `PATH`）。这个文件夹不在 `PATH` 里时，先加上：

```bash
export PATH="$HOME/go/bin:$PATH"
```

- 也可以装到已经在 `PATH` 里的文件夹，例如 `GOBIN=$HOME/.local/bin go install ./cmd/bootleg`。更新代码后要重新安装。
- 第一次编译要联网下载依赖。
- Python 版的虚拟环境激活时，`bootleg` 运行的是 Python 版。
- 平时在 macOS（Apple 芯片）上使用。Windows 的部分用 Wine 在 Mac 上测试过，还没有在 Windows 电脑上运行过，播放画面的窗口在 Wine 里也打不开。

## 语言

界面、消息和命令说明有中文和英文。默认跟随系统：系统语言是中文就用中文，否则用英文。
要改的话，在首页“设置”里选“语言”，命令行和 Python 版也跟着变。只改一次：

```bash
BOOTLEG_LANG=zh bootleg -h
```

英文写 `en`。两种语言的工程文件相同，只有注释不同；`match` 的值在文件里总是中文，显示时才翻译。

## 交互界面

在终端里不带参数运行：

```bash
bootleg
```

分四页，用 Tab / Shift+Tab 切换，全部操作都可以只用键盘完成。底部显示当前可用的按键，按 `?` 查看全部。快捷键不区分字母大小写，也接受对应的中文标点。

1. **文件**：把视频和录音一起拖进终端窗口，或按 A 浏览（空格勾选，`/` 输入路径），再按回车对齐。
   在文件列表中，← 返回上一级。在路径框中，Esc 返回列表，再按一次关闭选择器。
   第一次会问工程目录。对齐后弹出一次对齐结果。选中文件后，按空格试听对齐，按回车改归属、起始位置或移出工程。
   没有匹配上的文件，填写起始位置或移出工程后才能继续。还没有素材时，这一页列出最近工程和设置。

   ![文件页：全部素材已对齐](docs/zh-files.png)

2. **电平**：左右声道波形，削波处为红色。下面调整增益、声道平衡和削波修复。

   ![电平页：左右声道波形和增益](docs/zh-levels.png)

3. **时间线**：上面是输出、各路视频和各个机位的声音。下面按需列出段落或选段：有多个视频或空档时列段落，有选段时列选段；两者都有时按 V 切换。一段视频且没有选段时不显示列表。
   ↑↓ 到上一处、下一处边界，包括各段落以及选段的开头和结尾；光标跟过去。底部一行显示光标的准确时间，以及它停在哪处边界上，或在哪个选段、哪路画面里。有几路视频时在这里切换。
   移动光标有四档：Shift+`,` `.` 0.2 秒，`,` `.` 1 秒，←→ 5 秒，Shift+←→ 30 秒。放大到一格不足 5 秒时按比例减小，←→ 一次正好一格。播放窗口在前面时这些键同样有效。
   光标停在边界上时，`,` `.`（加不加 Shift 都是）连边界一起移动；播放中移动的是刚过去的那处边界，播放不中断。
   无重编码时，选段的开头和切换点停在关键帧上，每次至少移动一个关键帧；重编码、需要转码的画面和结尾按上面的秒数移动。
   I、O 可以标记多处，播放中也可以。只标一处就是裁切开头和结尾；标到第二处成为选段。在选段里按 I、O 改它的开头、结尾；在两段之间按 I 新开一段，按 O 延长前一段。回车填写名称，粘贴多行文字按顺序填写全部名称，Delete 去掉当前选段。
   空档里可以拖入图片；没有视频时在这里配图。
4. **导出**：分为视频、音频、容器三组。视频可选无重编码、H.265、H.264 或不输出（只导出声音）；音频默认与源同规格。灰色的是源参数，不能改。
   有选段时多一行“输出”：逐段（每个选段一个文件，放在一个文件夹里，文件名为“01 名称.mov”，编码和电平设置共用）或合并范围（从第一段开头到最后一段结尾导出成一个文件，中间未选的部分保留）。

   ![导出页：视频、音频、容器三组](docs/zh-export.png)

| 按键 | 作用 |
|---|---|
| Tab、Shift+Tab | 循环切换到下一页、上一页，恢复该页上次的焦点。对话框中 Tab 不提交 |
| ↑ ↓ | 循环选择上一项、下一项。时间线页到上一处、下一处边界 |
| ← → | 更改当前项；在时间线和波形上移动光标 5 秒，加 Shift 为 30 秒；放大后减小 |
| 回车 | 编辑、确定。编辑数值时默认选中原值 |
| 0–9 | 直接替换增益、声道平衡、视频码率、混音增益或导出范围，按回车确认 |
| 空格 | 文件页选中录音时试听对齐：开头、中间、结尾各 5 秒，左声道原声、右声道录音，没有回声就是对上了；其他情况从光标处播放、暂停，见[预览](#预览)。播放窗口里 A 切换音轨，Q 关闭 |
| Esc | 关闭对话框；处理中则取消任务并删除半成品 |
| Ctrl+Z | 撤销，可以连续撤销；关掉界面后不能再撤销之前的 |
| A | 文件页：添加文件；电平页：当前项设为自动 |
| N | 时间线页：下一空档（没有视频时是下一张画面）；电平页：下一处削波 |
| 1～4 | 时间线页：从光标处切换到第几路视频，播放中也可以 |
| I、O | 时间线页：标记选段的开头、结尾；只标一处时裁切成片 |
| V | 时间线页：在选段列表和段落列表之间切换 |
| Delete | 文件页：移出工程，不删除文件；时间线页：删除当前选段或切换点 |
| + -、Home、End | 时间线、电平页：缩放、开头、结尾 |
| `,` `.` | 时间线、电平页：移动光标 1 秒，加 Shift 为 0.2 秒；时间线页光标停在边界上时，边界一起移动 |
| G | 时间线、电平页：跳到指定时间，如 `42:10` 或 `1:02:03.5` |
| T | 外观：跟随系统、深色、浅色 |
| L | 日志 |
| Ctrl+Q | 退出，并列出这次导出的文件 |

F1 按键、F2 / F3 换页、F4 预览、F5 对齐、F6 导出（先到导出页，再按一次开始）、F7 试听对齐，在任何一页都能用；笔记本上可能需要按住 fn。

每次改动都会马上存进工程文件，导出参数也一起保存。

### 预览

按空格打开 mpv 播放窗口，直接读原片，不生成片段：

- 空格播放、暂停，可以一直放到结尾；键盘焦点留在终端里。
- 光标跟着画面走，暂停时停在那一帧，可以直接切换视频源；播放中也可以按 1～4 切换，按晚了就用 `,` 把切换点往前挪；移动光标，画面也跳过去。
- 改电平、要导出的声音、切换点或空档图片，播放窗口立即更新。
- 画面不缩放到成片尺寸，规格不同的片段按原样显示；导出时才转换。

## 命令行

`bootleg -h` 列出全部命令，`bootleg 命令 -h` 查看一条命令的参数。时间写成 `90`、`01:30` 或 `00:01:30.5`。
已有的输出文件默认不覆盖，加 `-y` 覆盖。`sync`、`cut`、`export` 加 `--dry-run` 只列出将要执行的 ffmpeg 命令。

**一个视频配一个录音**，或只裁剪一个视频，一条命令直接出成片：

```bash
bootleg info show.mp4 recorder.wav
bootleg sync show.mp4 recorder.wav                       # 输出 show_synced.mov
bootleg sync show.mp4 recorder.wav --keep-original       # 保留原声为第二音轨
bootleg sync show.mp4 recorder.wav --offset -1500        # 手动指定偏移（毫秒）；负值为录音先开始
bootleg cut show.mp4 --start 00:03:10 --end 01:45:00
```

**素材有好几段、几个机位或几台相机**，先建工程，再反复调整：

```bash
bootleg new show.toml A.mp4 B.mp4 1a.wav 1b.wav 2.wav    # 自动判断是第几路视频、第几个机位
bootleg add show.toml C.mp4 3.wav                        # 添加文件，重新对齐
bootleg clip show.toml 2.wav --track mic1                # 改归属；--position 改位置，--remove 移出工程
bootleg show show.toml                                   # 时间线、空档、电平、爆音
bootleg wave show.toml --track mic1 --start 10:00 --end 12:00

bootleg level show.toml mic1 --gain auto --balance auto  # auto 把最高峰值调到 -1 dB
bootleg level show.toml mic1 --declip                    # 修复爆音
bootleg gap show.toml 2 --image encore.jpg               # 第 2 个空档放图片；不写编号为全部，--black 为黑场
bootleg switch show.toml 12:30 2                         # 从 12:30 起用视频 2

bootleg preview show.toml --at 12:30                     # 弹窗预览，放到结尾；--duration 限定长度
bootleg preview show.toml --check                        # 试听对齐
bootleg export show.toml
bootleg export show.toml -o final.mkv --audio mic1 --attach original mic2
bootleg export show.toml -o final.mkv --mix mic1=0 mic2=-3
```

- 有选段时，`bootleg export show.toml` 默认逐段导出，每个选段一个文件；`--merge` 合并成一个文件。给出 `--start` 或 `--end` 时导出单个文件。
- `bootleg info show.toml` 和 `bootleg show show.toml` 会列出选段。目前没有标记选段的命令；在界面中标记，或在工程文件中写入 `[[pick]]`，其中 `start`、`end` 为秒，`name` 为名称。
- `export` 没写的参数用工程里保存的设置；写了的只管这一次，不改动保存的设置。

**没有视频**时，`new` 只列出录音即可：

```bash
bootleg new live.toml 1a.wav 1b.wav 2.wav
bootleg export live.toml -o live.wav
bootleg picture live.toml --at 3:20 --image song2.jpg    # 从 3:20 起显示这张图片
bootleg export live.toml -o live.mp4
```

### 重编码

原样复制的成片与原片一样大。要上传或分享时，可以在导出时压小，画面和声音各自选择：

```bash
bootleg export show.toml -o small.mp4 --video-bitrate mid --audio-bitrate 256
bootleg export show.toml -o small.mp4 --video-codec h264 --video-bitrate 12 --video-height 1080
bootleg export show.toml -o small.mov --video-codec h265 --video-fps half --video-encoder software
bootleg export show.toml -o show.wav --audio-depth 16 --audio-rate 44100
bootleg export show.toml -o show.flac
bootleg export show.toml -o show.m4a --audio-bitrate 320
```

- 视频：H.265 或 H.264，码率写 `high`、`mid`、`low` 或 Mbps 数，分辨率、位深只降不升，帧率可以减半。命令行只写了其他参数时用 H.265。
- 默认用硬件编码：Mac 用 VideoToolbox；其他电脑依次尝试 NVIDIA（NVENC）、Intel（Quick Sync）、AMD（AMF），各编码几帧，能用才列出。三家显卡都还没有在实机上试过。
- 软件编码（`--video-encoder software`）慢得多：M5 上 4K 50 帧 4:2:2 10 bit 的原片，硬件约 1.3 倍实时，x264 约 0.3 到 0.4 倍，x265 约 0.13 倍。
- 硬件编码的 H.264 只有 8-bit 4:2:0；H.265 的位深取决于显卡，AMD 没有 10-bit 4:2:2。HDR 的原片输出 8 bit 时转成普通画面。
- 音频：PCM、FLAC、ALAC 或 AAC，采样率只降不升。32 bit float（只有 PCM）超过 0 dB 也完整保留，24 bit 和 16 bit 会削平。
- 工程里保存了重编码、这次想原样导出时，用 `--video-codec copy --audio-codec source`。

### 输出格式

| 容器 | 源是 PCM 时 | 无损压缩 | 说明 |
|---|---|---|---|
| `.mov`（默认） | PCM | ALAC | 适合 QuickTime、ProRes |
| `.mkv` | PCM | FLAC | 兼容几乎所有编码；QuickTime 不能打开 |
| `.mp4` | PCM | ALAC | 不支持 ProRes 等编码；PCM 音轨有些播放器不能播放 |
| `.wav` | PCM | | 只有声音；超过 4 GB 时自动用 RF64 |
| `.flac` | | FLAC | 只有声音 |
| `.m4a` | | ALAC | 只有声音；也可以是 AAC |

音频默认与源同规格：32 bit float、24 bit 和采样率都保持；16 bit 的源做过增益、漂移修正等处理时存为 24 bit。
源是 AAC、MP3、FLAC 等时，有画面用无损压缩，只有声音用 24 bit WAV。原片的编码不能放进 MOV 时，默认改用 MKV。

## 文件放在哪里

- **素材**只读取，不会改动。
- **工程和成片**：在界面里建的，放在第一次对齐时选的工程目录；命令行建的，放在命令里写的位置。
- **中间文件**写在成片（对齐和预览时是工程）旁边的 `.bootleg-tmp` 里，用完就删，不占系统盘；那里不能写时才用系统的临时文件夹。
  被强行结束时可能留下一些，下次打开界面会在首页列出，按回车删除。
- **比对和测量的结果**存在工程旁的 `.bootleg-cache` 里，只有几 MB，可以随时删除，需要时会重新计算。
- **用户设置**在 `~/.config/handy-bootleg/settings.json`。

## 需要知道的事

- **裁剪起点会退到前一个关键帧**，可能比指定时间早几秒，日志会显示实际起点。重编码时不会。
- **切换视频也只能在关键帧**（重编码时不受限制），切换点会挪到新画面最近的关键帧，一般相差不到半秒。声音不跟着画面切换。
- **`sync` 置信度低时会停止**，不生成文件。可用 `--offset` 手动指定，或加 `--force` 继续。
- **漂移**总会检测并修正，全程累计不到 1 毫秒时不处理。
- **录音没有覆盖到的段落**默认静音，`export` 加 `--fill original` 用视频原声补上。
- **各段视频规格不同**时，以视频 1 里总时长最长的规格为准，其余转换；可以用 `export --size` 改选素材里的另一种。
- **爆音**：32 bit float 录音超过 0 dB 的部分，拉低电平即可完整恢复。16、24 bit 录音已经削掉的波形只能靠 `--declip` 推算，严重的救不回来。
- **空间不够**时，界面会先问，命令行直接停下，加 `--force` 才继续。

## 代码结构

- `cmd/bootleg`：程序入口
- `internal/cli`：命令行
- `internal/tui`：全屏界面，用 [Bubble Tea](https://github.com/charmbracelet/bubbletea)、[Lip Gloss](https://github.com/charmbracelet/lipgloss)、[Bubbles](https://github.com/charmbracelet/bubbles) 和 [huh](https://github.com/charmbracelet/huh)
- `internal/lang`：语言的选择和英文译文；源码里写中文，译文按中文原文查
- `internal/project`：工程的数据结构、`.toml` 读写、全部文件的统一对齐、时间线和电平
- `internal/render`：导出、预览（包括 mpv 播放窗口）、试听对齐、摘要和空间估算
- `internal/align`、`internal/fft`：互相关比对；macOS 上用系统的 Accelerate 计算 FFT，其他系统用 Go 实现
- `internal/levels`、`internal/wave`：电平测量、终端波形
- `internal/compress`：重编码的设置、码率换算和编码器
- `internal/findings`：对齐结果，以及 `show` 的检查清单
- `internal/media`、`internal/mp4`：ffmpeg / ffprobe 封装、MP4/MOV 索引的读取
- `internal/settings`、`internal/temp`、`internal/desktop`：用户设置、中间文件、系统通知和文件定位
- `internal/number`：数字的统一写法
- `internal/footage`：为测试生成素材
- `internal/parity`、`internal/baseline`：逐项核对与 Python 版的结果

## 测试

需要 FFmpeg，素材由测试自己生成：

```bash
go test ./...
```

与 Python 版的核对需要先由 Python 版导出用例，用例不在仓库里。没有设置 `BOOTLEG_PARITY`、`BOOTLEG_BASE` 时，这部分自动跳过。
