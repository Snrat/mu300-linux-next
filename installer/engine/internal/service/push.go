package service

import (
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/adb"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// pushChunks sends LOCAL to REMOTE through the root shell in verified chunks (adb.PushChunks), with the
// operation's cancellation points and progress when CTX is given.
func pushChunks(ctx *txn.Context, c *adb.Client, local, remote string) error {
	hooks := adb.Upload{}
	if ctx != nil {
		hooks = adb.Upload{Boundary: ctx.Boundary, Progress: ctx.Transfer}
	}
	return c.PushChunks(local, remote, adb.DefaultTimeout, hooks)
}
