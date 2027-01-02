---
name: superagent
description: 一个长驻主对话（chief）替用户推进多条工作线：事项是会话树的一层（`<chief>/<事项>/<序号>`），活一层派出去给 worker 会话干，回来看 `get_trajectory` 与真文件验收之后再对用户开口。chief 可以是一个 Gongga 会话，也可以是别的 harness（例如 minimax-code 的 Bunny）——同一个 skill，两条叫醒的路。要在一条主对话里同时推进几件事、把重活派出去又不想每件事开一个新窗口时读它。
compatibility: 需要 Python 3 与本 home 的 Python 客户端（`$GONGGA_SKILL_LIB` 或 `$GONGGA_HOME/ship/skills/gongga` 里的 `gongga.py`）；内层 chief 还需要 `subagent` 与 `model_pool` 两个 skill 在场。
---

# super agent：一条主对话，一堆事项，一层活

**chief 只做三件事**：把用户的话记成事项、把活派出去、回来看真东西再说话。活是 worker 会话干的——
一个 worker 就是一个普通 Gongga 会话，有自己的 trajectory、上下文与模型，和你是同一台服务端上的邻居。

**没有账本**。你的对话就是账本：用户原话、你派了什么、它回了什么，都在 transcript 里；
`get_trajectory` 读得到旧行、`events` 读得到事件日志、`ls` 读得到花名册。不要另立文档去记「已拍板 / 待办」，
那只是把同一件事写两遍。

## 事项就是会话树的一层

```
<chief>/<事项>/<序号>     例：main/docs/1、main/docs/2、main/fix-ci/1
```

- **chief 的名字**是路径第一段；一个会话当 chief 时它就是 `$GONGGA_SESSION`，外部 chief 自己起个名。
- **事项**是第二段，一个工作主题一个名字（`docs`、`fix-ci`）。同一事项的 worker 依次编号。
- 会话列表的树因此就是你的面板：哪条线有几个 worker、谁还在忙（`ls_session` 的 `status`），一眼看得到。

**一层，不套娃。** worker 不再派 worker：一层转述丢约束（多跳协作的成功率实测是下降的）。
真需要拆，就由你在 chief 这边拆成两个 worker，各自一份自足的 brief。

## 派活：`dispatch`

```python
import superagent
worker = superagent.dispatch(
    chief="main",                 # 你的名字
    item="docs",                  # 事项
    words="<用户的原话，原样贴>",
    acceptance="mbx fmt --check 绿；docs/x.md 里没有 TODO",
    cwd="C:/resource/gongga",     # worker 在哪干活；省略是当前目录
    tier="worker",                # 模型档：flash / pro / sota 由 model_pool 抽
)
```

它做三件事，按顺序：挑一个没人占的号、建会话（`new_session`，配置里带着抽到的模型与 cwd）、
把 brief 用 `send_message` 发过去，然后回答 worker 的名字。

- **`words` 必须原样贴用户的话**，不要改写、不要摘要。worker 是照着它干活的那个，你改一个词就是把约束换掉。
- **`acceptance` 写可观测的东西**：跑哪条命令、看哪个文件、什么算完。写不出验收，说明这件事还没想清。
- brief 里已经点了 `@skill(superagent/worker)`，worker 的第一条消息会把那段规矩带进它的 head；不用你重述。
- **`tier` 按活选**：读代码、跑测试、搬代码是 `flash`，疑难实现与 review 是 `pro`，设计与核心 review 是 `sota`。
  抽签失败会拒绝，不会悄悄退回你的模型。

## 被叫醒：内层 chief 与外部 chief 是同一条事件流的两个方向

**内层 chief**（你自己是一个 Gongga 会话）：`dispatch` 已经替你订阅了 worker 的 `turn_end`
（就是 `subagent` 的那个订阅），它每一轮结束都会有一条 `send_message` 落到你的会话里，正文是它最后的回答。
派完就走，回执会自己找上门；此刻只想等这一轮，就用 `wait` 工具（`wait {time: 600000}`）。
**别在会话里调 `superagent.wait`**——那是外部 chief 的门，在会话里会被拒。

