#!/usr/bin/env python3
"""卫戍协议·规程干员查询与数据完整性校验工具。

零第三方依赖，仅使用 Python 3 标准库解析并检索 references/operators.md 中的
干员数据、等阶人数统计与 PRTS 校注说明。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

# 禁止在 Skill 脚本目录生成 __pycache__/*.pyc
sys.dont_write_bytecode = True

# 标准等阶顺序与预期基准人数（用于 --verify 严格校验）。
# 注意：若后续游戏更新干员池并改动 references/operators.md，
# 请同步更新此处 BENCHMARK_TIER_COUNTS / BENCHMARK_TOTAL，或校验时附加 --skip-benchmark。
TIER_ORDER = ("Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ", "Ⅵ")
BENCHMARK_TIER_COUNTS = {
    "Ⅰ": 19,
    "Ⅱ": 24,
    "Ⅲ": 27,
    "Ⅳ": 27,
    "Ⅴ": 26,
    "Ⅵ": 20,
}
BENCHMARK_TOTAL = 143

# 等阶参数别名映射（统一规范为全角罗马数字）
TIER_ALIASES = {
    "1": "Ⅰ",
    "i": "Ⅰ",
    "Ⅰ": "Ⅰ",
    "2": "Ⅱ",
    "ii": "Ⅱ",
    "Ⅱ": "Ⅱ",
    "3": "Ⅲ",
    "iii": "Ⅲ",
    "Ⅲ": "Ⅲ",
    "4": "Ⅳ",
    "iv": "Ⅳ",
    "Ⅳ": "Ⅳ",
    "5": "Ⅴ",
    "v": "Ⅴ",
    "Ⅴ": "Ⅴ",
    "6": "Ⅵ",
    "vi": "Ⅵ",
    "Ⅵ": "Ⅵ",
}

EXPECTED_NOTES_HEADER = ["校注", "站点记录与核对结果", "AI 执行口径"]
EXPECTED_COUNTS_HEADER = ["等阶", "人数"]
EXPECTED_OPERATOR_HEADER = ["干员", "盟约", "售价", "时机与类别", "初始效果", "精锐效果"]

SECTION_HEADER_RE = re.compile(r"^##\s+(.+?)\s*$")
TIER_SECTION_RE = re.compile(r"^(Ⅰ|Ⅱ|Ⅲ|Ⅳ|Ⅴ|Ⅵ)阶干员$")
NOTE_TAG_RE = re.compile(r"〔校注\s*([^〕]*)〕")
SEPARATOR_CELL_RE = re.compile(r":?-{2,}:?")


class NoteEntry:
    """PRTS 校注条目。"""

    def __init__(self, code: str, label: str, record: str, execution: str) -> None:
        self.code = code
        self.label = label
        self.record = record
        self.execution = execution

    def to_dict(self) -> dict[str, str]:
        """转换为可 JSON 序列化的字典。"""
        return {
            "code": self.code,
            "label": self.label,
            "record": self.record,
            "execution": self.execution,
        }


class OperatorRecord:
    """干员效果全表中的单条干员记录。"""

    def __init__(
        self,
        tier: str,
        name: str,
        raw_name: str,
        notes: list[str],
        pacts: str,
        price: int,
        timing: str,
        initial: str,
        elite: str,
        line_no: int,
    ) -> None:
        self.tier = tier
        self.name = name
        self.raw_name = raw_name
        self.notes = notes
        self.pacts = pacts
        self.price = price
        self.timing = timing
        self.initial = initial
        self.elite = elite
        self.line_no = line_no

    def to_dict(self) -> dict[str, object]:
        """转换为输出规范要求的字典格式。"""
        return {
            "tier": self.tier,
            "name": self.name,
            "raw_name": self.raw_name,
            "notes": self.notes,
            "pacts": self.pacts,
            "price": self.price,
            "timing": self.timing,
            "initial": self.initial,
            "elite": self.elite,
        }


class ParsedDocument:
    """完整解析 operators.md 后得到的聚合结果。"""

    def __init__(
        self,
        operators: list[OperatorRecord],
        prts_notes: dict[str, NoteEntry],
        expected_counts: dict[str, int],
        expected_total: int | None,
        actual_counts: dict[str, int],
        found_tier_sections: set[str],
        errors: list[str],
    ) -> None:
        self.operators = operators
        self.prts_notes = prts_notes
        self.expected_counts = expected_counts
        self.expected_total = expected_total
        self.actual_counts = actual_counts
        self.found_tier_sections = found_tier_sections
        self.errors = errors


def configure_utf8_stdio() -> None:
    """确保在 Windows 环境下标准输出与错误输出使用 UTF-8 编码。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def default_operators_path() -> Path:
    """返回相对于本脚本位置的默认 operators.md 路径。"""
    return Path(__file__).resolve().parent.parent / "references" / "operators.md"


