# agentcheckup

> 在 agent 出错之前，先给它的环境做个体检。

[English](README.md) | 简体中文

**AgentCheckup 检查 MCP 工具冲突、配置风险和工具清单的 token 开销。** 即使只连接一个
服务器，也可以检查参数定义、工具描述和配置。跨服务器比较需要至少两个服务器返回工具。

仓库里的[示例配置](tests/fixtures/ci_config.json)声明了两个模拟服务器。在仓库根目录运行
`agentcheckup audit --no-discover --config tests/fixtures/ci_config.json`，只会检查这份配置。
两个服务器都提供了 `read_file`，因此示例命令返回退出码 1。以下是报告节选。

```console
  Grade B    Score  88/100   1 error

  CONFLICTS (1)
    AGT201  Tool name 'read_file' is exposed by both 'files' and 'git'.  [files/read_file <-> git/read_file]
```

## 多个服务器一起用时要看什么

**1. 名称冲突。** `files` 和 `git` 都有 `read_file`。有的客户端会给工具名加前缀，
有的可能只保留一个定义。改名之前，先检查客户端实际展示了哪些工具。

**2. 描述重叠。** 名称和描述都相似的工具可能难以区分。`AGT203` 提醒你检查描述，
补充每个工具适用的场景。

**3. 上下文开销。** AgentCheckup 将本次收集的工具定义合并，估算整份清单的 token 数。
清单可能跨多个客户端。单次请求的实际用量取决于客户端发送的工具和模型使用的分词器。

## 查什么

| 类别 | 检查内容 | 规则 |
|---|---|---|
| **冲突** | 同名、归一化后同名、描述重叠，以及不同客户端或配置作用域之间的同名提示 | AGT201–AGT205 |
| **工具与配置** | 工具名称、描述、参数定义和服务器配置中需要复核的地方 | AGT001–AGT044、AGT101–AGT108 |
| **预算** | 收集到的工具清单约占多少 token | 根据清单估算 |

共 38 条规则，完整说明见 [docs/rules.md](docs/rules.md)。

## 安装

```bash
pip install agentcheckup
```

这是 PyPI 上的 Python 包。运行需要 Python 3.10+，无运行时依赖。
读取 Codex TOML 配置需要 Python 3.11+ 提供的标准库 `tomllib`。
Python 3.10 会将这类文件标记为 `tomllib_unavailable`，仍可检查 JSON 配置。

## 用法

### 先预览，再决定检查范围

```bash
agentcheckup audit --dry-run  # 预览命令和远程地址
agentcheckup --no-spawn       # 只检查配置，包括作用域重名提示 AGT205
agentcheckup                  # 完整审计，启动 stdio 进程并访问配置中的远程 MCP 地址
```

前两条命令均不会启动服务器或访问远程地址。分享预览前，请复核其中的路径、参数和主机名。

不带参数时默认运行 `audit`，检查 26 个候选位置，涵盖 Claude Desktop、Claude Code、
Cursor、VS Code、VSCodium、Cline、Roo Code、Kilo Code、Windsurf、Zed、Codex CLI
和 Continue，包括当前目录的 `.mcp.json`、`.cursor/mcp.json`、`.vscode/mcp.json`。

审计会先处理配置作用域并合并重复的启动配置，再通过 stdio 或 Streamable HTTP 获取工具清单。
某个服务器未返回清单或只返回一部分时，会产生 `AGT105` 提示，报告标记为暂定，其他检查继续。

### 常用参数

```bash
agentcheckup --config path.json  # 补充一份配置
agentcheckup --no-discover --config path.json  # 只审计这一份配置
agentcheckup --timeout 40        # 每个服务器最多等待 40 秒
agentcheckup --format json       # 给程序读
agentcheckup --fail-on warning   # CI 门禁
agentcheckup --max-soft-pairs 200000  # 提高软冲突打分预算（0 表示只关软冲突）
agentcheckup --require-complete  # 配置读取、工具清单或冲突分析不完整时返回 1
```

