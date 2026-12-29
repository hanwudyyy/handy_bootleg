# handy_bootleg

中文 · [English](README.en.md)

给现场录像换上外部高清录音：自动对齐、无损合并、按关键帧裁剪。视频流原样复制，不重新编码；
例外只有两种：多段视频规格不同时，要转换少数的那几段；或者你在导出时选择了[重编码](#重编码)。
没有画面时，也可以只导出声音，或配上黑场、图片做成视频。

![时间线：输出、两路视频和两个机位，下面是选段](docs/zh-timeline.png)

图中的演出和歌曲都是虚构的。

Go 版功能相同，对齐更快，在 [`go` 分支](../../tree/go)。

## 安装

需要 Python ≥ 3.11、FFmpeg（包括 `ffprobe`、`ffplay`）和 [mpv](https://mpv.io)（在 0.42 上测试）：

- **macOS**：`brew install ffmpeg mpv`
- **Windows**：`winget install Gyan.FFmpeg shinchiro.mpv`，然后新开一个终端，确认能运行 `ffmpeg` 和 `mpv`；不能的话，把它们所在的文件夹加入 `PATH`

在项目目录下使用虚拟环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

Windows 上改为：

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install .
```

平时在 macOS（Apple 芯片）上使用。Windows 的部分用 Wine 在 Mac 上测试过，还没有在 Windows 电脑上运行过，播放画面的窗口在 Wine 里也打不开。

如果 pip 镜像下载 `audalign` 时报 403，改用官方源：`pip install --index-url https://pypi.org/simple .`

修改源码后需重新执行 `pip install .`。不建议用 `pip install -e .`：macOS 可能把 `.venv` 里的
`.pth` 文件标为隐藏，Python 会跳过它们，导致找不到 `bootleg` 模块。

### 在任意文件夹使用

上面的 `bootleg` 只在激活虚拟环境后可用。在 macOS 上，把项目里的 `bootleg-py` 链接到 `PATH` 里的文件夹，就能在任何地方直接运行：

```bash
ln -s "$PWD/bootleg-py" ~/.local/bin/bootleg-py
```

用法与 `bootleg` 相同，例如 `bootleg-py show show.toml`。它直接运行项目里的源码，修改后不用重新安装；项目文件夹挪动后要重新链接。

## 语言

界面、消息和命令说明有中文和英文。默认跟随系统：系统语言是中文就用中文，否则用英文。
要改的话，在刚打开时的文件页选“语言”，命令行也跟着变。只改一次：

```bash
BOOTLEG_LANG=zh bootleg -h
```

英文写 `en`。两种语言的工程文件相同，只有注释不同；`match` 的值在文件里总是中文，显示时才翻译。

## 交互界面

不带参数运行，打开全屏面板：

```bash
bootleg
```

分四页，用 Tab / Shift+Tab 切换，全部操作都可以只用键盘完成。底部显示当前可用的按键，按 `?` 查看全部。快捷键不区分字母大小写，也接受对应的中文标点。

1. **文件**：把所有视频和录音一起拖进终端窗口，或按 A 浏览（空格勾选多个，`/` 输入路径），再按回车对齐。
   在文件列表中，← 收起文件夹或返回上一级。在路径框中，Esc 返回列表，再按一次关闭选择器。
   第一次会问工程目录，见[文件放在哪里](#文件放在哪里)。还没有素材时，这一页列出最近工程，选中按回车就能继续。
   对齐后弹出一次**对齐结果**：对齐了几个文件、哪些音轨超过 0 dBFS、画面有几处空档。
   选中一个文件会显示它的起始位置、格式和匹配窗口数；按空格试听它的对齐，按回车改归属、起始位置或移出工程。
   没有匹配上的文件标为“未匹配”，填写起始位置或移出工程后才能继续。

   ![文件页：全部素材已对齐](docs/zh-files.png)

2. **电平**：左右声道波形，削波处为红色。下面调整增益、声道平衡和削波修复，←→ 每格 0.5 dB，直接键入数字可替换原值，A 设为自动。

   ![电平页：左右声道波形和增益](docs/zh-levels.png)

3. **时间线**：上面是输出、各路视频和各个机位的声音。下面按需列出段落或选段：有多个视频或空档时列段落，有选段时列选段；两者都有时按 V 切换。一段视频且没有选段时不显示列表。
   ↑↓ 到上一处、下一处边界，包括各段落以及选段的开头和结尾；光标跟过去。底部一行显示光标的准确时间，以及它停在哪处边界上，或在哪个选段、哪路画面里。有几路视频时在这里切换，见[多路视频](#多路视频)。
   移动光标有四档：Shift+`,` `.` 0.2 秒，`,` `.` 1 秒，←→ 5 秒，Shift+←→ 30 秒。放大到一格不足 5 秒时按比例减小，←→ 一次正好一格。播放窗口在前面时这些键同样有效。
   光标停在边界上时，`,` `.`（加不加 Shift 都是）连边界一起移动；播放中移动的是刚过去的那处边界，播放不中断。
   无重编码时，选段的开头和切换点停在关键帧上，每次至少移动一个关键帧；重编码、需要转码的画面和结尾按上面的秒数移动。
   I、O 可以标记多处，播放中也可以。只标一处就是裁切开头和结尾；标到第二处成为选段。在选段里按 I、O 改它的开头、结尾；在两段之间按 I 新开一段，按 O 延长前一段。回车填写名称，粘贴多行文字按顺序填写全部名称，Delete 去掉当前选段。
   光标停在空档里时，图片可以直接拖入，或按回车选黑场、图片。同一张图片可以用在多处；空档挤在同一格时按 N 逐个跳转。
   没有视频时在这里配图：移动光标，按回车选“在光标处分段”，再拖入图片，可以放多张。
4. **导出**：分为视频、音频、容器三组，见[重编码](#重编码)和[输出格式](#输出格式)。←→ 更改，回车列出全部选项。灰色的是源参数，不能改。完成后会发系统通知。
   有选段时多一行“输出”：逐段（每个选段一个文件，放在一个文件夹里，文件名为“01 名称.mov”，编码和电平设置共用）或合并范围（从第一段开头到最后一段结尾导出成一个文件，中间未选的部分保留）。
   - **视频**：编码可选无重编码（默认，原样复制）、H.265、H.264 或不输出。选 H.265、H.264 后可以改编码器、位深、分辨率、帧率和码率。各段视频规格不同时，要转码的文件会逐个列出。
   - **音频**：编码可选 PCM、无损压缩（MKV 为 FLAC，MOV、MP4 为 ALAC）或 AAC，默认与源同规格。只有一段视频、没有录音时，还可以原样复制。
   - **容器**：MOV（默认）、MKV 或 MP4。视频选“不输出”时，由音频编码决定：PCM 为 WAV，FLAC 为 FLAC，ALAC、AAC 为 M4A。

   ![导出页：视频、音频、容器三组](docs/zh-export.png)

| 按键 | 作用 |
|---|---|
| Tab、Shift+Tab | 循环切换到下一页、上一页，恢复该页上次的焦点。对话框中 Tab 不提交 |
| ↑ ↓ | 循环选择上一项、下一项。时间线页到上一处、下一处边界 |
| ← → | 更改当前项；在时间线和波形上移动光标 5 秒，加 Shift 为 30 秒；放大后减小 |
| 回车 | 编辑、确定。编辑数值时默认选中原值 |
| 0–9 | 直接替换增益、声道平衡、视频码率、混音增益或导出范围，按回车确认 |
| 空格 | 文件页试听对齐：开头、中间、结尾各 5 秒，左声道原声、右声道录音，没有回声就是对上了；其他页从光标处播放、暂停，见[预览](#预览)。播放窗口里 A 切换音轨，Q 关闭 |
| Esc | 取消编辑；处理中则取消任务并删除半成品 |
| Ctrl+Z | 撤销，可以连续撤销；连按 ←→ 调整同一项算一步。关掉界面后不能再撤销之前的 |
| A | 文件页：添加文件；电平页：当前项设为自动 |
| N | 时间线页：下一空档（没有视频时是下一张画面）；电平页：下一处削波 |
| 1～4 | 时间线页：从光标处切换到第几路视频，播放中也可以 |
| I、O | 时间线页：标记选段的开头、结尾；只标一处时裁切成片 |
| V | 时间线页：在选段列表和段落列表之间切换 |
| Delete | 文件页：移出工程，不删除文件；时间线页：删除当前选段或切换点 |
| + - | 时间线、电平页：缩放 |
| `,` `.` | 时间线、电平页：移动光标 1 秒，加 Shift 为 0.2 秒；时间线页光标停在边界上时，边界一起移动 |
| G | 时间线、电平页：跳到指定时间，如 `42:10` 或 `1:02:03.5` |
| T | 外观：跟随系统、深色、浅色 |
| L | 日志 |
| Ctrl+Q | 退出 |

F1 按键、F2 / F3 换页、F4 预览、F5 对齐、F6 导出（先到导出页，再按一次开始）、F7 试听对齐，在任何一页都能用；笔记本上可能需要按住 fn。

- **机位自动判断**：时间重叠的录音一定来自不同机位，最多 4 个；不重叠的看格式和文件名，都不像才分开，可能判断错。
  视频也一样，重叠的分到不同的路，总时长最长的是视频 1。
  手动改过的不会再被覆盖。
- **自动保存**：每次改动都会马上存进工程文件（`.toml`，与第一个视频同名）。下次在首页选它，或把它拖进来，都能继续，命令行也能使用。
- **导出参数**也随工程保存，路径不记。命令行 `export`、`preview` 也用这些参数。
- **只有一个视频、没有录音**时，填写范围后导出就是裁剪，画面和声音都原样复制。
- 覆盖已有文件前会先询问。

### 预览

按空格打开 mpv 播放窗口，直接读原片，不生成片段：

- 空格播放、暂停，可以一直放到结尾；键盘焦点留在终端里。
- 光标跟着画面走，暂停时停在那一帧，可以直接切换视频源；移动光标，画面也跳过去。
- 改电平、要导出的声音、切换点或空档图片，播放窗口立即更新。
- 画面不缩放到成片尺寸，规格不同的片段按原样显示；导出时才转换。

### 文件放在哪里

- **素材只读取**，不会改动。
- **工程和成片**放在第一次对齐时选的文件夹，之后不再问；要换的话，在刚打开时的文件页选“工程目录”。
  素材在外接盘上时，会建议放在同一块盘。也可以选“素材所在目录”。不同演出的素材同名时，工程自动叫“名字 2”。
  已有的工程仍留在原来的地方。
- **中间文件**写在成片（对齐和预览时是工程）旁边的 `.bootleg-tmp` 里，用完就删，不占系统盘；那里不能写时才用系统的临时文件夹。
  被强行结束时可能留下一些，下次打开界面会在首页列为“残留临时文件”，按回车删除。
- **空间不够**时，导出前会先问；命令行直接停下，加 `--force` 才继续。大小是估算的。
- 选过的文件夹、最近的工程、外观和语言记在 `~/.config/handy-bootleg/settings.json`。

## 命令怎么选

- **`sync` / `cut`**：一个视频配一个录音，或只裁剪一个视频，一条命令直接出成片，不留工程文件。
- **`new` / `show` / `level` / `export` 等**：素材有好几段、有几个机位或几台相机、没有视频，或要调电平、换空档图片、先预览再导出。
  先建工程，再反复调整。
- 不想记命令，就用上面的交互界面，两种情况都能处理。两边用的是同一个工程文件，可以随时换着用。

## 单个视频加单个录音

```bash
# 查看轨道信息
bootleg info show.mp4 recorder.wav

# 自动对齐并合并，输出 show_synced.mov
bootleg sync show.mp4 recorder.wav

# 先看偏移、置信度和将要执行的命令，不生成文件
bootleg sync show.mp4 recorder.wav --dry-run

# 保留原声为第二音轨
bootleg sync show.mp4 recorder.wav --keep-original

# 换声音格式；重编码的参数与 export 相同，见下文
bootleg sync show.mp4 recorder.wav --audio-depth 24

# 对齐的同时只导出一段
bootleg sync show.mp4 recorder.wav --start 00:03:10 --end 01:45:00 -o final.mkv

# 手动指定偏移（毫秒）
bootleg sync show.mp4 recorder.wav --offset -1500

# 只裁剪
bootleg cut show.mp4 --start 00:03:10 --end 01:45:00
```

时间可写成 `90`、`01:30` 或 `00:01:30.5`，一律以原视频为准。已有的输出文件默认不覆盖，加 `-y` 覆盖。

**声音格式**：默认与录音同规格，32 bit float 的录音仍输出 32 bit float，超过 0 dB 的部分完整保留。
想要更小的文件，用 `--audio-codec lossless`（FLAC 或 ALAC，最高 24 bit，超过 0 dB 会削顶，会有提示）或 `--audio-bitrate 256`。

**偏移的正负**：正值 = 录音比视频晚开始（开头补静音）；负值 = 录音先开始（裁掉录音开头）。

## 多段素材

视频断成几段、录音也断成几段，或有几个机位录音时，先建一个工程，再反复调整。对齐只做一次；之后加文件时，只比对新加的，其余沿用上次的结果。

```bash
# 建工程：把全部视频和录音列上，顺序随意，自动判断是第几路视频、第几个机位，排好并找出空档
bootleg new show.toml A.mp4 B.mp4 C.mp4 1a.wav 1b.wav 2.wav
bootleg new show.toml --video A.mp4 B.mp4 --mic1 1a.wav 1b.wav --mic2 2.wav      # 也可以自己指定，最多到 --mic4

# 之后再改：添加文件（会重新对齐）、改归属、改位置、移出工程（不删除文件）
bootleg add show.toml D.mp4 3.wav
bootleg clip show.toml 2.wav --track mic1
bootleg clip show.toml D.mp4 --position 1:23.5
bootleg clip show.toml D.mp4 --remove

# 时间线、空档、置信度、峰值、左右差、爆音位置
bootleg show show.toml

# 波形（! 爆音，| 文件接缝）
bootleg wave show.toml --track mic1 --start 10:00 --end 12:00

# 电平：一条音轨的所有文件共用同一组数值
bootleg level show.toml mic1 --gain auto --balance auto
bootleg level show.toml mic2 --gain -6 --left -1.5
bootleg level show.toml mic1 --declip          # 修复爆音，--no-declip 取消

# 画面空档：默认黑场，可换成图片
bootleg gap show.toml --image poster.jpg       # 所有空档
bootleg gap show.toml 2 --image encore.jpg     # 只改第 2 个
bootleg gap show.toml --black

# 弹窗预览，放到结尾为止，按 a 切换音轨，q 关闭
bootleg preview show.toml --at 12:30
bootleg preview show.toml --at 12:30 --duration 20
bootleg preview show.toml --check              # 检查对齐：左耳原声、右耳录音，三处各听 5 秒

# 导出：没写的都用工程里保存的设置（在界面的导出页调整），文件名与界面一样
bootleg export show.toml

# 写了的参数只管这一次，不会改动保存的设置
bootleg export show.toml -o final.wav --audio mic1        # 只要声音，有没有视频都可以
bootleg export show.toml -o final.mkv --audio mic1
bootleg export show.toml -o final.mkv --audio mic1 --attach original mic2        # --attach none 为不附带
bootleg export show.toml -o final.mkv --mix mic1=0 mic2=-3
```

- 有选段时，`bootleg export show.toml` 默认逐段导出，每个选段一个文件；`--merge` 合并成一个文件。给出 `--start` 或 `--end` 时导出单个文件。
- `bootleg info show.toml` 会列出选段。目前没有标记选段的命令；在界面中标记，或在工程文件中写入 `[[pick]]`，其中 `start`、`end` 为秒，`name` 为名称。
- **范围**：从第一段画面开头到最后一段画面结尾（没有视频时是全部录音的范围），可用 `--start` / `--end` 再裁，起点同样会退到关键帧。
- **录音中断处**默认静音，加 `--fill original` 用视频原声补上（有几路视频时，视频1 没有声音的地方用下一路）。
- **自动分段的录音**：录音机把一场录成首尾相接的几个文件时，会自动识别并按采样精确相接，接缝没有痕迹。
- **对不上的文件**会列出来，在 `show.toml` 里手动填写 `position`（秒）即可。
- **各段视频规格不同**（尺寸、编码、横竖拍等，例如手机和相机混用）也能放在一起。成片默认以视频1 里总时长最长的规格为准，
  也可以在导出页的“规格”改选素材里的另一种；命令行用 `export --size 1280x720`。
  规格相同的片段照旧原样复制；只有规格不同的片段会转换，按比例缩放、补黑边。导出页会逐个列出文件、转成什么、多长；命令行的 `show` 和导出摘要也有。
  转换优先用硬件编码。
  如果只是时间基或 H.265 参数不同，则不需要转换。各段都不是 H.264、H.265、ProRes、MJPEG 时不支持混用。
- **空档**：H.264、H.265、ProRes、MJPEG 可以插入黑场或图片，其他编码的空档会停在上一帧。
- **`--gain auto`** 把整条音轨的最高峰值调到 -1 dB，不压缩动态。
- **爆音**：32-bit float 录音超过 0 dB 的部分，拉低电平即可完整恢复。16/24-bit 录音录制时已削掉的波形只能靠 `--declip` 推算，轻微的有改善，严重的救不回来；处理较慢，两小时录音需要几分钟。
- **混音**：两个机位离舞台距离不同，相加后声音可能发闷，建议先预览。
- **极性**：有的录音与相机声音极性相反，直接相加会互相抵消。对齐时会自动识别，混音和用原声补空时自动统一；
  单独输出一条音轨时保持原样。旧工程需要重新对齐一次才有这项信息。
  如果只有部分频段反相，翻转也无法解决，对齐时会提示，建议单独使用录音。
- 工程旁的 `.bootleg-cache` 文件夹存放声音比对和电平测量的结果，只有几 MB，可以随时删除，需要时会重新计算。

## 多路视频

几台相机同时拍摄时，每台相机的画面各占一路，最多 4 路。成片仍是一条画面：

```bash
bootleg new show.toml --video A.mp4 B.mp4 --video2 phone.mov --mic1 1a.wav   # 最多到 --video4
bootleg switch show.toml 12:30 2           # 从 12:30 起用视频2
bootleg switch show.toml 14:05 1           # 从 14:05 起换回视频1
bootleg switch show.toml 14:10 --remove    # 取消 14:10 处生效的切换
```

- **默认用视频1**，它没有画面时自动换上有画面的另一路，都没有才算空档。
- **边播放边切换**：播放中按 1～4，从正在播放的位置切换，播放不中断；按晚了就用 `,` 把切换点往前挪。播放窗口在前面时这些键同样有效。
- **画面只能从关键帧接入**（重编码时不受限制）：切换点会挪到新画面最近的关键帧，一般相差不到半秒，界面和命令行会显示实际时间。
  自动补画面时，前一路会提前一点结束，换到另一路的关键帧，中间没有黑场；关键帧相隔很远时最多提前 5 秒，
  再远就等下一个关键帧，中间按空档处理。
- **开放 GOP 的关键帧不能用来接入**（播放器会排错前后几帧的顺序），会找更远的；找不到就不切换，并提示。
- **不重新编码**：规格相同的画面原样复制。规格不同的只转换成片里用到的部分，这时切换点可以在任意位置。
- **临时空间**：只用到一部分的视频会先取出那一部分，导出时需要相应的临时空间，摘要里会列出。
- **声音不跟着画面切换**。各路视频的原声分别是 `original`、`original2`……，可以单独选用、附带或混音。
- **时钟**：每台相机的快慢略有不同，成片以视频1 为准，录音据此修正。其他几路的画面不会变速，每次切换时重新对准。

## 重编码

原样复制的成片与原片一样大。要上传或分享时，可以在最后导出时压小，画面和声音各自选择，默认都不压
（工程里保存了重编码、这次想原样导出时，用 `--video-codec copy`、`--audio-codec source`）：

```bash
bootleg export show.toml -o small.mp4 --video-bitrate mid --audio-bitrate 256
bootleg export show.toml -o small.mp4 --video-codec h264 --video-bitrate 12 --video-height 1080
bootleg export show.toml -o small.mov --video-codec h265 --video-fps half --video-encoder software
bootleg export show.toml -o show.wav --audio-depth 16 --audio-rate 44100      # 只要声音，PCM
bootleg export show.toml -o show.flac                                         # 只要声音，FLAC
bootleg export show.toml -o show.m4a --audio-bitrate 320                      # 只要声音，AAC
```

**视频**
- **编码**：体积更小的 H.265，或兼容更多老设备的 H.264。命令行只写了其他参数时用 H.265。
- **编码器**：默认用硬件编码，也可以选软件编码（x265、x264，命令行 `--video-encoder software`），慢得多。
  Mac 用 VideoToolbox；其他电脑依次尝试 NVIDIA（NVENC）、Intel（Quick Sync）、AMD（AMF），各编码几帧，能用才列出。
  哪些位深可用取决于显卡，界面只列出可用的；AMD 没有 10-bit 4:2:2。三家显卡都还没有在实机上试过。
  M5 上 4K 50 帧 4:2:2 10 bit 的原片：硬件编码约 1.3 倍实时，x264 约 0.3 到 0.4 倍，x265 约 0.13 倍。没有硬件编码时只有软件编码。
- **位深**（`--video-depth`）：10-bit 4:2:2、10-bit 4:2:0 或 8-bit 4:2:0，默认最接近原片，只降不升。硬件编码的 H.264 只有 8-bit 4:2:0。
  HDR 的原片输出 10 bit 时保留 HDR，输出 8 bit 时转成普通画面。
- **码率**：默认按画面大小和帧率换算，1080p 50 帧用 H.265 时约为 8 Mbps，H.264 再多一半。界面里用 ←→ 逐档调整，或直接输入 Mbps 数；
  命令行还可以写 `high`、`mid`、`low`，高、低两档是中档的两倍和一半。
- **分辨率**：可以缩小到 4K、1080p、720p，只缩小不放大。
- **帧率**（`--video-fps half`）：原片不低于 47 帧时可以减半，例如 50 帧变 25 帧。声画同步和总长不变。
- 硬件编码默认速度优先，想用编码器的标准设置，加 `--video-speed standard`。转换规格不同的片段时也用这个设置。
- 所有画面都会重新编码，起点因此是准确的，不用退到关键帧。
  切换画面的位置不变。临时空间与成片差不多大。

**音频**（主音轨和附带音轨都用同一种；原样复制的原声除外，见“需要知道的事”）
- **AAC**：320、256、192、128 kbps，采样率 48 或 44.1 kHz。
- **PCM**：16 bit、24 bit 或 32 bit float，采样率 96、48、44.1 kHz。降到 16 bit 时会加抖动。
- **FLAC、ALAC**：无损压缩，16 bit 或 24 bit，不能存 32 bit float。`--audio-codec lossless` 按容器选择其中一种。
- **16、24 bit 还是 float**：24 bit 最高只能存到 0 dB，超过的部分会削平；增益调好（峰值不超过 0 dB）时用 24 bit 就够。
  32 bit float 超过 0 dB 也完整保留，适合还要继续做后期的成片，文件大三分之一。
- 采样率只降不升，界面只列出比录音低的。

导出前的摘要会列出预计大小、不重编码时的大小和大约用时（用时按 Mac 估算，其他电脑上不显示）。

## 没有视频

`new` 只列出录音即可，其余命令相同：

```bash
bootleg new live.toml 1a.wav 1b.wav 2.wav
bootleg export live.toml -o live.wav                      # 只要声音

bootleg picture live.toml --image poster.jpg              # 从开头起显示，默认是黑场
bootleg picture live.toml --at 3:20 --image song2.jpg     # 从 3:20 起换一张
bootleg picture live.toml --at 3:20 --remove              # 取消这一张，上一张延续
bootleg export live.toml -o live.mp4                      # 配上画面做成视频
```

- **对齐**：两个机位互相比对声音。没有重叠、无从比对的录音，按录音机写入的时间戳定位；
  没有时间戳就按文件名首尾相接，并提醒核对先后。
- **画面**是 25 帧的 H.264，默认 1920×1080，可以改成 4K 或照片原尺寸（多张时取最大的一张）：在导出页选“分辨率”，
  或用 `export --size 3840x2160`、`--size photo`。图片按比例缩放、补黑边。这里没有原片可以复制，所以画面需要编码。

## 输出格式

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
除了原样复制的原声，成片的声音总是双声道：单声道录音放到左右两边，多于两个声道的混成双声道。

## 需要知道的事

- **裁剪起点会退到前一个关键帧**（重编码时不会），可能比指定时间早几秒，日志会显示实际起点。
- **置信度低时会停止**，不生成文件。可用 `--offset` 手动指定，或加 `--force` 继续。
- **漂移**总会检测并修正，全程累计不到 1 毫秒时不处理。修正需要重采样录音。`sync --fix-drift` 仍可写，但不再需要。
- 录音没有覆盖到的视频段落会补静音。
- **附带的原声**：只有一段视频、没调过原声的电平时，原样复制，不重新编码。选了无损压缩、AAC 或 16、24 bit PCM 时跟着转换；
  视频有好几段时需要接在一起，用无损格式保存。
- `sync` 每次处理一个视频和一个录音；相机自动分段的文件请用 `new` 建工程，或用界面。

## 代码结构

- `bootleg/cli.py`：命令行入口
- `bootleg/tui.py`：全屏界面，用 [Textual](https://github.com/Textualize/textual) 实现；`bootleg/widgets.py` 是配色、控件和弹窗
- `bootleg/lang.py`、`bootleg/english.py`：语言的选择和英文译文；源码里写中文，译文按中文原文查
- `bootleg/pipeline.py`：命令行和界面共用的流程：导出、摘要、cut；sync 是一个用完就丢的工程
- `bootleg/project.py`：多段素材工程，`show.toml` 的读写与全部文件的统一对齐
- `bootleg/render.py`：工程的导出
- `bootleg/player.py`：mpv 播放窗口：把时间线转成播放列表，同步位置和电平
- `bootleg/compress.py`：重编码的设置、码率换算和编码器
- `bootleg/findings.py`：对齐结果，以及命令行 `show` 的检查清单
- `bootleg/levels.py`、`bootleg/wave.py`：电平测量与终端波形
- `bootleg/cache.py`：存取比对和测量的结果
- `bootleg/settings.py`、`bootleg/temp.py`、`bootleg/desktop.py`：用户设置和最近的工程、中间文件、系统通知和访达
- `bootleg/windows.py`：只在 Windows 上用到的系统调用
- `bootleg/mp4.py`：为 MP4/MOV 里的 H.265 空档画面补登编码说明
- `bootleg/align.py`：用 [audalign](https://github.com/benfmiller/audalign) 计算各窗口的偏移，再汇总出整体偏移、漂移和置信度
- `bootleg/ffmpeg.py`：ffmpeg / ffprobe 封装

运行测试：`pip install '.[test]' && pytest`
