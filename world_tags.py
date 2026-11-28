# -*- coding: utf-8 -*-
"""
世界书标签系统 — 默认值、清理、截断、格式化显示
"""

import json

from game_data import WORLD_TAG_DEFAULTS


def get_world_tags(world):
    """获取世界的初始标签（从预设默认值中复制）"""
    wid = world.get('id', '')
    tags = WORLD_TAG_DEFAULTS.get(wid)
    if tags:
        return json.loads(json.dumps(tags))
    parent = world.get('parent')
    if parent and parent in WORLD_TAG_DEFAULTS:
        return json.loads(json.dumps(WORLD_TAG_DEFAULTS[parent]))
    return {}


def _clean_world_tags(tags):
    """递归清理世界书标签：移除值为 None 的标签和空的分类。"""
    if not isinstance(tags, dict):
        return tags
    cleaned = {}
    for k, v in tags.items():
        if isinstance(v, dict):
            inner = {sk: sv for sk, sv in v.items() if sv is not None}
            if inner:
                cleaned[k] = inner
        elif v is not None:
            cleaned[k] = v
    return cleaned


def limit_world_tags(tags, max_tags=7):
    """限制世界书总标签数不超过 max_tags（默认 7 项）"""
    cleaned = _clean_world_tags(tags)
    if not isinstance(cleaned, dict):
        return cleaned
    limited = {}
    count = 0
    for cat, val in cleaned.items():
        if count >= max_tags:
            break
        if isinstance(val, dict):
            inner = {}
            for tag, score in val.items():
                if count >= max_tags:
                    break
                inner[tag] = score
                count += 1
            if inner:
                limited[cat] = inner
        else:
            limited[cat] = val
            count += 1
    return limited


def format_world_tags(tags):
    """格式化世界书标签，支持预定义分类和新添加的分类"""
    if not tags:
        return ''
    predefined_labels = {
        '社会结构': '【社会结构】', '自然环境': '【自然环境】',
        '经济体系': '【经济体系】', '超自然': '【超自然】',
        '人口构成': '【人口构成】', '文化面貌': '【文化面貌】',
    }
    lines = ['\n=== 世界书 ===']
    for key, label in predefined_labels.items():
        cat = tags.get(key, {})
        if cat and isinstance(cat, dict):
            parts = [f'{k}: {v}' for k, v in cat.items()]
            lines.append(f'{label}  {" | ".join(parts)}')
    for key, cat in tags.items():
        if key in predefined_labels:
            continue
        if cat and isinstance(cat, dict):
            label = f'【{key}】'
            parts = [f'{k}: {v}' for k, v in cat.items()]
            lines.append(f'{label}  {" | ".join(parts)}')
    return '\n'.join(lines)
