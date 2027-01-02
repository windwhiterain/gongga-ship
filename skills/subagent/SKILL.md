---
name: subagent
description: 把一块独立的工作交给另一个会话并行做——子 agent 不是一个工具，而是一个普通会话：自己的 trajectory、自己的上下文与阈值、自己的 turn。本 skill 的 `new_subagent(config, name)` 一次做完两件必须做的事：在调用者名下起一个撞不上、也不会选中别人的名字（`<父会话>/<名字>`，`new_session` 撞名就拒绝），并替调用者订阅它的 `turn_end`，所以父会话不必轮询。子会话的配置就是调用者自己那一行（`self_config()` 读回来）改几个键——想换模型就换 `model_config`——而不是重打一遍设置。派活用 `send_message`，等它用 `wait {time: …}`（工具，不是一个睡着的 shell）。用户已定好子 agent 配置时，`set_session --config` 把它和一张按角色的 config 表记在会话上，之后只要 `new_configured_subagent(name, role=…)`（那段用法提示是子 skill `subagent/config`）；`roles` 缺失时用 `config`，没有 `config` 时，省略 role 用自身，advisor 用 sota，worker / explorer 用 flash。当你要并行推进两条互不相干的实现、把大块验证/探查丢出去而不涨自己的上下文、或者要一个只读的侦察兵时读这个。
compatibility: 需要 Python 3、本 home 的 Python 客户端（`$GONGGA_SKILL_LIB` 或 `$GONGGA_HOME/ship/skills/gongga` 里的 `gongga.py`，发行包自带 `gongga_types.py` 里的 SPEC 类型），以及一个读得懂 SPEC 嵌套 `SessionConfig` 的服务端
---

# 子 agent

**一个子 agent 就是一个普通会话**：跟你在同一台服务端上，有自己的 trajectory、自己的
上下文与压缩阈值、自己的 turn。turn 的互斥锁是**每个会话一把**（`SessionHandle::gate`），
不是全局，所以两个会话的模型请求是真的同时在路上。

SPEC 把这个 skill 的事写成四步。动手的只有 `new_subagent`：它把前两步做成一条命令，因为
第二步一旦要人记得做，父会话就会退回去轮询。

| 步骤 | 谁做 | 为什么不是随手一条命令 |
| --- | --- | --- |
| 拿到自己的配置 | `self_config()` | 服务端没有"把我的 SessionConfig 给我"这条命令；用发布包的 `gongga.config_of_session` 读服务端发布的行，比抄一张字段表可靠 |
| 在调用者名下建一个会话 | `new_subagent(cfg, name)` | 名字会撞，而 `set_session` 撞名**不报错** |
| 订阅它的 `turn_end` | `new_subagent` 顺手做 | 父会话要的是"它停了叫我"，不是"我每十秒问一次" |
| 派活：`send_message` | 你 | 命令行本来就够 |
| 等它：`wait`（可选） | 你 | 等是回合里的一件事，不是一个睡着的进程 |

## 起一个：`self_config()` → 改几个键 → `new_subagent`

```python
import gongga
import model_pool, subagent

cfg: gongga.SessionConfig = subagent.self_config()      # 我这一行，SPEC 的 SessionConfig
cfg["model_config"] = model_pool.pick_config("flash")   # 便宜活：只换模型那三件
name = subagent.new_subagent(cfg, name="impl")          # -> main/impl
```

**配置是一份 dict，不是一串开关。** 形状由发布包里的 `gongga.SessionConfig` 定义
（`skills/gongga/gongga_types.py`，SPEC `## Server Cmd` 的 `SessionConfig`）：

```
{"model_config": {"model": {"provider": ..., "model": ...},
                  "thinking": ..., "ctx_limit": "70%", "cache_tier": ...,
                  "live_compact": {...}, "prefix_cache_plan": true},
 "workspace": {"cwd": ...},   # 一台机器就写在 cwd 里：remote://<name>/<abs path>
 "dream": false}
```

**别自己抄字段表。** 用 `gongga.SessionConfig` / `gongga.ModelConfig` / `gongga.Workspace`
（`self_config()` 的返回就是这样读出来的），或者用 `self_config()` 再改几个键。
这张表以前在 skill 里手写过一遍，SPEC 删掉 `workspace.remote` 之后它还在写，于是
服务端（`deny_unknown_fields`）直接拒绝了 `new_subagent` 的 config：
`unknown field 'remote', expected 'cwd' or 'worktree'`。

