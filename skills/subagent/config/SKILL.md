---
name: subagent/config
description: 你自己的 SessionConfig 里已经记着 `subagent_config` 时，按那份配置起子 agent：`new_configured_subagent(name, role=…)` 不需要传 config，`role` 是 advisor / worker / explorer 之一，名字是 `<本会话>/<name>`，`turn_end` 已经替你订好。
---

# 按配置起子 agent

用户的配置已经定在**你这个会话的 `SessionConfig`** 里了：字段 `subagent_config`，形状是
`{config, roles}`——`config` 是子会话要用的那份 `SessionConfig`；`roles` 是**三个可选角色**：
`advisor`、`worker`、`explorer`，每个（写了的话）是一份要叠上去的 `SessionConfig`。没写的角色就是
没有。

## 起一个

```python
name = subagent.new_configured_subagent("impl")                # -> <本会话>/impl
name = subagent.new_configured_subagent("impl", role="worker") # 用 roles["worker"]，名字还是 impl
```

- **不传 config**。一份 config 都不传：要起的就是用户替你定好的那份。想要别的，就自己读
  `self_config()`、改几个键，走 `new_subagent(config, name)`（见 `@skill(subagent)`）。
- `name` 是名字的最后一段：`<本会话>/<name>`，撞了照旧加 `/2`、`/3`……取回来的名字是真正占到的那个。
- `role` 只能是 `advisor`、`worker`、`explorer` 之一，而且要这个会话真的写了它；它按**顶层键**叠在
  `config` 上（`model_config`、`workspace`、`dream`、`subagent_config`）——角色只写了
  `model_config` 的话，其余留在 `config` 那份上。不是这三个、或这个会话没写的那一条，会被**拒绝**：
  拼错一个字就悄悄退回默认 config，是它不肯做的事。
- **`turn_end` 已经订好了**（`^turn_end:<名字>$`，两端锚死）：它这一轮结束会有一条 `send_message` 落到
  你这里，正文是它最后的回答。它是通知不是结果，要核对着 `get_trajectory`。

## 派活、等它、读它

和别的子会话一样：

```bash
$G '{"name":"send_message","args":{"session":"'"$name"'","message":"实现 @file(docs/notes/plan.md) 里的第一步。约定见 @skill(whiting-dev)。\n验收：mbx test 绿。不要动 docs/。"}}'
$G '{"name":"get_trajectory","args":{"session":"'"$name"'","range":"-1:"}}'
```

brief 必须自足（它看不到你的 trajectory），要读的东西在 brief 里一次写全。`wait` 是可选的：派完就走，
回执会自己找上门；只想等这一轮就 `wait {time: 600000}`。

## 没有这个字段时

`self_config()` 里没有 `subagent_config` 就调 `new_configured_subagent` 会被拒绝。两条路：

- 自己给一份 config：`new_subagent(self_config(), "impl")`（见 `@skill(subagent)`）；
- 或者由用户给你记上：`set_session --config '{"subagent_config": {"config": {...}, "roles": {...}}}'`
  （只影响这个会话，sticky）。