def split_markdown_row(line: str) -> list[str] | None:
    """将单行 Markdown 表格按未转义的竖线拆分为单元格列表。"""
    stripped = line.strip()
    if len(stripped) < 2 or not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    inner = stripped[1:-1]
    raw_cells = re.split(r"(?<!\\)\|", inner)
    return [cell.replace(r"\|", "|").strip() for cell in raw_cells]


def is_separator_row(cells: list[str]) -> bool:
    """判断拆分后的单元格是否构成 Markdown 表头分隔行。"""
    return bool(cells) and all(bool(SEPARATOR_CELL_RE.fullmatch(cell)) for cell in cells)


def extract_operator_name_and_notes(
    raw_name: str, line_no: int, errors: list[str]
) -> tuple[str, list[str]]:
    """从干员原名中剥离〔校注 ...〕标记并提取校注字母列表。"""
    notes: list[str] = []
    for match in NOTE_TAG_RE.finditer(raw_name):
        letters = [ch.upper() for ch in re.findall(r"[A-Za-z]+", match.group(1))]
        if not letters:
            errors.append(f"第 {line_no} 行：干员 '{raw_name}' 的校注标记未包含有效字母代号。")
        for letter in letters:
            if letter not in notes:
                notes.append(letter)

    base_name = NOTE_TAG_RE.sub("", raw_name).strip()
    if any(token in base_name for token in ("〔", "〕", "校注")):
        errors.append(f"第 {line_no} 行：干员名称 '{raw_name}' 存在未闭合或异常的校注标记。")
    return base_name, notes


def parse_note_row(cells: list[str], line_no: int, prts_notes: dict[str, NoteEntry], errors: list[str]) -> None:
    """解析校注表格的单行数据。"""
    if len(cells) != 3:
        errors.append(f"第 {line_no} 行：校注表格列数异常，预期 3 列，实际 {len(cells)} 列。")
        return

    label, record, execution = cells
    if not label or not record or not execution:
        errors.append(f"第 {line_no} 行：校注表格存在空字段。")
        return

    code_match = re.match(r"^([A-Za-z]+)\b", label)
    if not code_match:
        errors.append(f"第 {line_no} 行：无法从校注标签 '{label}' 提取字母代号。")
        return

    code = code_match.group(1).upper()
    if code in prts_notes:
        errors.append(f"第 {line_no} 行：重复定义校注 '{code}'。")
        return
    prts_notes[code] = NoteEntry(code=code, label=label, record=record, execution=execution)