`self_config()` 读的是**服务端发布的 session 行**（`server.sessions`），不是 sqlite 列：
行的形状是服务端的承诺，列名是表自己的事。`self_config(target="...")` 读另一会话的行；
省略 `target` 时读 caller 自己的行。一个会话没声明的项不出现在 dict 里——
缺键就是"用 model 的默认值"，这也是 `model_pool.pick_config` 用 `null` 表示默认的原因。

**`new_subagent(config, name="worker")` 只做两件事**：建会话，然后订阅。名字是
`<父会话>/<name>`（`name` 自己可以是一段，也可以是用 `/` 分开的几段），撞了就 `/2`、`/3`……；
建会话走服务端的 `new_session`（`id` 加一整份
`config` JSON），撞名是**被拒绝**而不是"注进别人的会话"。订阅用 `^turn_end:<名字>$` 两端
锚死，动作是发给你的一条 `send_message`（`persistant true`）。它自己读那一行、自己发
`new_session`、自己订阅：不经过任何别的 skill，所以"子会话是什么"只有一处定义。

在 shell 里，同一件事就是这两条（`config` 是一份 JSON，太长就用 Python 拼）：

```bash
CONFIG='{"model_config":{"model":{"provider":"<provider>","model":"<model>"}}}'
gongga-cli '{"name":"self_config","skill":"subagent","args":{}}'
gongga-cli "{\"name\":\"new_subagent\",\"skill\":\"subagent\",\"args\":{\"config\":$CONFIG,\"name\":\"impl\"}}"
```

skill 调用的拼法是 `skill` 技能的事；这里只写本 skill 的函数名与参数。

stdout 只有一行名字（给 `$(…)` 用）；哪个名字被占了、订阅了几号，都走 stderr。

**这些命令是给你在 shell 里手敲的；skill 自己不走命令行。** 它 `import gongga`（本 home 的
Python 客户端，`gongga.connect()` 自己读 home 的 key 和端口），一次 `call` 拿回一个 `Reply`。
子进程 `gongga-cli` 那条路在 Windows 上根本不成立：PATH 上的 `gongga-cli` 是**客户端**，它
对一条命令的回答是"a command belongs to gongga-cli"。

**名字是路径**，父会话是 `$GONGGA_SESSION`（服务端给每个会话的每个 shell 注入的那个）：

```
<父会话>/<名字>          例：main/impl、main/scan
<父会话>/<名字>/<n>      那个名字已被占：main/impl/2、main/impl/3
<父会话>/<段>/<段>       `name` 自己是几段：main/scan/3、main/scan/3/2
```

`name` 是**调用者下面的一段，或几段 `/` 分隔的路径**：空、只剩 `/`、或中间有空段
（`a//b`）都拒绝——服务端的 `checked_path` 同样拒绝空段。给你的 worker 分层的调用方
（`<chief>/<item>/<n>`）直接把那几段写进 `name`，它们就是会话树里的几层；撞名时补的 `/2`
接在整条路径下面，不改你写的那几段。

从 `main` 起的子 agent 叫 `main/impl`，它自己再起的叫 `main/impl/review`；跨父撞名不可能。
名字就是它在会话列表树里的位置。**没有 `parent` 参数**：能自己指定父会话的调用方，就能把工作
塞进别人的子树里、谎报出身。`new_session` 在同名已存在时**拒绝**这条命令（SPEC：
`new_session` 就是"必须新建的 `set_session`"），所以"选名字"和"占住名字"是一步，不存在
"探测完、创建前"被别人抢走的窗口。

自己用 `set_session` 建的会话也能当子 agent 用，只是没有订阅——那就自己补一条（见下一节）。

## 配置由用户定好时：`subagent/config` → `new_configured_subagent`

用户定好的配置写在那个会话**自己的 `SessionConfig`** 里：字段 `subagent_config`，形状是
`SubagentConfig = {config, roles}`——`config` 是子会话要用的那份 `SessionConfig`，`roles` 是
`advisor` / `worker` / `explorer` 三个可选角色，每个是一份要叠上去的 `SessionConfig`。server 知道
`subagent_config` 这个名字，只因为这个包在 `__init__.py` 的 `SESSION_CONFIG` 里声明了它（值由服务端调用 Python 按 `SubagentConfig` 这个 Python 类型注解检查；里面 `model_config.model` 写 `{provider, model}` 对象）；记配置是操作者的活（sticky，
只影响那么会话）：

