#!/usr/bin/env python3
"""卫戍协议·规程局面诊断与资金链核算辅助工具。

复用 query_operator.py 的 Markdown 数据解析逻辑，提供零第三方依赖的
阵容盟约统计、三合一合成进度检查、特殊校注/整备区提醒、缺人接入推荐
以及升级/购买资金动作链核算，避免大语言模型口算出错。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
import sys

# 禁止在 Skill 脚本目录生成 __pycache__/*.pyc，避免污染目录或泄露本机路径
sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import query_operator as qo  # noqa: E402
import run_state as rs  # noqa: E402

TIER_RANK = {tier: idx + 1 for idx, tier in enumerate(qo.TIER_ORDER)}
TWO_MERGE_OPERATORS = {"星极": 2}
DEFAULT_MERGE_COUNT = 3
DEFAULT_SELL_VALUE = 1

# 核心阵营盟约（大盟约，全表各 10 名干员）；其余 15 个归为小盟约（附加盟约）
CORE_PACTS = rs.CORE_PACTS

# 高优泛用叠层手：{干员名: (定位分类, 配合提醒)}
HIGH_PRIORITY_STACKERS: dict[str, tuple[str, str]] = {
    "云迹": ("自身双盟约叠层", "开技叠【灵巧】【奇迹】自身已激活盟约，尽量确保至少 1~2 项已激活。"),
    "霍尔海雅": ("自身双盟约叠层", "开技叠【奥术】【精准】自身已激活盟约，激活两项收益翻倍。"),
    "瑕光": ("自身双盟约叠层", "部署叠【卡西米尔】【突袭】自身已激活盟约，适合前期稳血兼叠层。"),
    "余": ("自身双盟约叠层", "周围元素损伤爆发叠【炎】【坚守】自身已激活盟约，须配元素输出。"),
    "夜莺": ("自身双盟约叠层", "战斗结束按存活我方人数叠【聚合】【协防干员】，残局尽量保存活数。"),
    "华法琳": ("身前一格赋特质", "战斗开始使身前紧邻一格干员开技叠自身已激活盟约（校注 B，按朝向）。"),
    "渡桥": ("身前一格传导叠层", "休整期结束使自身及身前紧邻一格干员已激活盟约叠层（校注 B）。"),
    "空弦": ("身前一格传导叠层", "进入休整期使自身及身前紧邻一格干员已激活盟约叠层（校注 B）。"),
    "旅骨": ("身前一格传导叠层", "休整期结束按售出价使自身及身前紧邻一格已激活盟约叠层（校注 B）。"),
    "帕拉斯": ("身前一格传导叠层", "休整期结束使自身及身前紧邻一格已激活盟约+9/+18（校注 B）。"),
    "塞雷娅": ("身前一格复制叠层", "复制身前紧邻一格干员〈休整期结束时〉特质（校注 B，不可跨空格）。"),
    "阿米娅": ("身前一格叠层增幅", "使身前紧邻一格干员每次叠层额外+1/+2且不受上限影响（校注 B、D）。"),
    "夏栎": ("整备区通用叠层", "休整期结束使当前已激活且层数最多盟约+1/+2（整备区也生效）。"),
    "星源": ("整备区通用叠层", "休整期结束使当前已激活且层数最多盟约+2/+4（整备区也生效）。"),
    "淬羽赫默": ("助力整备区叠层", "休整期结束使整备区每名干员已激活盟约+1/+2，适合配合助力体系。"),
    "迷迭香": ("助力精准双叠层", "休整期结束使已激活【精准】【助力】+10/+20。"),
    "青枳": ("身后一格传导叠层", "〈进入休整期时〉使自身及身后紧邻一格已激活盟约+3/+6；纯双小盟约【坚守／迅捷】，9 回合前极实用。"),
    "佩佩": ("身后一格控制触发叠层", "周围八格敌人或干员进入眩晕/沉睡时，叠自身及身后紧邻一格已激活盟约；自身技能间隔较长属社区经验，按局内配置核对，适合嵌入四合院周边联动。"),
}

GAME_DATA_PATH = SCRIPT_DIR.parent / "references" / "pacts-and-equips.md"
PACT_COLUMNS = ["盟约", "类别", "基础门槛", "进阶门槛", "整备区计入", "激活与叠层要点"]
EQUIP_COLUMNS = ["装备名称", "等阶", "售价", "类型", "进阶规则", "生效条件与避坑要点"]


def extract_self_stack_targets(op: qo.OperatorRecord) -> tuple[list[str], bool]:
    """仅提取效果明确依赖自身盟约的叠层；不推断目标格或被赋予的特质。"""
    effect = op.initial
    if "获得特质" in effect:
        return [], False
    own_pacts = split_pacts(op.pacts)
    directional = any(word in effect for word in ("身前", "身后", "被召唤干员"))
    if "自身" in effect and "已激活的盟约" in effect:
        return own_pacts, directional
    if "使已激活的" in effect:
        targets = [p for p in re.findall(r"【([^】]+)】", effect) if p in own_pacts]
        return list(dict.fromkeys(targets)), directional
    return [], False


def resolve_equipment(name_part: str, equipment: dict[str, dict]) -> dict | None:
    """精确匹配优先；仅在唯一子串命中时使用简称。"""
    if name_part in equipment:
        return equipment[name_part]
    query = name_part.lower()
    matches = [item for name, item in equipment.items() if query and query in name.lower()]
    return matches[0] if len(matches) == 1 else None


def parse_game_data(path: Path | None = None) -> dict:
    """读取单一 Markdown 事实源；仅文件不存在时回退，不掩盖坏表。"""
    path = Path(path) if path is not None else GAME_DATA_PATH
    data = {"pacts": {}, "equipment": {}, "warnings": [], "source": str(path)}
    if not path.exists():
        for name, base, advanced in [("维多利亚", 3, 6), ("谢拉格", 3, 6), ("精准", 2, 3), ("助力", 2, 3), ("远见", 2, None)]:
            data["pacts"][name] = dict(name=name, category="核心大盟约" if name in CORE_PACTS else "小盟约",
                threshold=base, advanced_threshold=advanced, bench_counted=name == "远见", notes="内置已核对门槛")
        data["warnings"].append("数据文件缺失：回退到内置已核对的 5 条门槛；装备售价未知。")
        return data

    def number(value: str, label: str) -> int | None:
        if value in {"待核对", "—"}:
            return None
        if not value.isdigit() or int(value) < 1:
            raise ValueError(f"{label}必须为正整数、—或待核对：{value}")
        return int(value)

    table = None
    found = set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        cells = qo.split_markdown_row(line)
        if cells is None:
            table = None
            continue
        if qo.is_separator_row(cells):
            continue
        if cells == PACT_COLUMNS or cells == EQUIP_COLUMNS:
            table = "pacts" if cells == PACT_COLUMNS else "equipment"
            found.add(table)
            continue
        if table is None:
            continue
        if len(cells) != 6 or not cells[0]:
            raise ValueError(f"数据表列数或名称无效：{line}")
        name = cells[0]
        if name in data[table]:
            raise ValueError(f"重复数据条目：{name}")
        if table == "pacts":
            if cells[1] not in {"核心大盟约", "小盟约"} or cells[4] not in {"是", "否", "待核对"}:
                raise ValueError(f"盟约类别或整备区字段无效：{name}")
            base = number(cells[2], name)
            advanced = number(cells[3], name)
            if base is not None and advanced is not None and advanced < base:
                raise ValueError(f"进阶门槛小于基础门槛：{name}")
            data[table][name] = dict(name=name, category=cells[1], threshold=base,
                advanced_threshold=advanced, advanced_unknown=cells[3] == "待核对",
                bench_counted={"是": True, "否": False}.get(cells[4]), notes=cells[5])
        else:
            if cells[2] in {"待核对", "—"}:
                price = None
            elif cells[2].isdigit():
                price = int(cells[2])
            else:
                raise ValueError(f"装备售价必须为非负整数、—或待核对：{name} -> {cells[2]}")
            data[table][name] = dict(name=name, tier=cells[1], price=price,
                price_unknown=cells[2] == "待核对", type=cells[3], upgrade=cells[4], notes=cells[5])
        if any("待核对" in cell for cell in cells):
            data["warnings"].append(f"{name}：存在待核对字段。")
    if found != {"pacts", "equipment"}:
        raise ValueError("数据文件缺少规定的盟约或装备表头。")
    return data


def verify_game_data(data: dict) -> list[str]:
    """检查结构完整性；待核对字段是警示，不伪装为错误或已核实。"""
    expected = CORE_PACTS | {"奥术", "坚守", "精准", "灵巧", "聚合", "迅捷", "不屈", "突袭", "奇迹", "助力", "远见", "协防干员", "投资人", "独行", "调和"}
    errors = []
    if set(data["pacts"]) != expected:
        errors.append("盟约必须恰好覆盖规定的 25 个名称。")
    for name, pact in data["pacts"].items():
        if (pact["category"] == "核心大盟约") != (name in CORE_PACTS):
            errors.append(f"盟约类别不一致：{name}")
    if not data["equipment"]:
        errors.append("装备表为空。")
    return errors


def pact_activation(count: int, rule: dict | None, uncertain_bench: bool = False) -> tuple[bool | None, str]:
    if rule is None or rule["threshold"] is None:
        return None, "门槛待核对"
    base, advanced = rule["threshold"], rule["advanced_threshold"]
    if count < base:
        if uncertain_bench:
            return None, "整备区计入规则待核对"
        return False, f"{'差1人激活' if count == base - 1 else '未激活'}({count}/{base})"
    if advanced is not None:
        if count >= advanced:
            return True, f"已达进阶({count}/{advanced})"
        if uncertain_bench:
            return True, "已激活；整备区计入规则待核对，进阶状态与缺口未知"
        return True, f"已激活({count}/{advanced}，差{advanced-count}人进阶)"
    return True, f"已激活({count}/{base})；进阶门槛{'待核对' if rule.get('advanced_unknown') else '未列出'}"
SPECIAL_SELL_NOTES = {
    "温蒂": "默认售价 3，但特质售出价为初始 3 / 精锐 6。",
    "海沫": "〈休整期结束时〉售出价递增（初始上限 4 / 精锐上限 8）。",
    "波登可": "〈售出时〉下回合额外获得 1 / 2 资金（非当轮立即获得）。",
    "吉星": "〈售出时〉触发免费特殊招募（初始 I 阶 / 精锐 V 阶）。",
    "伊桑": "〈售出时〉随机获得 1 名当前人数最多盟约的干员（不高于调度中心等级）。",
}

# 机制型干员提醒表：{干员名: (初始态提醒, 精锐态提醒)}，若两态相同可传相同文本
MECHANIC_REMINDERS: dict[str, tuple[str, str]] = {
    "缪尔赛思": (
        "缪尔赛思：〈获得时〉给 1 个变形同构体；联合模式若仅为触发效果而不留场，用完建议及时售出归还公共牌库，减少占用队友Ⅵ阶牌。",
        "缪尔赛思（精锐）：〈获得时〉给 2 个变形同构体；联合模式若非留场主力，触发完毕后可及时售出归还牌库。",
    ),
    "白铁": (
        "白铁：〈进入休整期时〉仅升级自身携带的装备（先给目标待升级装备再过回合）。",
        "白铁：〈进入休整期时〉仅升级自身携带的装备（先给目标待升级装备再过回合）。",
    ),
    "酒神": (
        "酒神：〈进入休整期时〉发放随机装备（不高于调度中心等级），注意预留装备槽位。",
        "酒神：〈进入休整期时〉发放随机装备（不高于调度中心等级），注意预留装备槽位。",
    ),
    "承曦格雷伊": (
        "承曦格雷伊：〈获得时〉给 1/2 件精准狙击镜，2 件同名初始装备会自动合并并卸下。",
        "承曦格雷伊：〈获得时〉给 1/2 件精准狙击镜，2 件同名初始装备会自动合并并卸下。",
    ),
    "塞雷娅": (
        "塞雷娅：仅复制身前紧邻一格干员的〈休整期结束时〉特质，注意朝向且不能跨空格。",
        "塞雷娅：仅复制身前紧邻一格干员的〈休整期结束时〉特质，注意朝向且不能跨空格。",
    ),
    "折桠": (
        "折桠：〈进入休整期时〉将已有【乌萨斯】临时层数转为固定层数，无临时层数时不凭空新增。",
        "折桠：〈进入休整期时〉将已有【乌萨斯】临时层数转为固定层数，无临时层数时不凭空新增。",
    ),
    "歌蕾蒂娅": (
        "歌蕾蒂娅（初始）：〈进入休整期时〉须满足同一行有 3 名干员才获得阿戈尔干员（精锐无此行数条件）。",
        "歌蕾蒂娅（精锐）：〈进入休整期时〉可直接获得 1 名阿戈尔干员，无同行人数条件（注意预留整备槽位）。",
    ),
    "机械师": (
        "机械师（初始）：〈进入休整期时〉须满足同一行至少 3 名干员才获得人数最多盟约干员（精锐无此行数条件）。",
        "机械师（精锐）：〈进入休整期时〉可直接获得 1 名人数最多盟约干员，无同行人数条件（注意预留整备槽位）。",
    ),
    "历阵锐枪芬": (
        "历阵锐枪芬：〈战斗中〉被击倒时召唤整备区【卡西米尔】干员（优先最右侧）并缩短整备区再部署时间；联合领袖轮右侧场地须按左右镜像核对最右顺序。",
        "历阵锐枪芬：〈战斗中〉被击倒时召唤整备区【卡西米尔】干员（优先最右侧）并缩短整备区再部署时间；联合领袖轮右侧场地须按左右镜像核对最右顺序。",
    ),
    "耀骑士临光": (
        "耀骑士临光：〈战斗中〉被击倒时召唤整备区最右侧【卡西米尔】【突袭】干员并叠层；联合领袖轮右侧场地须按镜像核对顺序，且布阵阶段二技能不免除部署位。",
        "耀骑士临光：〈战斗中〉被击倒时召唤整备区最右侧【卡西米尔】【突袭】干员并叠层；联合领袖轮右侧场地须按镜像核对顺序，且布阵阶段二技能不免除部署位。",
    ),
    "逻各斯": (
        "逻各斯：同时具有〈获得时〉（奥术 +10/+20、远见 +5/+10）与〈战斗中〉（每叠加 3 层攻速 +1/+2）双段特质，须分别记录。",
        "逻各斯：同时具有〈获得时〉（奥术 +10/+20、远见 +5/+10）与〈战斗中〉（每叠加 3 层攻速 +1/+2）双段特质，须分别记录。",
    ),
    "青枳": (
        "青枳：〈进入休整期时〉作用于自身及身后紧邻一格（非身前），须核对朝向且不可跨空格（联合领袖轮右侧按镜像）。",
        "青枳：〈进入休整期时〉作用于自身及身后紧邻一格（非身前），须核对朝向且不可跨空格（联合领袖轮右侧按镜像）。",
    ),
    "佩佩": (
        "佩佩：〈战斗中〉周围八格每有敌人或干员进入眩晕/沉睡，使自身及身后紧邻一格已激活盟约 +1（每回合上限 9）；非身前，须核对朝向、镜像且保活。",
        "佩佩（精锐）：〈战斗中〉周围八格每有敌人或干员进入眩晕/沉睡，使自身及身后紧邻一格已激活盟约 +2（每回合上限 18）；非身前，须核对朝向、镜像且保活。",
    ),
    "Mon3tr": (
        "Mon3tr（M3）：〈战斗中〉使周围八格干员每场战斗叠加上限 +30%，适合作为四合院上限放大位，注意覆盖核心并保活。",
        "Mon3tr（精锐）：〈战斗中〉使周围八格干员每场战斗叠加上限 +60%，注意覆盖中心叠层手并保活。",
    ),
    "凛御银灰": (
        "凛御银灰：〈战斗中〉使身前紧邻一格【谢拉格】【灵巧】干员每场战斗叠加上限 +75%（校注 B，须核对朝向与目标盟约）。",
        "凛御银灰（精锐）：〈战斗中〉使身前紧邻一格【谢拉格】【灵巧】干员每场战斗叠加上限 +150%（校注 B，须核对朝向与目标盟约）。",
    ),
    "薇薇安娜": (
        "薇薇安娜：〈战斗中〉使场上其他与自身拥有相同盟约的干员本回合战斗叠加上限 +7；转职后仍须核对实际盟约交集。",
        "薇薇安娜（精锐）：〈战斗中〉使场上其他与自身拥有相同盟约的干员本回合战斗叠加上限 +14；转职后仍须核对实际盟约交集。",
    ),
}


def collect_bench_active_ops(
    entries: list[tuple[qo.OperatorRecord, bool]],
) -> list[dict[str, str]]:
    """提取在效果文本中包含『整备区也生效』的干员信息（按名称与形态去重）。"""
    matched: list[dict[str, str]] = []
    seen: set[tuple[str, bool]] = set()
    for op, is_elite in entries:
        if (op.name, is_elite) in seen:
            continue
        effect_text = op.elite if is_elite else op.initial
        if "整备区也生效" in effect_text:
            seen.add((op.name, is_elite))
            matched.append(
                {
                    "name": op.name,
                    "state": "精锐" if is_elite else "初始",
                    "timing": op.timing,
                    "effect": effect_text,
                }
            )
    return matched


def build_operator_index(
    operators: list[qo.OperatorRecord],
) -> dict[str, qo.OperatorRecord]:
    """构建规范化干员名称索引。"""
    return {op.name.lower(): op for op in operators}


def resolve_operator_token(
    token: str,
    index: dict[str, qo.OperatorRecord],
    operators: list[qo.OperatorRecord],
) -> tuple[qo.OperatorRecord | None, bool]:
    """解析单个干员名称（支持“精锐:名称”或“名称*精锐”前缀后缀标注）。"""
    cleaned = token.strip()
    is_elite = False
    for prefix in ("精锐:", "精锐：", "[精锐]", "★"):
        if cleaned.startswith(prefix):
            is_elite = True
            cleaned = cleaned[len(prefix) :].strip()
            break
    for suffix in ("(精锐)", "（精锐）", "*精锐", "-精锐"):
        if cleaned.endswith(suffix):
            is_elite = True
            cleaned = cleaned[: -len(suffix)].strip()
            break

    normalized = qo.normalize_name_query(cleaned)
    if normalized in index:
        return index[normalized], is_elite

    # 回退到唯一子串匹配，防止因输入简称而完全失效
    candidates = [op for op in operators if normalized and normalized in op.name.lower()]
    if len(candidates) == 1:
        return candidates[0], is_elite
    return None, is_elite


def split_pacts(pacts_field: str) -> list[str]:
    """拆分干员所属盟约列表。"""
    return [part.strip() for part in pacts_field.split("／") if part.strip()]


def analyze_roster(
    doc: qo.ParsedDocument,
    field_tokens: list[str],
    bench_tokens: list[str],
    need_pact: str | None = None,
    round_num: int | None = None,
    game_data: dict | None = None,
    state: dict | None = None,
) -> dict[str, object]:
    """统计场上与整备区的盟约人数、合成差额、整备区特质与校注风险。"""
    game_data = parse_game_data() if game_data is None else game_data
    rules = game_data["pacts"]
    core_pacts = {name for name, rule in rules.items() if rule["category"] == "核心大盟约"}
    core_pacts |= CORE_PACTS - rules.keys()
    state = state or {}
    briefing = state.get("briefing", {})
    progress = state.get("progress", {})
    banned = set(briefing.get("banned_pacts", []))
    if banned - core_pacts:
        raise ValueError(f"禁用盟约须为核心盟约：{'、'.join(sorted(banned-core_pacts))}")
    index = build_operator_index(doc.operators)
    unknown_tokens: list[str] = []
    field_ops: list[tuple[qo.OperatorRecord, bool]] = []
    bench_ops: list[tuple[qo.OperatorRecord, bool]] = []

    for token in field_tokens:
        op, is_elite = resolve_operator_token(token, index, doc.operators)
        if op is None:
            unknown_tokens.append(token)
        else:
            field_ops.append((op, is_elite))

    for token in bench_tokens:
        op, is_elite = resolve_operator_token(token, index, doc.operators)
        if op is None:
            unknown_tokens.append(token)
        else:
            bench_ops.append((op, is_elite))

    for op, _ in field_ops + bench_ops:
        if banned.intersection(split_pacts(op.pacts)):
            raise ValueError(f"禁池冲突：已录入 {op.name}，请核对简报或当前阵容。")

    pact_field_unique: dict[str, set[str]] = defaultdict(set)
    pact_field_total: Counter[str] = Counter()
    pact_bench_unique: dict[str, set[str]] = defaultdict(set)
    pact_all_unique: dict[str, set[str]] = defaultdict(set)

    initial_copies: Counter[str] = Counter()
    all_matched_ops: list[qo.OperatorRecord] = []

    for op, is_elite in field_ops:
        all_matched_ops.append(op)
        if not is_elite:
            initial_copies[op.name] += 1
        for pact in split_pacts(op.pacts):
            pact_field_unique[pact].add(op.name)
            pact_field_total[pact] += 1
            pact_all_unique[pact].add(op.name)

    for op, is_elite in bench_ops:
        all_matched_ops.append(op)
        if not is_elite:
            initial_copies[op.name] += 1
        for pact in split_pacts(op.pacts):
            pact_bench_unique[pact].add(op.name)
            pact_all_unique[pact].add(op.name)

    # 汇总合成精锐进度（仅统计初始形态同名卡）
    merge_alerts: list[dict[str, object]] = []
    for name, count in sorted(initial_copies.items()):
        op = index[name.lower()]
        required = TWO_MERGE_OPERATORS.get(name, DEFAULT_MERGE_COUNT)
        remaining = max(0, required - count)
        merge_alerts.append(
            {
                "name": name,
                "tier": op.tier,
                "unit_price": op.price,
                "current_initial_count": count,
                "required_for_elite": required,
                "missing_copies": remaining,
                "estimated_buy_cost": remaining * op.price,
                "ready_to_merge": count >= required,
            }
        )

    # 检测整备区生效（整备区中 / 场上可撤回）与特殊机制/校注提醒
    bench_active_ops = collect_bench_active_ops(bench_ops)
    field_benchable_ops = collect_bench_active_ops(field_ops)

    special_reminders: list[str] = []
    seen_reminders: set[str] = set()

    def add_reminder(msg: str) -> None:
        if msg not in seen_reminders:
            seen_reminders.add(msg)
            special_reminders.append(msg)

    if len(field_tokens) > 8:
        add_reminder(f"容量提醒：场上 {len(field_tokens)} 个单位，超过默认 8 部署位；请核对本局加成或录入。")
    if len(bench_tokens) >= 9:
        add_reminder(f"容量提醒：整备区 {len(bench_tokens)}/10 个干员槽，{'已超出默认上限' if len(bench_tokens)>10 else '接近或达到上限'}；装备另有 5 槽，合成前分别核对。")
    mutations = set(progress.get("mutations", []))
    if "火力" in mutations and len(bench_tokens) < 3:
        add_reminder(f"机变「火力」需整备区 ≥3 单位，当前仅 {len(bench_tokens)} 个，准备前注意补齐。")
    if "锐利" in mutations and bench_tokens:
        add_reminder(f"机变「锐利」需整备区为空，当前 {len(bench_tokens)} 个单位会令条件不满足。")
    frozen = progress.get("frozen_shop", [])
    if frozen:
        add_reminder(f"账本记录的冻结商店：{'、'.join(frozen)}；先看新画面核对能否购买或解冻。")
    coop = briefing.get("coop", {})
    directional = {"莎草", "渡桥", "旅骨", "空弦", "华法琳", "凛御银灰", "塞雷娅", "阿米娅", "帕拉斯", "青枳", "佩佩", "铃兰", "历阵锐枪芬", "耀骑士临光"}
    if coop.get("enabled") and coop.get("mirror_right"):
        affected = sorted({op.name for op, _ in field_ops + bench_ops} & directional)
        if affected:
            add_reminder(f"镜像高危：联合领袖轮右侧场地，{'、'.join(affected)} 的朝向/相邻格/最右整备位须按左右镜像核对。")

    for op, is_elite in field_ops + bench_ops:
        if op.name in TWO_MERGE_OPERATORS:
            add_reminder(f"{op.name}：只需 2 名即可合成为精锐。")
        if op.name in SPECIAL_SELL_NOTES:
            add_reminder(f"{op.name}：{SPECIAL_SELL_NOTES[op.name]}")
        if op.name in MECHANIC_REMINDERS:
            init_msg, elite_msg = MECHANIC_REMINDERS[op.name]
            add_reminder(elite_msg if is_elite else init_msg)

    courtyard_cores = {"华法琳", "Mon3tr", "凛御银灰", "阿米娅", "佩佩"}
    owned_courtyard = sorted(
        {op.name for op, _ in field_ops + bench_ops if op.name in courtyard_cores}
    )
    if len(owned_courtyard) >= 2:
        add_reminder(
            f"四合院叠层联动（已持有：{'、'.join(owned_courtyard)}）："
            "先核对“谁触发谁、覆盖几人、多久触发一次”，布阵服务于触发拓扑而非照外形摆圈，"
            "且务必保住叠层核心存活。持有含整备区，不代表已部署或联动已生效。"
        )

    referenced_notes = qo.collect_referenced_notes(all_matched_ops, doc.prts_notes)

    high_priority_stackers: list[dict[str, str]] = []
    seen_stackers: set[tuple[str, str, bool]] = set()
    for location, entries in (("场上", field_ops), ("整备区", bench_ops)):
        for op, is_elite in entries:
            if op.name in HIGH_PRIORITY_STACKERS and (location, op.name, is_elite) not in seen_stackers:
                seen_stackers.add((location, op.name, is_elite))
                role, tip = HIGH_PRIORITY_STACKERS[op.name]
                high_priority_stackers.append(
                    {
                        "name": op.name,
                        "tier": op.tier,
                        "location": location,
                        "state": "精锐" if is_elite else "初始",
                        "pacts": op.pacts,
                        "role": role,
                        "tip": tip,
                    }
                )

    early_phase = round_num is not None and round_num < 9
    pact_summary: list[dict[str, object]] = []

    def pact_effective_count(pact_name: str) -> int:
        if rules.get(pact_name, {}).get("bench_counted") is True:
            return len(pact_all_unique[pact_name])
        return len(pact_field_unique[pact_name])

    for pact in sorted(
        pact_all_unique.keys(),
        key=lambda p: (
            -pact_effective_count(p),
            1 if (early_phase and p in core_pacts) else 0,
            -len(pact_all_unique[p]),
            p,
        ),
    ):
        rule = rules.get(pact)
        threshold = rule["threshold"] if rule else None
        effective_count = pact_effective_count(pact)
        bench_counted = rule.get("bench_counted") if rule else None
        active, activation_state = pact_activation(effective_count, rule,
            uncertain_bench=bench_counted is None and len(pact_all_unique[pact]) > len(pact_field_unique[pact]))
        if active is False and unknown_tokens:
            active, activation_state = None, "存在未识别单位，激活状态待核对"
        if active is True and unknown_tokens and rule.get("advanced_threshold") is not None and effective_count < rule["advanced_threshold"]:
            activation_state = "已激活；存在未识别单位，进阶状态与缺口待核对"
        if pact in core_pacts and any("调和" in split_pacts(op.pacts) for op, _ in field_ops):
            active, activation_state = None, "调和人数修正未建模，请按局内效果核对"
        pact_summary.append(
            {
                "pact": pact,
                "pact_category": "核心大盟约" if pact in core_pacts else "小盟约",
                "field_unique_count": len(pact_field_unique[pact]),
                "field_total_count": pact_field_total[pact],
                "field_operators": sorted(pact_field_unique[pact]),
                "bench_unique_count": len(pact_bench_unique[pact]),
                "bench_operators": sorted(pact_bench_unique[pact]),
                "combined_unique_count": len(pact_all_unique[pact]),
                "effective_unique_count": effective_count,
                "bench_counted": bench_counted,
                "activation_threshold": threshold,
                "advanced_threshold": rule.get("advanced_threshold") if rule else None,
                "is_active": active,
                "activation_state": activation_state,
                "bench_activated": bench_counted is True and active is True,
            }
        )

    active_by_pact = {row["pact"]: row["is_active"] for row in pact_summary}
    for op, _ in field_ops:
        targets, directional = extract_self_stack_targets(op)
        if not targets:
            continue
        states = {p: active_by_pact.get(p) for p in targets}
        inactive = [p for p, active in states.items() if active is False]
        unknown = [p for p, active in states.items() if active is None]
        direction_note = "；相邻格目标盟约须另行核对" if directional else ""
        if len(inactive) == len(targets):
            add_reminder(f"[空转风险] {op.name} 自身叠层目标【{'、'.join(inactive)}】均未激活，当前自身盟约叠层无法生效{direction_note}；转职或额外赋予盟约须另行核对。")
        elif inactive and not any(active is True for active in states.values()):
            add_reminder(f"[部分空转风险] {op.name} 自身【{'、'.join(inactive)}】未激活，其余【{'、'.join(unknown)}】门槛待核对{direction_note}，请核对局内激活状态。")

    recommendations: list[dict[str, object]] = []
    if need_pact:
        owned_names = {op.name for op, _ in field_ops + bench_ops}
        candidates = [
            op
            for op in doc.operators
            if need_pact.lower() in op.pacts.lower() and op.name not in owned_names
            and not banned.intersection(split_pacts(op.pacts))
        ]
        candidates.sort(
            key=lambda op: (
                0 if op.name in HIGH_PRIORITY_STACKERS else 1,
                TIER_RANK.get(op.tier, 99),
                op.price,
                op.name,
            )
        )
        for op in candidates[:12]:
            recommendations.append(
                {
                    "tier": op.tier,
                    "name": op.raw_name,
                    "pacts": op.pacts,
                    "price": op.price,
                    "timing": op.timing,
                    "initial": op.initial,
                    "is_high_priority_stacker": op.name in HIGH_PRIORITY_STACKERS,
                }
            )

    round_guidance: str | None = None
    if round_num is not None:
        if round_num == 2:
            round_guidance = (
                "第 2 回合：一般不急着升本，先算收入，优先买过渡干员/装备稳血并争取稳收悬赏；"
                "9 回合前小盟约优先，但不等于长期停二本；配套策略下可在经济与战力允许时提前升本。"
            )
        elif round_num < 9:
            round_guidance = (
                f"第 {round_num} 回合（9 回合前）：小盟约（附加盟约）优先级高于大盟约（阵营盟约），"
                "高优抓泛用叠层手；低本体系残缺时，综合经济和悬赏能力科学速本至 4 本抓坚守/聚合等过渡并碰牌找 5 本，避免长期死卡二本。"
            )
        else:
            round_guidance = (
                f"第 {round_num} 回合（9 回合及以后）：可依托已激活小盟约与泛用叠层手，"
                "逐步向核心大盟约（阵营盟约）高阶成型及领袖对策推进。"
            )

    return {
        "round": round_num,
        "round_guidance": round_guidance,
        "field_count": len(field_tokens),
        "bench_count": len(bench_tokens),
        "data_warnings": game_data["warnings"],
        "state_summary": {"updated_at": state.get("updated_at"), "briefing": briefing, "progress": progress, "recent_issues": state.get("recent_issues", [])} if state else None,
        "unknown_tokens": unknown_tokens,
        "pact_summary": pact_summary,
        "high_priority_stackers": high_priority_stackers,
        "merge_alerts": merge_alerts,
        "bench_active_ops": bench_active_ops,
        "field_benchable_ops": field_benchable_ops,
        "special_reminders": special_reminders,
        "prts_notes": {
            code: entry.to_dict() for code, entry in referenced_notes.items()
        },
        "need_pact_query": need_pact,
        "need_pact_candidates": recommendations,
    }


def analyze_economy(
    doc: qo.ParsedDocument,
    gold: int,
    upgrade_cost: int,
    refresh_cost: int,
    refresh_count: int,
    buy_tokens: list[str],
    sell_count: int,
    sell_special: list[str],
    game_data: dict | None = None,
) -> dict[str, object]:
    """核算休整期资金动作链（升级 + 刷新 + 购买 - 出售回收）。"""
    game_data = parse_game_data() if game_data is None else game_data
    index = build_operator_index(doc.operators)
    if any(value < 0 for value in (gold, upgrade_cost, refresh_cost, refresh_count, sell_count)):
        raise ValueError("资金、费用、刷新次数与卖卡数量均不得为负。")
    equipment_reminders = []
    buy_items: list[dict[str, object]] = []
    unknown_buys: list[str] = []
    total_buy_cost = 0

    for token in buy_tokens:
        override_price: int | None = None
        name_part = token.strip()
        if ":" in name_part or "：" in name_part:
            sep = ":" if ":" in name_part else "："
            left, right = name_part.split(sep, 1)
            if right.strip().isdigit():
                name_part = left.strip()
                override_price = int(right.strip())

        op, _ = resolve_operator_token(name_part, index, doc.operators)
        if op is None:
            equip = resolve_equipment(name_part, game_data["equipment"])
            if equip:
                equipment_reminders.append(f"{equip['name']}：{equip['notes']}；进阶规则：{equip['upgrade']}")
            price = override_price if override_price is not None else (equip["price"] if equip else None)
            if price is not None:
                buy_items.append(
                    {"name": equip["name"] if equip else name_part, "tier": equip["tier"] if equip else "未知", "price": price,
                     "source": "手动指定" if override_price is not None else "装备表载售价"}
                )
                total_buy_cost += price
            else:
                unknown_buys.append(token)
        else:
            actual_price = override_price if override_price is not None else op.price
            buy_items.append(
                {
                    "name": op.name,
                    "tier": op.tier,
                    "price": actual_price,
                    "source": "手动覆盖" if override_price is not None else "表载售价",
                }
            )
            total_buy_cost += actual_price

    special_sell_total = 0
    special_sell_items: list[dict[str, object]] = []
    for item in sell_special:
        if "=" in item:
            name_part, val_str = item.split("=", 1)
            if val_str.strip().isdigit():
                val = int(val_str.strip())
                special_sell_total += val
                special_sell_items.append({"name": name_part.strip(), "sell_value": val})
                continue
        raise ValueError(f"--sell-special 参数格式无效：'{item}'，请使用 '名称=金额'（如 温蒂=3）。")

    total_sell_gain = sell_count * DEFAULT_SELL_VALUE + special_sell_total
    total_refresh_cost = max(0, refresh_cost) * max(0, refresh_count)
    total_spend = max(0, upgrade_cost) + total_refresh_cost + total_buy_cost
    available_gold = max(0, gold) + total_sell_gain
    remaining_gold = available_gold - total_spend

    return {
        "starting_gold": gold,
        "sell_gain_default": sell_count * DEFAULT_SELL_VALUE,
        "sell_special_items": special_sell_items,
        "total_available_gold": available_gold,
        "upgrade_cost": upgrade_cost,
        "refresh_cost": refresh_cost,
        "refresh_count": refresh_count,
        "total_refresh_cost": total_refresh_cost,
        "buy_items": buy_items,
        "unknown_buys": unknown_buys,
        "total_buy_cost": total_buy_cost,
        "total_spend": total_spend,
        "remaining_gold": remaining_gold,
        "deficit": max(0, -remaining_gold),
        "min_extra_sells": max(0, -remaining_gold),
        "equipment_reminders": equipment_reminders,
        "data_warnings": game_data["warnings"],
        "feasible": remaining_gold >= 0 and not unknown_buys,
    }


def format_roster_text(result: dict[str, object]) -> str:
    """将阵容诊断结果格式化为清晰文本。"""
    lines = [
        f"局面诊断：场上 {result['field_count']} 名，整备区 {result['bench_count']} 名"
    ]
    if result.get("state_summary"):
        saved = result["state_summary"]
        lines.append(f"账本快照（须以新画面核对）：{json.dumps(saved, ensure_ascii=False)}")
    if result.get("data_warnings"):
        lines.append(f"数据提示：{len(result['data_warnings'])} 条未核对/降级提示；未知不等于未激活，详见 lookup --verify。")
    if result.get("round_guidance"):
        lines.append(f"阶段节奏：{result['round_guidance']}")
    if result["unknown_tokens"]:
        lines.append(f"未识别干员名称：{', '.join(result['unknown_tokens'])}")

    lines.append("")
    lines.append("【盟约人数统计（按有效激活人数排序；标注小盟约/核心大盟约）】")
    lines.append("  按已识别干员原始盟约与基础人数统计；转职、额外赋予盟约和局内特殊修正须另行核对。")
    pact_summary = result["pact_summary"]
    if not pact_summary:
        lines.append("  暂无干员记录。")
    else:
        for row in pact_summary:
            bench_note = (
                f" | 整备区({row['bench_unique_count']}): {', '.join(row['bench_operators'])}"
                if row["bench_operators"]
                else ""
            )
            extra_tag = ""
            if row.get("bench_counted") is True:
                threshold = row["activation_threshold"]
                eff = row["effective_unique_count"]
                if threshold is None:
                    extra_tag = f" [整备区也计入：{eff}（门槛待核对）]"
                elif row.get("bench_activated"):
                    extra_tag = f" ★[整备区也计入，已达 {threshold} 人激活门槛({eff})！]"
                else:
                    extra_tag = f" [整备区也计入：{eff}/{threshold}]"
            lines.append(
                f"  - [{row['pact_category']}] {row['pact']}: 场上独立 {row['field_unique_count']} 名"
                f"（总计 {row['field_total_count']}）[{', '.join(row['field_operators']) or '无'}]"
                f"{bench_note}{extra_tag} | {row.get('activation_state', '门槛待核对')}"
            )

    if result["high_priority_stackers"]:
        lines.append("")
        lines.append("【已持有高优泛用叠层手及配合提醒】")
        for s in result["high_priority_stackers"]:
            lines.append(
                f"  - ★ {s['name']}（{s['tier']}阶·{s['location']}·{s['state']} | {s['pacts']} | {s['role']}）：{s['tip']}"
            )

    merge_alerts = [m for m in result["merge_alerts"] if m["current_initial_count"] >= 2 or m["ready_to_merge"] or m["required_for_elite"] == 2]
    if merge_alerts:
        lines.append("")
        lines.append("【精锐化进度提醒（已达2张/可合成/星极2合1）】")
        for m in merge_alerts:
            status = "已可立即合精锐！" if m["ready_to_merge"] else f"还差 {m['missing_copies']} 张（约 {m['estimated_buy_cost']} 金）"
            lines.append(
                f"  - {m['name']}（{m['tier']}阶，单价 {m['unit_price']}）：持有初始 {m['current_initial_count']}/{m['required_for_elite']} -> {status}"
            )

    if result["bench_active_ops"]:
        lines.append("")
        lines.append("【整备区即可生效的特质】")
        for item in result["bench_active_ops"]:
            lines.append(f"  - {item['name']}（{item['state']} | {item['timing']}）：{item['effect']}")

    if result["field_benchable_ops"]:
        lines.append("")
        lines.append("【已在场上但整备区也生效（可考虑撤回整备区省部署位）】")
        for item in result["field_benchable_ops"]:
            lines.append(
                f"  - {item['name']}（{item['state']} | {item['timing']}）：撤回整备区仍可触发特质，撤回前确认不影响所属盟约场上激活人数 — {item['effect']}"
            )

    if result["special_reminders"]:
        lines.append("")
        lines.append("【特殊机制与操作口径提醒】")
        for note in result["special_reminders"]:
            lines.append(f"  - {note}")

    if result["prts_notes"]:
        lines.append("")
        lines.append("【命中 PRTS 校注】")
        for code, entry in result["prts_notes"].items():
            lines.append(f"  - [校注 {code}] {entry['label']}：{entry['execution']}")

    if result["need_pact_query"]:
        lines.append("")
        lines.append(f"【补充『{result['need_pact_query']}』盟约的未持有低阶接入候选】")
        candidates = result["need_pact_candidates"]
        if not candidates:
            lines.append("  未找到未持有的同盟约候选干员。")
        else:
            for c in candidates:
                badge = " ★高优叠层手" if c.get("is_high_priority_stacker") else ""
                lines.append(
                    f"  - [{c['tier']}阶 | 售价 {c['price']}]{badge} {c['name']}（{c['pacts']} | {c['timing']}）: {c['initial']}"
                )

    return "\n".join(lines)


def format_economy_text(result: dict[str, object]) -> str:
    """将资金链核算结果格式化为清晰文本。"""
    status = "可行" if result["feasible"] else "资金不足或存在未知购买项"
    lines = [
        f"资金动作链核算：{status}",
        f"  可用资金：{result['total_available_gold']}（现有 {result['starting_gold']} + 普通售出 {result['sell_gain_default']} + 特殊售出 {sum(i['sell_value'] for i in result['sell_special_items'])}）",
        f"  总支出：{result['total_spend']} = 升级 {result['upgrade_cost']} + 付费刷新 {result['total_refresh_cost']}（{result['refresh_count']}×{result['refresh_cost']}）+ 购买 {result['total_buy_cost']}",
        f"  动作后结余：{result['remaining_gold']}（休整期结束未花清零）",
    ]
    if result["buy_items"]:
        lines.append("  购买明细：")
        for item in result["buy_items"]:
            lines.append(
                f"    - {item['name']}（{item['tier']}阶）：{item['price']} 金（{item['source']}）"
            )
    if result["unknown_buys"]:
        lines.append(f"  未知购买项（请补充 `:价格` 如 `某干员:3`）：{', '.join(result['unknown_buys'])}")
        lines.append("  总支出仅含已识别价格，不能据此认为动作链可行。")
    if result.get("deficit"):
        lines.append(f"  资金缺口 {result['deficit']} 金，按普通干员 1 金/张至少还需卖 {result['min_extra_sells']} 张非核心闲卡；若凑不够或破坏关键功能，一张都别卖，保留高价值目标并冻结商店。")
    for reminder in result.get("equipment_reminders", []):
        lines.append(f"  装备提醒：{reminder}")
    if (
        result["feasible"]
        and result["refresh_cost"] > 0
        and result["remaining_gold"] >= result["refresh_cost"]
    ):
        lines.append(
            f"  门禁提醒：结余 {result['remaining_gold']} 金够执行付费刷新（每次 {result['refresh_cost']} 金），"
            "点刷新前须先过商店门禁——确认无待买/待冻高价值牌才可末款看牌。"
        )
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="《卫戍协议·规程》局面盟约诊断与资金链核算辅助工具。"
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=qo.default_operators_path(),
        help="指定 operators.md 路径（默认读取 ../references/operators.md）。",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出。")
    parser.add_argument("--data-file", type=Path, default=GAME_DATA_PATH, help="盟约装备 Markdown 事实源。")
    parser.add_argument("--state", type=Path, default=rs.DEFAULT_STATE_PATH, help="单局账本路径，多局须分别指定。")

    # 子解析器不设默认值，防止覆盖已经传给根解析器的选项。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--file", type=Path, default=argparse.SUPPRESS, help="指定 operators.md 路径。")
    common.add_argument("--data-file", type=Path, default=argparse.SUPPRESS, help="盟约装备 Markdown 事实源。")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="以 JSON 格式输出。")

    subparsers = parser.add_subparsers(dest="command", required=True)
    rs.add_state_parser(subparsers)
    lookup_p = subparsers.add_parser("lookup", parents=[common], help="检索盟约与装备；--verify 校验数据结构。")
    lookup_p.add_argument("--pact", help="按盟约名子串筛选。")
    lookup_p.add_argument("--equip", help="按装备名子串筛选。")
    lookup_p.add_argument("--verify", action="store_true", help="检查 25 盟约与固定表结构，未知字段仅警示。")

    roster_p = subparsers.add_parser("roster", parents=[common], help="诊断当前场上与整备区阵容、盟约与合成进度。")
    roster_p.add_argument("--field", nargs="*", default=None, help="场上干员列表（可用 精锐:姓名 标注精锐）；空列表可覆盖账本。")
    roster_p.add_argument("--bench", nargs="*", default=None, help="整备区干员列表；空列表可覆盖账本。")
    roster_p.add_argument("--use-state", action="store_true", help="只读继承单局账本；显式阵容/回合参数临时覆盖。")
    roster_p.add_argument("--state", type=Path, default=argparse.SUPPRESS, help="单局账本路径。")
    roster_p.add_argument("--need-pact", help="筛选可补充该盟约的未持有低阶干员（优先排序高优叠层手）。")
    roster_p.add_argument("--round", type=int, help="当前回合数（<9 回合自动提示小盟约优先级高于大盟约）。")

    econ_p = subparsers.add_parser("economy", parents=[common], help="核算升级、刷新、买卖动作链资金余缺。")
    econ_p.add_argument("--gold", type=int, required=True, help="当前可用资金。")
    econ_p.add_argument("--upgrade-cost", type=int, default=0, help="本次调度中心升级费用。")
    econ_p.add_argument("--refresh-cost", type=int, default=1, help="单次付费刷新费用（默认 1）。")
    econ_p.add_argument(
        "--refresh-count",
        type=int,
        default=0,
        help="计划付费刷新次数（默认 0；奥斯塔/忍冬/灵知/机变等免费或特殊刷新请排除）。",
    )
    econ_p.add_argument(
        "--buy",
        nargs="*",
        default=[],
        help="拟购买干员或物品（干员自动读取表载售价，也可写成 名称:价格 覆盖标价）。",
    )
    econ_p.add_argument("--sell-count", type=int, default=0, help="计划按默认 1 金售出的普通干员数。")
    econ_p.add_argument(
        "--sell-special",
        nargs="*",
        default=[],
        help="特殊卖价干员（如 温蒂=3 海沫=4）。",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    qo.configure_utf8_stdio()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "state":
            result = rs.handle_state(args)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        game_data = parse_game_data(args.data_file)
        if args.command == "lookup":
            errors = verify_game_data(game_data) if args.verify else []
            result = {
                "pacts": [r for n, r in game_data["pacts"].items() if args.pact is None or args.pact in n] if args.pact is not None or args.equip is None else [],
                "equipment": [r for n, r in game_data["equipment"].items() if args.equip is None or args.equip in n] if args.equip is not None or args.pact is None else [],
                "warnings": game_data["warnings"], "errors": errors, "source": game_data["source"],
            }
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                if args.verify:
                    print(f"数据校验：{'失败' if errors else '通过'}；{len(game_data['pacts'])} 条盟约，{len(game_data['equipment'])} 条装备；{len(game_data['warnings'])} 条待核对/降级提示。")
                for row in result["pacts"]:
                    base = row['threshold'] if row['threshold'] is not None else '待核对'
                    advanced = row['advanced_threshold'] if row['advanced_threshold'] is not None else ('待核对' if row.get('advanced_unknown') else '—')
                    bench = {True: '是', False: '否', None: '待核对'}[row['bench_counted']]
                    print(f"{row['name']} | {row['category']} | 基础 {base} / 进阶 {advanced} | 整备区计入 {bench} | {row['notes']}")
                for row in result["equipment"]:
                    tier = row['tier'] if row['tier'] in {'待核对', '—'} else f"{row['tier']}阶"
                    price = row['price'] if row['price'] is not None else ('待核对' if row.get('price_unknown') else '—')
                    print(f"{row['name']} | {tier} | 售价 {price} | {row['type']} | {row['upgrade']} | {row['notes']}")
                for message in result["warnings"] + errors:
                    print(f"提示：{message}")
            return 2 if errors else 0

        doc = qo.parse_operators_markdown(args.file)
        if args.command == "roster":
            state = rs.load_state(args.state) if args.use_state else None
            progress = state["progress"] if state else {}
            field = args.field if args.field is not None else progress.get("field", [])
            bench = args.bench if args.bench is not None else progress.get("bench", [])
            round_num = args.round if args.round is not None else progress.get("round")
            if round_num is not None and round_num < 1:
                raise ValueError("回合数必须为正整数。")
            if state:
                # 推演用快照；从不保存命令行临时覆盖。
                state["progress"] = dict(progress, field=field, bench=bench, round=round_num)
            result = analyze_roster(
                doc,
                field_tokens=field,
                bench_tokens=bench,
                need_pact=args.need_pact,
                round_num=round_num,
                game_data=game_data,
                state=state,
            )
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(format_roster_text(result))
            return 0

        if args.command == "economy":
            result = analyze_economy(
                doc,
                gold=args.gold,
                upgrade_cost=args.upgrade_cost,
                refresh_cost=args.refresh_cost,
                refresh_count=args.refresh_count,
                buy_tokens=args.buy,
                sell_count=args.sell_count,
                sell_special=args.sell_special,
                game_data=game_data,
            )
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(format_economy_text(result))
            return 2 if result["unknown_buys"] else 0
    except (ValueError, OSError, UnicodeError) as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