### 哪个服务的工具清单占用最多？（0.12.0）

在独立环境安装本地源码后，从仓库根目录运行以下示例。它只启动仓库内的两个模拟服务，
不会自动查找本机客户端配置。

```bash
agentcheckup audit --no-discover --config tests/fixtures/ci_config.json --token-breakdown --max-manifest-tokens 450 --fail-on never
```

合并清单约 442 tokens。`files` 和 `git` 单独估算约为 228 和 215 tokens。
每份清单各自序列化、取整，因此分项相加可能与合计略有差异。预算按合并清单判断。
客户端可能只加载部分工具，实际计费取决于客户端和模型。

- `--token-breakdown` 复用本次检查结果，按估算值降序列出前 10 个服务。
  加 `--verbose` 查看全部。JSON 和 SARIF 保留全部行。未读取的清单标为未知。
- `--max-manifest-tokens N` 设置上限。估算超过 N、配置读取失败或工具清单不完整时，
  即便指定 `--fail-on never` 也会返回 1。示例用后者忽略模拟重名冲突对退出码的影响。

详见[预算和输出字段说明](docs/mcp-tool-manifest-token-cost.md)。

### 单个 server

```bash
agentcheckup scan tools.json                    # 工具数组、tools、result.tools 或 messages 日志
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
    agentcheckup --no-discover --config .mcp.json --no-spawn --fail-on warning
```

退出码 `0` 表示所设条件通过，报告仍可能有警告或未完成的检查。退出码 `1` 表示发现达到
`--fail-on` 阈值（默认 `error`）、分数低于 `--min-score`、未通过清单预算或严格完整性检查。
审计遇到配置读取或结构错误时也会返回 `1`，除非使用 `--fail-on never`。
退出码 `2` 表示用法或输入错误，例如 `scan` 指定的文件不存在。

## 冲突是怎么判的

比较在本地进行。先按原名和归一化后的名称分组，再对剩下的软冲突候选按两个信号打分。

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
- 两个服务器的已知客户端集合互不相交时，原名或归一化后同名只报 `AGT204`（info）。
- `AGT202` 要求**非空**归一化签名相同且原名不同：`a`/`b`、`1`/`2`、`_`/`-` 这类
  归一化为空的特征不再互相碰撞；中文单字（如 `中` 与 `文`）保留单字 token，正常工作。
- 原名完全相同的工具对只在精确匹配阶段处理，即使触发了分组上限，
  也不会再报 `AGT202` 或 `AGT203`。
- **同一物理 server 被多个客户端声明**：启动身份完全相同的条目
  只探测一次，但保留**全部**客户端归属（`ServerConfig.clients` / `ToolRef.clients`）。
  是否冲突按客户端集合**是否有交集**判定：`shared` 属于 Codex+Cursor、`extra` 只属于
  Cursor 时，两者在 Cursor 下提供同名工具会触发 `AGT201`（error）。已知客户端集合
  互不相交时，同名提示为 `AGT204`（info）。未知客户端保持保守语义，物理 server 不会与自己冲突，且结论与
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

**审计结果要结合完成度来读。** 审计成功读取全部配置、验证全部服务器、获取完整工具清单、
完成冲突分析，且既没有发现问题、也没有基线过滤的条目时，才会输出 `No findings. Ship it.`。
配置读取、工具清单或分析不完整时，等级标注 `(provisional)`，并给出 `Result: INCOMPLETE`
与原因。跨服务器比较不适用（`not_applicable`）和基线过滤后无新增发现各有单独的提示。
完成度本身不扣分，`AGT105` 等具体发现仍按严重级别计分。
JSON 新增 `analysis_complete` / `provisional` /
`completeness_reasons` 与四个配置字段，SARIF 对应 `analysisComplete` / `provisional` /
`configsRequested` / `configsLoaded` / `configsFailed` / `configDiagnostics`，
自动化可直接据此判定完整性。

