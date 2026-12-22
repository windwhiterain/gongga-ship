---
name: dreamer
description: 收到 keepalive notice 后按 context 决定——context 长就用 `@skill(handoff)` 并显式传 `continue = false`，避免缓存冷后下次重读整份 context；context 不多或有重要未完成工作，就用 `mute_keep_alive()` 静音后继续。`dream()` 只用于让一次性副本整理文档。这个包的函数是 `dream()` 与 `mute_keep_alive()`，均无需参数。
---

# Keepalive 是一个决定，不是一个命令

服务端在缓存将冷时只问一次。不要忽略它：context 长就交接，context 不多或有重要未完成工作就静音后继续。这个包提供 `dream()` 与 `mute_keep_alive()`，交接用 `@skill(handoff)`。

| 决定 | 做的事 |
| --- | --- |
| `dream()` | `clone_session` 以 `dream_of=true` 复制当前会话到 `<session>/dream`，名字被占用时依次取 `<session>/dream/2`、`/3`……（与 subagent 相同的副本命名规则），静音当前会话的 keepalive，再把 dream notice 发给副本、启动它的 turn |
| `@skill(handoff)` | context 长时使用；显式传 `continue = false`，不启动续接 turn，避免缓存冷后下次重读整份 context |
| `mute_keep_alive()` | context 不多或有重要未完成工作时使用；静音当前会话的 keepalive，然后继续当前工作 |

`dream()` 与 `mute_keep_alive()` 两个函数都在当前会话的 shell 里运行：会话名取自 `GONGGA_SESSION`，命令走 `GONGGA_CLI`。不用写数据库——工具调用和它的结果之间多一行，provider 就收不到合法的 trajectory。

## 什么时候用哪个

- 想让缓存继续热、同时把 `.agents/notes/` 与 `docs/notes/` 的文档合并去重：用 `dream()`。副本拿走当前 prefix；**不要让它自己调用 `del_session`**——那样会在自己的 turn 里等自己的 gate，120 秒后超时。带 `dream_of=true` 的副本由服务端在 turn 真正结束时清理。
- context 已经很长：不要调用本包，改调 `@skill(handoff)`，并显式传 `continue = false`。缓存一旦转冷，下次请求会重新读取并付费整份 context。
- context 不多，或有重要且未完成的工作必须留在这条 trajectory：用 `mute_keep_alive()`，然后继续当前工作；不要什么都不做。
- 接下来很长一段时间都不需要心跳提醒：用 `mute_keep_alive()`。

静音只管计时器。任何真正注入到这个会话上下文的消息（包括排队后在 step boundary 注入的 subagent 通知）都会解除静音；仅仅接受或入队不会。下一次 turn end 会重新计时。
