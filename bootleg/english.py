"""英文译文，键是源码里的中文原文，见 lang.py。译文里的 {1} 是换了先后的参数。

同一句中文只有一种译法；写进工程文件的词（高、按文件名……）只在显示时翻译。
"""

ENGLISH = {
    # 对齐
    "低": "low",
    "高": "high",
    "中": "medium",
    "视频与录音的重叠部分不足 5 秒，无法自动对齐":
        "The video and the recording overlap by less than 5 seconds; cannot align automatically",
    "找不到匹配的内容，音轨可能是静音": "No matching content found; the track may be silent",

    # 命令行
    "  容器  {}": "  Container  {}",
    "  时长  {}": "  Duration   {}",
    "视频重编码": "Video re-encoding",
    "音频重编码": "Audio re-encoding",
    "{}    总长 {}": "{}    Length {}",
    "检查结果": "Checks",
    "  峰值 {:+.1f} dB → {:+.1f} dB（增益 {:+.1f}，左 {:+.1f}，右 {:+.1f}{}）":
        "  Peak {:+.1f} dB → {:+.1f} dB (gain {:+.1f}, left {:+.1f}, right {:+.1f}{})",
    "工程    {}": "Project  {}",
    "现场录播无重编码音视频同步与剪辑。不带参数运行可打开交互界面":
        "Sync and trim live-show video and audio without re-encoding. Run without arguments to open the full-screen interface",
    "查看媒体轨道信息": "Show the streams of media files",
    "位深和色度采样，默认尽量与源相同": "Bit depth and chroma subsampling, closest to the source by default",
    "原帧率，或在原片至少 47 fps 时减半": "Source frame rate or half for sources of at least 47 fps",
    "默认优先使用硬件编码": "Prefer hardware encoding by default",
    "lossless 按容器选择 FLAC 或 ALAC；source 与源同规格，不用工程里保存的设置":
        "lossless selects FLAC or ALAC based on the container; source uses the format of the source instead of the saved settings",
    "source 不能与其他音频重编码参数一起使用": "source cannot be combined with other audio encoding options",
    "工程里没有音轨": "The project has no audio tracks",
    "输出路径，默认 .mov；.wav、.flac、.m4a 只要声音": "Output path, .mov by default. Use .wav, .flac or .m4a for audio only",
    "输出路径（.mkv / .mp4 / .mov）": "Output path (.mkv / .mp4 / .mov)",
    "起始时间，以原视频为准": "Start time (in the original video)",
    "结束时间，以原视频为准": "End time (in the original video)",
    "只计算并打印 ffmpeg 命令": "Only compute and print the ffmpeg commands",
    "覆盖已有输出文件": "Overwrite an existing output file",
    "按关键帧无损裁剪": "Trim losslessly at keyframes",
    "对齐外部录音并合并，默认无损": "Align an external recording and merge it, lossless by default",
    "手动指定偏移（毫秒）；正值 = 录音比视频晚开始":
        "Set the offset manually (ms); positive = the recording starts after the video",
    "漂移现在总会修正，保留这个参数只为兼容以前的命令": "Drift is now always corrected; kept only for compatibility",
    "保留原声为第二音轨": "Keep the original sound as a second track",
    "置信度低，或磁盘空间不够时仍然继续": "Continue despite low confidence or insufficient disk space",
    "未知音轨 {!r}": "Unknown track {!r}",
    "对齐全部文件并建立工程": "Align all files and create a project",
    "工程文件，如 show.toml": "Project file, e.g. show.toml",
    "全部视频和录音，自动判断是第几路视频、第几个机位":
        "All videos and recordings; camera and mic numbers are detected automatically",
    "不用自动判断时，直接指定各段视频": "List the video clips explicitly instead of detecting them",
    "直接指定机位1 的录音文件": "List the recordings of mic 1 explicitly",
    "机位2 的录音文件；还有 --mic3、--mic4": "Recordings of mic 2; also --mic3 and --mic4",
    "另一台相机同时拍的视频；还有 --video3、--video4": "Video from a second camera; also --video3 and --video4",
    "覆盖已有工程": "Overwrite an existing project",
    "工程：添加文件并重新对齐": "Project: add files and realign",
    "工程：改一个文件的归属、位置，或移出工程": "Project: reassign, reposition or remove a file",
    "文件名，可以不写扩展名": "File name, extension optional",
    "属于第几路视频、第几个机位": "The video or mic it belongs to",
    "在时间线上的位置；早于开头的写成 --position=-0:05":
        "Position on the timeline; before the start, write --position=-0:05",
    "移出工程，不删除文件": "Remove from the project; the file is not deleted",
    "工程：查看时间线、空档、电平和爆音": "Project: show the timeline, gaps, levels and clipping",
    "工程：在终端里看波形": "Project: draw the waveform in the terminal",
    "默认显示全部音轨": "Default: all tracks",
    "工程：调整一条音轨的电平与左右平衡": "Project: adjust the level and balance of a track",
    "整轨增益；auto 把最高峰值调到 -1 dB": "Gain for the whole track; auto brings the highest peak to -1 dB",
    "auto 按平均响度降低较响的一侧": "auto lowers the louder side by average loudness",
    "左声道增减": "Left channel gain",
    "右声道增减": "Right channel gain",
    "修复爆音（较慢）": "Repair clipping (slow)",
    "工程：有几路视频时，从某个时间起改用另一路画面":
        "Project: with several cameras, switch to another video from a given time",
    "从哪里开始，会挪到最近的关键帧": "Where to switch; moved to the nearest keyframe",
    "第几路视频": "Video number",
    "取消这个时间生效的切换": "Remove the switch in effect at this time",
    "工程：设置画面空档显示什么": "Project: set what the picture gaps show",
    "第几个空档；省略表示全部": "Gap number; omit for all gaps",
    "显示图片": "Show an image",
    "显示黑场": "Show black",
    "工程：没有视频时，设置从某个时间起显示的画面": "Project: without video, set the picture shown from a given time",
    "从哪里开始显示（默认开头）": "Where it starts (default: the beginning)",
    "显示图片，直到下一张": "Show an image until the next one",
    "取消从这里开始的画面，上一张延续下来": "Remove the picture starting here; the previous one continues",
    "输出哪条声音": "Which track to output",
    "混音，并指定比例，如 mic1=0 mic2=-3": "Mix tracks with these gains, e.g. mic1=0 mic2=-3",
    "录音中断处用视频原声补上，还是静音":
        "Fill breaks in the recording with the original sound, or leave them silent",
    "成片尺寸：视频规格不同时从素材里选一种，如 1920x1080；没有视频时可选 1920x1080、3840x2160 或 photo（照片原尺寸）；auto 为默认":
        "Output size: one of the source sizes when the videos differ, e.g. 1920x1080; without video, 1920x1080, 3840x2160 or photo (original image size); auto is the default",
    "工程：弹窗预览合成效果": "Project: preview the result in a window",
    "从哪里开始": "Where to start",
    "播放多长，默认到结尾": "How long to play; default: to the end",
    "检查对齐：开头、中间、结尾各听几秒，左耳原声、右耳录音（用 --audio 选机位）":
        "Check the alignment: a few seconds at the start, middle and end, original in the left ear, recording in the right (choose the mic with --audio)",
    "工程：导出成片": "Project: export the result",
    "没写的参数用工程里保存的设置（在界面的导出页调整）；写了的只管这一次。":
        "Options not given use the settings saved in the project (edited on the Export page); options given apply to this run only.",
    "输出路径，默认在工程旁边（.mov / .mkv / .mp4；.wav、.flac、.m4a 只要声音）":
        "Output path, by default next to the project (.mov / .mkv / .mp4; .wav, .flac and .m4a for audio only)",
    "附带的其他音轨，可在播放器里切换；none 为不附带":
        "Extra tracks, selectable in the player; none for no extra tracks",
    "起始时间，以时间线为准": "Start time (on the timeline)",
    "结束时间，以时间线为准": "End time (on the timeline)",
    "只打印 ffmpeg 命令": "Only print the ffmpeg commands",
    "磁盘": "Drive",
    "磁盘空间不够时仍然继续": "Continue despite insufficient disk space",
    "copy 为原样复制": "copy leaves the video as is",
    "high、mid（默认）、low，按画面大小换算；或 Mbps 数，如 12":
        "high, mid (default) or low, scaled to the frame size; or a number in Mbps, e.g. 12",
    "缩小到 4K、1080p 或 720p": "Scale down to 4K, 1080p or 720p",
    "画面需要编码时：fast（默认）速度优先，standard 为编码器的标准设置":
        "When video must be encoded: fast (default) favours speed, standard uses the encoder's normal settings",
    "AAC 的 kbps，默认 256": "kbps for AAC, default 256",
    "PCM、FLAC、ALAC 的位深；仅 PCM 支持 32 位浮点":
        "Bit depth for PCM, FLAC and ALAC. Only PCM supports 32-bit float",
    "采样率，只降不升": "Sample rate; only lowered, never raised",
    "没有这种尺寸：{}（可选 auto、{}）": "No such size: {} (available: auto, {})",
    "--audio-bitrate 只用于 AAC":
        "--audio-bitrate is for AAC only",
    "--audio-depth 只用于 PCM、FLAC、ALAC":
        "--audio-depth is for PCM, FLAC and ALAC only",
    "copy 不能与其他视频重编码参数一起使用":
        "copy cannot be combined with other video encoding options",
    "画面": "Picture",
    "画面（没有视频，导出成视频时使用）": "Picture (no video; used when exporting a video file)",
    "  成片尺寸 {}（可选 {}）": "  Output size {} (available: {})",
    "成片": "Result",
    "  {}声道原本响 {:.1f} dB": "  {} channel is {:.1f} dB louder in the source",
    "  爆音 {} 处：{}{}": "  Clipping ({}): {}{}",
    "请指定 --track、--position，或单独用 --remove": "Give --track or --position, or --remove on its own",
    "这个工程有视频，请用 bootleg gap 设置画面空档": "This project has video; set the picture gaps with bootleg gap",
    "这个时间没有换画面，或者它是开头的画面，不能取消":
        "The picture does not change at this time, or it is the first one and cannot be removed",
    "对不上  {}\n        填写位置：bootleg clip {} 文件名 --position 1:23.5":
        "Unmatched  {}\n           Set the position: bootleg clip {} FILE --position 1:23.5",
    "未知编码": "unknown codec",
    "无效增益 {!r}，格式如 mic2=-3": "Invalid gain {!r}; use the form mic2=-3",
    "无效码率 {!r}，请用 high、mid、low 或 Mbps 数": "Invalid bitrate {!r}; use high, mid, low or a number in Mbps",
    "--audio-rate 需要与 --audio-codec 一起使用": "--audio-rate requires --audio-codec",
    "视频{} {}": "Video {} {}",
    "空档 {}（{:.1f} 秒）：{}": "Gap {} ({:.1f} s): {}",
    "，已修复爆音": ", clipping repaired",
    "、": ", ",
    "这是工程里最后一个文件，不能移除": "This is the last file in the project and cannot be removed",
    "{} 是{}，不能放到 {}": "{} ({}) cannot be placed on {}",
    "错误：{}": "Error: {}",
    "\n已取消": "\nCancelled",
    "封面图": "cover image",
    "{} 声道": "{} channels",
    "  视频{}  {} → {}  {}  {}": "  Video {}  {} → {}  {}  {}",
    "  {}{} → {}  {}  {}  漂移 {:+.1f} ppm{}": "  {}{} → {}  {}  {}  drift {:+.1f} ppm{}",
    "左": "Left",
    "右": "Right",
    "黑场": "Black",
    "! 爆音   | 文件接缝": "! clipping   | file boundary",
    "视频": "Video",
    "录音": "Recording",
    "  极性与相机相反": "  inverted relative to the camera",
    "时间范围无效：起点必须早于终点": "Invalid time range: the start must be before the end",
    "工程里没有音轨 {}": "The project has no track {}",
    "请指定 --gain、--balance、--left、--right 或 --declip": "Give --gain, --balance, --left, --right or --declip",
    "这个工程只有一路视频，没有可以切换的画面": "This project has only one video; there is nothing to switch to",
    "已取消 {} 的切换": "Removed the switch at {}",
    "{} 起用视频{}": "Video {1} from {0}",
    "这个时间没有切换点": "No switch point at this time",
    "已设置{}：{}": "Set {}: {}",
    "这个工程没有视频，请用 bootleg picture 设置画面":
        "This project has no video; set the picture with bootleg picture",
    "全部空档": "all gaps",
    "第 {} 个空档": "gap {}",

    # 重编码
    "{}，{:g} kHz{}": "{}, {:g} kHz{}",
    "，{:g} kbps": ", {:g} kbps",
    "视频重编码的设置无效": "Invalid video re-encoding settings",
    "视频码率应在 0.1 到 500 Mbps 之间": "The video bitrate must be between 0.1 and 500 Mbps",
    "成片.mp4": "output.mp4",
    "音频重编码的设置无效": "Invalid audio re-encoding settings",
    "{} 只支持 16-bit 或 24-bit": "{} supports only 16-bit or 24-bit audio",

    # ffmpeg
    "无法解码 {} 的音频": "Cannot decode the audio of {}",
    "找不到 {}，请先安装（macOS：brew install ffmpeg mpv）":
        "Cannot find {}; install it first (macOS: brew install ffmpeg mpv)",
    "找不到 {}，请先安装并加入 PATH（Windows：winget install Gyan.FFmpeg shinchiro.mpv）":
        "Cannot find {}; install it and add it to PATH (Windows: winget install Gyan.FFmpeg shinchiro.mpv)",
    "文件不存在：{}": "File not found: {}",
    "无法读取 {}": "Cannot read {}",
    "输出文件不能与素材相同": "The output file cannot be one of the source files",
    "输出文件已存在：{}（加 -y 覆盖）": "The output file already exists: {} (add -y to overwrite)",
    "输出目录不存在：{}": "The output folder does not exist: {}",
    "不支持输出 {}，请使用 .mkv、.mp4 或 .mov": "Cannot write {}; use .mkv, .mp4 or .mov",
    "{} 不适合封装 {} 视频，请改用 .mkv 输出": "{} cannot hold {} video; output .mkv instead",
    "ffmpeg 执行失败（退出码 {}）": "ffmpeg failed (exit code {})",
    "{}：{}": "{}: {}",
    "无法读取 {} 的关键帧": "Cannot read the keyframes of {}",
    "{} 不适合封装 {} 音轨，请改用 .mkv 输出": "{} cannot hold {} audio; output .mkv instead",
    "ffmpeg 执行失败：{}": "ffmpeg failed: {}",
    "无法读取 {} 的画面时长": "Cannot read the frame durations of {}",
    "无扩展名的文件": "files without an extension",
    "已取消": "Cancelled",

    # 检查结果
    "文件": "Files",
    "{}/{} 已对齐": "{}/{} aligned",
    "未匹配": "Unmatched",
    "无法比对": "Not compared",
    "{}，按文件名排列": "{}, placed by file name",
    "{} 对不上": "{} could not be matched",
    "{} 个录音无法比对，按文件名首尾相接，请核对":
        "Recordings that could not be compared and were joined by file name: {}; please verify",
    "按录音机时间戳定位：{}": "Placed by recorder timestamp: {}",
    "没有视频：可以只导出声音，或配上黑场、图片": "No video: export audio only, or add black or images",
    "{} 处共 {} 没有主画面，自动用视频{}": "Places without the main video: {}, {} in total; video {} is used instead",
    "{} 规格不同，导出视频时只转换这一段：{}": "{} has a different format; only this clip is converted on export: {}",
    "画面空档 {}（{}）：{}": "Picture gap {} ({}): {}",
    "画面没有空档": "No picture gaps",
    "导出不会削顶": "The export will not clip",
    "峰值 {:+.1f} dBFS，削波": "Peak {:+.1f} dBFS, clipping",
    "空档 {} 处，": "Gaps: {}, ",
    "{} 个文件全部有位置": "All {} files have a position",
    "{} 的位置是手动填写的": "{} was positioned manually",
    "{}导出会削顶（峰值 {} dB）": "{} will clip on export (peak {} dB)",
    "{}录音本身有 {} 处爆音": "{}: clipping in the recording itself: {}",
    "{}有 {} 处共 {} 没有录音": "{}: places without a recording: {}, {} in total",
    "{}与原声只有部分频段反相，不适合混在一起":
        "{} is out of phase with the original in some bands only; mixing the two is not recommended",
    "共 {}": "{} in total",
    "{} 与 {} 无缝衔接": "{} and {} join seamlessly",
    "{}峰值 {} dB，float 会保留，但直接播放会爆": "{} peaks at {} dB; float keeps it, but direct playback will clip",

    # 电平
    "测量    {}{}": "Measure {}{}",
    "注意    {}": "Note    {}",
    "无法测量 {} 的音频": "Cannot measure the audio of {}",
    "--balance 不能与 --left / --right 同时使用": "--balance cannot be combined with --left / --right",
    "（含爆音修复，较慢）": " (with clipping repair, slow)",

    # mp4
    "找不到 moov": "moov not found",
    "moov 不在文件末尾": "moov is not at the end of the file",

    # 流程
    "输出    {}": "Output  {}",
    "起点    {:.3f} 秒（指定 {:.3f} 秒，已退到前一个关键帧）":
        "Start   {:.3f} s (requested {:.3f} s; moved back to the previous keyframe)",
    "分析    正在比对音频…": "Analyse Comparing the audio…",
    "置信度  {}（{}/{} 个窗口一致）": "Confidence  {} ({}/{} windows agree)",
    "偏移    {:+.1f} ms（录音比视频{}开始 {:.3f} 秒）":
        "Offset  {0:+.1f} ms (the recording starts {2:.3f} s {1} the video)",
    "{}。确定要继续请加 --force": "{}. Add --force to continue anyway",
    "，磁盘只剩 {}": ", free space {}",
    "{} 中没有视频轨": "{} has no video stream",
    "请填写要保留的开始或结束时间（--start、--end）": "Give the start or end time to keep (--start, --end)",
    "命令    {}": "Command {}",
    "未生成文件（--dry-run）": "No file was written (--dry-run)",
    "时间范围无效：起点必须早于终点，且在视频时长 {:.3f} 秒以内":
        "Invalid time range: the start must be before the end and within the video length of {:.3f} seconds",
    "{} 中没有音轨": "{} has no audio stream",
    "视频没有原声音轨，无法使用 --keep-original": "The video has no original sound; --keep-original cannot be used",
    "--fix-drift 需要自动对齐，不能与 --offset 同时使用":
        "--fix-drift needs automatic alignment and cannot be combined with --offset",
    "视频没有原声音轨，无法自动对齐，请手动指定偏移（--offset）":
        "The video has no original sound and cannot be aligned automatically; set the offset manually (--offset)",
    "置信度过低，已停止（计算出的偏移为 {:+.1f} ms，很可能不对）。请确认两个文件是同一场演出，或用 --offset 手动指定，或加 --force 强制继续":
        "Stopped: the confidence is too low (computed offset {:+.1f} ms, probably wrong). Check that both files are from the same show, set --offset manually, or add --force to continue",
    "漂移    {:+.1f} ppm，全程累计 {:.1f} ms，已修正":
        "Drift   {:+.1f} ppm, {:.1f} ms over the whole length, corrected",
    "漂移    可以忽略，不需要修正": "Drift   negligible, no correction needed",
    "按这个偏移，录音与要导出的视频段落完全没有重叠":
        "With this offset the recording does not overlap the exported section at all",
    "注意    录音没有覆盖视频开头 {:.1f} 秒，这一段为静音":
        "Note    The recording does not cover the first {:.1f} s of the video; this part is silent",
    "注意    录音没有覆盖视频结尾 {:.1f} 秒，这一段为静音":
        "Note    The recording does not cover the last {:.1f} s of the video; this part is silent",
    "空间不够：大约需要 {}": "Not enough space: about {} needed",
    "总长": "Length",
    "处理": "Processing",
    "只裁剪，画面和声音都原样复制": "Trim only; video and audio are copied",
    "偏移    {:+.1f} ms（手动指定）": "Offset  {:+.1f} ms (set manually)",
    "{}。可以手动指定偏移（--offset）": "{}. The offset can be set manually (--offset)",
    "晚": "after",
    "早": "before",
    "（其中中间文件 {}，用完就删）": " (including {} of temporary files, deleted afterwards)",

    # 工程
    "时间戳": "timestamp",
    "按文件名": "by file name",
    "单独": "single",
    "手动": "manual",
    "原声": "Original",
    "机位1": "Mic 1",
    "机位2": "Mic 2",
    "机位3": "Mic 3",
    "机位4": "Mic 4",
    "原声2": "Original 2",
    "原声3": "Original 3",
    "原声4": "Original 4",
    "无重编码": "No re-encoding",
    "无效时间 {!r}，格式如 90、01:30 或 00:01:30.5": "Invalid time {!r}; use the form 90, 01:30 or 00:01:30.5",
    "# handy_bootleg 工程文件，可以手动修改；用 bootleg 命令调整后会重写，自己加的注释不会保留":
        "# handy_bootleg project file. It can be edited by hand; bootleg rewrites it, and your own comments are not kept",
    "# position：在时间线上的位置（秒）。视频指第一帧画面，录音指文件开头":
        "# position: place on the timeline in seconds; the first frame of a video, the beginning of a recording",
    "# 画面空档：black 为黑场，也可以写图片路径；用编号单独指定某个空档":
        "# Picture gaps: black, or the path of an image; use a number to set one gap",
    "工程文件不存在：{}": "The project file does not exist: {}",
    "工程文件 {} 没有素材，或 levels 中有未知音轨":
        "The project file {} lists no media, or levels names an unknown track",
    "工程文件已存在：{}（加 -y 覆盖）": "The project file already exists: {} (add -y to overwrite)",
    "目录不存在：{}": "The folder does not exist: {}",
    "同一个文件被指定了多次": "The same file was given more than once",
    "请给出视频或录音文件": "Give at least one video or audio file",
    "同一路视频的画面": "Clips of the same video",
    "同一机位的录音": "Recordings of the same mic",
    "视频{} 在这里没有画面": "Video {} has no picture here",
    "这里用的已经是视频{}": "Video {} is already used here",
    "视频{} 在这附近没有可以接入的关键帧": "Video {} has no usable keyframe near this point",
    "超出总长 {:.3f} 秒": "Beyond the total length of {:.3f} seconds",
    "找不到图片：{}": "Image not found: {}",
    "不是图片：{}": "Not an image: {}",
    "{} 是图片，请在时间线页（命令行用 gap、picture）设置":
        "{} is an image; set it on the Timeline page (or with gap or picture on the command line)",
    "已经添加过：{}": "Already added: {}",
    "没有音视频内容：{}": "No audio or video in {}",
    "这些文件还没有位置：{}。请先填写位置（命令行用 bootleg clip 工程 文件 --position 时间）":
        "These files have no position yet: {}. Set it first (on the command line: bootleg clip PROJECT FILE --position TIME)",
    "各段视频规格不同，又都不是能转换的编码（H.264、H.265、ProRes、MJPEG）":
        "The video formats differ, and none uses a codec that can be converted (H.264, H.265, ProRes, MJPEG)",
    "size = {}  # 成片尺寸；删掉这行恢复默认": "size = {}  # output size; delete this line to restore the default",
    "# 画面切换：从 start（秒）起用第几路视频，直到下一个切换点":
        "# Video switches: the video used from start (seconds) until the next switch",
    "# 没有视频时的画面：从 start（秒）起显示，直到下一张":
        "# Pictures when there is no video: shown from start (seconds) until the next one",
    "# 界面导出页的设置": "# Settings of the Export page",
    "[export] 的内容无效": "[export] is invalid",
    "[[cut]] 的 video 只能是 1 到 4": "video in [[cut]] must be 1 to 4",
    "无法读取工程文件 {}：{}": "Cannot read the project file {}: {}",
    "比对    {} 对文件沿用上次的结果": "Compare Reused earlier results for file pairs: {}",
    "分析    正在解码音频…": "Analyse Decoding the audio…",
    "匹配    {} ↔ {}：{}/{} 个窗口一致": "Match   {} ↔ {}: {}/{} windows agree",
    "注意    各文件的对齐结果互相矛盾，最大相差 {:.0f} ms，请用预览仔细核对":
        "Note    The alignments of the files contradict each other by up to {:.0f} ms; check carefully with the preview",
    "注意    {} 对不上，请手动填写位置": "Note    {} could not be matched; set its position manually",
    "{} 与 {}": "{} and {}",
    "已到边界，不能继续移动": "At the edge; cannot move further",
    "# 选段：start 到 end（秒），各自导出成一个文件": "# Selections: from start to end (seconds), each exported to its own file",
    "[[pick]] 的 end 须晚于 start，各段不能重叠": "In [[pick]], end must be later than start and selections cannot overlap",
    "开始须早于结束": "The start must be before the end",
    "没有第 {} 个空档（共 {} 个）": "There is no gap {} (total: {})",
    "有几个文件都叫 {}，请写完整路径": "Several files are named {}; give the full path",
    "工程里没有 {}。现有：{}": "{} is not in the project. Available: {}",
    "混音至少需要两条音轨，请填写它们的 dB 数": "A mix needs at least two tracks; set their gains in dB",
    "衔接    {} → {}：连续录音，无缝衔接": "Join    {} → {}: continuous recording, joined seamlessly",
    "极性    {} 与{}相反，混音和用原声补空时会自动统一":
        "Phase   {} is inverted relative to {}; corrected automatically when mixing or filling with the original",
    "注意    {} 与相机只有部分频段反相，翻转极性也无法统一；与原声混音时有的频段会变薄，建议单独使用":
        "Note    {} is out of phase with the camera in some bands only, which inverting cannot fix; mixed with the original, some bands become thin. Use it on its own",
    "注意    {}时间重叠：{}。最多支持 {} 路，请移除多余的文件或改归属":
        "Note    {} overlap in time: {}. At most {} are supported; remove the extra files or reassign them",
    "{} 与 {} 的画面重叠了 {:.3f} 秒，请检查 position；如果是两台相机同时拍的，请放到不同的视频轨":
        "{} and {} overlap by {:.3f} seconds; check position. If two cameras filmed at the same time, put them on different videos",
    "# position = 0.0  # 自动对齐失败，请手动填写并去掉开头的 #":
        "# position = 0.0  # automatic alignment failed; fill this in and remove the leading #",
    "inverted = true  # 声音极性与相机相反": "inverted = true  # the sound is inverted relative to the camera",
    "mixed_phase = true  # 与相机只有部分频段反相，不适合混音":
        "mixed_phase = true  # out of phase with the camera in some bands only; not suited to mixing",
    "相机": "the camera",
    "其他录音": "the other recordings",

    # 导出
    "第 {} 个空档（{:.1f} 秒）": "gap {} ({:.1f} s)",
    "handy_bootleg 预览": "handy_bootleg preview",
    "预览    空格暂停，a 切换音轨，左右方向键快进快退，q 关闭":
        "Preview Space pauses, a switches tracks, left/right arrows seek, q closes",
    "播放窗口没有打开，请检查 mpv 和素材文件": "The player window did not open; check mpv and the source files",
    "无法生成空档画面": "Cannot prepare the picture for a gap",
    "试听    L 原声，R {}：{}": "Listen  L original, R {}: {}",
    "handy_bootleg 对齐试听：L 原声，R 录音": "handy_bootleg alignment check: L original, R recording",
    "重编码  画面 {} {}x{}，约 {:g} Mbps": "Encode  Video {} {}x{}, about {:g} Mbps",
    "重新封装 {}": "Remux {}",
    "取出 {}": "Extract {}",
    "无法读取图片 {}": "Cannot read the image {}",
    "空档    {}：{}": "Gap     {}: {}",
    "时间范围无效：起点必须早于终点，且在总长 {:.3f} 秒以内":
        "Invalid time range: the start must be before the end and within the total length of {:.3f} seconds",
    "合成": "Render",
    "找不到 ffplay，请安装完整版 FFmpeg 并加入 PATH（Windows：winget install Gyan.FFmpeg）":
        "ffplay not found; install the full FFmpeg and add it to PATH (Windows: winget install Gyan.FFmpeg)",
    "找不到 ffplay，请安装完整版 FFmpeg（macOS：brew install ffmpeg）":
        "ffplay not found; install the full FFmpeg (macOS: brew install ffmpeg)",
    "{}没有与原声重叠的部分，无法试听对齐": "{} does not overlap the original sound; the alignment cannot be checked",
    "图片": "image",
    "停在上一帧": "holds the previous frame",
    "音轨": "Track",
    "峰值": "Peak",
    "无录音": "Unrecorded",
    "大小": "Size",
    "附带的音轨不能是 mix，也不能重复": "Extra tracks cannot be mix and cannot repeat",
    "混音至少需要两条音轨，例如 --mix mic1=0 original=-6":
        "A mix needs at least two tracks, e.g. --mix mic1=0 original=-6",
    "图片画面只能使用 H.264":
        "Only H.264 is available for still images",
    "压缩 {}/{}": "Encode {}/{}",
    "空档    {} 起（{:.1f} 秒）：{}": "Gap     from {} ({:.1f} s): {}",
    "这个时间范围里没有画面": "There is no picture in this time range",
    "{}x{} 竖拍": "{}x{} portrait",
    "旋转 {}°": "rotated {}°",
    "转换 {}": "Convert {}",
    "画面.mp4": "picture.mp4",
    "画面    {} 起：{}": "Picture from {}: {}",
    "找不到空档图片：{}": "Gap image not found: {}",
    "注意    {} 视频不支持插入画面，{}停在上一帧":
        "Note    Pictures cannot be inserted into {} video; {} holds the previous frame",
    "混音    相加后峰值可能到 {:+.1f} dB，整体拉低 {:.1f} dB":
        "Mix     The sum may peak at {:+.1f} dB; lowered by {:.1f} dB overall",
    "混音": "Mix",
    "输出": "Output",
    "只要声音，{}": "Audio only, {}",
    "空档": "Gap",
    "无": "None",
    "工程里没有音轨 {}（现有：{}）": "The project has no track {} (available: {})",
    "--mix 需要与 --audio mix 一起使用": "--mix requires --audio mix",
    "{} 只能放一条音轨，不能附带其他音轨": "{} holds a single track; extra tracks are not possible",
    "仅音频请将 PCM 保存为 .wav，FLAC 保存为 .flac，ALAC 或 AAC 保存为 .m4a": "For audio only, save PCM as .wav, FLAC as .flac, and ALAC or AAC as .m4a",
    "转换    {}：{}（{}）": "Convert {}: {} ({})",
    "无法读取拼接列表": "Cannot read the concat list",
    "注意    {}峰值 {:+.1f} dB，超出部分会削顶；建议把 {} 的增益设为自动（level --gain auto）":
        "Note    {} peaks at {:+.1f} dB and will clip; consider automatic gain for {} (level --gain auto)",
    "无法准备要听的声音": "Cannot prepare the audio",
    "{} 段，{}，": "clips: {}, {}, ",
    "{} 个，共 {}，{}": "{}, {} in total, {}",
    "来源": "Sources",
    "用时": "Time",
    "大约 {}，视电脑而定": "about {}, depending on the computer",
    "（主）": " (main)",
    "，": ", ",
    "（空间不够）": " (not enough)",
    "{} 空档": "{}, gap",
    "注意    起点落在画面空档里，这种编码只能从下一段画面开始":
        "Note    The start falls in a picture gap; with this codec the output can only begin at the next clip",
    "无法读取 {} 的编码参数": "Cannot read the codec parameters of {}",
    "空档 {} 的画面": "Picture for gap {}",
    "拼接列表\n": "Concat list\n",
    "，{}": ", {}",
    "约 {:g} Mbps，全部重新编码": "about {:g} Mbps, fully re-encoded",
    "（原样复制）": " (copied)",
    "编码": "Codec",
    "，用原声补上": ", filled with the original",
    "，静音": ", silent",
    "，磁盘剩余 {}": ", free space {}",
    "第 {} 段画面": "Picture {}",
    "无法生成空档画面": "Cannot create the gap picture",
    "{} 段规格不同需转换（{}），其余不重编码": "{} converted for a different format ({}), the rest not re-encoded",
    "不重编码": "not re-encoded",
    "（超过 0 dB，float 会保留）": " (above 0 dB, kept by float)",
    "（会削顶）": " (will clip)",
    "约 {}": "≈ {}",
    "，中间文件约 {}": ", temporary files ≈ {}",
    "（不重编码约 {}{}）": " (without re-encoding ≈ {}{})",
    "，不会变小": ", no smaller",
    "{} 张图片": "images: {}",

    # 界面
    "通用\n"
    "  tab  shift+tab    下一页、上一页，首尾相接\n"
    "  ↑ ↓               选择，首尾相接\n"
    "  ← →               更改当前项；时间线和波形上移动光标\n"
    "  回车              编辑、确定\n"
    "  0–9               直接输入当前项的数值\n"
    "  esc               取消编辑；处理中则取消任务\n"
    "  空格              文件页：试听对齐，L 原声，R 录音\n"
    "                    其他页：从光标处播放、暂停\n"
    "                    播放窗口：a 切换音轨，q 关闭\n"
    "  ctrl+z            撤销，可连续撤销\n"
    "  t                 外观：跟随系统、深色、浅色\n"
    "  l                 日志\n"
    "  ctrl+q            退出\n"
    "\n"
    "文件\n"
    "  a                 添加文件；也可以拖入\n"
    "  delete            移出工程，不删除文件\n"
    "\n"
    "电平\n"
    "  a                 当前项设为自动\n"
    "  n                 下一处削波\n"
    "\n"
    "时间线\n"
    "  ↑ ↓               上一处、下一处边界\n"
    "  1–4               从光标处切换到该路视频，播放中也可以\n"
    "  i  o              从光标处开始、到光标处结束；可标多个选段\n"
    "  ,  .              光标在边界上时，边界一起移动\n"
    "                    播放中移动刚过的边界；无重编码按关键帧\n"
    "  v                 列表：选段、段落\n"
    "  回车              编辑选段名称、空档画面、视频源\n"
    "  n                 下一空档\n"
    "  delete            删除列表中当前的选段或切换点\n"
    "\n"
    "电平、时间线\n"
    "  ,  .              移动 1 秒，加 shift 为 0.2 秒\n"
    "  ← →               移动 5 秒，加 shift 为 30 秒；放大后减小\n"
    "  + -               缩放\n"
    "  g                 跳到指定时间\n"
    "  home  end         开头、结尾\n"
    "\n"
    "功能键\n"
    "  F1 按键  F2 上一页  F3 下一页  F4 预览\n"
    "  F5 对齐  F6 导出    F7 试听对齐":
    "General\n"
    "  tab  shift+tab    Next page, previous page; wraps around\n"
    "  ↑ ↓               Select; wraps around\n"
    "  ← →               Change the item; move the cursor\n"
    "  enter             Edit, confirm\n"
    "  0–9               Type a value for the current item\n"
    "  esc               Cancel editing; cancel the task\n"
    "  space             Files page: L original, R recording\n"
    "                    Other pages: play, pause at the cursor\n"
    "                    Player: a switches tracks, q closes\n"
    "  ctrl+z            Undo, repeatable\n"
    "  t                 Appearance: system, dark, light\n"
    "  l                 Log\n"
    "  ctrl+q            Quit\n"
    "\n"
    "Files\n"
    "  a                 Add files; dragging in also works\n"
    "  delete            Remove from project, keep the file\n"
    "\n"
    "Levels\n"
    "  a                 Set the current item to auto\n"
    "  n                 Next clipping\n"
    "\n"
    "Timeline\n"
    "  ↑ ↓               Previous, next edge\n"
    "  1–4               Switch to that video; also while playing\n"
    "  i  o              Start, end here; mark several selections\n"
    "  ,  .              On an edge, move the edge with the cursor\n"
    "                    Playing: the last edge passed; by keyframe\n"
    "  v                 List: selections, parts\n"
    "  enter             Edit selection name, gap picture, video\n"
    "  n                 Next gap\n"
    "  delete            Remove the listed selection or switch\n"
    "\n"
    "Levels, Timeline\n"
    "  ,  .              Move 1 s; with shift, 0.2 s\n"
    "  ← →               Move 5 s; with shift, 30 s; less zoomed in\n"
    "  + -               Zoom\n"
    "  g                 Go to a time\n"
    "  home  end         Start, end\n"
    "\n"
    "Function keys\n"
    "  F1 Keys   F2 Previous  F3 Next    F4 Preview\n"
    "  F5 Align  F6 Export    F7 Check alignment",
    "电平": "Levels",
    "时间线": "Timeline",
    "导出": "Export",
    "对齐": "Align",
    "在访达中显示": "Show in Finder",
    "在资源管理器中显示": "Show in Explorer",
    "跟随系统": "System",
    "深色": "Dark",
    "浅色": "Light",
    "中文": "中文",
    "起始位置": "Start position",
    "无效数值 {!r}，单位为 {}": "Invalid value {!r}; the unit is {}",
    "外观  {}": "Appearance: {}",
    "语言  {}": "Language: {}",
    "残留临时文件已删除": "Leftover temporary files deleted",
    "机位": "Mic",
    "{}  起始 {}": "{} starts at {}",
    "已打开 {}": "Opened {}",
    "已移出 {}": "Removed {}",
    "对齐完成": "Aligned",
    "测量电平": "Measuring levels",
    "已撤销，还可撤销 {} 步": "Undone; steps left: {}",
    "已删除切换点 {}": "Removed the switch at {}",
    "削波修复": "Declip",
    " · 可用 {}": " · Free {}",
    "导出完成  {}": "Exported {}",
    "导出完成：{}": "Export finished: {}",
    "预览": "Preview",
    "试听对齐": "Check alignment",
    "按键": "Keys",
    "添加文件": "Add files",
    "工程目录": "Project folder",
    "外观": "Appearance",
    "语言": "Language",
    "起始 {}": "Start {}",
    "漂移 {:+.1f} ppm": "Drift {:+.1f} ppm",
    "移出工程": "Remove from project",
    "正在处理": "Busy",
    "一次只能放一张图片": "Only one image at a time",
    "已添加 {} 个文件": "Files added: {}",
    "未添加素材": "No media added",
    "没有可撤销的操作": "Nothing to undo",
    "没有视频 {}": "There is no video {}",
    "切换点 {}  视频 {}": "Switch at {}: Video {}",
    "光标处没有切换点": "No switch point at the cursor",
    "光标处已经是分段的边界": "The cursor is already at a boundary",
    "自动": "Auto",
    "无效数值 {!r}，格式为 L / R，如 0 / -1.5": "Invalid value {!r}; use the form L / R, e.g. 0 / -1.5",
    "{}  削波修复完成": "{}: declip finished",
    "输出峰值": "Output peak",
    "临时文件 {}": "Temporary {}",
    "无效范围 {!r}，格式如 3:10 - 1:45:00": "Invalid range {!r}; use the form 3:10 - 1:45:00",
    "无效范围：开始须早于结束，且在总长 {} 以内":
        "Invalid range: the start must be before the end and within the total length of {}",
    "不支持的扩展名 {}，可用 mov、mkv、mp4、wav、flac、m4a": "Unsupported extension {}; use mov, mkv, mp4, wav, flac or m4a",
    "未对齐": "Not aligned",
    "（收尾）": " (finishing)",
    "意外错误：{}: {}": "Unexpected error: {}: {}",
    "回车": "enter",
    "确定": "OK",
    "取消": "Cancel",
    "取消任务": "Cancel task",
    "{} 个文件未对齐": "Files not aligned: {}",
    "设置": "Settings",
    "未设定": "Not set",
    "残留临时文件": "Leftover files",
    "上次中断的任务，回车删除": "From an interrupted task; enter deletes them",
    "匹配 {}": "Match {}",
    "工程目录不可用：{}（{}）": "The project folder is not available: {} ({})",
    "{} 个文件未匹配，需指定起始位置或移出工程": "Unmatched files: {}. Set the start position or remove them",
    "工程保存失败：{}": "Cannot save the project: {}",
    "无法撤销：{}": "Cannot undo: {}",
    "图片…": "Image…",
    "视频源 · 从 {} 起": "Video source · from {}",
    "光标处没有可编辑的内容": "Nothing to edit at the cursor",
    "  对齐到关键帧，偏移 {:+.2f} 秒": ", moved {:+.2f} s to a keyframe",
    "增益": "Gain",
    "声道平衡": "Balance",
    "源 {}": "Source {}",
    "范围": "Range",
    "路径": "Path",
    "分辨率": "Resolution",
    "规格": "Format",
    "码率": "Bitrate",
    "音频": "Audio",
    "采样率": "Sample rate",
    "附带音轨": "Extra tracks",
    "无录音段": "Unrecorded",
    "约 {} 分钟": "≈ {} min",
    "约 {} 秒": "≈ {} s",
    "约 {:.1f} 小时": "≈ {:.1f} h",
    "未设定范围，输出与源文件相同": "No range set; the output would equal the source",
    "选择": "Select",
    "打开": "Open",
    "退出": "Quit",
    "最近工程": "Recent projects",
    "素材所在目录": "Same folder as the media",
    "反相": "Inverted",
    "图片只能放在时间线的空档": "Images can only be placed in gaps on the timeline",
    "图片只能放在时间线页": "Images can only be placed on the Timeline page",
    "视频 {}": "Video {}",
    "{} 处削波": "Clipping: {}",
    "无削波": "No clipping",
    "没有音轨": "No audio tracks",
    "格式": "Format",
    "帧率": "Frame rate",
    "编码器": "Encoder",
    "不输出": "Off",
    "{} · 约 {:g} 倍实时": "{} · ≈ {:g}× real time",
    "音频将削波 {:+.1f} dBFS": "Audio will clip at {:+.1f} dBFS",
    "容器": "Container",
    "照片原尺寸": "Image size",
    "同源": "Same as source",
    "另 {} 个文件": "Other files: {}",
    "不加入": "Not mixed",
    "位深": "Bit depth",
    "（空）": "(empty)",
    "导出没有完成": "The export did not finish",
    "添加": "Add",
    "在光标处分段": "Split at the cursor",
    "无画面": "No picture",
    "删除切换点": "Remove switch",
    "关": "Off",
    "开": "On",
    "{} 段，图片 {} 张": "Sections: {}, images: {}",
    "硬件编码": "Hardware encoder",
    "硬件编码（{}）": "Hardware encoder ({})",
    "软件编码": "Software encoder",
    "转码": "Converted",
    "静音": "Silent",
    "文件已存在，是否覆盖？\n{}": "The file already exists. Overwrite it?\n{}",
    "覆盖": "Overwrite",
    "仍然导出": "Export anyway",
    "编辑": "Edit",
    "段落": "Parts",
    "切换": "Switch",
    "微调": "Nudge",
    "标记": "Mark",
    "裁切": "Trim",
    "播放": "Play",
    "移动": "Move",
    "缩放": "Zoom",
    "空格": "space",
    "换页": "Page",
    "工程文件已存在，是否覆盖？\n{}": "The project file already exists. Overwrite it?\n{}",
    "并入上一段": "Merge with the previous",
    "输入": "Type",
    "跳到": "Go to",
    "时间，如 42:10 或 1:02:03.5": "Time, e.g. 42:10 or 1:02:03.5",
    "下一处削波": "Next clipping",
    "试听": "Listen",
    "切换点": "Switch",
    "结尾": "End",
    "裁切 {}": "Trimmed {}",
    "开头": "Start",
    "边界": "Edge",
    "素材": "Clip",
    "自动切换": "Automatic switch",
    "视频 {} → {}": "Video {} → {}",
    " · 视频 {} 无画面": " · Video {} has no picture",
    "选段": "Selection",
    "名称": "Name",
    "名称，用作文件名": "Name, used as the file name",
    "未命名": "Untitled",
    "已删除选段 {:02}": "Removed selection {:02}",
    "已填写 {} 个名称": "Filled in {} names",
    "，多出 {} 行": ", {} lines left over",
    "逐段": "Separate files",
    "合并范围": "One file",
    "{} 个文件 · 共 {}": "{} files · {} in total",
    "{} 个文件已存在，是否覆盖？\n{}": "{} files already exist. Overwrite them?\n{}",
    "选段 {:02}/{:02} {}": "Selection {:02}/{:02} {}",
    "从第一段开头到最后一段结尾导出成一个文件": "Export one file from the start of the first selection to the end of the last",
    "全长": "Whole",
    "调整": "Adjust",
    "更改": "Change",

    # 界面的控件
    "日志": "Log",
    "路径不存在：{}": "Path not found: {}",
    "对齐结果": "Alignment",
    "工程和导出文件的默认位置，素材文件夹只读取、不写入。":
        "Default location for projects and exports. Media folders are only read, never written to.",
    "使用此目录": "Use this folder",
    "选择图片": "Choose an image",
    "关闭": "Close",
    "无记录": "No entries",
    "滚动": "Scroll",
    "退格": "backspace",
    "上级目录": "Parent",
    "输入路径": "Type a path",
    "勾选": "Check",
}