```bash
gongga-cli '{"name":"set_session","args":{"id":"main","config":{"subagent_config":{"config":{...},"roles":{"worker":{"model_config":{...}}}}}}}'
```

`roles` 是**封闭对象**：只有 `advisor`、`worker`、`explorer` 这三个可选键，每个的值是一份
`SessionConfig`，写出的顶层键（`model_config`、`workspace`、`dream`、`subagent_config`）**覆盖**
`config`，没写的留在 `config` 那份上；`model_config` 写出来就是那个角色的整张 `model_config`，
里面没写的子项由服务端按新模型重新默认。第四个键会被 Python 类型检查直接拒。角色里的 `config` 自己也
可以再带 `subagent_config`（给孙子辈的）。

给这种会话的用法提示不在这个包里，而是子 skill **`subagent/config`**：
`ls_skill subagent` 会把它列在 `subagent` 下面。记下配置不会再注入任何字——把那一段 prose 交给
`subagent/config`，想让新会话照着做就在消息里用引用点名 `subagent/config`（写法见 `skill` 技能）。

`new_configured_subagent(name="worker", role=None)` 不接受 config 参数。它先读**本会话**的
`SessionConfig.subagent_config`：`roles` 存在时，给了 `role`（`advisor`/`worker`/`explorer` 之一）
就把那一条叠到 `config` 上，再走 `new_subagent(config, name)` 的同一套（挑名字、订阅 `turn_end`、回答名字）。
不是这三个之一、或 `roles` 存在却没写那一个的，会被**拒绝**（拼错一个字就悄悄退回默认 config，是它不肯做的事）。
**整个 `roles` 表缺失时不报错**：有 `config` 就用它；`config` 也缺失时，省略 `role` 复制本会话，
显式 `advisor` 从 `sota` 抽，`worker` / `explorer` 从 `flash` 抽。`name` 和 `new_subagent` 的同一个：
调用者下面的一段或几段 `/` 分隔的路径，撞了照旧在整条路径下面加 `/2`。

```python
name = subagent.new_configured_subagent()                      # 有配置：config 那份；没配置：本会话自己
name = subagent.new_configured_subagent("impl")                # -> <本会话>/impl
name = subagent.new_configured_subagent("impl", role="worker") # roles 缺失：config；无 config：flash
name = subagent.new_configured_subagent("review", role="advisor") # roles 缺失：config；无 config：sota
```

没有可用的 `subagent_config.config` 时，省略 `role` 就复制本会话自己的配置；显式 `advisor` 从 model
pool 的 `sota` 档抽一个，显式 `worker` / `explorer` 从 `flash` 档抽一个。抽签失败就是拒绝，不会悄悄
退回父会话模型。这条路的用处是**少注入**：用户已经把子 agent 的配置定下来时，父会话只需要读一段
关于 `new_configured_subagent` 用法的 prose（就是 `subagent/config`），而不必读整篇 skill、也不必
自己挑 `model_config`。

## 它每一轮结束，你会收到一条消息

`new_subagent` 替你发的就是这一条：

```bash
$G '{"name":"subscribe","args":{"pattern":"^turn_end:main/impl$","persistant":"true","cmds":[{"name":"send_message","args":{"session":"main","message":"main/impl finished its turn ({event.outcome}, {event.steps} step(s), {event.elapsed_ms}ms):\n\n{event.answer}"}}]}}'
```

**订阅只做 SPEC 写的那一件事：匹配了就按顺序执行行里带的命令。** 服务端自己不替你说话，
"通知"是你的 `send_message` 寄出来的；它落到你的 trajectory 里就是一条普通的 user 消息：

```
main/impl finished its turn (done, 14 step(s), 182031ms):

<它这一轮最后说的话>
```

**答案是服务端替你填的，不是子会话自己发的。** 参数在 `subscribe` 那一刻就定死了，但字符串参数
可以点名匹配到的那个事件的字段：`{event.answer}`、`{event.outcome}`、`{event.session}`，服务端
在跑命令之前把它们换成值——日志行的 payload 平铺在同一层，所以是 `{event.answer}` 而不是
`{event.payload.answer}`。写错的字段名不是发一条字面文本，而是让这次匹配拒绝执行，并报出事件
到底有哪些字段。答案是整段的：`turn_end` 存的是全量，没有截断。

