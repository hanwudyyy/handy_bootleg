// Package media 封装 ffmpeg / ffprobe：探测文件，解码分析用的音频。
package media

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"

	"handy_bootleg/internal/lang"
)

// Error 是给用户看的错误。
type Error struct{ Text string }

func (e Error) Error() string { return e.Text }

// Errorf 构造给用户看的错误。
func Errorf(format string, args ...any) error { return Error{lang.F(format, args...)} }

// Stream 是 ffprobe 给出的一条流；没有的项为空。
type Stream struct {
	CodecType         string         `json:"codec_type"`
	CodecName         string         `json:"codec_name"`
	StartTime         string         `json:"start_time"`
	Duration          string         `json:"duration"`
	BitRate           string         `json:"bit_rate"`
	TimeBase          string         `json:"time_base"`
	ExtradataHash     string         `json:"extradata_hash"`
	Disposition       map[string]int `json:"disposition"`
	SampleRate        string         `json:"sample_rate"`
	SampleFormat      string         `json:"sample_fmt"`
	Channels          int            `json:"channels"`
	ChannelLayout     string         `json:"channel_layout"`
	BitsPerSample     int            `json:"bits_per_sample"`
	BitsPerRawSample  string         `json:"bits_per_raw_sample"`
	Width             int            `json:"width"`
	Height            int            `json:"height"`
	SampleAspectRatio string         `json:"sample_aspect_ratio"`
	PixelFormat       string         `json:"pix_fmt"`
	FrameRateText     string         `json:"avg_frame_rate"`
	FieldOrder        string         `json:"field_order"`
	ColorRange        string         `json:"color_range"`
	ColorSpace        string         `json:"color_space"`
	ColorPrimaries    string         `json:"color_primaries"`
	ColorTransfer     string         `json:"color_transfer"`
	SideData          []struct {
		Rotation *float64 `json:"rotation"`
	} `json:"side_data_list"`
}

// Rate 是音频流的采样率。
func (s *Stream) Rate() int {
	rate, _ := strconv.Atoi(s.SampleRate)
	return rate
}

// FrameRate 是平均帧率。
func (s *Stream) FrameRate() float64 { return Fraction(s.FrameRateText, "/") }

// Depth 是声音的位深；有损编码没有位深，为 0。
func (s *Stream) Depth() int {
	if raw := int(parse(s.BitsPerRawSample)); raw != 0 {
		return raw
	}
	return s.BitsPerSample
}

// Bits 是每秒的 bit 数；没有写明时为 0。
func (s *Stream) Bits() float64 { return parse(s.BitRate) }

// Rotation 是播放时要顺时针转的角度，0～359。
func (s *Stream) Rotation() int {
	for _, d := range s.SideData {
		if d.Rotation != nil {
			return (int(*d.Rotation)%360 + 360) % 360
		}
	}
	return 0
}

// Fraction 计算 "30000/1001" 这样的文字；分母为 0 时返回 0。
func Fraction(text, separator string) float64 {
	a, b, _ := strings.Cut(text, separator)
	if parse(b) == 0 {
		return 0
	}
	return parse(a) / parse(b)
}

type Media struct {
	Path      string
	Format    string
	Duration  float64
	StartTime float64
	Streams   []Stream
	Tags      map[string]string // 文件级标签，键为小写
}

// Video 是第一条画面；没有则为 nil。封面图不算。
func (m *Media) Video() *Stream {
	for i := range m.Streams {
		if s := &m.Streams[i]; s.CodecType == "video" && s.Disposition["attached_pic"] == 0 {
			return s
		}
	}
	return nil
}

// Audio 是全部音轨。
func (m *Media) Audio() []*Stream {
	var out []*Stream
	for i := range m.Streams {
		if m.Streams[i].CodecType == "audio" {
			out = append(out, &m.Streams[i])
		}
	}
	return out
}

// AudioStart 是第一条音轨相对文件开头的起点（秒）。
func (m *Media) AudioStart() float64 { return m.startOf(m.Audio()[0]) }

// VideoStart 是画面相对文件开头的起点（秒）。
func (m *Media) VideoStart() float64 { return m.startOf(m.Video()) }

func (m *Media) startOf(s *Stream) float64 { return max(0, parse(s.StartTime)-m.StartTime) }

// AudioEnd 是第一条音轨的结束（秒，从文件开头算起）。
func (m *Media) AudioEnd() float64 {
	if s := m.Audio()[0]; s.Duration != "" {
		return m.AudioStart() + parse(s.Duration)
	}
	return m.Duration
}

func parse(text string) float64 {
	value, _ := strconv.ParseFloat(text, 64)
	return value
}

// CheckTools 确认工具都装好了。
func CheckTools() error {
	var missing []string
	for _, tool := range []string{"ffmpeg", "ffprobe", "mpv"} {
		name := tool
		if tool == "mpv" && runtime.GOOS == "windows" {
			name = "mpv.exe"
		}
		if _, err := exec.LookPath(name); err != nil {
			missing = append(missing, tool)
		}
	}
	if len(missing) > 0 {
		return missingTool(strings.Join(missing, lang.T("、")))
	}
	return nil
}

func missingTool(name string) error {
	if runtime.GOOS == "windows" {
		return Errorf("找不到 %s，请先安装并加入 PATH（Windows：winget install Gyan.FFmpeg shinchiro.mpv）", name)
	}
	return Errorf("找不到 %s，请先安装（macOS：brew install ffmpeg mpv）", name)
}

