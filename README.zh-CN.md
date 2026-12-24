# agentcheckup

> 在 agent 出错之前，先给它的环境做个体检。

[English](README.md) | 简体中文

**所有 MCP 工具都只看一个 server。没有一个回答「同时装五个会发生什么」。**

```console
$ agentcheckup

agentcheckup 0.4.0  |  3 server(s)  |  4 tool(s)  |  ~442 tokens per request

  Grade C    Score  79/100   1 error  2 warning  1 info

  CONFLICTS (1)
    AGT201  Tool name 'read_file' is exposed by both 'files' and 'git'.
            [files/read_file <-> git/read_file]
            fix: 硬冲突：客户端只保留一个，另一个永远调不到。改名，或用网关加前缀。

  RISKS (2)
    AGT101  Server 'github' runs unpinned npx package '@modelcontextprotocol/server-github'.
    AGT107  Server 'github' stores credential(s) inline: GITHUB_PERSONAL_ACCESS_TOKEN.

  NUDGES (1 across 1 rule(s), no score impact)
    AGT105  Server did not return a tool list  (1)
            github
```

## 没人在测的三个问题

两个 server 互相看不见，但你的模型看得见。它拿到的是五个 server 摊平后的
47 个工具，只能靠描述相似度选——它没有任何办法知道 `files.read_file` 和
`git.read_file` 是两回事。

**1. 硬冲突。** 两个 server 暴露同名工具，客户端只保留一个，另一个静默不可达。
你花一下午 debug「为什么读不到文件」，答案是「它调的是另一个」。

**2. 软冲突。** `github.search` 和 `docs.search` 描述重叠 70%。选择变成抛硬币，
表现和模型不稳定一模一样。但问题不在模型，在你的清单。

**3. 上下文税。** agent 在**每一次**请求里都为完整工具清单付费。47 个工具、
每个 200 字描述，用户还没开口就已经几千 token。没人做预算，因为没人测量。

`agentcheckup` 用一条命令把这三件事都量出来。

## 查什么

| 层 | 回答什么问题 | 规则 |
|---|---|---|
| **冲突** | 我的 agent 会不会选错工具？ | AGT201–AGT203 |
| **风险** | 我的配置安全吗？ | AGT001–AGT107 |
| **预算** | 每次请求要为清单付多少 token？ | 每次运行都报 |

共 36 条规则，完整说明见 [docs/rules.md](docs/rules.md)。

## 安装

```bash
pip install agentcheckup
```

需要 Python 3.10+。**零运行时依赖**——不依赖 SDK、不需要 tokenizer、不做 embedding。
没有遥测、不上传任何数据；唯一的外部请求是对你配置中声明的远程 `url` 发起的
MCP `initialize` / `tools/list` 自省（`--no-spawn` 可完全跳过）。

## 用法

### 一条命令，不带参数

```bash
agentcheckup
```

自动找到你的配置：Claude Desktop、Claude Code（含 per-project 的 `mcpServers`）、
Cursor、Windsurf、Cline，以及项目内的 `.mcp.json` / `.cursor/mcp.json` /
`.vscode/mcp.json`，逐个拉起 server、收集工具、出报告。

启动失败的 server 报 `AGT105` 后跳过，**不会中断整次体检**。一个坏 server 不该
挡住另外四个的审计。

### 常用参数

```bash
agentcheckup --no-spawn          # 只看配置，不启动进程
agentcheckup --config path.json  # 补一个没被发现的配置
agentcheckup --no-discover       # 只审计 --config 传入的
agentcheckup --format json       # 给程序读
agentcheckup --fail-on warning   # CI 门禁
agentcheckup --max-soft-pairs 200000  # 提高软冲突打分预算（0 表示只关软冲突）
agentcheckup --require-complete  # 严格 CI：工具或冲突分析不完整时退出码为 1
```

### 单个 server

```bash
agentcheckup scan tools.json                    # 各种 JSON 形状都吃
agentcheckup scan --cmd "python my_server.py"   # 实机握手
agentcheckup scan --url https://example.com/mcp # 远程 Streamable HTTP 握手
agentcheckup config ~/.claude.json              # 只跑配置规则
agentcheckup rules                              # 列出全部规则
```

### 接入 CI

```yaml
- name: Diagnose agent setup
  run: |
    pip install agentcheckup
    agentcheckup --no-spawn --fail-on warning
```

退出码：`0` 干净，`1` 有达到阈值的发现，`2` 用法/加载错误。

## 冲突是怎么判的