下面的合成示例包含 20 台服务器、800 个重叠工具。报告节选展示了服务器全部可达，
但冲突分析只完成一部分的情况。

```console
coverage: 20/20 server(s) inspected (100%), 0 unverified
conflict analysis: partial
soft comparisons: 60,000 / 60,000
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
- **候选生成按客户端兼容性建索引**：已知客户端只访问自己的 server
  bucket 加未知归属 bucket，互不相交的客户端之间**零** bucket/pair 扫描。测试场景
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
  （已用 0.10.0 / 0.10.2 / 0.11.0 预发布版本写出的基线在本版读取验证）。非冲突规则
  （工具规则、配置规则、`AGT004`、`AGT105`、`AGT205`）与 `AGT201` 指纹**完全不变**；
  只有 `AGT202`/`AGT204`（冲突对方向统一为规范顺序）与 `AGT203`（文案不再声称随机选择）
  在 0.11.0 变过一次，此后保持稳定，且相同语义的不同输入顺序不会再改变指纹。
  迁移是显式手动的：升级后先跑一次 `--baseline`，变化的条目会作为**新发现**出现
  （安全方向，不会悄悄隐藏新问题），确认只是上述修复后再用 `--write-baseline`
  刷新并提交。工具不会自动改写你的基线，也不会按规则号或工具名做粗粒度匹配。
- **dry-run 与失败原因脱敏**：`audit --dry-run` 的远程 URL 经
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

作者在[回归样本](tests/fixtures/collision_benchmark.json)中人工标注了 44 对工具。
在 0.11.0 上运行 `python scripts/benchmark.py` 得到以下结果。

| 指标 | 值 |
|---|---|
| 样本 | 44 对（20 正 / 24 负） |
| 精确率 | **0.952** |
| 召回率 | **1.000** |
| F1 | 0.976 |

唯一的误报是 `n17`。`lookup_contact` 和 `lookup_user` 查询的对象不同，
描述却几乎相同。这些标签来自作者判断。`tests/test_benchmark.py` 会在精确率或召回率
跌破 0.90 时让 CI 失败。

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

按基线过滤后剩余的发现计算。每条 `error` 计 10 点，每条 `warning` 计 3 点，
每条 `info` 计 1 点，所有 `info` 合计最多计 10 点。

```text
扣分点数 = 10 × 错误数 + 3 × 警告数 + min(提示数, 10)
总预算   = 20 × max(数量, 1)
分数     = round(100 × max(0, 1 − 扣分点数 / 总预算))
```

`audit` 和 `scan` 的数量取实际收集到的工具数，`config` 取服务器数。
`audit --no-spawn` 不收集工具，总预算为 20。开头的示例中，4 个工具的预算为 80，
1 条错误扣 10 点，分数取整后为 88（B 级）。这条错误仍然会触发默认的失败条件。

文本报告会合并重复风险，并按规则汇总 `info` 提示。可用 `--format json`
查看逐条发现，审计时结合 `analysis_complete` 判断分数是否为暂定结果。

## 设计原则

- **零运行时依赖。** 因为传递依赖挂掉而失效的诊断工具，比没有更糟。
- **规则编号永久不变。** `AGT201` 的含义永远不变（0.11.0 只是修正误报边界：跨客户端软重叠不再报 `AGT203`，空签名不再报 `AGT202`，既有 `AGT205` 作用域语义不变）。
- **每条发现都带修法。** 只说「这不好」的规则，训练用户忽略输出。
- **降级而不是崩溃。** 起不来的 server 是一条发现，不是中断。
- **无遥测。** 完整审计会访问配置中的远程 MCP 地址，并启动本地服务器进程，
  这些进程可能自行联网。`scan --url` 会访问指定地址。离线检查配置可用 `audit --no-spawn`。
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