def parse_count_row(
    cells: list[str],
    line_no: int,
    expected_counts: dict[str, int],
    errors: list[str],
) -> int | None:
    """解析『等阶与人数』表格的单行数据，若是合计行则返回总人数。"""
    if len(cells) != 2:
        errors.append(f"第 {line_no} 行：等阶与人数表格列数异常，预期 2 列，实际 {len(cells)} 列。")
        return None

    tier_label, count_str = cells
    if not tier_label or not count_str:
        errors.append(f"第 {line_no} 行：等阶与人数表格存在空字段。")
        return None

    if not re.fullmatch(r"\d+", count_str):
        errors.append(f"第 {line_no} 行：等阶人数 '{count_str}' 不是有效整数。")
        return None

    count_val = int(count_str)
    if tier_label == "合计":
        return count_val
    if tier_label in BENCHMARK_TIER_COUNTS:
        if tier_label in expected_counts:
            errors.append(f"第 {line_no} 行：等阶 '{tier_label}' 在汇总表中重复出现。")
        else:
            expected_counts[tier_label] = count_val
    else:
        errors.append(f"第 {line_no} 行：等阶与人数表包含未识别的等阶 '{tier_label}'。")
    return None


def parse_operator_row(
    tier: str,
    cells: list[str],
    line_no: int,
    operators: list[OperatorRecord],
    actual_counts: dict[str, int],
    errors: list[str],
) -> None:
    """解析单名干员的 6 列表格行并做基础字段校验。"""
    if len(cells) != 6:
        errors.append(
            f"第 {line_no} 行（{tier}阶）：列数异常，预期 6 列，实际 {len(cells)} 列。"
        )
        return

    raw_name, pacts, price_str, timing, initial, elite = cells
    base_name, notes = extract_operator_name_and_notes(raw_name, line_no, errors)

    required_fields = {
        "干员": base_name,
        "干员原文": raw_name,
        "盟约": pacts,
        "售价": price_str,
        "时机与类别": timing,
        "初始效果": initial,
        "精锐效果": elite,
    }
    empty_fields = [field_name for field_name, val in required_fields.items() if not val]
    if empty_fields:
        errors.append(
            f"第 {line_no} 行（{tier}阶）：关键字段为空：{', '.join(empty_fields)}。"
        )
        return

    if not re.fullmatch(r"\d+", price_str):
        errors.append(f"第 {line_no} 行（{tier}阶干员 {base_name}）：售价 '{price_str}' 不是有效整数。")
        return

    operators.append(
        OperatorRecord(
            tier=tier,
            name=base_name,
            raw_name=raw_name,
            notes=notes,
            pacts=pacts,
            price=int(price_str),
            timing=timing,
            initial=initial,
            elite=elite,
            line_no=line_no,
        )
    )
    actual_counts[tier] = actual_counts.get(tier, 0) + 1