**它替它说的话担保，不替它的活担保。** 那条消息是它自己的总结，可能漏、可能夸大、可能只说
了它做的那一半。要核对，读 trajectory：`get_trajectory --session main/impl`（见下）。模式两端锚死
（`^…$`），所以 `main/impl` 不会听见 `main/impl/2` 的回合——那正是 `new_subagent` 替你拼的东西。

**动作直接走命令层，不起 shell。** 订阅匹配时服务端在自己的命令层里跑这个动作，所以没有
`--bash`、没有 named shell、也没有 `GONGGA_EVENT_*` 环境变量——那些都是旧机制，已经退役。
动作能调的就是这个会话能调的命令，越不过命令层；它跑在服务端里，不依赖哪台机器上有没有
`gongga-cli`。

**动作也会失败，那时它不响。** 命令层跑这个动作，失败（比如 `send_message` 被拒）只留下
一条 `kind=subscription` 的日志行：`ok=false`、原因，以及 `ran`——这一串跑完了几条（`cmds` 是序列不是批处理：
第一条被拒，后面的就不跑）。查它：

```bash
$G '{"name":"events","args":{"kind":"subscription","session":"'"$GONGGA_SESSION"'","since":"<派活前的 last_id>"}}'
```

正在停的服务端是例外：`cancel` 会等回调跑完，那时寄出的 `send_message` 变成一条 pending 行，
下次启动照常投给你。

它是**通知，不是结果**：它停了，不等于它说的话已经在你手里。要读，用 `get_trajectory`。

`--persistant true` 是"以后每一轮都告诉我"；不给就只有下一轮。订阅挂在**订阅者的名字**上：
`del_session` 删掉的如果是子会话，走的是子会话自己名下的订阅，你那条还在（它挂在你的名字
上）——而名字不会被重用，所以它不会再响，只有有人手写同一个名字建会话时才会。

## 派活：`send_message`

```bash
$G '{"name":"send_message","args":{"session":"'"$name"'","message":"实现 @file(<path>) 里的第一步。约定见 @skill(<name>)。
验收：cargo test -p gongga-server 绿。不要动 docs/。"}}'
```

brief 里有引号、反引号、多行，所以用 heredoc，不要单引号。`send_message` 在**回合被接收时
就返回**，不等回合跑完：它忙的时候拿到的是排队的一条消息，下一个 step 边界读到；
空闲时这一条直接把回合拉起来。

## 等它：`wait`（可选）

派完就接着干别的，那条通知会自己找上门。如果你这一刻**只想等这一轮**，用 `wait` 工具：

```
wait {time: 600000}
```

任何东西落到本会话它都返回（channel 结束的通知、订阅命中寄来的消息、人来消息），并且**什么都不消费**：
消息仍然在下一个 step 边界按原路进 trajectory。超时不是错误，只是"还没到"。

**它会不会等空？不会，因为通知是回执。** `new_subagent` 在派活**之前**订阅并把回调装上，所以每一轮
`turn_end` 都必然给你寄一条：你忙，它作为一条排队的 inject 打断你正在等的 `wait`（实测：父会话
在 `wait` 里，子会话 20 ms 跑完，工具当时就回 `1 row(s) arrived … (a subscribe match)`）；
你闲，它就是把你叫起来的那条 user 消息。代价是这条回执要过一次命令层 dispatch（服务端里跑一次 send_message），不是直接写一行。所以"它早就结束了"不是 `wait` 能漏掉的事。

**但回执已经在你眼前时不要 `wait`。** `wait` 等的是"下一件"，不是"上一件"：那条通知如果已经
是这一轮的输入（它把你叫起来的，或上一步边界已经投递的），`wait` 里什么都等不到，只会坐满
超时——实测 2.5 s 的 `wait` 正是这样坐满的，而回执就在同一段上下文里。看一眼再等：它已经
说过 `turn_end`，就去 `get_trajectory` 读结果。

会等空的只有一种**写法**：订阅挂在事件之后。手写 `set_session` 建的会话没有订阅，事后补一条
`subscribe` 也只覆盖补上之后的回合（`--persistant false` 更只覆盖一轮）；那一条 `turn_end`
没有回执，`wait` 就只会坐到超时。自己搭的子会话要么补订阅、要么别 `wait`，直接看状态：