// Probe 读取一个文件的格式和各条流。
func Probe(ctx context.Context, path string) (*Media, error) {
	if info, err := os.Stat(path); err != nil || info.IsDir() {
		return nil, Errorf("文件不存在：%s", path)
	}
	raw, err := Output(ctx, lang.F("无法读取 %s", path), "ffprobe", "-v", "error", "-show_format", "-show_streams",
		"-show_data_hash", "md5", "-of", "json", path)
	if err != nil {
		return nil, err
	}
	var data struct {
		Format struct {
			Name     string `json:"format_name"`
			Duration string `json:"duration"`
			Start    string `json:"start_time"`
			Tags     map[string]string
		} `json:"format"`
		Streams []Stream `json:"streams"`
	}
	if err := json.Unmarshal(raw, &data); err != nil {
		return nil, Errorf("无法读取 %s：%v", path, err)
	}
	f := data.Format
	tags := map[string]string{}
	for k, v := range f.Tags {
		tags[strings.ToLower(k)] = v
	}
	return &Media{path, f.Name, parse(f.Duration), parse(f.Start), data.Streams, tags}, nil
}

// Gather 把解码出的碎块合并成大块再往下传；不合并时，ffmpeg 大半的 CPU 都花在传递上。
// 块不能太大：时间戳中途有断点时，补静音的位置最多会偏这么多个采样。
const Gather = "asetnsamples=8192:p=0"

// MonoFilter 把声音变成单声道 16 位的分析音频；以 s16le 输出后由 ReadMono 读取。
func MonoFilter(rate int) string {
	// 先转成 16 位单声道、滤波器减半，降采样快一倍多；对齐结果不变
	return fmt.Sprintf("aformat=sample_fmts=s16p:channel_layouts=mono,aresample=%d:async=1:first_pts=0:filter_size=16", rate)
}

// ReadMono 读取 MonoFilter 的输出；开头补齐，使第 0 个采样对应文件的 0 秒。
func (m *Media) ReadMono(r io.Reader, rate int) ([]int16, error) {
	lead := 0
	if strings.Contains(m.Format, "mpegts") {
		// 只选音轨时，ffmpeg 会把 MPEG-TS 的 0 秒改到音轨起点，需自行补回
		lead = int(math.RoundToEven(m.AudioStart() * float64(rate)))
	}
	samples := make([]int16, lead, lead+int((m.Duration+1)*float64(rate)))
	raw := make([]byte, 1<<16)
	for {
		n, err := io.ReadFull(r, raw)
		for i := 0; i+1 < n; i += 2 {
			samples = append(samples, int16(binary.LittleEndian.Uint16(raw[i:])))
		}
		if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) {
			return samples, nil
		}
		if err != nil {
			return nil, err
		}
	}
}

// Mono 解码第一条音轨为单声道，第 0 个采样对应文件的 0 秒。
func (m *Media) Mono(ctx context.Context, rate int) (samples []int16, err error) {
	err = m.Run(ctx, lang.F("无法解码 %s 的音频", m.Path),
		[]string{"-map", "0:a:0", "-af", Gather + "," + MonoFilter(rate), "-f", "s16le", "-"},
		func(r io.Reader) (err error) {
			samples, err = m.ReadMono(r, rate)
			return err
		})
	return samples, err
}

// Run 用 ffmpeg 读取这个文件，output 是输出部分的参数。
// 同时读取它的各路输出：第一路是标准输出，之后依次是 pipe:3、pipe:4……
// 任何一路出错或 ctx 取消时停掉 ffmpeg。
func (m *Media) Run(ctx context.Context, message string, output []string, readers ...func(io.Reader) error) error {
	running, stop := context.WithCancel(ctx)
	defer stop()
	args := slices.Concat([]string{"-v", "error"}, m.prefetch(running), output)
	cmd := exec.CommandContext(running, "ffmpeg", args...)
	var problem bytes.Buffer
	cmd.Stderr = &problem
	first, stdout, err := os.Pipe()
	if err != nil {
		return err
	}
	defer first.Close()
	defer stdout.Close()
	cmd.Stdout = stdout
	rest, started, exited, err := extra(cmd, len(readers)-1)
	defer func() {
		for _, r := range rest {
			r.Close()
		}
	}()
	if err != nil {
		return err
	}
	pipes := append([]io.ReadCloser{first}, rest...)
	err = cmd.Start()
	stdout.Close() // 只留 ffmpeg 手里的写端，它退出后读端才会结束
	started()
	if err != nil {
		return explain(ctx, err, message, "")
	}
	ended := make(chan error, 1)
	go func() {
		err := cmd.Wait()
		exited(err)
		ended <- err
	}()
	failed := make([]error, len(readers))
	var group sync.WaitGroup
	for i, read := range readers {
		group.Go(func() {
			if failed[i] = read(pipes[i]); failed[i] != nil {
				stop()
			}
		})
	}
	group.Wait()
	err = <-ended
	if problem := errors.Join(failed...); problem != nil {
		return problem
	}
	return explain(ctx, err, message, problem.String())
}

// Output 运行一条命令并返回它的标准输出；失败时的错误以 message 开头。
func Output(ctx context.Context, message, name string, args ...string) ([]byte, error) {
	cmd := exec.CommandContext(ctx, name, args...)
	var out, problem bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &problem
	err := cmd.Run()
	return out.Bytes(), explain(ctx, err, message, problem.String())
}

func explain(ctx context.Context, err error, message, problem string) error {
	if err == nil {
		return nil
	}
	if cause := context.Cause(ctx); cause != nil {
		return cause
	}
	if errors.Is(err, exec.ErrNotFound) {
		return missingTool("ffmpeg")
	}
	return Errorf("%s：%s", message, strings.TrimSpace(problem))
}
