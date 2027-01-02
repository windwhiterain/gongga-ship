---
name: superagent
description: 一个长驻主对话（chief）替用户推进多条工作线：事项是会话树的一层（`<chief>/<事项>/<序号>`），活一层派出去给 worker 会话干，回来看 `get_trajectory` 与真文件验收之后再对用户开口。要在一条主对话里同时推进几件事、把重活派出去又不想每件事开一个新窗口时读它。外部 harness（minimax-code 等）当 chief 用社区那个同名的 `superagent` skill。
compatibility: 需要 Python 3 与本 home 的 Python 客户端（`$GONGGA_SKILL_LIB` 或 `$GONGGA_HOME/ship/skills/gongga` 里的 `gongga.py`）；还需要 `subagent` 与 `model_pool` 两个 skill 在场。
---

# super agent：一条主对话，一堆事项，一层活

**chief 只做三件事**：把用户的话记成事项、把活派出去、回来看真东西再说话。活是 worker 会话干的——
一个 worker 就是一个普通 Gongga 会话，有自己的 trajectory、上下文与模型，和你是同一台服务端上的邻居。

**没有账本**。你的对话就是账本：用户原话、你派了什么、它回了什么，都在 transcript 里；
「已拍板 / 待办」，那只是把同一件事写两遍。

## 事项就是会话树的一层

```
<chief>/<事项>/<序号>     例：main/docs/1、main/docs/2、main/fix-ci/1
```

- **chief 的名字**是路径第一段，就是你自己的会话名（`$GONGGA_SESSION`）。
- **事项**是第二段，一个工作主题一个名字（`docs`、`fix-ci`）。同一事项的 worker 依次编号。
- 会话列表的树因此就是你的面板：哪条线有几个 worker、谁还在忙（`ls_session` 的 `status`），一眼看得到。

**一层，不套娃。** worker 不再派 worker：一层转述丢约束。真需要拆，就由你在 chief 这边拆成两个 worker。

## 派活：`dispatch`

```python
import superagent
worker = superagent.dispatch(
    chief="main",                 # 你自己的会话名
    item="docs",                  # 事项
    words="<用户的原话，原样贴>",
    acceptance="cargo fmt --check 绿；docs/x.md 里没有 TODO",
    cwd="C:/resource/gongga",     # worker 在哪干活；省略是当前目录
    tier="worker",                # 模型档：flash / pro / sota 由 model_pool 抽
)
```

它做三件事，按顺序：挑一个没人占的号、建会话（走 `subagent.new_subagent`——建会话与订阅是它一件事）、
把 brief 用 `send_message` 发过去，然后回答 worker 的名字。

- **`words` 必须原样贴用户的话**，不要改写、不要摘要。worker 是照着它干活的那个，你改一个词就是把约束换掉。
- **`acceptance` 写可观测的东西**：跑哪条命令、看哪个文件、什么算完。写不出验收，说明这件事还没想清。
- brief 里已经点了 `@skill(superagent/worker)`，worker 的第一条消息会把那段规矩带进它的 head。
- **`tier` 按活选**：读代码、跑测试、搬代码是 `flash`，疑难实现与 review 是 `pro`，设计与核心 review 是 `sota`。
- 只有 chief 自己能调：`chief` 不是 `$GONGGA_SESSION` 时它拒绝（worker 的 `turn_end` 要落到它这里，别处收不到）。

## 被叫醒

`dispatch` 已经替你订阅了 worker 的 `turn_end`（就是 `subagent` 的那个订阅）：它每一轮结束都会有一条
`send_message` 落到你的会话里，正文是它最后的回答。派完就走，回执会自己找上门；
此刻只想等这一轮，就用 `wait` 工具（`wait {time: 600000}`）。

## 验收：它说了不算，你去读

worker 的 `answer` 是它**自己**的总结，不替它的活担保。醒来之后：

1. `get_trajectory --session <worker> --range -20:` 看它走过的路（改了什么、跑了什么、在哪停的）。
2. **看真文件**：它报的路径在不在、`cwd` 在不在它说的那台机器上（`remote://<name>/<abs>` 的路径是另一台机器的）。
3. 不达标就**连回同一个 worker**（`send_message` 给它，说清哪里不对），它记得自己的上下文；不要开新的重做。
4. 达标了，才在 chief 这边对用户说结论。**用户要看的是结论和交付物，不是转录。**

回来的 `outcome` 也看一眼：失败的一轮（`failed`）是 provider 或 harness 的事，服务端的 Monitor 在修，别自己重派。

## 什么时候对用户开口

- 有事要他拍板（一个岔路、一个要权限的步骤）；
- 有可交付的结果（通过验收的）；
- 做不成，要说清卡在哪。

其余时候闭嘴：内部返工、中间进度、还没验完的东西，都不该变成一条对用户的汇报。

## 读它、删它

- `ls` 列 chief 下面的会话（谁还在忙、跑在哪个模型与目录）。只吃 chief 与事项。
- worker 的 trajectory 是返工时唯一能读的东西——**不要在收工时顺手 `del_session`**。确认交付、不再需要了再删。
- 删掉一个事项就是删它下面那些会话（`del_session` 按路径前缀走）；没有别的账要清。
