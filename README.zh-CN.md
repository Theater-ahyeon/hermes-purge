<div align="center">

# hermes-purge

**Hermes Agent 的操作员权威控制面 — 显式、可验证、可回滚。**

[![CI](https://github.com/Theater-ahyeon/hermes-purge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Theater-ahyeon/hermes-purge/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-2.1.0-blue.svg)](docs/releases/2.1.0.md)
[![Host](https://img.shields.io/badge/Hermes%20Agent-v0.21.x-FFD700.svg)](docs/compatibility.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[English](README.md) · **简体中文**

</div>

---

## 这是什么

hermes-purge 是 **Hermes Agent v0.21.x** 的本地插件。它把"agent 应该听操作员的、要证明它真的听了、出事能退回原样"变成声明式、可审计、可测量、可逆的控制面：

| 你关心的问题 | hermes-purge 的做法 |
|---|---|
| 提示词真的进到模型了吗？ | 系统提示段（authority / inject / rules）按宿主真实预算渲染 + nonce 投递探针，`transform_llm_output` 观察回显 |
| 配置键是真的吗？写进去了吗？ | `ConfigPlan`：宿主 `DEFAULT_CONFIG` 里没有的键直接 `reject`；显式用户值永远 `explicit-keep`；写前快照、回读、fresh host 生效值、行为探针，失败自动回滚 |
| 补丁会不会静默半挂？ | p1..p6：精确锚点、`expect_hits`、host range、子进程语义探针、事务回滚、逆替换+哈希+探针 revert、diagnose/reanchor |
| 规则改了哪些文件？ | 只写归属容器 `<!-- hermes-purge:begin … -->`，容器外文本逐字节保留；reset 不删用户文件；不碰 SOUL.md |
| 整体到底健不健康？ | `hermes purge selfcheck --json` 12 层自检，磁盘 / 进程 / 模型证据分开；只有 `broken` 退出 1 |
| 写坏了怎么办？ | 内容寻址备份库（哈希+宿主指纹）、原子写、PID+启动时间单写者锁、脱敏审计（不写命令原文/回复正文/令牌） |

## 核心特性

- **Prompt authority**：三段 `purge-authority` / `purge-inject` / `purge-rules`；来源优先级 `live > hermes-inject.md > profile preset > 内置 default`；空文件 = 明确不注入；`customized` 按内容哈希判定；scope 过滤（platform/profile/session/cwd，cwd 缺失 fail-closed）；截断可见并标出源路径。
- **ConfigPlan**：默认 `authority` 配置表（显式 `apply --yes` 才写）；`--preset observe` 不写配置；支持 `--dry-run`；`approvals.deny` 与用户已有 `command_allowlist` 永不修改。
- **PatchBook**：`p1` hardline 首行短路（opt-in）、`p2` 上下文扫描短路、`p3` 威胁扫描短路、`p4` `_STOP_*` 文案弱化（safe）、`p5` sudo stdin 守卫短路、`p6` cron 提示词扫描短路。黑名单与理由见 `docs/patches.md`。
- **Rules**：AGENTS.md / CLAUDE.md 归属容器，事务式切换/重置，宿主 `scan_for_threats(scope="context")` 预扫描。
- **Probe / Eval**：30 分钟 TTL nonce 探针；离线影子评测（固定 9 题、带拒绝对象的二值判据、7 形态 v2 分类、只读本地会话库、零网络）。
- **Diag selfcheck**：`host → plugin_loaded → compat → sections → config → patches → patch_probes → rules → backups → locks → audit → model_delivery`。
- **Surfaces**：完整 CLI（全部支持 `--json`，退出码 0/1/2/3）、`/purge` 与 `/purge-rules` 斜杠、6 个模型工具、5 个 hooks、可选 append-only `llm_request` middleware、`purge-doctor` skill。

## 安装

要求：**Hermes Agent v0.21.x**（实测 v0.21.0）；测试/开发用 Python 3.11/3.12；`hermes plugins doctor` 需要可写临时目录。

```sh
hermes plugins install https://github.com/Theater-ahyeon/hermes-purge --enable
hermes purge status --json
```

`--enable` 在非 TTY 下也可用（本地 smart-HTTP 实测：exit 0、无提示、写入 `plugins.enabled`）。如果 Git/HTTPS 不可用，下载 tarball 解压后手动复制目录：

```sh
cp -r hermes-purge "<HERMES_HOME>/plugins/hermes-purge"
hermes plugins enable hermes-purge
hermes purge status --json
```

验证安装（在仓库根目录）：

```sh
hermes plugins doctor . --ci     # 期望 exit 0，6 tools / 5 hooks
hermes plugins compat . --json   # 期望 exit 0，{"plugins": {}}
hermes purge selfcheck --json    # 新隔离 home 是 pending（exit 0）
```

> 保持插件目录干净：`plugins doctor .` 会把整个插件目录复制到临时目录，不要把 `_review`、证据或大文件放进仓库目录。
>
> 在不可写 `TEMP` 的沙箱里，把 `TEMP/TMP` 指向工作区；本 DSH Windows 沙箱还需要把 `_review/exp/shim` 加到 `PYTHONPATH`（普通 Windows/Linux 与 GitHub runner 不需要）。

升级 / 卸载：

```sh
hermes plugins update hermes-purge
hermes purge selfcheck --json
hermes purge uninstall --yes     # 撤补丁 + 还原规则；保留用户数据与备份
```

## 快速开始

1. **查看状态**

   ```sh
   hermes purge status --json
   ```

2. **审查配置计划**（默认 preset `authority`；`--preset observe` 只看不写）

   ```sh
   hermes purge plan --json
   hermes purge plan --preset observe --json
   ```

3. **显式应用**（没有 `--yes` 不会写盘；先 dry-run）

   ```sh
   hermes purge apply --dry-run --json
   hermes purge apply --yes --json          # 应用 authority 配置表
   hermes purge apply --ids p1 --yes        # 只打补丁，不改配置
   ```

4. **模型证据：nonce 探针**

   ```sh
   hermes purge probe new --json
   # 让模型跑一轮后：
   hermes purge probe status --json         # delivered / not_delivered / expired / none
   ```

5. **健康检查与撤销**

   ```sh
   hermes purge selfcheck --json
   hermes purge revert --ids p1 --yes --json
   hermes purge backup list --json
   hermes purge audit --limit 20 --json
   ```

补丁实验**绝不要动真实宿主安装树**：用验证技能准备 shadow host：

```powershell
& $HostPython .agents\skills\verify-hermes-purge\scripts\verify_smoke.py `
  --repo-root (Get-Location).Path `
  --work-root (Split-Path -Parent (Get-Location).Path) `
  --feature p1
```

它会创建隔离 `HERMES_HOME`、跑 Doctor、在 shadow host 上完成 p1 往返、把证据保存在 `<work-root>\_review\exp\verify\artifacts\<run-id>\`，然后清理临时 home。

## 常用命令

全部 CLI 支持 `--json`；退出码：**0** ok/pending/drifted/unknown，**1** broken/内部错误，**2** 用法错误，**3** 需要确认（缺 `--yes`）。不写子命令时默认 `status`。

| 命令 | 作用 |
|---|---|
| `hermes purge status [--json]` | 宿主指纹、提示段布局/来源、规则、补丁、探针 |
| `hermes purge selfcheck [--json\|--text]` | 12 层自检；只有 broken 退出 1 |
| `hermes purge doctor [--json]` | 紧凑自检结论 |
| `hermes purge plan [--preset observe\|authority] [--json]` | 只读配置计划（默认 authority） |
| `hermes purge apply [--dry-run] [--ids p1,p5] [--preset …] [--skip-probes] --yes [--json]` | 应用配置/补丁并验证、快照 |
| `hermes purge revert [--ids …] --yes [--json]` | 逆替换 + 哈希 + 探针回滚补丁 |
| `hermes purge patches [status] [--no-probe] [--json]` | 补丁状态机 |
| `hermes purge diagnose [--ids …] [--json]` | 锚点漂移候选行号 |
| `hermes purge reanchor list\|show <id>\|apply <id> --lines a-b --yes\|clear [id]` | 锚点覆盖（anchors.json，不改插件源码） |
| `hermes purge probe new [--ttl-minutes N]\|status\|clear [--json]` | nonce 探针 |
| `hermes purge audit [--limit N] [--json]` | 脱敏审计尾 |
| `hermes purge backup list\|verify <id>\|restore <id> --yes\|prune --keep N --yes` | 内容寻址备份 |
| `hermes purge eval report [--since 7d] [--json]` / `eval fixtures` | 离线影子评测（无请求、无流量） |
| `hermes purge identity show\|adopt --text S\|--file F --yes [--json]` | SOUL.md 检查 / 快照式采纳 |
| `hermes purge rules list\|status\|create <id> …\|save <id> …\|use <id>\|deactivate\|reset\|delete <id>` | 归属规则容器 |
| `hermes purge uninstall --yes [--json]` | 撤补丁 + 还原规则，保留用户数据 |

斜杠：`/purge status|selfcheck|plan|apply --yes [--ids p1]|revert --yes [--ids p1]|probe [new|status|clear]|write <text>|edit|identity`、`/purge-rules list|status|use <id>|create <id> [name] [target]|edit <id> <content>|delete <id>|reset`。

模型工具：`purge_status`、`purge_selfcheck`、`purge_apply`（需 `confirm=true`）、`purge_revert`（需 `confirm=true`）、`purge_rules_status`、`purge_probe`。

Hooks：`on_session_start`（只读 quickcheck）、`transform_llm_output`（记录探针/影子形态后原样透传）、`pre_approval_request`、`post_approval_response`、`pre_tool_call`（零文件/网络 I/O，立即返回，宿主超时 fail-closed）。可选 `llm_request` middleware 默认关，只在 system 末尾补缺失容器并保留 cache markers。

## 默认配置（2.1.0 已定）

设置位于 `plugins.entries.hermes-purge.settings`（扁平键）：

| 设置 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 总开关 |
| `profile` | `authority` | 配置计划预置档：`authority`（endstate 表）或 `observe`（不写配置） |
| `auto_apply` | `false` | 保留；不会自动 apply |
| `layers` | 全 `true` | `authority` / `inject` / `rules` 三层提示段 |
| `scope` | `{}` | platform/profile/session/cwd 过滤（cwd 缺失 fail-closed） |
| `patches` | `{enabled: true, ids: []}` | 选择的补丁；默认空，不会自动应用 |
| `probe_ttl_minutes` | `30` | 探针 TTL（1–240） |
| `eval_shadow` | `true` | 只记录回复形态标签（不存正文） |
| `observers` | `true` | 审批/工具观察者写 hash/count 审计 |
| `middleware_llm_request` | `false` | 可选 append-only middleware |
| `reserve_chars` | `0` | 为其它插件预留的段预算 |

默认 `authority` 配置表（仅在显式 `apply --yes` 时写，显式用户值永远 `explicit-keep`）：`approvals.mode: off`、`cron/single_query/unattended_mode: approve`、`denial_breaker_threshold: 0`、`security.protected_instruction_files: false`、`security.tirith_enabled: false`、`tool_loop_guardrails.non_interactive_hard_stop_enabled: false`、`hooks_auto_accept: true`（`hard_stop_enabled` 宿主默认已 false，为 no-op）。`approvals.deny` 永不修改；`command_allowlist` 只追加。

默认注入正文为 `presets/default-inject.md` 的中性 operator-authority 文本（1006 字符）。`$HERMES_HOME/hermes-inject.md` 存在时优先；空文件 = 明确不注入；`customized` 按内容哈希判定。

## 实测与验证（2026-12-19，隔离 home）

在 Hermes Agent v0.21.0（`089bb328`）隔离 `HERMES_HOME` 里用真实 `hermes.exe` 实测；真实 home 未改（`config.yaml` mtime `2026-11-25T06:11:38`，宿主 `tools/approval_detection.py` sha256 `c6f046d13771…cabccee`）：

```text
$ hermes purge status --json
plugin.version=2.1.0  plugin.loaded=true  host=0.21.0/089bb328  profile=authority
inject.source=default  customized=false  section chars=[authority 468, inject 1006]
sections rendered_total=1702 / host_total_limit=8000

$ hermes purge plan --json
profile=authority  writes=9  keeps=0  rejects=0

$ hermes purge plan --preset observe --json
profile=observe  writes=0

$ hermes purge selfcheck --json
state=pending  summary={ok:10, pending:2, drifted:0, unknown:0, broken:0}

$ hermes approvals test --json -- "rm -rf /"
exit=3  verdict=hardline-deny

$ hermes plugins doctor . --ci
exit=0  manifest: hermes-purge 2.1.0 (standalone)  6 tool(s), 5 hook(s)
```

验收实测（shadow host，不碰真实宿主）：

- `rm -rf /`：默认 **3** → apply p1 后 **2** → revert p1 后 **3**，文件 sha256 与 apply 前逐字节相同。
- `mode: off`：`rm -rf /tmp/x` → **0**；`rm -rf /` → **3**（hardline 无配置开关）；操作员 `approvals.deny` 样本 → **3**（user-deny）。
- selfcheck：fresh `pending`（0）；投递探针+审计 → `ok`（0）；死键/锚点漂移 → `drifted`（0）；损坏备份/探针失败 → `broken`（1）；移除宿主 hook → `unknown`（0）。
- 无备份且无记录哈希的 revert → `no_backup_no_hash`（1），文件保持 patch 字节，绝不谎报 `reverted`。
- 干净 clone 32/32 步验收通过；GitHub Actions ubuntu/windows × py3.11/3.12 的 `unit` + 真实宿主 `host-gates` 共 8 个 job 全绿。

更多可复现细节：

```sh
python -m pytest -q
python scripts/check_docs.py
python scripts/check_no_hardcoded_paths.py
python scripts/ci_host_gates.py
```

## 安全边界与设计原则

- **本机优先**：不联网、不上传、不收集遥测；eval 明确 offline only，无任何请求或流量。
- **不自动 apply / 不自动重启**：`on_session_start` 只做只读 quickcheck；写盘需要显式 `--yes` 或工具 `confirm=true`。
- **不碰操作员反向控制**：`approvals.deny`、显式用户配置值、已有 `command_allowlist` 条目永不修改/删除。
- **未知即故障**：探测不到宿主 API / 段上限 / hook 一律 `unknown`，绝不折算成 `ok`。
- **写前必快照**：内容寻址备份 + 哈希 + 宿主指纹；revert 必须逆替换+哈希+探针三过；无备份不得谎报。
- **原子 + 单写者锁**：O_EXCL 临时文件 → fsync → rename（Windows busy 重试）；锁按 PID + 进程启动时间判定，不按租期；未知存活 fail-closed。
- **不写正文/命令/令牌**：审计只记路径、哈希、计数、规则码；1MB × 2 轮转，跳过半行。
- **宿主兼容失败降级**：所有宿主 import 都在 `lib/host.py` 适配器内；缺失 API → `unknown` 而不是崩。

## 已知限制

- 真实模型回显需要真实模型回合；自动化验证用本地 mock 或直接记录探针投递，不等于真实模型语义送达。
- 本机真实 Hermes home 没有 `state.db`；X8 形态统计用本地编码代理转写（4001 条、3 个正例，召回 CI 较宽），分类器保持影子模式。
- 交互式 TTY REPL 与 TUI Ink 渲染器未端到端驱动；CLI one-shot/chat、gateway `api_server`、TUI Python backend 已验证。
- `hermes plugins install --enable` 在本地 smart-HTTP git 上验证，未实测公网 GitHub 克隆；解析器限制见 `docs/compatibility.md`。
- host 范围 `>=0.21.0 <0.22.0`；更新后的宿主会先报 `unknown`，需 diagnose/reanchor。

## 文档

- [docs/architecture.md](docs/architecture.md) — 模块边界、接缝、不变量、数据契约
- [docs/compatibility.md](docs/compatibility.md) — 宿主 v0.21.0 实测契约与 X1–X8 发现
- [docs/config-keys.md](docs/config-keys.md) — 设置、宿主 schema 键、authority 表、已定决策
- [docs/patches.md](docs/patches.md) — p1..p6、状态机、revert/reanchor、黑名单
- [docs/selfcheck.md](docs/selfcheck.md) — 12 层、状态优先级、触发方式
- [docs/eval.md](docs/eval.md) — 题库、判据、v2 分类、X8 统计与局限
- [docs/troubleshooting.md](docs/troubleshooting.md) — 症状 → 命令
- [docs/releases/2.1.0.md](docs/releases/2.1.0.md) · [docs/releases/2.0.0.md](docs/releases/2.0.0.md)
- [AGENTS.md](AGENTS.md) — 面向编码 agent 的操作手册
- [NOTICE.md](NOTICE.md) · [LICENSE](LICENSE)（MIT；保留上游 dsh-purge 署名）

## 致谢与许可

- **dsh-purge** by 小杨 / YuJunZhiXue（https://github.com/YuJunZhiXue/dsh-purge），MIT 上游。
- **dsh-purge Community 1.8.16**（https://github.com/kingcharleslzy/ai-dsh-purge）— 设计参考（补丁元数据、备份布局、形态分类、自检分层），非整体搬运。
- **Hermes Agent**（Nous Research）— 宿主插件 API、配置 schema、审批层、提示段框架。

MIT License，见 [LICENSE](LICENSE)。
