package mp4

import (
	"encoding/binary"
	"os"
	"path/filepath"
	"slices"
	"testing"
)

func pack(kind string, body ...[]byte) []byte {
	all := slices.Concat(body...)
	out := binary.BigEndian.AppendUint32(nil, uint32(len(all)+8))
	return append(append(out, kind...), all...)
}

func words(values ...uint32) (out []byte) {
	for _, v := range values {
		out = binary.BigEndian.AppendUint32(out, v)
	}
	return out
}

func track(kind string, tables ...[]byte) []byte {
	return pack("trak", pack("mdia", pack("hdlr", words(0, 0), []byte(kind), words(0, 0, 0)),
		pack("minf", pack("stbl", tables...))))
}

func TestAudioChunks(t *testing.T) {
	groups := pack("stsc", words(0, 2, 1, 2, 1, 3, 1, 1)) // 前两块各 2 个采样，之后各 1 个
	video := track("vide", pack("stco", words(0, 1, 7)))
	for name, c := range map[string]struct {
		audio []byte
		want  []Range
	}{
		"大小各不相同": {track("soun", groups, pack("stsz", words(0, 0, 5, 10, 20, 30, 40, 50)),
			pack("stco", words(0, 3, 100, 200, 300))), []Range{{100, 30}, {200, 70}, {300, 50}}},
		"大小相同，64 位位置": {track("soun", groups, pack("stsz", words(0, 4, 5)),
			pack("co64", words(0, 3, 1, 0, 2, 0, 3, 0))), []Range{{1 << 32, 8}, {2 << 32, 8}, {3 << 32, 4}}},
		"没有音轨": {nil, nil},
		"表不完整": {track("soun", groups, pack("stsz", words(0, 0, 1, 10)), pack("stco", words(0, 1, 100))), nil},
	} {
		path := filepath.Join(t.TempDir(), "a.mp4")
		data := slices.Concat(pack("ftyp", []byte("isom")), pack("mdat", make([]byte, 50)), pack("moov", video, c.audio))
		if err := os.WriteFile(path, data, 0o600); err != nil {
			t.Fatal(err)
		}
		f, err := os.Open(path)
		if err != nil {
			t.Fatal(err)
		}
		defer f.Close()
		got, err := AudioChunks(f)
		if !slices.Equal(got, c.want) || (err != nil) != (c.want == nil) {
			t.Errorf("%s：%v %v", name, got, err)
		}
	}
}