**外部 chief**（别的 harness，例如 minimax-code / Bunny）：它没有 Gongga 会话，所以没有消息落进来。
它走命令行的门，自己拉事件日志：

```bash
gongga-cli '{"name":"dispatch","skill":"superagent","args":{"chief":"bunny","item":"docs","words":"…","cwd":"C:/resource/gongga"}}'
gongga-cli '{"name":"inbox","skill":"superagent","args":{"chief":"bunny"}}'          # 读积压，不阻塞
gongga-cli '{"name":"wait","skill":"superagent","args":{"chief":"bunny","since":<游标>,"time":600000}}'
gongga-cli '{"name":"ls","skill":"superagent","args":{"chief":"bunny"}}'             # 花名册
```

- `inbox` / `wait` 回的都是 `{"since": <新游标>, "events": [{id, session, outcome, answer}, …]}`；
  **把它的 `since` 原样传给下一次调用**，就是你只看见新东西的那个游标（它就是事件日志的行 id）。
- `since` 省略是**从 0 读**（把这条 chief 的历史全捞回来）——第一次用 `inbox` 拿到游标，之后带上游标。
- 没有人会在外部 chief 的对话里说话：**醒来是它自己的事**——它的 harness 调 `wait`，把回来的行喂给模型。
- 外部 chief 没有 `GONGGA_SESSION`，所以 `chief` 这个名字由它自己给（写在它的提示词或插件里），
  并且**它得把游标记住**（它自己的状态里；这是外部 harness 那一侧的事）。

## 验收：它说了不算，你去读

worker 的 `answer` 是它**自己**的总结，不替它的活担保。醒来之后：

1. `get_trajectory --session <worker> --range -20:` 看它走过的路（改了什么、跑了什么、在哪停的）。
2. **看真文件**：它报的路径在不在、`cwd` 在不在它说的那台机器上（`remote://<name>/<abs>` 的路径是另一台机器的）。
3. 不达标就**连回同一个 worker**（`send_message` 给它，说清哪里不对），它记得自己的上下文；不要开新的重做。
4. 达标了，才在 chief 这边对用户说结论。**用户要看的是结论和交付物，不是转录。**

`wait` 里回来的 `outcome` 也看一眼：失败的一轮（`failed`）是 provider 或 harness 的事，服务端的 Monitor 在修，
别自己去重派一遍。

## 什么时候对用户开口

- 有事要他拍板（一个岔路、一个要权限的步骤）；
- 有可交付的结果（通过验收的）；
- 做不成，要说清卡在哪。

其余时候闭嘴：内部返工、中间进度、还没验完的东西，都不该变成一条对用户的汇报。

## 读它、删它

- `ls` 列 chief 下面的会话（谁还在忙、跑在哪个模型与目录）。只吃 chief 与事项，不吃别的。
- worker 的 trajectory 是返工时唯一能读的东西——**不要在收工时顺手 `del_session`**。确认交付、不再需要了再删。
- 删掉一个事项就是删它下面那些会话（`del_session` 按路径前缀走）；没有别的账要清。

## 外部 harness 的接法（以 minimax-code / Bunny 为例）

外部 harness 需要三样东西，别的都不要：

1. **一条跑命令的路**：`gongga-cli '{"name":…,"skill":"superagent","args":{…}}'`（它自带在 PATH 上，
   用 `GONGGA_HOME` / `GONGGA_HTTP` / `GONGGA_KEY` 找服务端；跨机器时加全局旗标 `--home` / `--server`）。
   把 `dispatch` / `inbox` / `wait` / `ls` 四条命令当成四个工具暴露给模型即可（Bunny 里是插件或 bash 工具）。
2. **一个会阻塞的「等」**：`wait` 进程一直挂到有 event 回来才打印一行。Bunny 的并发位长、会话本来就常驻，
   这个调用占的是它自己的一个后台任务，不是 Gongga 的资源。
3. **chief 的名字与游标**：名字由它的提示词给（`bunny`），游标存在它自己的状态里（Bunny 的 bunny-store 正合适）。

它**不需要**的东西：一个 Gongga 会话、一个订阅、一份账本文件。它的对话就是账本，它的 harness 就是叫醒它的人。
