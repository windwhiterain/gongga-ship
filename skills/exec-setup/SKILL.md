---
name: exec-setup
description: 为一个 mode 创建/删除本机执行账户（Windows 专用）——按 home 的 `[exec]` / `[exec.read]` 表创建本地用户、生成随机密码文件、授予 `~` 与 home 的 ACL，并写下 setup stamp。服务端在 channel 启动前发现账户 pending 时会调用 `__main__.py`；本 skill 也可由操作者手动运行 `setup` / `check` / `remove`。`check` 只报告不改动，不需要提权；`setup` 与 `remove` 需要 UAC。`ssh = "copy"` 时给该账户复制一份私钥（owner 改成账户）并在系统 `ssh_config` 写 `Match User` 块；原 key 不动。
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
on. The source private key is never touched: the profile grant skips `.ssh` and
the SSH grant stops at the directory. `ssh = "copy"` is the one deliberate
exception; see below.

## Configuration

The content ships the setup table enabled, with the SSH copy on:

```toml
[exec]
user = "gongga-agent"
password_file = "exec/password"

[exec.read]
user = "gongga-agent-ro"
password_file = "exec/password-ro"

[exec.setup]
create = true     # a missing user or password file is pending, not a startup error
ssh = "copy"      # the shipped default; "none" opts out
```

Without `create = true`, the server keeps refusing a table whose password file
is missing, exactly as before. The accounts themselves are still hardcoded in
the `[exec]` tables; the setup never invents a name.

## SSH copy

`ssh = "copy"` is the default (it comes from the shipped `[exec.setup]`) and is
the operator's explicit delegation of the SSH identity:

- copy `~/.ssh/id_ed25519` to `~/.ssh/id_ed25519_<mode>`;
- make the copy owned by the account (`/setowner`), DACL the account `(R)` plus
  `SYSTEM`/`Administrators`, inheritance off;
- append a marked `Match User <account>` block to
  `C:\ProgramData\ssh\ssh_config` with `IdentityFile` pointing at the copy and
  `IdentitiesOnly yes`;
- copy the operator's `config` and `known_hosts` into the account's own
  `~/.ssh`, replacing references to the source key with the copy. The copied
  `config` keeps host aliases, remote users and proxy jumps; the copied
  `known_hosts` keeps host-key verification. Both files are owned by the account
  with an inheritance-free DACL, and a marked block makes setup idempotent
  without discarding settings the account added itself;
- append a marked `Match all` block to the operator's `config` that lists the
  account's copied identity after the source identity. Git for Windows' MSYS
  OpenSSH reads the server profile's config even when `HOME` names the account;
  the source file then fails for the account and the copied identity succeeds.
  The server account still tries the source identity first.

The public key is unchanged (GitHub needs no new key), and the source key's owner
and DACL are not touched. `remove` deletes the copy and removes the marked
blocks from the system, source and per-account config files. If the machine has
no `~/.ssh/id_ed25519`, the account is still made without a copy; the stamp records
`ssh_key: false`, and a later `setup` after a key is added makes the copy.

It is a delegation, not a link: one file has one owner and one DACL, and OpenSSH
refuses a key that another account can read. A hardlink or symlink to the source
would fail for both accounts. The account can read and copy its key out — that is
what `copy` means. A home that does not want the account to hold the identity
sets `ssh = "none"`; an agent/signing service is the alternative that lets it
sign without holding the key.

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
   `SYSTEM` and `Administrators`. `~/.ssh/id_ed25519` must have lost no ACE.
4. With `ssh = "copy"`, also check that `~/.ssh/id_ed25519_<mode>` exists, is
   owned by the account, and its DACL is the account `(R)` plus
   `SYSTEM`/`Administrators`; that the account can run
   `ssh-keygen -y -f ~/.ssh/id_ed25519_<mode>`; that `ssh -G github.com` as the
   account shows that `IdentityFile`, the operator's remote user and host name;
   that the account's own `~/.ssh/config` and `~/.ssh/known_hosts` carry the
   marked copied blocks; and that
   `C:\ProgramData\ssh\ssh_config` carries the marked `Match User` block. The
   source `~/.ssh/id_ed25519` is unchanged.
5. Repeat and click **No** (or cancel). The channel must fail with
   `permission setup declined/failed: ...` and must not run as the server.

`remove` follows the same prompt and takes the user, password file, rights,
stamp, and (with `ssh = "copy"`) the key copy and its marked config blocks back
out; the source SSH key stays the operator's.

## Platforms

Windows is the only backend. On Linux and macOS the package still loads, but
`check` answers `{"supported": false, ...}` and `setup`/`remove` refuse as
`unsupported`. There is no logon there for a second account to hold.
