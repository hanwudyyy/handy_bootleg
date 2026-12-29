# handy_bootleg · Go version

[中文](README.md) · English

Replaces the sound of live-show video with an external high-quality recording: automatic alignment, lossless merging, trimming at keyframes.
The video stream is copied, not re-encoded. There are two exceptions: when the clips differ in format, the few that differ are converted;
and you can choose to [re-encode](#re-encoding) when exporting.
Without video, export the audio alone, or combine it with black or images to make a video.

![Timeline: the output, two videos and two mics, with the selections below](docs/en-timeline.png)

The show and songs in the pictures are fictional.

This is the `go` branch, which contains only the Go version. The Python version is in the `python` branch; its command is `bootleg-py`, and its documentation is in [that branch](../../tree/python).

## Relation to the Python version

Features, commands, options and project files (`.toml`) are the same. Both versions can open the same project in turn, and they share the user settings.
New features are first built and verified in the Python version, then ported to Go, so the Python version may temporarily have more features.

| Same footage | Python | Go |
|---|---|---|
| `info` on one file | 0.54 s | 0.03 s |
| `new`: align 5 video clips and 2 recordings | 20.0 s | 3.5 s |
| `show` on that project | 1.0 s | 0.2 s |
| `export` without re-encoding, first 5 minutes | 29.9 s | 29.3 s |

Apple M5, external disk, files already in the system cache, the faster of two runs. `new` compared everything from scratch each time.
**Exporting is not faster**: the time goes to ffmpeg and disk writes.

Differences:

- No Python environment is needed. The result is a single program of about 12 MB with its own alignment code, without audalign.
- Each version caches its own analysis and measurements. A project is measured again the first time it is opened in the other version.
- The interface uses [Charm](https://github.com/charmbracelet) components: values and paths are edited in a dialog, and errors appear below the input. Dialogs are keyboard-only.

## Installation

Requires Go ≥ 1.27.5, FFmpeg (including `ffprobe` and `ffplay`) and [mpv](https://mpv.io) (tested with 0.42):

- **macOS**: `brew install go ffmpeg mpv`
- **Windows**: install Go and run `winget install Gyan.FFmpeg shinchiro.mpv`, then open a new terminal and check that `ffmpeg` and `mpv` run. If not, add their folders to `PATH`

In the project folder:

```bash
go install ./cmd/bootleg
```

The program is installed as `~/go/bin/bootleg` (`%USERPROFILE%\go\bin\bootleg.exe` on Windows, which the Go installer adds to `PATH`). If that folder is not in `PATH`, add it:

```bash
export PATH="$HOME/go/bin:$PATH"
```

- It can also be installed in a folder already in `PATH`, e.g. `GOBIN=$HOME/.local/bin go install ./cmd/bootleg`. Install again after updating the code.
- The first build downloads the dependencies.
- While the Python version's virtual environment is active, `bootleg` runs the Python version.
- Used on macOS (Apple silicon). The Windows support has been tested on a Mac under Wine, but not on a Windows computer yet. The video window does not open under Wine.

## Language

The interface, messages and help are available in English and Chinese. By default the program follows the system language: Chinese if it is Chinese, English otherwise.
To change it, use Settings → Language on the start page. The setting also applies to the command line and to the Python version. To set it for one run:

```bash
BOOTLEG_LANG=en bootleg -h
```

Use `zh` for Chinese. Project files are the same in both languages, except for the comments. The `match` values stay in Chinese in the file and are translated when shown.

## Interface

Run without arguments in a terminal:

```bash
bootleg
```

There are four pages; switch with Tab / Shift+Tab. Everything can be done from the keyboard. The bottom line shows the available keys. Press `?` for the full list. Shortcuts accept either letter case and the corresponding Chinese punctuation marks.

1. **Files**: drag all videos and recordings into the terminal window, or press A to browse (Space marks files, `/` types a path), then press Enter to align.
   In the file list, ← moves up one level. In the path field, Esc returns to the list. Press Esc again to close the picker.
   The first time, you are asked for the project folder. The alignment result is shown once. With a file selected, Space plays an alignment check; Enter reassigns it, sets its start position or removes it from the project.
   For files that could not be matched, set the start position or remove them before continuing. When no files have been added, this page lists recent projects and settings.

   ![Files page: everything aligned](docs/en-files.png)

2. **Levels**: waveforms of the left and right channels, with clipping in red. Gain, balance and declipping are adjusted below.

   ![Levels page: left and right waveforms and gain](docs/en-levels.png)

3. **Timeline**: the output, each video and the sound of each mic on top. Below, a list appears as needed: parts when there are multiple videos or gaps, and selections when there are any; when both exist, switch with V. With one video and no selections, there is no list.
   ↑↓ move to the previous or next boundary: every part, and the start or end of each selection; the cursor follows. The bottom line shows the exact time of the cursor and the boundary it is on, or the selection and video it is in. Switch between videos here when there are several.
   The cursor moves in four steps: Shift+`,` `.` 0.2 s, `,` `.` 1 s, ←→ 5 s, Shift+←→ 30 s. When zoomed in so that one cell is less than 5 s, the steps shrink in proportion and ←→ moves exactly one cell. The keys also work in the player window.
   When the cursor is on a boundary, `,` `.` (with or without Shift) move the boundary with it; during playback they move the boundary just passed, without interrupting playback.
   Without re-encoding, selection starts and switches stay on keyframes and move by at least one keyframe; re-encoded or converted video and the end move by the steps above.
   I and O can mark multiple places, including during playback. One mark trims the start and end; the second mark creates a selection. Within a selection, I and O change its start and end; between selections, I starts a new selection and O extends the previous one. Enter fills in the name; pasting multiple lines fills all names in order. Delete removes the current selection.
   Drag an image into a gap; set the pictures here when there is no video.
4. **Export**: three groups, Video, Audio and Container. Video can be No re-encoding, H.265, H.264 or Off (audio only); audio keeps the format of the source by default. Grey parameters describe the source and cannot be changed.
   When there are selections, an additional Output row offers Separate files (one per selection in one folder, named `01 name.mov`; encoding and level settings are shared) or One file (from the start of the first selection to the end of the last, retaining unselected parts in between).

   ![Export page: Video, Audio and Container](docs/en-export.png)

| Key | Action |
|---|---|
| Tab, Shift+Tab | Cycle forward or backward through pages. Each page remembers its focus. Tab does not submit dialogs |
| ↑ ↓ | Cycle through items. On the timeline, move to the previous or next boundary |
| ← → | Change the current item; move the cursor on the timeline and waveform by 5 s, or 30 s with Shift; less when zoomed in |
| Enter | Edit or confirm. Numeric values are selected when editing starts |
| 0–9 | Replace gain, channel balance, video bitrate, mix gain or export range. Press Enter to confirm |
| Space | On the Files page with a recording selected, check the alignment: 5 seconds each at the start, middle and end, original on the left, recording on the right; no echo means they are aligned. Elsewhere, play and pause at the cursor; see [Preview](#preview). In the player, A switches tracks and Q closes |
| Esc | Close the dialog; while a task runs, cancel it and delete the unfinished file |
| Ctrl+Z | Undo, repeatable; changes made before the interface was closed cannot be undone |
| A | Files: add files; Levels: set the current item to auto |
| N | Timeline: next gap (next picture when there is no video); Levels: next clipping |
| 1–4 | Timeline: switch to that video from the cursor, also during playback |
| I, O | Timeline: mark the start or end of a selection; one mark trims the output |
| V | Timeline: switch between the selection and part lists |
| Delete | Files: remove from the project, keeping the file; Timeline: remove the current selection or switch |
| + -, Home, End | Timeline and Levels: zoom, start, end |
| `,` `.` | Timeline and Levels: move the cursor by 1 s, or 0.2 s with Shift; on the timeline, a boundary under the cursor moves with it |
| G | Timeline and Levels: jump to a time such as `42:10` or `1:02:03.5` |
| T | Appearance: system, dark, light |
| L | Log |
| Ctrl+Q | Quit and list the files exported in this session |

F1 keys, F2 / F3 change page, F4 preview, F5 align, F6 export (first press opens the Export page, the second starts), F7 check alignment. These work on every page; laptops may need fn held down.

Every change is saved to the project file immediately, including the export settings.

### Preview

Space opens an mpv window that reads the source files directly, without rendering a clip first:

- Space plays and pauses, and playback can run to the end. The keyboard focus stays in the terminal.
- The cursor follows the picture and stays on the frame where you pause, ready for switching cameras. 1–4 also switches during playback; if you press it late, move the switch back with `,`. Moving the cursor moves the picture.
- Changes to levels, the exported sound, switches or gap images show up in the player at once.
- Pictures are not scaled to the output size; clips with other sizes appear as they are and are converted only on export.

## Command line

`bootleg -h` lists all commands; `bootleg COMMAND -h` shows the options of one. Times are written as `90`, `01:30` or `00:01:30.5`.
Existing output files are not overwritten unless `-y` is given. With `--dry-run`, `sync`, `cut` and `export` only list the ffmpeg commands they would run.

**One video with one recording**, or trimming a single video, takes one command:

```bash
bootleg info show.mp4 recorder.wav
bootleg sync show.mp4 recorder.wav                       # writes show_synced.mov
bootleg sync show.mp4 recorder.wav --keep-original       # keep the original sound as a second track
bootleg sync show.mp4 recorder.wav --offset -1500        # set the offset manually (ms); negative: the recording starts first
bootleg cut show.mp4 --start 00:03:10 --end 01:45:00
```

**With several clips, mics or cameras**, create a project first, then adjust it:

```bash
bootleg new show.toml A.mp4 B.mp4 1a.wav 1b.wav 2.wav    # camera and mic numbers are detected automatically
bootleg add show.toml C.mp4 3.wav                        # add files and realign
bootleg clip show.toml 2.wav --track mic1                # reassign; --position moves it, --remove takes it out
bootleg show show.toml                                   # timeline, gaps, levels, clipping
bootleg wave show.toml --track mic1 --start 10:00 --end 12:00

bootleg level show.toml mic1 --gain auto --balance auto  # auto brings the highest peak to -1 dB
bootleg level show.toml mic1 --declip                    # repair clipping
bootleg gap show.toml 2 --image encore.jpg               # image for gap 2; without a number, all gaps; --black for black
bootleg switch show.toml 12:30 2                         # use video 2 from 12:30

bootleg preview show.toml --at 12:30                     # preview in a window up to the end; --duration limits it
bootleg preview show.toml --check                        # check the alignment
bootleg export show.toml
bootleg export show.toml -o final.mkv --audio mic1 --attach original mic2
bootleg export show.toml -o final.mkv --mix mic1=0 mic2=-3
```

- With selections, `bootleg export show.toml` exports one file per selection by default; `--merge` merges them into one file. Giving `--start` or `--end` exports one file.
- `bootleg info show.toml` and `bootleg show show.toml` list the selections. There is currently no command to mark selections; mark them in the interface, or write `[[pick]]` in the project file with `start` and `end` in seconds and `name` as the name.
- Options not given to `export` use the settings saved in the project. Options given apply to that run only and are not saved.

**Without video**, list only the recordings:

```bash
bootleg new live.toml 1a.wav 1b.wav 2.wav
bootleg export live.toml -o live.wav
bootleg picture live.toml --at 3:20 --image song2.jpg    # show this image from 3:20
bootleg export live.toml -o live.mp4
```

### Re-encoding

A copied export is as large as the source. To upload or share, reduce the size when exporting; video and audio are chosen separately:

```bash
bootleg export show.toml -o small.mp4 --video-bitrate mid --audio-bitrate 256
bootleg export show.toml -o small.mp4 --video-codec h264 --video-bitrate 12 --video-height 1080
bootleg export show.toml -o small.mov --video-codec h265 --video-fps half --video-encoder software
bootleg export show.toml -o show.wav --audio-depth 16 --audio-rate 44100
bootleg export show.toml -o show.flac
bootleg export show.toml -o show.m4a --audio-bitrate 320
```

- Video: H.265 or H.264; the bitrate is `high`, `mid`, `low` or a number in Mbps; resolution and bit depth can only be reduced, and the frame rate can be halved. The command line uses H.265 when only other options are given.
- Hardware encoding by default: VideoToolbox on Macs. Other computers try NVIDIA (NVENC), Intel (Quick Sync) and AMD (AMF) in that order by encoding a few frames, and list one only if it works. None of the three has been tried on real hardware yet.
- Software encoding (`--video-encoder software`) is much slower: on an M5 with a 4K 50 fps 4:2:2 10-bit source, hardware runs at about 1.3× real time, x264 at 0.3 to 0.4× and x265 at 0.13×.
- Hardware H.264 supports 8-bit 4:2:0 only. For H.265 the bit depths depend on the graphics card; AMD has no 10-bit 4:2:2. HDR sources become standard dynamic range in 8-bit.
- Audio: PCM, FLAC, ALAC or AAC; the sample rate can only be reduced. 32-bit float (PCM only) keeps everything above 0 dB; 24-bit and 16-bit clip it.
- If the project has re-encoding saved and you want a plain copy this time, use `--video-codec copy --audio-codec source`.

### Output formats

| Container | PCM source | Lossless compression | Notes |
|---|---|---|---|
| `.mov` (default) | PCM | ALAC | Suited to QuickTime and ProRes |
| `.mkv` | PCM | FLAC | Accepts almost every codec; QuickTime cannot open it |
| `.mp4` | PCM | ALAC | Does not support ProRes and some other codecs; some players cannot play PCM in it |
| `.wav` | PCM | | Audio only; RF64 is used above 4 GB |
| `.flac` | | FLAC | Audio only |
| `.m4a` | | ALAC | Audio only; can also hold AAC |

Audio keeps the format of the source by default: 32-bit float, 24-bit and the sample rate are preserved. A 16-bit source that has been processed (gain, drift correction and so on) is stored as 24-bit.
For AAC, MP3, FLAC and similar sources, exports with video use lossless compression and audio-only exports use 24-bit WAV. If the source video cannot be stored in MOV, MKV is used by default.

## Where files go

- **Source files** are only read, never changed.
- **Projects and exports**: those created in the interface go to the project folder chosen at the first alignment; those created on the command line go where the command says.
- **Temporary files** are written to `.bootleg-tmp` next to the export (next to the project when aligning and previewing) and deleted after use, so the system disk is not used. The system's temporary folder is used only if that location is not writable.
  If the program is killed, some may remain; they are listed on the start page the next time, and Enter deletes them.
- **Analysis and measurements** are stored in `.bootleg-cache` next to the project. It is only a few MB, can be deleted at any time and is recreated when needed.
- **User settings** are in `~/.config/handy-bootleg/settings.json`.

## Good to know

- **The start of a trim moves back to the previous keyframe**, possibly a few seconds earlier than requested; the log shows the actual start. This does not apply when re-encoding.
- **Video switches also happen only at keyframes** (except when re-encoding): a switch moves to the nearest keyframe of the new video, usually less than half a second away. The sound does not follow the video.
- **`sync` stops when the confidence is low** and writes no file. Set the offset with `--offset`, or add `--force` to continue.
- **Drift** is always detected and corrected, unless it adds up to less than 1 ms over the whole length.
- **Parts not covered by a recording** are silent by default; `export --fill original` fills them with the original sound.
- **When the clips differ in format**, the format with the longest total duration in video 1 is used and the others are converted; `export --size` selects another source format.
- **Clipping**: in 32-bit float recordings, anything above 0 dB is fully restored by lowering the level. Waveforms already clipped in 16-bit and 24-bit recordings can only be estimated with `--declip`; severe clipping cannot be repaired.
- **When disk space is short**, the interface asks first and the command line stops; add `--force` to continue.

## Code structure

- `cmd/bootleg`: entry point
- `internal/cli`: command line
- `internal/tui`: full-screen interface, built with [Bubble Tea](https://github.com/charmbracelet/bubbletea), [Lip Gloss](https://github.com/charmbracelet/lipgloss), [Bubbles](https://github.com/charmbracelet/bubbles) and [huh](https://github.com/charmbracelet/huh)
- `internal/lang`: language selection and the English translations; the source text is Chinese and serves as the lookup key
- `internal/project`: project data, `.toml` reading and writing, joint alignment of all files, timeline and levels
- `internal/render`: export, preview (including the mpv player window), alignment check, summary and space estimates
- `internal/align`, `internal/fft`: cross-correlation; the FFT uses the system's Accelerate on macOS and Go code elsewhere
- `internal/levels`, `internal/wave`: level measurement, terminal waveforms
- `internal/compress`: re-encoding settings, bitrate calculation and encoders
- `internal/findings`: alignment result, and the checklist of `show`
- `internal/media`, `internal/mp4`: ffmpeg / ffprobe wrapper, reading of MP4/MOV indexes
- `internal/settings`, `internal/temp`, `internal/desktop`: user settings, temporary files, system notifications and file managers
- `internal/number`: consistent number formatting
- `internal/footage`: generates footage for the tests
- `internal/parity`, `internal/baseline`: item-by-item comparison with the results of the Python version

## Tests

FFmpeg is required; the tests generate their own footage:

```bash
go test ./...
```

The comparison with the Python version needs cases exported by it, which are not in the repository. Without `BOOTLEG_PARITY` and `BOOTLEG_BASE`, that part is skipped.
