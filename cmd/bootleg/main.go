// bootleg 是现场录播的无重编码音视频同步与剪辑工具。
package main

import (
	"os"

	"handy_bootleg/internal/cli"
)

func main() { os.Exit(cli.Main(os.Args[1:])) }
