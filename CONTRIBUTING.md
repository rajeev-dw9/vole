# Contributing to Vole

Vole is a fork of [Mole CLI (Linux)](https://github.com/tw93/Mole/tree/linux). Report Vole problems to this fork, with your distribution and version in the title, not to the Mole project.

## Setup

- Bash, Go (version pinned in `go.mod`), `bats`, and `shellcheck`
- Review the safety contract in [AGENTS.md](AGENTS.md) before changing cleanup, uninstall, purge, or Trash paths. It is kept as upstream wrote it, so it says Mole and `mo` where this fork says Vole and `vole`.

## Verification

Run these as a normal user, since Vole refuses root:

```bash
make build
go test ./cmd/... ./internal/...
bats tests/
./vole clean --dry-run
```

## Changes

1. Keep changes focused.
2. Add or update Bats or Go tests that fail without your fix and pass with it.
3. Never delete arbitrary paths as root, never bypass `mole_remove_cache` / `mole_remove_artifact` / `internal/xdgtrash`, and keep `--dry-run` read-only.
4. Describe what changed, which distribution you tested on, and how you verified it.

By contributing you agree that your work is released under the [GPL-3.0](LICENSE) license.