```bash
$G '{"name":"ls_session","args":{"path":"'"$name"'"}}'                            # status 是 Idle 就已经结束
$G '{"name":"events","args":{"kind":"turn_end","session":"'"$name"'","since":"<日志里上一行的 id>"}}'
```

**shell 里没有阻塞的等了。** 原先的 `wait --kind turn_end` 已经退役：一个睡在 socket 上的
进程既不进 trajectory，也不会随回合取消。脚本想知道一轮什么时候结束就去问日志——
`events --kind turn_end --session <name> --since <id>`，那些记录 `payload` 里的 `answer` 正是上面通知里那段正文。

## 读它：`get_trajectory`

```bash
$G '{"name":"get_trajectory","args":{"session":"'"$name"'","range":"-20:"}}'     # 它最后 20 行（负数是倒数，闭区间）
$G '{"name":"ls_session","args":{"path":"'"$name"'"}}'                            # 它还忙不忙：status 在会话行里
$G '{"name":"interrupt_session","args":{"id":"'"$name"'"}}'              # 别干了，丢掉这一轮
$G '{"name":"del_session","args":{"id":"'"$name"'"}}'                    # 收尾：trajectory、它名下的 channel 一起走
```

`status` 在 `ls_session` 的会话行里，所以"它还忙不忙"不必查库。想一次看所有子会话
（只读打开，服务端在跑时也安全）：

```bash
uv run --no-project python - <<'EOF'
import os, sqlite3
home = os.environ.get("GONGGA_HOME") or "~/.gongga"
db = sqlite3.connect(f"file:{os.path.join(os.path.expanduser(home), 'gongga.db')}?mode=ro", uri=True)
for name, status, tokens in db.execute("select name,status,context_tokens from sessions order by name"):
    print(f"{status:8} {tokens:>8}  {name}")
EOF
```


## 模型：档是派的活决定的

**子会话的模型就是 `model_config` 里那个 `model`**，它从哪里来由你决定：`self_config()` 给的是
你自己的模型，想让便宜活落到便宜档，就把 `model_config` 换成 model_pool 抽的那一份。

`model_pool pick_config` 输出的正是 SPEC 的 `ModelConfig`：档内按各 provider 当前额度抽一个
这台机器真能跑、真有额度的模型，另外三个字段是 `null`（SPEC 的 `provider_default()`）——
换模型时思考档、上下文预算、缓存档本来就该重新默认，所以它不替你编。`pick` 是同一次抽签的
另一种印法，输出 `<provider>/<model id>`：

```bash
gongga-cli '{"name":"pick_config","skill":"model_pool","args":{"tier":"flash"}}'
gongga-cli '{"name":"pick","skill":"model_pool","args":{"tier":"flash"}}'   # deepseek-official/deepseek-flash
```

```python
cfg["model_config"] = model_pool.pick_config("flash")   # 便宜活：读文件、跑测试、搬代码
cfg["model_config"] = model_pool.pick_config("pro")     # 要判断：疑难实现、review 别人的改动
cfg["model_config"] = model_pool.pick_config("sota")    # 一次错就全错：设计、核心 review
```

**档是派的活决定的，不是抽出来的**；`flash` 是价格档不是能力档。档内抽到哪个由额度决定，
所以两条并行的子 agent 一般落在两个不同的 provider 上，正好不互相抢配额。它死在额度上时
（trajectory 里一行 403/429）：`skill: model_pool` 的 `mark <provider>/<model>` 挡一会儿
再抽，不要自己编一个模型名。

不动 `model_config` 时它跑**你**的模型，不是服务端的默认模型。服务端的默认模型
（`DEFAULT_SESSION_MODEL`，这台机器是 `deepseek-official/deepseek-flash`）只在你
`set_session` 一个什么都不新说的会话时才用得上；配置里的 `[model]` 是服务端自己想事情用的，
永远不是任何会话的模型。

**建好之后再换模型**有两条等价的路：`set_session --model <provider>/<model>`（sticky，之后
这个会话的 `set_session` 自动带上），或者只给一份带 `model_config` 的 `--config`——它的
trajectory 还在，下一轮就换过去了。

