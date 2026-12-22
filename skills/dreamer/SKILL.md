---
name: dreamer
description: 收到 keepalive notice 后的选择——`dream()` 复制当前会话成一个一次性的 dreamer 去整理文档，并静音原会话的计时器；`@skill(handoff)` 让工作本身换一份新鲜上下文，调用时显式传 `continue = false`；也可以直接继续当前工作，不需要调用函数。`mute_keep_alive()` 只静音计时器，表示当前工作不需要再提醒。这个包的函数是 `dream()` 与 `mute_keep_alive()`，均无需参数。
---

# Keepalive 是一个决定，不是一个命令

服务端在缓存将冷时只问一次：要不要开一个一次性副本整理文档，要不要交接，或者直接继续当前工作。选哪一个由你决定；这个包提供 `dream()` 与 `mute_keep_alive()`，交接用 `@skill(handoff)`，继续工作不需要工具调用。

| 决定 | 做的事 |
| --- | --- |
| `dream()` | `clone_session` 以 `dream_of=true` 复制当前会话到 `<session>/dream`，名字被占用时依次取 `<session>/dream/2`、`/3`……（与 subagent 相同的副本命名规则），静音当前会话的 keepalive，再把 dream notice 发给副本、启动它的 turn |
| `@skill(handoff)` | 把当前工作交接给一份新鲜上下文；显式传 `continue = false`，不启动续接 turn |
| 继续当前工作 | 不调用本包，也不交接；当前 turn 结束后服务端会重新武装 keepalive 计时器 |
| `mute_keep_alive()` | 只静音当前会话的 keepalive；不开副本，不改上下文 |

`dream()` 与 `mute_keep_alive()` 两个函数都在当前会话的 shell 里运行：会话名取自 `GONGGA_SESSION`，命令走 `GONGGA_CLI`。不用写数据库——工具调用和它的结果之间多一行，provider 就收不到合法的 trajectory。

## 什么时候用哪个

- 想让缓存继续热、同时把 `.agents/notes/` 与 `docs/notes/` 的文档合并去重：用 `dream()`。副本拿走当前 prefix；**不要让它自己调用 `del_session`**——那样会在自己的 turn 里等自己的 gate，120 秒后超时。带 `dream_of=true` 的副本由服务端在 turn 真正结束时清理。
- 工作还会安静地持续很久，但现在没有文档要整理、也不想交接：直接继续当前工作，不需要调用本包；当前 turn 结束后计时器会重新武装。
- 工作本身需要换一副更大的工作记忆：不要调用本包，改调 `@skill(handoff)`，并显式传 `continue = false`。
- 接下来很长一段时间都不需要心跳提醒：用 `mute_keep_alive()`。

静音只管计时器。任何真正注入到这个会话上下文的消息（包括排队后在 step boundary 注入的 subagent 通知）都会解除静音；仅仅接受或入队不会。下一次 turn end 会重新计时。