不用 embedding、不用模型、不联网——因为一个需要 200MB wheel 的 linter，就是一个
在飞机上跑不起来的 linter。

每一对跨 server 的工具按两个信号打分：

- **名字重叠**：归一化后的 token Jaccard（`read_files` ≡ `read_file`）
- **描述重叠**：去停用词、粗词干化之后的 token Jaccard

中文按**字符二元组**切分（`读取文件` → `读取`、`取文`、`文件`），没有引入分词器——
分词器就是依赖。这比真正的分词粗，但没有它的时候中文描述会得到空集合，
两个中文工具根本无法比较。

软冲突（`AGT203`）判定条件：名字**至少共享一个归一化词元**，且满足「描述重叠 ≥ 65%」
或「加权分 `0.45*name + 0.55*desc` ≥ 0.55」之一。这个共享检查就是字面的「有共同词元」，
不是语法上的中心名词提取——`read_file` 和 `write_file` 也共享 `file`，所以还要看描述重叠。

跨客户端与归一化的边界（0.11.0 起明确）：

- `AGT203` 只在**同一个已知客户端内**打分（任一客户端未知时保守保留检测）。
  Cursor 和 Codex 各自加载自己的配置，两个已知不同客户端之间的软重叠不产生 `AGT203`。
- 同名但在两个已知不同客户端出现：仍是 `AGT204`（info），不升级为 `AGT201`。
- `AGT202` 要求**非空**归一化签名相同且原名不同：`a`/`b`、`1`/`2`、`_`/`-` 这类
  归一化为空的特征不再互相碰撞；中文单字（如 `中` 与 `文`）保留单字 token，正常工作。
- 原名完全相同的 pair 只归 `AGT201` 管，即使 `AGT201` 组达到 200 条上限被截断，
  也不会改头换面以 `AGT202` 或 `AGT203` 重新出现。
- **同一物理 server 被多个客户端声明**（第二轮审查修复）：启动身份完全相同的条目
  只探测一次，但保留**全部**客户端归属（`ServerConfig.clients` / `ToolRef.clients`）。
  是否冲突按客户端集合**是否有交集**判定：`shared` 属于 Codex+Cursor、`extra` 只属于
  Cursor 时，二者在 Cursor 内真实相遇 → `AGT201`（error）；只有集合完全不相交才是
  `AGT204`（info）。未知客户端保持保守语义，物理 server 不会与自己冲突，且结论与
  配置读取顺序无关（全部排列 + 多 `PYTHONHASHSEED` 子进程验证）。作用域遮蔽先按客户端
  解析、再做物理合并，`AGT205` 提示不会丢失。启动身份精确比较（`args`、`url` **不再**
  统一小写），并纳入 `cwd`（新增支持）与 `env_vars`；env/header 的值只在进程内比较，
  绝不输出。

这是启发式，文档里写明了。`AGT203` 是「可能导致选择歧义」的风险提示，不是对模型行为的预测。

### 服务器覆盖率 ≠ 冲突分析完成度 ≠ 配置读取完整性（0.11.0+）

四件事独立呈现：配置**文件**是否读成功（`configs_requested` / `configs_loaded` /
`configs_failed` / `config_diagnostics`）、工具清单是否拉到（`coverage`）、冲突算法
是否在资源预算内跑完（`conflict_analysis`）、基线过滤掉了哪些发现（`suppressed`，
baseline 只按指纹过滤 Finding，**不会隐藏截断、未检查状态或配置读取失败**）。

配置读取失败有明确分类：`ok`、`empty`（合法空配置，不算失败）、`not_found`、
`permission_denied`、`encoding_error`、`invalid_json`、`invalid_toml`、`invalid_root`、
`invalid_server_block`（MCP 块不是对象，如 `"mcpServers": []` / `"oops"` / `null`）、
`invalid_server_entry`（Server 声明不是对象，如 `"bad": "oops"`）、
`invalid_field_type`（受支持字段类型错误，如 `command: []` / `url: {}`）、
`tomllib_unavailable`（Python 3.10 无 `tomllib`）、`read_error`。结构校验覆盖项目实际
读取的 `mcpServers` / `servers` / `mcp_servers` / `context_servers`、`mcp.servers`、
`mcp.mcpServers`、匹配当前 cwd 的 `projects.<cwd>.mcpServers` 与 Codex TOML；字段包括
`command`、`url`、`serverUrl`、`args`、`env`、`headers`、`env_vars`、`cwd`、`transport`、
`type`、`startup_timeout_sec`。同一文件里正常与错误声明混合时，正常 Server 仍会被检查，
但该文件记为失败，错误声明不会进入 launch identity / 进程启动；诊断只给出 Server 名、
字段名与预期/实际类型，绝不输出原始值。诊断信息绝不引用文件内容、凭据、env 值或授权
Header；自动发现时本来就不存在的候选路径不会被误报为损坏。正常配置仍会继续检查，
但报告不会把不完整检查说成全部成功：