def parse_operators_markdown(file_path: Path) -> ParsedDocument:
    """读取并解析 operators.md 中的校注表、人数汇总表与各阶干员表。"""
    content = file_path.read_text(encoding="utf-8")
    lines = content.splitlines()

    operators: list[OperatorRecord] = []
    prts_notes: dict[str, NoteEntry] = {}
    expected_counts: dict[str, int] = {}
    expected_total: int | None = None
    actual_counts: dict[str, int] = {tier: 0 for tier in TIER_ORDER}
    found_tier_sections: set[str] = set()
    errors: list[str] = []

    section_kind: str | None = None
    section_tier: str | None = None
    # 状态机：idle -> header_seen -> in_rows -> closed
    table_state = "idle"
    found_notes_table = False
    found_counts_table = False

    def expected_header_for_section() -> list[str] | None:
        if section_kind == "notes":
            return EXPECTED_NOTES_HEADER
        if section_kind == "counts":
            return EXPECTED_COUNTS_HEADER
        if section_kind == "tier":
            return EXPECTED_OPERATOR_HEADER
        return None

    for line_no, raw_line in enumerate(lines, start=1):
        section_match = SECTION_HEADER_RE.match(raw_line.strip())
        if section_match:
            if table_state == "header_seen":
                errors.append(f"第 {line_no} 行前：表格缺少分隔行。")
            title = section_match.group(1)
            table_state = "idle"
            section_tier = None
            tier_match = TIER_SECTION_RE.match(title)
            if title == "使用方法与校注":
                section_kind = "notes"
            elif title == "等阶与人数":
                section_kind = "counts"
            elif tier_match:
                section_kind = "tier"
                section_tier = tier_match.group(1)
                found_tier_sections.add(section_tier)
            else:
                section_kind = None
            continue

        if section_kind is None:
            continue

        stripped = raw_line.strip()
        if not stripped.startswith("|"):
            # 非表格行结束当前正在解析的表格；若只读到表头未见分隔行则记错
            if table_state == "header_seen":
                errors.append(f"第 {line_no} 行：表头后缺少 Markdown 分隔行。")
                table_state = "closed"
            elif table_state == "in_rows":
                table_state = "closed"
            continue

        cells = split_markdown_row(raw_line)
        if cells is None:
            errors.append(f"第 {line_no} 行：表格行格式异常（缺少结尾 '|'）。")
            continue

        if table_state == "closed":
            errors.append(f"第 {line_no} 行：同一章节内出现多余或被空行打断的表格行。")
            continue

        if table_state == "idle":
            expected_header = expected_header_for_section()
            if expected_header is not None and cells != expected_header:
                errors.append(
                    f"第 {line_no} 行：表头不匹配，预期 {expected_header}，实际 {cells}。"
                )
            table_state = "header_seen"
            if section_kind == "notes":
                found_notes_table = True
            elif section_kind == "counts":
                found_counts_table = True
            continue

        if table_state == "header_seen":
            expected_header = expected_header_for_section()
            if not is_separator_row(cells):
                errors.append(f"第 {line_no} 行：表头后未找到合法分隔行。")
            elif expected_header is not None and len(cells) != len(expected_header):
                errors.append(
                    f"第 {line_no} 行：分隔行列数异常，预期 {len(expected_header)} 列，实际 {len(cells)} 列。"
                )
            table_state = "in_rows"
            continue

        # 处理正式数据行 (table_state == "in_rows")
        if section_kind == "notes":
            parse_note_row(cells, line_no, prts_notes, errors)
        elif section_kind == "counts":
            total_val = parse_count_row(cells, line_no, expected_counts, errors)
            if total_val is not None:
                if expected_total is not None:
                    errors.append(f"第 {line_no} 行：『合计』行重复出现。")
                else:
                    expected_total = total_val
        elif section_kind == "tier" and section_tier is not None:
            parse_operator_row(section_tier, cells, line_no, operators, actual_counts, errors)

    if table_state == "header_seen":
        errors.append("文件末尾：表格缺少分隔行与数据。")
    if not found_notes_table:
        errors.append("缺少『## 使用方法与校注』中的校注表格。")
    if not found_counts_table:
        errors.append("缺少『## 等阶与人数』中的人数统计表格。")

    return ParsedDocument(
        operators=operators,
        prts_notes=prts_notes,
        expected_counts=expected_counts,
        expected_total=expected_total,
        actual_counts=actual_counts,
        found_tier_sections=found_tier_sections,
        errors=errors,
    )


