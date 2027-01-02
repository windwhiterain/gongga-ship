---
name: subagent/config
description: 按本会话的 `subagent_config` 起子 agent；`roles` 缺失时用 `config`，两者都没有时，省略 role 就复制本会话，advisor 从 model pool 的 sota 档抽，worker / explorer 从 flash 档抽。`new_configured_subagent(name, role=…)` 不需要传 config，名字是 `<本会话>/<name>`，`turn_end` 已经替你订好。
---

# 按配置起子 agent

用户的配置已经定在**你这个会话的 `SessionConfig`** 里了：字段 `subagent_config`，形状是
`{config, roles}`——`config` 是子会话要用的那份 `SessionConfig`；`roles` 是**三个可选角色**：
`advisor`、`worker`、`explorer`，每个（写了的话）是一份要叠上去的 `SessionConfig`。两个字段都可以
不写。

## 起一个

```python
name = subagent.new_configured_subagent("impl")                # -> <本会话>/impl
name = subagent.new_configured_subagent("impl", role="worker") # roles 缺失时用 config
```

- **不传 config**。一份 config 都不传：要起的就是用户替你定好的那份。
- `name` 和 `new_subagent` 的同一个：调用者下面的一段或几段 `/` 分隔的路径，`<本会话>/<name>`，撞了照旧在整条路径下面加 `/2`、`/3`……取回来的名字是真正占到的那个。
- `role` 只能是 `advisor`、`worker`、`explorer` 之一。`roles` 存在时，它按**顶层键**叠在
  `config` 上（`model_config`、`workspace`、`dream`、`subagent_config`）——角色只写了
  `model_config` 的话，其余留在 `config` 那份上。不是这三个、或 `roles` 存在却没写那一条，会被
  **拒绝**：拼错一个字就悄悄退回默认 config，是它不肯做的事。
- **整个 `roles` 表缺失时不报错**：省略 `role` 用 `config`；显式 `role` 也用 `config`，不套角色覆盖。
  如果 `config` 也缺失，省略 `role` 复制本会话；显式 `advisor` 从 model pool 的 `sota` 档抽，
  `worker` / `explorer` 从 `flash` 档抽。抽签失败会拒绝，不会退回本会话模型。
- **`turn_end` 已经订好了**（`^turn_end:<名字>$`，两端锚死）：它这一轮结束会有一条 `send_message` 落到
  你这里，正文是它最后的回答。它是通知不是结果，要核对着 `get_trajectory`。

## 派活、等它、读它

和别的子会话一样：

```bash
$G '{"name":"send_message","args":{"session":"'"$name"'","message":"实现 @file(<path>) 里的第一步。\n验收：cargo test 绿。不要动 docs/。"}}'
$G '{"name":"get_trajectory","args":{"session":"'"$name"'","range":"-1:"}}'
```

brief 必须自足（它看不到你的 trajectory），要读的东西在 brief 里一次写全。`wait` 是可选的：派完就走，
回执会自己找上门；只想等这一轮就 `wait {time: 600000}`。

## 没有这个字段时

省略 `role`：子会话复制你自己的配置。显式 `role`：`advisor` 从 model pool 的 `sota` 档抽，
`worker` / `explorer` 从 `flash` 档抽；抽签失败会拒绝，不会退回你的模型。

要改成用户固定的配置，由用户给你这个会话记上（`set_session --config`，只影响这个会话，sticky）：

```bash
gongga-cli '{"name":"set_session","args":{"id":"<本会话>","config":{"subagent_config":{"config":{...},"roles":{"worker":{...}}}}}}'
```
