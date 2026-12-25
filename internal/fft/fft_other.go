//go:build !darwin || !cgo

// Package fft 计算实数序列的 FFT，长度必须是 2 的幂。
//
// macOS 上用系统自带的 Accelerate，比纯 Go 的实现快几倍；其他情况用 gonum。
package fft

import "gonum.org/v1/gonum/dsp/fourier"

// FFT 不能由几个 goroutine 同时使用。
type FFT struct{ fft *fourier.FFT }

func New(size int) *FFT { return &FFT{fourier.NewFFT(size)} }

// Forward 把 size 个实数变成 size/2+1 个频率分量。数值的整体倍数没有约定。
func (f *FFT) Forward(out []complex128, x []float64) { f.fft.Coefficients(out, x) }

// Inverse 是 Forward 的逆变换，数值的整体倍数没有约定。
func (f *FFT) Inverse(out []float64, x []complex128) { f.fft.Sequence(out, x) }
