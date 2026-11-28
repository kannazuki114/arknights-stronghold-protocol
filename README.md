# Arknights Stronghold Protocol Skill

明日方舟《卫戍协议·规程》决策辅助 Skill / An AI skill for Arknights Stronghold Protocol.

[中文](#中文) · [English](#english)

## 中文

### 用途

根据截图或文字局面，辅助判断购买、刷新、冻结、升本、合成、配装与站位。默认目标为稳定通关，并可按任务目标调整路线。

- 查询143名干员的盟约、售价、初始/精锐效果与触发时机。
- 统计盟约人数、合成进度与容量，提示空转、禁池冲突、镜像及机变条件。
- 核算升级、购买、刷新和出售的资金动作链，查询常用装备。
- 用单局账本保存简报、当轮快照和最近3条问题。
- 可选通过 ADB 截图、点击或拖拽；每次改变局面后重新观察。

这是社区辅助项目。游戏机制以当前局内规则为准；脚本提供核算与提醒，不会独立完成整局游戏。

### 安装

将仓库克隆或解压到所用 AI 工具能够识别的 skills 目录中，保留目录结构，并加载 [SKILL.md](SKILL.md)。具体加载方式取决于所用工具。

```sh
git clone https://github.com/kannazuki114/arknights-stronghold-protocol.git
cd arknights-stronghold-protocol
```

命令行工具使用 Python 3.10 或更高版本，仅依赖标准库。ADB 功能另外需要安装 Android Platform Tools、连接设备并完成设备授权；纯查表和核算无需 ADB。

### 常用命令

以下命令在仓库根目录执行；也可使用脚本绝对路径。干员和盟约名称沿用中文数据表。

```sh
python scripts/query_operator.py --name 华法琳 Mon3tr
python scripts/analyze_board.py lookup --pact 精准
python scripts/analyze_board.py lookup --equip 狙击镜
python scripts/analyze_board.py roster --round 2 --field 慕斯 霍尔海雅 --json
python scripts/analyze_board.py economy --gold 5 --buy 精准狙击镜 慕斯
```

单局账本：

```sh
python scripts/analyze_board.py state init --mode 标准独立模拟 --goal 稳定通关
python scripts/analyze_board.py state update --round 4 --field 云迹 空弦 --bench 夏栎 星源
python scripts/analyze_board.py roster --use-state
python scripts/analyze_board.py state show
```

账本默认位于 `.runtime/run_state.json`。多局使用 `--state <路径>` 分开保存；未传的更新字段保持原值，显式空的 `--field` 或 `--bench` 会清空名单。`roster --use-state` 的参数覆盖只用于本次诊断，不写回账本。更多参数见各子命令的 `-h`。

### 数据与维护

[盟约与装备表](references/pacts-and-equips.md)包含25条盟约，目前5条门槛与3件装备有已核对数据，其余相关字段保留“待核对”。未知不等于未激活；转职、人数修正、目标格和具体触发条件仍须结合局内画面判断。

更新表格后运行：

```sh
python scripts/query_operator.py --verify
python scripts/analyze_board.py lookup --verify --json
```

校验通过表示数据结构与相应完整性检查通过，不表示全部机制已核实，也不代表阵容已经过实战验证。发布内容保留核心文件，不包含开发测试、修改日志或运行账本；`.gitignore` 不代替打包时的文件排除。

## English

### Purpose

This skill helps an AI assistant evaluate shops, refreshes, freezes, upgrades, merges, equipment and positioning from screenshots or a written board state. Its default goal is a consistent clear; the plan can change for specific objectives.

- Look up pact membership, prices, base/elite traits and trigger timing for 143 operators.
- Count pact members, merge progress and occupied slots; flag inactive stacking targets, banned-pool conflicts, mirrored layouts and mutation conditions.
- Calculate upgrade, purchase, refresh and sale budgets, with equipment price lookup.
- Keep a local run ledger containing the briefing, current snapshot and three recent issues.
- Optionally capture screenshots and send taps or drags through ADB, with a fresh observation after each board-changing action.

This is an unofficial community tool. Current in-game rules take precedence. The scripts provide calculations and reminders; they do not play a complete run on their own.

### Installation

Clone or extract this repository into a skills directory recognized by your AI tool. Keep its directory structure and load [SKILL.md](SKILL.md). The loading procedure depends on your tool.

```sh
git clone https://github.com/kannazuki114/arknights-stronghold-protocol.git
cd arknights-stronghold-protocol
```

The CLI scripts require Python 3.10 or newer and use only the standard library. Optional ADB commands also require Android Platform Tools, a connected device and device authorization. Data lookup and calculations work without ADB.

### Usage

Run these commands from the repository root, or use absolute script paths. Operator names, pact names, reference data and CLI messages currently use Chinese.

```sh
python scripts/query_operator.py --name 华法琳 Mon3tr
python scripts/analyze_board.py lookup --pact 精准
python scripts/analyze_board.py lookup --equip 狙击镜
python scripts/analyze_board.py roster --round 2 --field 慕斯 霍尔海雅 --json
python scripts/analyze_board.py economy --gold 5 --buy 精准狙击镜 慕斯
```

Create a run ledger, update observed changes, then diagnose the saved snapshot:

```sh
python scripts/analyze_board.py state init --mode 标准独立模拟 --goal 稳定通关
python scripts/analyze_board.py state update --round 4 --field 云迹 空弦 --bench 夏栎 星源
python scripts/analyze_board.py roster --use-state
python scripts/analyze_board.py state show
```

The default ledger is `.runtime/run_state.json`. Use `--state <path>` to keep separate runs. Omitted update fields retain their values; an explicitly empty `--field` or `--bench` clears that list. Overrides passed to `roster --use-state` affect only that diagnosis and are never saved. Each subcommand provides `-h` help.

### Data and maintenance

The [pact and equipment table](references/pacts-and-equips.md) lists 25 pacts. It currently contains previously checked thresholds for five pacts and data for three equipment items; other relevant fields remain marked `待核对` (pending verification). Unknown does not mean inactive. Class changes, count modifiers, adjacent targets and trigger conditions still require in-game checks.

After editing the tables, run:

```sh
python scripts/query_operator.py --verify
python scripts/analyze_board.py lookup --verify --json
```

Passing verification confirms the corresponding structural and completeness checks. It does not establish that every mechanic is verified or that a build has been tested in play. This distribution contains the core skill, without development tests, change logs or run ledgers. Packaging must exclude runtime files explicitly; `.gitignore` alone does not do so.

## 文件导航 / File guide

| 文件 / File | 内容 / Contents |
| --- | --- |
| [SKILL.md](SKILL.md) | 核心决策流程与红线 / Core workflow and constraints |
| [operators.md](references/operators.md) | 143名干员与校注 / 143 operators and corrections |
| [pacts-and-equips.md](references/pacts-and-equips.md) | 盟约与装备数据 / Pact and equipment data |
| [mechanics-and-builds.md](references/mechanics-and-builds.md) | 深度机制、构筑与四合院 / Mechanics, builds and stacking layouts |
| [automation-and-ui.md](references/automation-and-ui.md) | ADB连接与界面操作 / Device connection and UI guidance |
| [round-decision-examples.md](examples/round-decision-examples.md) | 回合决策示例 / Round decision examples |