## brief 是它的第一句话：引用写进去

`send_message --session <name> <brief>` 的 brief 就是子 agent 的**第一条** user 消息，而它的 index 就是**那一次**写下的：
brief 里写的 `@file(...)` / `@skill(...)` 的正文进系统提示的 index，一次付费，之后每一轮都是命中；
消息里 `@file(...)` 保持字面，`@skill(...)` 留成带路径的指针。

**head 只写一次**（`prompt_in_force`：有行就再也不渲染），所以 index 里永远只有 brief 点名
的那些。之后的消息再写引用**不会**补进 index：`@file(...)` 就只是一个路径字面，
`@skill(<名字>)` 被就地换成 `@skill(<名字>) (<它 SKILL.md 的路径>)`，正文没有进去——它得
自己去读。实测（`agent::index_of` 只在那一次跑）：

```
probe 的第一条 = "Start here with @file(<path>) please."
  -> prompt row rooted = ['@file(<path>)']，index 里有那份正文
probe 的后一条 = "Now also look at @file(<other path>) and @skill(<name>), then stop."
  -> 存下的行：@file(<other path>) 原样；@skill(<name>) (…\SKILL.md)
  -> 同一轮请求的 instructions 里没有那份正文
```

所以：**要它读什么，在 brief 里一次写完。** 写成路径（`<path>`）或者让它自己 `cat`，
那份正文就躺在 trajectory 中间，每一轮都跟着前缀一起重发——这就是 brief 比"到时候再说"便宜
的全部原因。拼写规则与写错的后果见 `prefix-cache` 技能。

两条最容易踩的：

- **括号写全。** `@file(<path>)` 对；`@file: <path>` 和
  `@file(<path>`（漏了右括号）都不认——它们只是一段文字。括号里的路径有空格、
  有括号都没关系，解析器按配对读。
- **读不出来的引用不报错**：消息照发，index 里没有它，日志里没有一行。写错时唯一的信号是
  "模型还是自己去读了那个文件"。

## 规矩

1. **brief 必须自足。** 它看不到你的 trajectory，只有你发的那条消息和它自己的 cwd：要它做
   什么、验收标准、不许动什么，都写进去。把引用写进去是同一件事的省钱版本：不是把文件内容
   贴进 brief，而是让 index 替你贴。
2. **一份工作树只有一个写者。** 两个会话同时改同一份文件会互相覆盖：给它 `git worktree add`
   一份自己的，或者让它只读。名字也一样：**不要手写会话名**，用 `new_subagent`——它挑名字、
   撞了就试下一个，而手写的 `set_session` 撞名不报错，会把你的 brief 注进别人的会话。
3. **它的上下文记在它自己账上。** 父会话不会因为它干活而变大，这就是它的价值：一个会话承载
   全部工作时，上下文会一路涨到阈值以上几倍。反过来，它收到 `Context notice` 时也要尽快交接（handoff），先整理好材料再交，和你没有区别。
4. **通知带着它最后说的话，不替它担保。** 那条 `send_message` 的正文是它这一轮的
   `{event.answer}`——它自己的总结，不是验收结论。
   它说了什么、改了什么、走了哪条路，都要 `get_trajectory` 读 trajectory 才知道；别把"回合结束"
   当成"活干对了"。
5. **它和你抢同一个 provider 配额。** 并发越多，单个请求越慢；开到你自己读得过来的数量，
   并用 model_pool 把它们摊到不同 provider 上。
6. **它先留着，删不删你说了算。** 子 agent 的 trajectory 是**返工时唯一能读的东西**：活没干好，
   你要读它走过的路、把它叫醒重做，或者换个角色再来一遍，都靠这份 trajectory。所以**不要在
   收工时顺手 `del_session`**——它连 trajectory 和它名下的 channel 一起删，删了就没了。
   什么时候删由你决定：确认交付、不再需要它了，再删。
   删掉的如果是 `main/impl`，它名下的会话 `main/impl/review` 不会跟着走——它们按名字挂着，
   树只要还有一层在就仍然画得出来——但 `main/impl` 名下的**订阅**会跟着走，所以 `review`
   之后没人再听见。
7. **它是普通会话，不是过程。** 不用新进程、新服务端、新 home 或新端口；`set_session`、
   `interrupt_session`、`del_session`、`set_render_session` 对它都和对你自己一样。