def verify_document(doc: ParsedDocument, skip_benchmark: bool = False) -> list[str]:
    """执行全量完整性校验，返回所有发现的错误列表。"""
    errors = list(doc.errors)

    missing_sections = [t for t in TIER_ORDER if t not in doc.found_tier_sections]
    if missing_sections:
        errors.append(f"缺少以下等阶干员章节：{', '.join(f'{t}阶干员' for t in missing_sections)}。")

    # 检查『等阶与人数』表自身与基准（19, 24, 27, 27, 26, 20, total=143）一致性
    for tier in TIER_ORDER:
        if tier not in doc.expected_counts:
            errors.append(f"『等阶与人数』表缺少 {tier} 阶记录。")
        elif not skip_benchmark and doc.expected_counts[tier] != BENCHMARK_TIER_COUNTS[tier]:
            errors.append(
                f"『等阶与人数』表中 {tier} 阶预期人数为 {doc.expected_counts[tier]}，"
                f"与基准值 {BENCHMARK_TIER_COUNTS[tier]} 不一致（若已更新干员池，请同步调整脚本顶部常量或使用 --skip-benchmark）。"
            )

    if doc.expected_total is None:
        errors.append("『等阶与人数』表缺少『合计』行。")
    else:
        table_sum = sum(doc.expected_counts.values())
        if table_sum != doc.expected_total:
            errors.append(
                f"『等阶与人数』表各阶之和（{table_sum}）与合计行（{doc.expected_total}）不一致。"
            )
        if not skip_benchmark and doc.expected_total != BENCHMARK_TOTAL:
            errors.append(
                f"『等阶与人数』表合计人数为 {doc.expected_total}，与基准总数 {BENCHMARK_TOTAL} 不一致"
                "（若已更新干员池，请同步调整脚本顶部常量或使用 --skip-benchmark）。"
            )

    # 严格比对实际解析行数与『等阶与人数』表及基准值
    for tier in TIER_ORDER:
        actual = doc.actual_counts.get(tier, 0)
        expected_from_table = doc.expected_counts.get(tier)
        benchmark = BENCHMARK_TIER_COUNTS[tier]
        if expected_from_table is not None and actual != expected_from_table:
            errors.append(
                f"{tier}阶实际解析干员数为 {actual}，与『等阶与人数』表（{expected_from_table}）不一致。"
            )
        elif not skip_benchmark and actual != benchmark:
            errors.append(
                f"{tier}阶实际解析干员数为 {actual}，与基准值（{benchmark}）不一致。"
            )

    actual_total = len(doc.operators)
    if doc.expected_total is not None and actual_total != doc.expected_total:
        errors.append(
            f"实际解析总干员数为 {actual_total}，与『等阶与人数』表合计（{doc.expected_total}）不一致。"
        )
    elif not skip_benchmark and actual_total != BENCHMARK_TOTAL:
        errors.append(f"实际解析总干员数为 {actual_total}，与基准总数（{BENCHMARK_TOTAL}）不一致。")

    # 检查干员引用的所有校注代号是否均在校注表内定义
    for op in doc.operators:
        for code in op.notes:
            if code not in doc.prts_notes:
                errors.append(
                    f"第 {op.line_no} 行（{op.raw_name}）：引用了未在校注表定义的校注 '{code}'。"
                )

    return errors


def resolve_tier(tier_input: str) -> str:
    """将用户输入的等阶参数（如 1/I/Ⅰ/Ⅴ阶）规范化为全角罗马数字。"""
    cleaned = tier_input.strip()
    if cleaned.endswith("阶干员"):
        cleaned = cleaned[:-3].strip()
    elif cleaned.endswith("阶"):
        cleaned = cleaned[:-1].strip()

    normalized = TIER_ALIASES.get(cleaned.lower()) or TIER_ALIASES.get(cleaned)
    if not normalized:
        raise ValueError(
            f"无效的等阶参数 '{tier_input}'。支持：Ⅰ/Ⅱ/Ⅲ/Ⅳ/Ⅴ/Ⅵ 或 1/2/3/4/5/6。"
        )
    return normalized


def normalize_name_query(query: str) -> str:
    """剥离查询词中的〔校注 ...〕并转为小写，用于与基础干员名比对。"""
    return NOTE_TAG_RE.sub("", query).strip().lower()