```console
coverage: 1/1 server(s) inspected (100%), 0 unverified
configs: 1/2 config(s) loaded (1 failed)
config errors (not hidden by baseline):
    invalid_json: explicit (…/b.json) — config is not valid JSON (line 1, column 2)
  Grade A (provisional)   Score  90/100   2 info
  Result: INCOMPLETE — limited coverage or partial analysis; …
```

**不完整结果不会再说 `Ship it`**（第二轮审查修复）：只有「配置全部读成功 + 服务器
全部验证 + 工具清单未截断 + 冲突分析 complete + 基线没有隐藏任何发现」时才输出
`No findings. Ship it.`。其余情况等级标注 `(provisional)` 并给出 `Result: INCOMPLETE`
与原因；单 server 的 `not_applicable`、基线过滤后无新增也各有专门措辞。未执行的检查
不会被当成用户配置错误扣分。JSON 新增 `analysis_complete` / `provisional` /
`completeness_reasons` 与四个配置字段，SARIF 对应 `analysisComplete` / `provisional` /
`configsRequested` / `configsLoaded` / `configsFailed` / `configDiagnostics`，
自动化可直接据此判定完整性。

**当所有服务器都可达、但冲突分析是 partial 时**（20 台合成 server、800 个重叠工具、
默认预算下的真实输出）：

```console
coverage: 20/20 server(s) inspected (100%), 0 unverified
conflict analysis: partial
soft comparisons: 60,000 / 60,000
note: additional tool overlaps may not have been evaluated (soft comparison budget reached).
```

服务器覆盖率是 100%，但软比较预算用尽了，`conflict_analysis.status` 就是 `partial`。
不知道剩余候选总数时，报告不会编造百分比。

资源与输出上限规则：

- `--max-soft-pairs N`（Python 侧 `max_pairs`）限制的是**实际软相似度打分次数**，
  跨客户端、同 server、以及已被 `AGT201`/`AGT202`/作用域规则覆盖的 pair 不消耗它。
  `N=0` 关闭软冲突打分但保留精确/归一化冲突；负数在 Python 抛 `ValueError`、CLI 报退出码 2。
  另有**工作量预算** `max(8 * max_pairs, 4096)`，同时约束「展开的目标 bucket 数」
  （`soft_bucket_visits`）与「内层 pair 位置访问数」（`soft_candidate_visits`，含被去重/
  过滤跳过者），因此也约束 `seen` 内存（`soft_unique_candidates`）。触发时标
  `soft_truncation_reason="work_budget"`；打分预算用尽则是 `"scoring_budget"`，
  两者在报告里分开呈现，不会把「没打分」和「没找完」混为一谈。
- **候选生成按客户端兼容性建索引**（第二轮审查修复）：已知客户端只访问自己的 server
  bucket 加未知归属 bucket，互不相交的客户端之间**零** bucket/pair 扫描。审查场景
  （共享词元、每个工具各属一个不同客户端，`--max-soft-pairs 1`）实测：500 工具
  0.0098s → 0.0026s，4,000 0.502s → 0.029s，8,000 2.094s → 0.063s，打分 0 次、
  bucket/candidate 访问 0 次，且 `status: complete`（确实没有可比较的 pair，不是被截断）。
  归一化同名阶段改为按 server 切片结构化迭代，不再在同 server pair 上空转二次循环。
  其余场景 findings 数量与规则分布**逐格一致**（未丢弃有效候选）；代价是额外索引带来
  约 10–35% 时间与约 30% 追踪内存开销，已如实记录。
- 每组输出上限 `MAX_PER_GROUP = 200` 按**每个冲突组、每种规则**独立计算：`AGT204`（info）
  不会挤掉 `AGT201`（error），一个超大组也不会让后面的组只报 1 条。恰好 200 条且后面
  没有更多候选时不误报截断。
- `conflict_analysis.status` 取值：`complete` / `partial` / `disabled`（`--no-spawn`
  或 `max_pairs=0`）/ `not_applicable`（不足 2 台 server 返回工具）。JSON 新增
  `conflict_analysis` 字段，SARIF 放在 `runs[0].properties.conflictAnalysis`，
  不伪造漏洞条目；分数与默认退出码语义不变。
