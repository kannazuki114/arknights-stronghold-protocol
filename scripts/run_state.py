"""单局简报 JSON 账本。只有显式 state 命令写入，诊断调用只读。"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
DEFAULT_STATE_PATH = Path(__file__).resolve().parents[1] / '.runtime' / 'run_state.json'
CORE_PACTS = frozenset({
    '维多利亚', '谢拉格', '阿戈尔', '萨尔贡', '卡西米尔',
    '乌萨斯', '炎', '莱塔尼亚', '叙拉古', '伊比利亚',
})


def _normalized_text(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError('输入文字不能是空字符串或仅含空白。')
    return cleaned


def _normalize_input(value):
    if isinstance(value, str): return _normalized_text(value)
    if isinstance(value, list): return [_normalized_text(item) for item in value]
    return value


def new_state() -> dict:
    return {
        'schema_version': 1,
        'updated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'briefing': {
            'goal': '稳定通关', 'mode': '未知', 'difficulty': '未知', 'map': '未知',
            'final_boss': '未知', 'special_enemies': [], 'banned_pacts': [],
            'strategy': '未知', 'coop': {'enabled': False, 'mirror_right': False},
        },
        'progress': {
            'round': None, 'hp': None, 'depot_level': None, 'mutations': [],
            'frozen_shop': [], 'field': [], 'bench': [],
        },
        'recent_issues': [],
    }


def validate_state(state: object) -> dict:
    """严格 schema v1：未知和缺失字段均报错，绝不静默丢弃。"""
    template = new_state()

    def structure(value, expected, path):
        if isinstance(expected, dict):
            if not isinstance(value, dict) or value.keys() != expected.keys():
                raise ValueError(f'账本 {path} 字段不完整或含未知字段。')
            for key, child in expected.items(): structure(value[key], child, f'{path}.{key}')
        elif expected is None:
            if value is not None and type(value) is not int:
                raise ValueError(f'账本 {path} 须为整数或 null。')
        elif type(value) is not type(expected):
            raise ValueError(f'账本 {path} 类型错误。')
        elif isinstance(expected, str):
            if not value or value != value.strip():
                raise ValueError(f'账本 {path} 须为无首尾空白的非空文字。')
        elif isinstance(expected, list) and path != 'root.recent_issues':
            if any(not isinstance(x, str) or not x or x != x.strip() for x in value):
                raise ValueError(f'账本 {path} 须为无首尾空白的非空字符串列表。')

    structure(state, template, 'root')
    if state['schema_version'] != 1:
        raise ValueError('不支持的账本 schema_version，要求 1。')
    banned = state['briefing']['banned_pacts']
    if any(pact not in CORE_PACTS for pact in banned) or len(banned) != len(set(banned)):
        raise ValueError('账本 banned_pacts 须为不重复的十个核心盟约名称；不能填写小盟约或未知名称。')
    try:
        stamp = datetime.fromisoformat(state['updated_at'])
        if stamp.tzinfo is None: raise ValueError()
    except ValueError as exc:
        raise ValueError('账本 updated_at 须包含时区。') from exc
    progress = state['progress']
    for key, minimum, maximum in [('round', 1, None), ('hp', 0, None), ('depot_level', 1, 6)]:
        value = progress[key]
        if value is not None and (value < minimum or (maximum is not None and value > maximum)):
            raise ValueError(f'账本 progress.{key} 超出有效范围。')
    if state['briefing']['coop']['mirror_right'] and not state['briefing']['coop']['enabled']:
        raise ValueError('右侧镜像要求联合模式 coop.enabled=true。')
    if len(state['recent_issues']) > 3:
        raise ValueError('账本 recent_issues 最多保留 3 条。')
    for issue in state['recent_issues']:
        if (not isinstance(issue, dict) or issue.keys() != {'round', 'summary'}
                or type(issue['round']) is not int or issue['round'] < 1
                or not isinstance(issue['summary'], str) or not issue['summary']
                or issue['summary'] != issue['summary'].strip()):
            raise ValueError('账本 recent_issues 条目须包含正整数 round 和非空 summary。')
    return state


def load_state(path: Path | str = DEFAULT_STATE_PATH) -> dict:
    try:
        return validate_state(json.loads(Path(path).read_text(encoding='utf-8-sig')))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'无法读取账本 {path}：{exc}') from exc


def save_state(path: Path | str, state: dict) -> dict:
    validate_state(state)
    target = Path(path)
    temporary = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix=f'.{target.name}.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        raise ValueError(f'无法保存账本 {target}：{exc}') from exc
    finally:
        if temporary is not None and temporary.exists(): temporary.unlink()
    return state


def _state_path_flag(parser):
    parser.add_argument('--state', type=Path, default=argparse.SUPPRESS,
                        help='单局账本路径；多局使用不同路径。')
    parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                        help='以 JSON 输出；也可放在根命令前。')


def _briefing_flags(parser):
    for flag in ('goal', 'mode', 'difficulty', 'map', 'boss', 'strategy'):
        parser.add_argument(f'--{flag}', default=None)
    parser.add_argument('--special-enemies', nargs='*', default=None)
    parser.add_argument('--banned', nargs='*', default=None)
    parser.add_argument('--coop', action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument('--mirror-right', action=argparse.BooleanOptionalAction, default=None)


def add_state_parser(subparsers):
    parser = subparsers.add_parser('state', help='维护单局简报账本。')
    _state_path_flag(parser)
    actions = parser.add_subparsers(dest='state_action', required=True)
    for action in ('init', 'update', 'show', 'reset'):
        child = actions.add_parser(action)
        _state_path_flag(child)
        if action in ('init', 'update'): _briefing_flags(child)
        if action == 'init': child.add_argument('--force', action='store_true', help='显式覆盖已有账本。')
        if action == 'update':
            for flag in ('round', 'hp', 'depot-level'):
                child.add_argument(f'--{flag}', type=int, default=None)
            for flag in ('field', 'bench', 'freeze'):
                child.add_argument(f'--{flag}', nargs='*', default=None)
            for flag in ('add-mutation', 'remove-mutation'):
                child.add_argument(f'--{flag}', nargs='+', default=None)
            child.add_argument('--issue', default=None)
    return parser


def handle_state(args) -> dict:
    path = Path(getattr(args, 'state', DEFAULT_STATE_PATH))
    action = args.state_action
    if action == 'show': return load_state(path)
    if action == 'init' and path.exists() and not args.force:
        raise ValueError('账本已存在；请使用 update，或显式 --force 重新建档。')
    state = load_state(path) if action == 'update' else new_state()
    if action in ('init', 'update'):
        for source, key in [('goal', 'goal'), ('mode', 'mode'), ('difficulty', 'difficulty'),
                            ('map', 'map'), ('boss', 'final_boss'), ('strategy', 'strategy'),
                            ('special_enemies', 'special_enemies'), ('banned', 'banned_pacts')]:
            value = getattr(args, source, None)
            if value is not None:
                value = _normalize_input(value)
                if key == 'banned_pacts': value = list(dict.fromkeys(value))
                state['briefing'][key] = value
        for source, key in [('coop', 'enabled'), ('mirror_right', 'mirror_right')]:
            value = getattr(args, source, None)
            if value is not None: state['briefing']['coop'][key] = value
        if args.coop is False and args.mirror_right is None:
            state['briefing']['coop']['mirror_right'] = False
    if action == 'update':
        for source, key in [('round', 'round'), ('hp', 'hp'), ('depot_level', 'depot_level'),
                            ('field', 'field'), ('bench', 'bench'), ('freeze', 'frozen_shop')]:
            value = getattr(args, source, None)
            if value is not None: state['progress'][key] = _normalize_input(value)
        mutations = state['progress']['mutations']
        for value in _normalize_input(args.add_mutation or []):
            if value not in mutations: mutations.append(value)
        removals = _normalize_input(args.remove_mutation or [])
        state['progress']['mutations'] = [v for v in mutations if v not in removals]
        if args.issue is not None:
            if state['progress']['round'] is None:
                raise ValueError('记录问题前须提供当前 --round。')
            state['recent_issues'].append({'round': state['progress']['round'], 'summary': _normalized_text(args.issue)})
            state['recent_issues'] = state['recent_issues'][-3:]
    state['updated_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    return save_state(path, state)