def filter_operators(
    operators: list[OperatorRecord],
    names: list[str] | None = None,
    pact: str | None = None,
    tier: str | None = None,
    timing: str | None = None,
    keyword: str | None = None,
) -> list[OperatorRecord]:
    """按组合条件筛选干员列表（多个非空参数之间取交集）。"""
    normalized_tier = resolve_tier(tier) if tier is not None else None

    normalized_names: list[str] = []
    if names:
        normalized_names = [normalize_name_query(n) for n in names]
        normalized_names = [n for n in normalized_names if n]
        if not normalized_names:
            raise ValueError("--name 参数未包含有效的干员名称。")

    pact_q = pact.strip().lower() if pact else None
    timing_q = timing.strip().lower() if timing else None
    keyword_q = keyword.strip().lower() if keyword else None

    matched: list[OperatorRecord] = []
    for op in operators:
        if normalized_tier is not None and op.tier != normalized_tier:
            continue

        if normalized_names:
            op_name_lower = op.name.lower()
            if not any(q == op_name_lower or q in op_name_lower for q in normalized_names):
                continue

        if pact_q is not None and pact_q not in op.pacts.lower():
            continue

        if timing_q is not None and timing_q not in op.timing.lower():
            continue

        if keyword_q is not None:
            searchable = (
                op.name,
                op.raw_name,
                op.pacts,
                op.timing,
                op.initial,
                op.elite,
            )
            if not any(keyword_q in field.lower() for field in searchable):
                continue

        matched.append(op)

    return matched


def collect_referenced_notes(
    operators: list[OperatorRecord], prts_notes: dict[str, NoteEntry]
) -> dict[str, NoteEntry]:
    """收集命中干员所涉及的所有 PRTS 校注详情并按代号排序。"""
    codes: set[str] = set()
    for op in operators:
        codes.update(op.notes)
    return {code: prts_notes[code] for code in sorted(codes) if code in prts_notes}


def format_query_text(
    operators: list[OperatorRecord], prts_notes: dict[str, NoteEntry]
) -> str:
    """将干员查询结果及关联 PRTS 校注格式化为易读文本。"""
    if not operators:
        return "未找到符合条件的干员。"

    lines = [f"共找到 {len(operators)} 名干员：", ""]
    for op in operators:
        note_badge = f"  [校注: {', '.join(op.notes)}]" if op.notes else ""
        lines.append(f"[{op.tier}阶] {op.raw_name}{note_badge}")
        lines.append(
            f"  盟约: {op.pacts} | 售价: {op.price} | 时机与类别: {op.timing}"
        )
        lines.append(f"  初始效果: {op.initial}")
        lines.append(f"  精锐效果: {op.elite}")
        lines.append("")

    referenced_notes = collect_referenced_notes(operators, prts_notes)
    if referenced_notes:
        lines.append("--- PRTS 校注详情 ---")
        for code, entry in referenced_notes.items():
            lines.append(f"[校注 {code}] {entry.label}")
            lines.append(f"  站点记录与核对结果: {entry.record}")
            lines.append(f"  AI 执行口径: {entry.execution}")

    return "\n".join(lines).rstrip()


