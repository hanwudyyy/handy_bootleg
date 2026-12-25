//go:build darwin && cgo

// Package fft 计算实数序列的 FFT，长度必须是 2 的幂。
//
// macOS 上用系统自带的 Accelerate，比纯 Go 的实现快几倍；其他情况用 gonum。
package fft

/*
#cgo CFLAGS: -DACCELERATE_NEW_LAPACK -O2
#cgo LDFLAGS: -framework Accelerate
#include <Accelerate/Accelerate.h>

// 频谱的两端（直流和最高频）都是实数，Accelerate 把它们挤在同一格里，这里拆开和合上。
static void forward(FFTSetupD setup, int log, const double *x, double *out, double *work) {
	vDSP_Length half = 1ul << (log - 1);
	DSPDoubleSplitComplex s = {work, work + half};
	vDSP_ctozD((const DSPDoubleComplex *)x, 2, &s, 1, half);
	vDSP_fft_zripD(setup, &s, 1, log, FFT_FORWARD);
	vDSP_ztocD(&s, 1, (DSPDoubleComplex *)out, 2, half);
	out[2 * half] = s.imagp[0];
	out[2 * half + 1] = out[1] = 0;
}

static void inverse(FFTSetupD setup, int log, const double *f, double *out, double *work) {
	vDSP_Length half = 1ul << (log - 1);
	DSPDoubleSplitComplex s = {work, work + half};
	vDSP_ctozD((const DSPDoubleComplex *)f, 2, &s, 1, half);
	s.imagp[0] = f[2 * half];
	vDSP_fft_zripD(setup, &s, 1, log, FFT_INVERSE);
	vDSP_ztocD(&s, 1, (DSPDoubleComplex *)out, 2, half);
}
*/
import "C"

import (
	"math/bits"
	"unsafe"

	"handy_bootleg/internal/lang"
)

// FFT 不能由几个 goroutine 同时使用。
type FFT struct {
	setup C.FFTSetupD
	log   C.int
	work  []float64
}

const maxLog = 20

var setup = C.vDSP_create_fftsetupD(maxLog, C.kFFTRadix2) // 只读，可以共用

func New(size int) *FFT {
	log := bits.Len(uint(size)) - 1
	if size != 1<<log || log < 2 || log > maxLog {
		panic(lang.T("fft: 长度必须是 2 的幂，且不超过 2^20"))
	}
	return &FFT{setup, C.int(log), make([]float64, size)}
}

// Forward 把 size 个实数变成 size/2+1 个频率分量。数值的整体倍数没有约定。
func (f *FFT) Forward(out []complex128, x []float64) {
	_, _ = x[len(f.work)-1], out[len(f.work)/2]
	C.forward(f.setup, f.log, number(&x[0]), number(&out[0]), number(&f.work[0]))
}

// Inverse 是 Forward 的逆变换，数值的整体倍数没有约定。
func (f *FFT) Inverse(out []float64, x []complex128) {
	_, _ = out[len(f.work)-1], x[len(f.work)/2]
	C.inverse(f.setup, f.log, number(&x[0]), number(&out[0]), number(&f.work[0]))
}

func number[T any](p *T) *C.double { return (*C.double)(unsafe.Pointer(p)) }
