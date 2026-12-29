# handy_bootleg

[中文](README.md) · English

Replaces the sound of live-show video with an external high-quality recording: automatic alignment, lossless merging, trimming at keyframes.
The video stream is copied, not re-encoded. There are two exceptions: when the clips differ in format, the few that differ are converted;
and you can choose to [re-encode](#re-encoding) when exporting.
Without video, export the audio alone, or combine it with black or images to make a video.

![Timeline: the output, two videos and two mics, with the selections below](docs/en-timeline.png)

The show and songs in the pictures are fictional.

The Go version has the same features and aligns faster; it is in the [`go` branch](../../tree/go).

## Installation

Requires Python ≥ 3.11, FFmpeg (including `ffprobe` and `ffplay`) and [mpv](https://mpv.io) (tested with 0.42):

- **macOS**: `brew install ffmpeg mpv`
- **Windows**: `winget install Gyan.FFmpeg shinchiro.mpv`, then open a new terminal and check that `ffmpeg` and `mpv` run. If not, add their folders to `PATH`

Use a virtual environment in the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

On Windows:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install .
```

Used on macOS (Apple silicon). The Windows support has been tested on a Mac under Wine, but not on a Windows computer yet. The video window does not open under Wine.

If a pip mirror returns 403 for `audalign`, use the official index: `pip install --index-url https://pypi.org/simple .`

After changing the source, run `pip install .` again. `pip install -e .` is not recommended: macOS may mark the `.pth` file in `.venv` as hidden,
Python then skips it, and the `bootleg` module cannot be found.

### Use from any folder

The `bootleg` command above works only while the virtual environment is active. On macOS, to run it from anywhere, link `bootleg-py` from the project into a folder in `PATH`:

```bash
ln -s "$PWD/bootleg-py" ~/.local/bin/bootleg-py
```

It is used like `bootleg`, e.g. `bootleg-py show show.toml`. It runs the source in the project directly, so changes take effect without reinstalling; link it again after moving the project folder.

## Language

The interface, messages and help are available in English and Chinese. By default the program follows the system language: Chinese if it is Chinese, English otherwise.
To change it, select Language on the Files page right after opening. The setting also applies to the command line. To set it for one run:

```bash
BOOTLEG_LANG=en bootleg -h
```

Use `zh` for Chinese. Project files are the same in both languages, except for the comments. The `match` values stay in Chinese in the file and are translated when shown.

## Interface

Run without arguments to open the full-screen interface:

```bash
bootleg
```

There are four pages; switch with Tab / Shift+Tab. Everything can be done from the keyboard. The bottom line shows the available keys. Press `?` for the full list. Shortcuts accept either letter case and the corresponding Chinese punctuation marks.

1. **Files**: drag all videos and recordings into the terminal window, or press A to browse (Space marks files, `/` types a path), then press Enter to align.
   In the file list, ← collapses a folder or moves up one level. In the path field, Esc returns to the list. Press Esc again to close the picker.
   The first time, you are asked for the project folder; see [Where files go](#where-files-go). When no files have been added, this page lists recent projects; select one and press Enter to continue it.
   After aligning, the **alignment result** is shown once: how many files were aligned, which tracks exceed 0 dBFS, and how many gaps the picture has.
   A selected file shows its start position, format and number of matching windows. Space plays an alignment check; Enter reassigns it, sets its start position or removes it from the project.
   Files that could not be matched are marked Unmatched; set the start position or remove them before continuing.

   ![Files page: everything aligned](docs/en-files.png)

2. **Levels**: waveforms of the left and right channels, with clipping in red. Gain, balance and declipping are adjusted below: ←→ changes by 0.5 dB, typing a digit replaces the value, A sets it to auto.

   ![Levels page: left and right waveforms and gain](docs/en-levels.png)

3. **Timeline**: the output, each video and the sound of each mic on top. Below, a list appears as needed: parts when there are multiple videos or gaps, and selections when there are any; when both exist, switch with V. With one video and no selections, there is no list.
   ↑↓ move to the previous or next boundary: every part, and the start or end of each selection; the cursor follows. The bottom line shows the exact time of the cursor and the boundary it is on, or the selection and video it is in. Switch between videos here when there are several; see [Several cameras](#several-cameras).
   The cursor moves in four steps: Shift+`,` `.` 0.2 s, `,` `.` 1 s, ←→ 5 s, Shift+←→ 30 s. When zoomed in so that one cell is less than 5 s, the steps shrink in proportion and ←→ moves exactly one cell. The keys also work in the player window.
   When the cursor is on a boundary, `,` `.` (with or without Shift) move the boundary with it; during playback they move the boundary just passed, without interrupting playback.
   Without re-encoding, selection starts and switches stay on keyframes and move by at least one keyframe; re-encoded or converted video and the end move by the steps above.
   I and O can mark multiple places, including during playback. One mark trims the start and end; the second mark creates a selection. Within a selection, I and O change its start and end; between selections, I starts a new selection and O extends the previous one. Enter fills in the name; pasting multiple lines fills all names in order. Delete removes the current selection.
   With the cursor in a gap, drag an image in, or press Enter to choose black or an image. The same image can be used in several places. When gaps share one cell, N steps through them.
   Without video, set the pictures here: move the cursor, press Enter, choose Split at the cursor, then drag in an image. Several images can be used.
4. **Export**: three groups, Video, Audio and Container; see [Re-encoding](#re-encoding) and [Output formats](#output-formats). ←→ changes a value and Enter lists all choices. Grey parameters describe the source and cannot be changed. A system notification appears when the export is done.
   When there are selections, an additional Output row offers Separate files (one per selection in one folder, named `01 name.mov`; encoding and level settings are shared) or One file (from the start of the first selection to the end of the last, retaining unselected parts in between).
   - **Video**: the codec is No re-encoding (default, copied), H.265, H.264 or Off. With H.265 or H.264 you can change the encoder, bit depth, resolution, frame rate and bitrate. When the clips differ in format, the files to be converted are listed.
   - **Audio**: PCM, lossless compression (FLAC in MKV, ALAC in MOV and MP4) or AAC, in the format of the source by default. With a single video and no recording, the sound can also be copied.
   - **Container**: MOV (default), MKV or MP4. When Video is Off, the audio codec decides: PCM gives WAV, FLAC gives FLAC, ALAC and AAC give M4A.

   ![Export page: Video, Audio and Container](docs/en-export.png)

| Key | Action |
|---|---|
| Tab, Shift+Tab | Cycle forward or backward through pages. Each page remembers its focus. Tab does not submit dialogs |
| ↑ ↓ | Cycle through items. On the timeline, move to the previous or next boundary |
| ← → | Change the current item; move the cursor on the timeline and waveform by 5 s, or 30 s with Shift; less when zoomed in |
| Enter | Edit or confirm. Numeric values are selected when editing starts |
| 0–9 | Replace gain, channel balance, video bitrate, mix gain or export range. Press Enter to confirm |
| Space | On the Files page, check the alignment: 5 seconds each at the start, middle and end, original on the left, recording on the right; no echo means they are aligned. On other pages, play and pause at the cursor; see [Preview](#preview). In the player, A switches tracks and Q closes |
| Esc | Cancel editing; while a task runs, cancel it and delete the unfinished file |
| Ctrl+Z | Undo, repeatable; consecutive ←→ on one item count as one step. Changes made before the interface was closed cannot be undone |
| A | Files: add files; Levels: set the current item to auto |
| N | Timeline: next gap (next picture when there is no video); Levels: next clipping |
| 1–4 | Timeline: switch to that video from the cursor, also during playback |
| I, O | Timeline: mark the start or end of a selection; one mark trims the output |
| V | Timeline: switch between the selection and part lists |
| Delete | Files: remove from the project, keeping the file; Timeline: remove the current selection or switch |
| + - | Timeline and Levels: zoom |
| `,` `.` | Timeline and Levels: move the cursor by 1 s, or 0.2 s with Shift; on the timeline, a boundary under the cursor moves with it |
| G | Timeline and Levels: jump to a time such as `42:10` or `1:02:03.5` |
| T | Appearance: system, dark, light |
| L | Log |
| Ctrl+Q | Quit |

F1 keys, F2 / F3 change page, F4 preview, F5 align, F6 export (first press opens the Export page, the second starts), F7 check alignment. These work on every page; laptops may need fn held down.

- **Automatic mic detection**: recordings that overlap in time must come from different mics, 4 at most. For those that do not overlap, format and file name are compared, and they are separated only when neither is similar; this can be wrong.
  Videos work the same way: overlapping ones are put on different videos, and the one with the longest total duration is video 1.
  Assignments changed by hand are not overwritten.
- **Automatic saving**: every change is saved to the project file immediately (`.toml`, named after the first video). To continue later, select it on the start page or drag it in. The command line can use it too.
- **Export settings** are saved with the project, except the path. The commands `export` and `preview` use them as well.
- **With a single video and no recording**, setting a range and exporting is a plain trim; video and audio are both copied.
- Existing files are overwritten only after confirmation.

### Preview

Space opens an mpv player window that reads the source files directly, without rendering a clip first:

- Space plays and pauses, and playback can run to the end. The keyboard focus stays in the terminal.
- The cursor follows the picture and stays on the frame where you pause, ready for switching cameras. Moving the cursor moves the picture.
- Changes to levels, the exported sound, switches or gap images show up in the player at once.
- Pictures are not scaled to the output size; clips with other sizes appear as they are and are converted only on export.

### Where files go

- **Source files** are only read, never changed.
- **Projects and exports** go to the folder chosen at the first alignment; you are not asked again. To change it, select Project folder on the Files page right after opening.
  When the media are on an external disk, a folder on the same disk is suggested. You can also choose Same folder as the media. If media from different shows have the same name, the project is named “name 2”.
  Existing projects stay where they are.
- **Temporary files** are written to `.bootleg-tmp` next to the export (next to the project when aligning and previewing) and deleted after use, so the system disk is not used. The system's temporary folder is used only if that location is not writable.
  If the program is killed, some may remain; the start page lists them as Leftover files, and Enter deletes them.
- **When disk space is short**, the interface asks before exporting. The command line stops; add `--force` to continue. Sizes are estimates.
- The chosen folder, recent projects, appearance and language are stored in `~/.config/handy-bootleg/settings.json`.

## Which command to use

- **`sync` / `cut`**: one video with one recording, or trimming a single video. One command produces the result and leaves no project file.
- **`new` / `show` / `level` / `export` and so on**: several clips, mics or cameras, no video, or when you want to adjust levels, set gap images, or preview before exporting.
  Create a project first, then adjust it.
- If you prefer not to remember commands, the interface handles both cases. Both use the same project file, so you can switch between them at any time.

## One video with one recording

```bash
# Show the streams
bootleg info show.mp4 recorder.wav

# Align automatically and merge; writes show_synced.mov
bootleg sync show.mp4 recorder.wav

# Show the offset, confidence and commands without writing a file
bootleg sync show.mp4 recorder.wav --dry-run

# Keep the original sound as a second track
bootleg sync show.mp4 recorder.wav --keep-original

# Change the audio format; re-encoding options are the same as for export, see below
bootleg sync show.mp4 recorder.wav --audio-depth 24

# Align and export only a part
bootleg sync show.mp4 recorder.wav --start 00:03:10 --end 01:45:00 -o final.mkv

# Set the offset manually (ms)
bootleg sync show.mp4 recorder.wav --offset -1500

# Trim only
bootleg cut show.mp4 --start 00:03:10 --end 01:45:00
```

Times are written as `90`, `01:30` or `00:01:30.5` and always refer to the original video. Existing output files are not overwritten unless `-y` is given.

**Audio format**: the format of the recording by default. 32-bit float recordings are written as 32-bit float, keeping everything above 0 dB.
For a smaller file, use `--audio-codec lossless` (FLAC or ALAC, 24-bit at most; anything above 0 dB is clipped, with a warning) or `--audio-bitrate 256`.

**Sign of the offset**: positive = the recording starts after the video (silence is added at the start); negative = the recording starts first (its beginning is trimmed).

## Several files

When the video or the recording is split into several files, or there are several mics, create a project first, then adjust it. Alignment is done once; files added later are the only ones compared, and earlier results are kept.

```bash
# Create a project: list all videos and recordings in any order. Camera and mic numbers are detected, files are placed and gaps are found
bootleg new show.toml A.mp4 B.mp4 C.mp4 1a.wav 1b.wav 2.wav
bootleg new show.toml --video A.mp4 B.mp4 --mic1 1a.wav 1b.wav --mic2 2.wav      # or assign them yourself, up to --mic4

# Change it later: add files (realigns), reassign, move, remove from the project (the file is kept)
bootleg add show.toml D.mp4 3.wav
bootleg clip show.toml 2.wav --track mic1
bootleg clip show.toml D.mp4 --position 1:23.5
bootleg clip show.toml D.mp4 --remove

# Timeline, gaps, confidence, peaks, left/right difference, clipping positions
bootleg show show.toml

# Waveform (! clipping, | file boundary)
bootleg wave show.toml --track mic1 --start 10:00 --end 12:00

# Levels: all files of a track share the same values
bootleg level show.toml mic1 --gain auto --balance auto
bootleg level show.toml mic2 --gain -6 --left -1.5
bootleg level show.toml mic1 --declip          # repair clipping; --no-declip turns it off

# Picture gaps: black by default, or an image
bootleg gap show.toml --image poster.jpg       # all gaps
bootleg gap show.toml 2 --image encore.jpg     # only gap 2
bootleg gap show.toml --black

# Preview in a window up to the end; A switches tracks, Q closes
bootleg preview show.toml --at 12:30
bootleg preview show.toml --at 12:30 --duration 20
bootleg preview show.toml --check              # check the alignment: original left, recording right, 5 seconds at three points

# Export: options not given use the settings saved in the project (edited on the Export page); the file name is the same as in the interface
bootleg export show.toml

# Options given apply to this run only and are not saved
bootleg export show.toml -o final.wav --audio mic1        # audio only, with or without video in the project
bootleg export show.toml -o final.mkv --audio mic1
bootleg export show.toml -o final.mkv --audio mic1 --attach original mic2        # --attach none for no extra tracks
bootleg export show.toml -o final.mkv --mix mic1=0 mic2=-3
```

- With selections, `bootleg export show.toml` exports one file per selection by default; `--merge` merges them into one file. Giving `--start` or `--end` exports one file.
- `bootleg info show.toml` lists the selections. There is currently no command to mark selections; mark them in the interface, or write `[[pick]]` in the project file with `start` and `end` in seconds and `name` as the name.
- **Range**: from the start of the first clip to the end of the last (without video, the range of all recordings). `--start` / `--end` trim it further; the start also moves back to a keyframe.
- **Breaks in the recording** are silent by default; `--fill original` fills them with the video's original sound (with several videos, the next one is used where video 1 has no sound).
- **Automatically split recordings**: when a recorder splits one show into consecutive files, this is detected and the files are joined sample-accurately, without audible seams.
- **Files that could not be matched** are listed; fill in `position` (seconds) in `show.toml` by hand.
- **Clips in different formats** (size, codec, orientation, for example phone and camera together) can be combined. By default the result uses the format with the longest total duration in video 1.
  Another source format can be selected under Format on the Export page, or with `export --size 1280x720`.
  Clips in the same format are still copied; only those that differ are converted, scaled proportionally with black bars. The Export page lists each file, its target format and its length; so do `show` and the export summary.
  Conversion uses a hardware encoder when available.
  If only the time base or the H.265 parameters differ, no conversion is needed. Clips cannot be combined if none of them is H.264, H.265, ProRes or MJPEG.
- **Gaps**: black or images can be inserted into H.264, H.265, ProRes and MJPEG. With other codecs, gaps hold the previous frame.
- **`--gain auto`** brings the highest peak of the track to -1 dB without compressing the dynamics.
- **Clipping**: in 32-bit float recordings, anything above 0 dB is fully restored by lowering the level. Waveforms already clipped in 16/24-bit recordings can only be estimated with `--declip`: slight clipping improves, severe clipping cannot be repaired. It is slow; a two-hour recording takes several minutes.
- **Mixing**: two mics at different distances from the stage may sound dull when added together; preview first.
- **Polarity**: some recordings have the opposite polarity to the camera sound and cancel it when added directly. This is detected during alignment and corrected when mixing or filling with the original sound;
  a track exported on its own is left as it is. Older projects need to be realigned once to have this information.
  If only some bands are out of phase, inverting does not help; a note is shown when aligning, and using the recording on its own is recommended.
- The `.bootleg-cache` folder next to the project stores alignment and level results. It is only a few MB, can be deleted at any time and is recreated when needed.

## Several cameras

When several cameras film at the same time, each one is a separate video, up to 4. The result still has one picture:

```bash
bootleg new show.toml --video A.mp4 B.mp4 --video2 phone.mov --mic1 1a.wav   # up to --video4
bootleg switch show.toml 12:30 2           # use video 2 from 12:30
bootleg switch show.toml 14:05 1           # back to video 1 from 14:05
bootleg switch show.toml 14:10 --remove    # remove the switch in effect at 14:10
```

- **Video 1 is used by default**. Where it has no picture, another video that has one is used; only where none has one is there a gap.
- **Switching during playback**: press 1–4 while playing to switch at the playback position without interrupting it; if you were late, move the switch earlier with `,`. The keys also work in the player window.
- **A picture can only start at a keyframe** (except when re-encoding): the switch moves to the nearest keyframe of the new video, usually less than half a second away; the interface and the command line show the actual time.
  When another video fills in automatically, the previous one ends slightly early, at a keyframe of the other, with no black in between. It ends at most 5 seconds early when keyframes are far apart;
  beyond that, the next keyframe is used and the time in between is treated as a gap.
- **Open-GOP keyframes cannot be used as a start** (players would show the surrounding frames in the wrong order). A more distant one is used; if there is none, the switch is not made and a message is shown.
- **No re-encoding**: pictures in the same format are copied. For those in a different format, only the part used is converted, and the switch can then be at any position.
- **Temporary space**: when only part of a video is used, that part is extracted first, which needs a corresponding amount of space during the export; the summary lists it.
- **The sound does not follow the video**. The original sounds of the videos are `original`, `original2` and so on; each can be selected, attached or mixed.
- **Clocks**: every camera runs at a slightly different speed. The result follows video 1, and the recordings are corrected to it. The other videos are not changed in speed; they are realigned at each switch.

## Re-encoding

A copied export is as large as the source. To upload or share, reduce the size at the final export; video and audio are chosen separately, and neither is compressed by default
(if the project has re-encoding saved and you want a plain copy this time, use `--video-codec copy` and `--audio-codec source`):

```bash
bootleg export show.toml -o small.mp4 --video-bitrate mid --audio-bitrate 256
bootleg export show.toml -o small.mp4 --video-codec h264 --video-bitrate 12 --video-height 1080
bootleg export show.toml -o small.mov --video-codec h265 --video-fps half --video-encoder software
bootleg export show.toml -o show.wav --audio-depth 16 --audio-rate 44100      # audio only, PCM
bootleg export show.toml -o show.flac                                         # audio only, FLAC
bootleg export show.toml -o show.m4a --audio-bitrate 320                      # audio only, AAC
```

**Video**
- **Codec**: H.265, which is smaller, or H.264, which works on more old devices. The command line uses H.265 when only other options are given.
- **Encoder**: a hardware encoder by default. Software encoding (x265, x264; `--video-encoder software`) is much slower.
  Macs use VideoToolbox. Other computers try NVIDIA (NVENC), Intel (Quick Sync) and AMD (AMF) in that order by encoding a few frames, and list one only if it works.
  The available bit depths depend on the graphics card; only usable ones are listed. AMD has no 10-bit 4:2:2. None of the three has been tried on real hardware yet.
  On an M5 with a 4K 50 fps 4:2:2 10-bit source, hardware runs at about 1.3× real time, x264 at 0.3 to 0.4× and x265 at 0.13×. Without a hardware encoder, only software encoding is available.
- **Bit depth** (`--video-depth`): 10-bit 4:2:2, 10-bit 4:2:0 or 8-bit 4:2:0. The default is the closest to the source, and it can only be reduced. Hardware H.264 supports 8-bit 4:2:0 only.
  HDR sources stay HDR in 10-bit and become standard dynamic range in 8-bit.
- **Bitrate**: by default calculated from the picture size and frame rate: about 8 Mbps for 1080p at 50 fps with H.265, half as much again for H.264. In the interface, ←→ steps through the values or you can type a value in Mbps;
  the command line also accepts `high`, `mid` and `low`, where high and low are twice and half of mid.
- **Resolution**: can be reduced to 4K, 1080p or 720p; never enlarged.
- **Frame rate** (`--video-fps half`): sources of at least 47 fps can be halved, for example from 50 to 25 fps. Sync and total length do not change.
- Hardware encoding favours speed by default. For the encoder's standard settings, add `--video-speed standard`. The setting also applies when converting clips in a different format.
- All pictures are re-encoded, so the start is exact and does not move back to a keyframe.
  The positions of video switches do not change. The temporary space needed is about the size of the result.

**Audio** (the main track and the extra tracks use the same format, except a copied original; see “Good to know”)
- **AAC**: 320, 256, 192 or 128 kbps, at 48 or 44.1 kHz.
- **PCM**: 16-bit, 24-bit or 32-bit float, at 96, 48 or 44.1 kHz. Dither is added when reducing to 16-bit.
- **FLAC, ALAC**: lossless compression, 16-bit or 24-bit; they cannot store 32-bit float. `--audio-codec lossless` picks the one that suits the container.
- **16-bit, 24-bit or float**: 24-bit holds at most 0 dB and clips anything above; it is enough when the gain is set properly (peak not above 0 dB).
  32-bit float also keeps everything above 0 dB, which suits results that will be processed further; files are a third larger.
- The sample rate can only be reduced; the interface lists only rates below that of the recording.

The summary before exporting lists the estimated size, the size without re-encoding and the approximate time (measured on Macs; not shown on other computers).

## Without video

List only the recordings for `new`; the other commands are the same:

```bash
bootleg new live.toml 1a.wav 1b.wav 2.wav
bootleg export live.toml -o live.wav                      # audio only

bootleg picture live.toml --image poster.jpg              # shown from the start; black by default
bootleg picture live.toml --at 3:20 --image song2.jpg     # change the image at 3:20
bootleg picture live.toml --at 3:20 --remove              # remove it; the previous image continues
bootleg export live.toml -o live.mp4                      # make a video with the pictures
```

- **Alignment**: the sounds of the mics are compared with each other. Recordings that do not overlap and cannot be compared are placed by the timestamp written by the recorder;
  without timestamps, they are joined by file name, with a reminder to check the order.
- **The picture** is H.264 at 25 fps, 1920×1080 by default. It can be changed to 4K or the original image size (the largest one if there are several): choose Resolution on the Export page,
  or use `export --size 3840x2160` or `--size photo`. Images are scaled proportionally with black bars. There is no source video to copy here, so the picture has to be encoded.

## Output formats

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
Except for a copied original, the result is always stereo: mono recordings are placed on both sides, and more than two channels are mixed down to stereo.

## Good to know

- **The start of a trim moves back to the previous keyframe** (not when re-encoding), possibly a few seconds earlier than requested; the log shows the actual start.
- **When the confidence is low, processing stops** and no file is written. Set the offset with `--offset`, or add `--force` to continue.
- **Drift** is always detected and corrected, unless it adds up to less than 1 ms over the whole length. Correction resamples the recording. `sync --fix-drift` is still accepted but no longer needed.
- Parts of the video not covered by the recording are silent.
- **An attached original sound** is copied without re-encoding when there is only one video and its level has not been changed. When lossless compression, AAC or 16/24-bit PCM is selected, it is converted too;
  when there are several clips, they have to be joined and are stored in a lossless format.
- `sync` handles one video and one recording at a time. For files split automatically by the camera, create a project with `new`, or use the interface.

## Code structure

- `bootleg/cli.py`: command line entry point
- `bootleg/tui.py`: full-screen interface, built with [Textual](https://github.com/Textualize/textual); `bootleg/widgets.py` contains the colours, widgets and dialogs
- `bootleg/lang.py`, `bootleg/english.py`: language selection and the English translations; the source text is Chinese and serves as the lookup key
- `bootleg/pipeline.py`: steps shared by the command line and the interface: export, summary, cut; sync is a project that is discarded after use
- `bootleg/project.py`: projects with several files, reading and writing `show.toml`, joint alignment of all files
- `bootleg/render.py`: export of projects
- `bootleg/player.py`: the mpv player window: turns the timeline into a playlist and keeps position and levels in step
- `bootleg/compress.py`: re-encoding settings, bitrate calculation and encoders
- `bootleg/findings.py`: alignment result, and the checklist of `show`
- `bootleg/levels.py`, `bootleg/wave.py`: level measurement and terminal waveforms
- `bootleg/cache.py`: stores alignment and measurement results
- `bootleg/settings.py`, `bootleg/temp.py`, `bootleg/desktop.py`: user settings and recent projects, temporary files, system notifications and Finder
- `bootleg/windows.py`: system calls used only on Windows
- `bootleg/mp4.py`: registers the codec description of H.265 gap pictures in MP4/MOV
- `bootleg/align.py`: computes the offset of each window with [audalign](https://github.com/benfmiller/audalign), then combines them into the overall offset, drift and confidence
- `bootleg/ffmpeg.py`: ffmpeg / ffprobe wrapper

Run the tests: `pip install '.[test]' && pytest`
