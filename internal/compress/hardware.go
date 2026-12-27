package compress

import (
	"context"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"handy_bootleg/internal/number"
)

var Encoders = sync.OnceValue(func() []string {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second) // Windows 第一次运行时要等杀毒软件扫描
	defer cancel()
	out, _ := exec.CommandContext(ctx, "ffmpeg", "-hide_banner", "-encoders").Output()
	if ctx.Err() != nil {
		return nil
	}
	return strings.Fields(string(out))
})

func has(encoder string) bool { return slices.Contains(Encoders(), encoder) }

func pixels(family, depth string) string {
	if family == "qsv" && depth == "422-10" {
		return "y210le"
	}
	if (family == "qsv" || family == "amf") && depth == "420-8" {
		return "nv12"
	}
	return Pixels[depth][0]
}

func gpuArgs(family, codec, depth string, bits int, fast bool) []string {
	profile := map[string]string{"420-8": "main", "420-10": "main10", "422-10": "rext"}[depth]
	if codec == "h264" {
		profile = "high"
	}
	args := []string{names[codec] + "_" + family, "-pix_fmt", pixels(family, depth), "-profile:v", profile, "-bf", "0", "-flags:v", "+cgop-global_header"}
	switch family {
	case "nvenc":
		args = append(args, "-preset", map[bool]string{true: "p3", false: "p5"}[fast], "-rc", "vbr", "-forced-idr", "1")
	case "qsv":
		args = append(args, "-preset", map[bool]string{true: "veryfast", false: "medium"}[fast], "-idr_interval", "0", "-forced_idr", "1")
	case "amf":
		args = append(args, "-quality", map[bool]string{true: "speed", false: "balanced"}[fast], "-rc", "vbr_peak", "-forced_idr", "1")
		if codec == "h265" {
			args = append(args, "-gops_per_idr", "1", "-header_insertion_mode", "idr")
		}
	}
	peak := strconv.Itoa(number.Int(float64(bits) * 1.5))
	return append(args, "-b:v", strconv.Itoa(bits), "-maxrate", peak, "-bufsize", peak)
}

func GOP(encoder string, frames int) []string {
	args := []string{"-g", strconv.Itoa(frames)}
	if encoder == "h264_amf" { // 让参数集与 IDR 同步插入
		args = append(args, "-header_spacing", args[1])
	}
	return args
}

var (
	probeLock sync.Mutex
	results   = map[[3]string]bool{}
)

var Probe = func(family, codec, depth string) bool {
	probeLock.Lock()
	defer probeLock.Unlock()
	key := [3]string{family, codec, depth}
	if ok, found := results[key]; found {
		return ok
	}
	// 禁止自动换格式，否则不支持 10-bit 的编码器也可能成功。
	source := "color=s=640x360:r=25,format=" + pixels(family, depth)
	encoder := gpuArgs(family, codec, depth, 1000000, true)
	args := slices.Concat([]string{"-noauto_conversion_filters", "-f", "lavfi", "-i", source, "-frames:v", "3", "-c:v"}, encoder, GOP(encoder[0], 50), []string{"-f", "null", "-"})
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	results[key] = exec.CommandContext(ctx, "ffmpeg", args...).Run() == nil
	return results[key]
}

func Supports(family, codec, depth string) bool {
	if codec == "h264" && depth != "420-8" || family == "amf" && depth == "422-10" {
		return false
	}
	return family == "videotoolbox" || Probe(family, codec, depth)
}

// Hardware 是这台电脑能用于该编码的首选硬件，和用户是否选择软件编码无关。
func (v Video) Hardware() string {
	if v.pending {
		return ""
	}
	for _, family := range []string{"videotoolbox", "nvenc", "qsv", "amf"} {
		if has(names[v.Codec]+"_"+family) && Supports(family, v.Codec, "420-8") {
			return family
		}
	}
	return ""
}

// Pending 只给界面用，导出仍用原设置，等探测结果。
func (v Video) Pending() *Video {
	v.pending = true
	return &v
}

func WarmUp() {
	for _, codec := range []string{"h265", "h264"} {
		v := Video{Codec: codec}
		if family := v.Hardware(); family != "" && codec == "h265" {
			for _, depth := range VideoDepths[:2] {
				Supports(family, codec, depth)
			}
		}
	}
}