- `--require-complete`（默认关闭）要求严格完整：只要**有配置文件读失败**、有 server
  未验证/部分读取，或冲突分析为 `partial`/`disabled`，退出码为 **1**（复用现有
  `EXIT_FINDINGS`）。它**不受 `--fail-on never` 影响**：`--fail-on` 管的是发现严重级别，
  `--require-complete` 管的是审计有没有做完。普通模式下配置读取失败也是非零退出，
  除非显式 `--fail-on never`。与 `--no-spawn` / `--dry-run` 同用属于参数冲突，退出码 **2**。
  在 GitHub Action 里可通过 `args: "--require-complete"` 传入，Action 原有 inputs/outputs 不变。
- **确定性**：输入工具集合与预算相同时，打乱输入顺序或更换 `PYTHONHASHSEED` 都得到
  相同的规则、冲突对方向与顺序（已用多哈希种子子进程测试验证）。输入工具或预算不同，
  结果当然可能不同。
- **基线迁移提醒**：`Finding.fingerprint` 公式未变，`version: 1` 文件格式跨版本可读
  （已用 0.10.0 / 0.10.2 / 0.11.0-round1 写出的基线在本版读取验证）。非冲突规则
  （工具规则、配置规则、`AGT004`、`AGT105`、`AGT205`）与 `AGT201` 指纹**完全不变**；
  只有 `AGT202`/`AGT204`（冲突对方向统一为规范顺序）与 `AGT203`（文案不再声称随机选择）
  在 0.11.0 变过一次，本轮之后保持稳定，且相同语义的不同输入顺序不会再改变指纹。
  迁移是显式手动的：升级后先跑一次 `--baseline`，变化的条目会作为**新发现**出现
  （安全方向，不会悄悄隐藏新问题），审查后确认只是上述修复再用 `--write-baseline`
  刷新并提交。工具不会自动改写你的基线，也不会按规则号或工具名做粗粒度匹配。
- **dry-run 与失败原因脱敏**（第二轮审查修复）：`audit --dry-run` 的远程 URL 经
  `redact_url` 输出，命令参数里的 URL 同样脱敏；`_introspect` 返回的失败原因会清除
  URL 凭据、Header 值与敏感 env 值后才进入 text/JSON/SARIF/baseline。内部实际连接
  URL 不被修改，dry-run 仍然零进程、零网络。第三轮补齐驼峰/帕斯卡/缩写形式敏感参数
  （`accessToken`、`refreshToken`、`apiKey`、`APIKey`、`clientSecret`、`privateKey` 等），
  query 与 fragment 使用同一识别逻辑，`monkey` / `keyboard` / `keyframe` /
  `tokenization` 等非敏感参数保持可读。

## 大规模与资源受控（0.11.0+）

`scripts/perf_matrix.py` 在隔离子进程中对 8 类合成场景 × 50/200/1000/5000/10000 工具
规模做修改前后对比，带超时和 RSS 看门狗。本机（Windows、Python 3.12.7）实测：
旧版在「单 server 大量共享词元」和「大量同名/归一化同名组」的 5,000–10,000 规模全部
超过 1 GiB RSS 保护线被终止（1,000 个同名工具时旧版产生 499,500 条发现、tracemalloc
追踪峰值 263.3 MiB）；新版在对应规模 0.007–0.29s 完成，每组每规则最多 200 条发现，
峰值 RSS < 110 MiB。也有如实记录的不利项：当旧版把预算浪费在无效候选上导致几乎没做
软打分时（例如多客户端混合里旧版只做了 1 次有效打分），新版会做满真实预算的 60,000
次有效打分，耗时高于旧版的「空转快」；1,000 个独立同名重复组场景下新版按组配额输出
的真实 AGT201 更多，追踪内存相应高于旧版的全局截断。所有内存对比中的 `tracemalloc`
数字都是 **Python 分配追踪值，不是进程完整 RSS**（脚本同时单独测了峰值 Working Set RSS）。

## 冲突检测到底准不准

这是测出来的，不是声称的。`tests/fixtures/collision_benchmark.json` 里有 44 对人工标注的工具对
（20 对该报、24 对不该报），`scripts/benchmark.py` 拿检测器去跑：

| 指标 | 值 |
|---|---|
| 样本 | 44 对（20 正 / 24 负） |
| 精确率 | **0.952** |
| 召回率 | **1.000** |
| F1 | 0.976 |

