---
name: exec-setup
description: 为一个 mode 创建/删除本机执行账户（Windows 专用）——按 home 的 `[exec]` / `[exec.read]` 表创建本地用户、生成随机密码文件、授予 `~` 与 home 的 ACL，并写下 setup stamp。服务端在 channel 启动前发现账户 pending 时会调用 `__main__.py`；本 skill 也可由操作者手动运行 `setup` / `check` / `remove`。`check` 只报告不改动，不需要提权；`setup` 与 `remove` 需要 UAC。`ssh = "copy"` 尚未实现。
compatibility: 需要 Windows 10/11 与 PowerShell 5.1；读取配置用 Python 3.11+ 的 tomllib
---

# Create the account a mode's channels run as

A Gongga home names one local account per writing mode. `[exec]` is
`no-del-home`; `[exec.read]` is `read`; `all` runs as the server's own user and
has no account. This skill makes the named account exist, gives it the password
file the server logs on with, and grants the ACLs the mode means:

| mode | scope | grant over the user profile |
| --- | --- | --- |
| `no-del-home` | read and write, never delete | `(OI)(CI)(RX,W)` |
| `read` | read and execute; its channel's own directory is the one write | `(OI)(CI)(RX)` |

Both get `(OI)(CI)(RX)` over the Gongga home, and `(OI)(CI)(R)` over `.ssh`.
The password file is the exception: its DACL is the invoking user, `SYSTEM` and
`Administrators` alone, inheritance off, so the account cannot read how it logs
on. The private key is never touched: the profile grant skips `.ssh` and the
SSH grant stops at the directory.

## Configuration

The home must allow this before the server will run it:

```toml
[exec]
user = "gongga-agent"
password_file = "exec/password"

[exec.read]
user = "gongga-agent-ro"
password_file = "exec/password-ro"

[exec.setup]
create = true     # a missing user or password file is pending, not a startup error
ssh = "none"      # "copy" is a future feature and is refused today
```

Without `create = true`, the server keeps refusing a table whose password file
is missing, exactly as before.

## Running it

`__main__.py` is the entry the server calls. It reads
`<home>/ship/config/config.toml`, resolves the account for `--mode`, and starts
`setup.ps1` beside it. Both flags are explicit; nothing is guessed from the
environment.

```bash
# Where this SKILL.md was read from:
SKILL_DIR=<this skill's directory>
python "$SKILL_DIR/__main__.py" --mode read --home "<the Gongga home>" --check
python "$SKILL_DIR/__main__.py" --mode no-del-home --home "<the Gongga home>"
python "$SKILL_DIR/__main__.py" --mode read --home "<the Gongga home>" --remove
```

`--check` prints JSON and changes nothing. The server only calls the plain
setup; it runs once per mode at a time, so two channels that meet the same
pending account see one UAC prompt, not two.

The three functions are also the skill call itself: `check(mode, home)`,
`setup(mode, home)`, `remove(mode, home)`.

## The manual UAC scenario

There is no elevated run in the development gates: a UAC prompt and a real local
user are the operator's, not a test's. To exercise it by hand:

1. In a disposable home, add the `[exec.setup]` table above with `create = true`
   and a `[exec.read]` (or `[exec]`) account name that does not exist.
2. Start a channel in that mode. The server runs this skill and a Windows UAC
   prompt appears for `powershell`.
3. Click **Yes**. The channel should start. Then check that
   `<home>/exec/setup-<mode>.json` exists, that `<home>/exec/password*` exists,
   and that `icacls <home>/exec/password*` names only the invoking user,
   `SYSTEM` and `Administrators`. `~/.ssh/id_*` must have lost no ACE.
4. Repeat and click **No** (or cancel). The channel must fail with
   `permission setup declined/failed: ...` and must not run as the server.

`remove` follows the same prompt and takes the user, password file, rights and
stamp back out; the SSH key stays the operator's.

## Platforms

Windows is the only backend. On Linux and macOS the package still loads, but
`check` answers `{"supported": false, ...}` and `setup`/`remove` refuse as
`unsupported`. There is no logon there for a second account to hold.