def format_verify_text(
    file_path: Path,
    doc: ParsedDocument,
    errors: list[str],
    skip_benchmark: bool = False,
) -> str:
    """将完整性校验结果格式化为终端摘要报告。"""
    status = "通过" if not errors else "失败"
    mode_note = "（已跳过基准比对）" if skip_benchmark else ""
    lines = [f"数据完整性校验{status}{mode_note}：{file_path}", "各阶人数统计："]
    for tier in TIER_ORDER:
        actual = doc.actual_counts.get(tier, 0)
        table_expected = doc.expected_counts.get(tier, "-")
        benchmark_str = "已跳过比对" if skip_benchmark else str(BENCHMARK_TIER_COUNTS[tier])
        lines.append(
            f"  {tier}阶: 实际 {actual} / 表载 {table_expected} / 基准 {benchmark_str}"
        )

    total_expected = doc.expected_total if doc.expected_total is not None else "-"
    total_benchmark_str = "已跳过比对" if skip_benchmark else str(BENCHMARK_TOTAL)
    lines.append(
        f"  合计: 实际 {len(doc.operators)} / 表载 {total_expected} / 基准 {total_benchmark_str}"
    )

    note_codes = ", ".join(sorted(doc.prts_notes.keys())) or "无"
    lines.append(f"校注定义: {len(doc.prts_notes)} 条 ({note_codes})")

    if errors:
        lines.append("")
        lines.append(f"发现 {len(errors)} 项问题：")
        for idx, err in enumerate(errors, start=1):
            lines.append(f"  {idx}. {err}")
    else:
        lines.append("所有干员表格式、人数统计、关键字段及校注引用校验均无异常。")

    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="查询《卫戍协议·规程》干员数据表并验证文档完整性。"
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=default_operators_path(),
        help="指定 operators.md 文件路径（默认读取 ../references/operators.md）。",
    )
    parser.add_argument(
        "--name",
        nargs="+",
        help="按干员名称查询（支持多个名称、精确或子串、不区分大小写，自动忽略校注标记）。",
    )
    parser.add_argument(
        "--pact",
        help="按盟约子串筛选（例如：维多利亚、谢拉格、助力）。",
    )
    parser.add_argument(
        "--tier",
        help="按等阶筛选（支持 Ⅰ/Ⅱ/Ⅲ/Ⅳ/Ⅴ/Ⅵ 或 1/2/3/4/5/6）。",
    )
    parser.add_argument(
        "--timing",
        help="按时机与类别子串筛选（例如：获得时、进入休整期时、休整期结束时、战斗中）。",
    )
    parser.add_argument(
        "--keyword",
        help="按关键词筛选（在干员名、盟约、时机与类别、初始效果、精锐效果中任意位置匹配）。",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出结果。",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="严格校验各阶人数（19/24/27/27/26/20，合计 143）、表格列数及关键字段完整性。",
    )
    parser.add_argument(
        "--skip-benchmark",
        action="store_true",
        help="配合 --verify 使用：跳过硬编码 143 人基准比对，仅校验文档内部表格自洽性。",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    configure_utf8_stdio()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    target_file: Path = args.file
    if not target_file.is_file():
        print(f"错误：找不到干员数据文件：{target_file}", file=sys.stderr)
        return 1

    has_filters = any(
        [args.name, args.pact, args.tier, args.timing, args.keyword]
    )
    if not args.verify and not has_filters and not args.json:
        parser.print_help()
        return 0

    doc = parse_operators_markdown(target_file)

    if args.verify:
        errors = verify_document(doc, skip_benchmark=args.skip_benchmark)
        if args.json:
            payload = {
                "ok": not errors,
                "skip_benchmark": args.skip_benchmark,
                "file": str(target_file),
                "expected_counts": doc.expected_counts,
                "expected_total": doc.expected_total,
                "actual_counts": doc.actual_counts,
                "actual_total": len(doc.operators),
                "benchmark_counts": BENCHMARK_TIER_COUNTS,
                "benchmark_total": BENCHMARK_TOTAL,
                "notes_defined": sorted(doc.prts_notes.keys()),
                "errors": errors,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                format_verify_text(
                    target_file, doc, errors, skip_benchmark=args.skip_benchmark
                )
            )
        return 0 if not errors else 1

    if doc.errors:
        print(
            f"警告：解析 {target_file} 时发现 {len(doc.errors)} 项结构问题，建议运行 --verify 检查。",
            file=sys.stderr,
        )

    try:
        matched = filter_operators(
            doc.operators,
            names=args.name,
            pact=args.pact,
            tier=args.tier,
            timing=args.timing,
            keyword=args.keyword,
        )
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        referenced_notes = collect_referenced_notes(matched, doc.prts_notes)
        payload = {
            "count": len(matched),
            "operators": [op.to_dict() for op in matched],
            "prts_notes": {
                code: entry.to_dict() for code, entry in referenced_notes.items()
            },
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_query_text(matched, doc.prts_notes))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