唯一的分歧是一对类似 `lookup_contact` / `lookup_user`、描述几乎一样的工具——检测器报了，
我的标注说不该报。**这更像是检测器对、标注太严。**

两个必须说明的限制：标注是我自己做的，不是用户标注（判断标准是「模型选错会不会拿到实质不同的结果」）；
这个基准是 0.4.4 才有的，**之前那句「零误报」是在 18 个根本没有冲突的工具上跑出来的，什么都没测到**。
`tests/test_benchmark.py` 会在精确率或召回率跌破 0.90 时让 CI 失败。

另有一份独立的**合成**回归集 `tests/fixtures/conflict_regression_synthetic.json`
（36 对，全部标注 `synthetic: true`，原 44 对标签完全未动），覆盖多客户端上下文、
归一化、单字符/空签名、中英文/混合名称和易混淆反例：

- `python scripts/benchmark.py` —— 只跑原始 44 对（0.11.0 实测仍为 P 0.952 / R 1.000 /
  F1 0.976，环境：Windows、Python 3.12.7）。
- `python scripts/benchmark.py --suite synthetic` —— 只跑合成集。
- `python scripts/benchmark.py --suite all` —— 原始、合成、合并，以及分开的
  「纯 pairwise 相似度」与「多客户端上下文」子集。

修改前后实测对比：多客户端上下文 6 对 precision 从 0.667（1 个跨客户端 `AGT203` 误报）
提升到 1.000；pairwise 合成 30 对 precision 从 0.789（4 个单字符空签名误报）提升到
1.000，两者 recall 均为 1.000。这 36 对是作者构造的小样本，**不是生产采样**，
上面的 1.000 不能外推成真实场景准确率。

## 分数是怎么算的

大多数 linter 在这里翻车：一条在 18 个工具上全部触发的规则，是**偏好**不是缺陷，
每条扣 1 分就会把官方 MCP server 打成 0/100——那个数字毫无意义。所以评分是**校准出来的**，不是拍脑袋定的：

| 级别 | 扣分 | 含义 |
|---|---|---|
| `error` | 10 | 会坏，或者会出事 |
| `warning` | 3 | 大概率导致行为错误 |
| `info` | 1，**总数上限 10** | 人来判断 |

预算是**每个工具 20 分**，所以 200 个工具的清单不会因为大而被扣光，4 个工具的清单也不会因为小而被放过。

四个真实输入的校准结果：

| 输入 | 工具数 | 结果 |
|---|---|---|
| 干净样本 | 2 | A · 100 |
| 官方 `fetch` + `git` + `time` | 18 | B · 87 |
| 硬冲突 + 未锁版本 + 明文密钥 | 4 | C · 79 |
| 故意写坏的样本 | 7 | F · 36 |

重复发现会合并：12 个工具都缺参数描述，只打一行并列出这 12 个；info 级发现按规则汇总。
**读不完的报告等于没人看的报告。**

## 设计原则

- **零运行时依赖。** 因为传递依赖挂掉而失效的诊断工具，比没有更糟。
- **规则编号永久不变。** `AGT201` 的含义永远不变（0.11.0 只是修正误报边界：跨客户端软重叠不再报 `AGT203`，空签名不再报 `AGT202`，既有 `AGT205` 作用域语义不变）。
- **每条发现都带修法。** 只说「这不好」的规则，训练用户忽略输出。
- **降级而不是崩溃。** 起不来的 server 是一条发现，不是中断。
- **自己不联网。** 没有遥测、没有 API、不上传任何东西，配置不会离开本机。
  但它会**启动你配置的 server**，那些进程会做什么取决于它们自己——`--no-spawn` 可完全跳过。
- **启发式要标明是启发式。** `info` 的意思是「人来判断」。分数是讨论起点，不是认证。

## 这不是什么

- 不是沙箱。它告诉你清单有风险，但拦不住 server。
- 不是运行时防护。它不在 agent 会话里运行。
- 不是 MCP 协议校验器。协议一致性由官方 `modelcontextprotocol/conformance` 负责。

## 相关文章

- [多个 MCP Server 一起使用时，如何检测工具冲突？](https://juejin.cn/post/7704995965740580904) —— 设计复盘：为什么从单 server linter 改成跨 server 冲突检测，以及评分把官方 server 打成 0 分之后怎么重做。

## 贡献

加一条规则大约十分钟、一个文件，见 [CONTRIBUTING.md](CONTRIBUTING.md)。
规则和客户端适配器是这个项目的全部意义，这类 PR 最受欢迎。

## 许可

MIT
