# -*- coding: utf-8 -*-
"""
LLM 客户端 — 配置加载、合并、OpenAI 格式 API 调用
"""

import json
import os
import random
import re
import secrets
from pathlib import Path

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

from world_tags import get_world_tags, format_world_tags, limit_world_tags


# 历史版本写入过的硬编码密钥。一旦在配置中检出，自动轮换为随机值，
# 否则任何人都能用这个公开已知的密钥伪造 Flask session cookie。
_LEAKED_SECRET_KEYS = {'ai_life_restart_secret_key_2024'}


def ensure_config():
    """确保 config.json 存在且完整，自动补全缺失的键值对（仅在确实需要补全时才写回磁盘）"""
    config_path = Path(__file__).parent / 'config.json'
    default_config = {
        'llm': {
            'enabled': True,
            'api_base': 'https://api.openai.com/v1',
            'api_key': '',
            'model': 'gpt-3.5-turbo',
            'temperature': 0.9,
            'max_tokens': 8192,
            'json_mode': False,
            'top_p': None,
            'batch_min': 1,
            'batch_max': 3,
            'event_words': '50-150',
            'writing_style': '',
            'custom_request_body': {}
        },
        'image_gen': {
            'enabled': False,
            'api_base': 'https://api.openai.com/v1',
            'api_key': '',
            'model': 'dall-e-3',
            'size': '1024x1024',
            'quality': 'standard',
            'style': 'vivid'
        },
        'app': {
            # 首次生成配置时随机产生，写入 config.json 后保持稳定，
            # 既避免硬编码密钥，也不会每次重启都让 session 失效。
            'secret_key': secrets.token_hex(32),
            'host': '0.0.0.0',
            'port': 3000,
            'debug': False
        }
    }
    # 读取现有配置
    existing = {}
    if config_path.exists():
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        except:
            existing = {}
    # 递归补全缺失键，记录是否有变化
    changed = False

    def deep_update(default, source):
        nonlocal changed
        for key, value in default.items():
            if key not in source:
                source[key] = value
                changed = True
            elif isinstance(value, dict) and isinstance(source.get(key), dict):
                deep_update(value, source[key])
        return source

    merged = deep_update(default_config, existing)

    # 迁移：把历史遗留的硬编码密钥换成随机值
    if merged.get('app', {}).get('secret_key') in _LEAKED_SECRET_KEYS:
        merged['app']['secret_key'] = secrets.token_hex(32)
        changed = True
        print("[Security] 检测到历史硬编码 SECRET_KEY，已自动轮换为随机密钥"
              "（旧 session 将失效，这是预期行为）")

    # 仅在有缺失键补全时才写回文件，减少不必要的磁盘 I/O
    if changed or not config_path.exists():
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
    return merged


def load_config():
    """加载配置文件（自动初始化）"""
    return ensure_config()


def merge_config():
    """合并配置文件和环境变量"""
    config = load_config().get('llm', {})
    env_config = {
        'enabled': os.environ.get('LLM_ENABLED', None),
        'api_base': os.environ.get('LLM_API_BASE', None),
        'api_key': os.environ.get('LLM_API_KEY', None),
        'model': os.environ.get('LLM_MODEL', None),
        'temperature': os.environ.get('LLM_TEMPERATURE', None),
        'max_tokens': os.environ.get('LLM_MAX_TOKENS', None),
        'custom_request_body': os.environ.get('LLM_CUSTOM_BODY', None),
    }
    for key, value in env_config.items():
        if value is not None:
            if key == 'enabled':
                config[key] = value.lower() == 'true'
            elif key == 'temperature':
                config[key] = float(value)
            elif key == 'max_tokens':
                config[key] = int(value)
            elif key == 'custom_request_body':
                try:
                    config[key] = json.loads(value)
                except:
                    pass
            else:
                config[key] = value

    config.setdefault('enabled', False)
    config.setdefault('api_base', 'https://api.openai.com/v1')
    config.setdefault('api_key', '')
    config.setdefault('model', 'gpt-3.5-turbo')
    config.setdefault('temperature', 0.9)
    config.setdefault('max_tokens', 8192)
    config.setdefault('json_mode', False)
    config.setdefault('top_p', None)
    config.setdefault('batch_min', 1)
    config.setdefault('batch_max', 3)
    config.setdefault('event_words', '50-150')
    config.setdefault('writing_style', '')
    config.setdefault('custom_request_body', {})
    return config


class LLMClient:
    """OpenAI 格式的 LLM 客户端"""

    def __init__(self, config):
        self.config = config
        self.enabled = config['enabled'] and config['api_key'] and HAS_REQUESTS
        self.custom_body = config.get('custom_request_body', {})

    def _make_request(self, messages, override=None):
        """发送请求到 LLM API。

        override 的判定：override 非空且含 api_key 且 (override.enabled 或全局 enabled) 为 True。
        这样即使 override 里没有 enabled 字段，只要配置了 key 且在 guard 中被认为启用，就优先用 override。
        """
        use_override = (
            override
            and override.get('api_key', '').strip()
            and (override.get('enabled', False) or self.enabled)
        )
        if use_override:
            cfg = override
            url_base = cfg.get('api_base', '') or self.config.get('api_base', '')
            url = f"{url_base.rstrip('/')}/chat/completions"
            body = cfg.get('custom_request_body', {})
            if not cfg.get('model'):
                cfg['model'] = self.config.get('model', '')
            if not cfg.get('api_key'):
                cfg['api_key'] = self.config.get('api_key', '')
        else:
            cfg = self.config
            url = f"{cfg['api_base'].rstrip('/')}/chat/completions"
            body = self.custom_body

        request_body = {
            'model': cfg.get('model', ''),
            'messages': messages,
            'temperature': float(cfg.get('temperature', 0.9)),
            'max_tokens': max(int(cfg.get('max_tokens', 8192)), 2048),
        }
        if cfg.get('top_p') is not None:
            body = {**body, 'top_p': float(cfg['top_p'])}
        # JSON 模式：session override 显式设置优先，否则用全局 config
        if override and 'json_mode' in override:
            effective_json_mode = override['json_mode']
        else:
            effective_json_mode = cfg.get('json_mode', False)
        if effective_json_mode and 'response_format' not in body:
            body = {**body, 'response_format': {'type': 'json_object'}}
        if body:
            request_body.update(body)

        return requests.post(
            url,
            headers={
                'Authorization': f"Bearer {cfg.get('api_key', '')}",
                'Content-Type': 'application/json',
            },
            json=request_body,
            timeout=3600
        )

    def _parse_json_response(self, content):
        """从 LLM 响应中提取 JSON（兼容 ```json / json:## 等 Markdown 包裹与前后杂文）"""
        if not content or not isinstance(content, str):
            return None
        text = content.strip()

        # 1. 优先提取 ```...``` 代码块内容
        for block in re.findall(r'```(?:[^\n`]*)\n?(.*?)```', text, flags=re.DOTALL):
            cleaned = re.sub(r'^\s*json\s*[:#]*\s*', '', block.strip(), flags=re.IGNORECASE)
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

        # 2. 去掉常见前缀/围栏后直接解析
        stripped = re.sub(r'```(?:json[^\n]*)?', '', text, flags=re.IGNORECASE).replace('```', '').strip()
        stripped = re.sub(r'^\s*json\s*[:#]+\s*', '', stripped, flags=re.IGNORECASE)
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # 3. 用 raw_decode 从每个 '{' 尝试精确截取首个合法 JSON 对象（忽略尾部杂文或多余 '}'）
        decoder = json.JSONDecoder()
        pos = 0
        while True:
            idx = stripped.find('{', pos)
            if idx < 0:
                break
            try:
                obj, _ = decoder.raw_decode(stripped, idx)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
            pos = idx + 1
        return None

    def generate_events_batch(self, world, game_state, override=None):
        """使用 LLM 生成批量人生事件 + 一个选择点"""
        if not self._is_llm_usable(override):
            return None

        try:
            traits = game_state.get('traits', {})
            current_year = game_state.get('current_year', 0)
            is_level_mode = world.get('level_mode', False) or world.get('parent') == 'backrooms'
            current_level = game_state.get('current_level') or world.get('initial_level', 'Level 0')
            gender = game_state.get('gender', {}).get('name', '未知')
            history = game_state.get('history', [])
            talents = game_state.get('talents', [])
            background = game_state.get('background', '')

            trait_text = '，'.join([f'{k}: {v}' for k, v in traits.items()])
            batch_min = (override or {}).get('batch_min', self.config.get('batch_min', 1))
            batch_max = (override or {}).get('batch_max', self.config.get('batch_max', 3))
            batch_size = random.randint(batch_min, batch_max)
            world_traits = world.get('traits', ['容貌', '智力', '体质', '家境'])
            tc_example = ', '.join([f'\"{t}\": 0' for t in world_traits])

            talent_text = '无'
            if talents:
                parts = []
                for t in talents:
                    effects = t.get('effect', {})
                    if effects:
                        eff_str = '，'.join([f'{k}+{v}' for k, v in effects.items()])
                        parts.append(f'{t["name"]}({eff_str})')
                    else:
                        parts.append(t['name'])
                talent_text = '，'.join(parts)

            race = game_state.get('race', {})
            custom_race = game_state.get('custom_race', '')
            custom_race_desc = game_state.get('custom_race_desc', '')
            race_text = ''
            if custom_race:
                race_text = f'自定义种族：{custom_race}'
                if custom_race_desc:
                    race_text += f'（{custom_race_desc}）'
            elif race:
                race_text = f'种族：{race.get("name", "未知")}'
                if race.get('desc'):
                    race_text += f'（{race["desc"]}）'
                if race.get('effect'):
                    race_text += f'，种族特性：{race["effect"]}'

            # 历史文本分成两段，为的是让 LLM 前缀缓存尽可能命中：
            #   history_text          —— 只增不改（append-only），可以进入缓存前缀
            #   recent_detail_text    —— 滑动窗口，每回合内容都变，必须放在提示词末尾
            # 注意 background 也放进 history_text，它整局不变。
            history_text = ''
            recent_detail_text = ''
            if background:
                history_text += f'身世：{background}\n\n'

            # 实验性功能：使用事件日志替代完整历史
            use_journal = (override or {}).get('use_journal', False)
            if use_journal:
                journal = game_state.get('journal', [])
                if journal:
                    # 日志条目只追加不重排（见 routes/api.py 的 journal.append），因此可缓存
                    history_text += '关键事件摘要：\n'
                    for entry in journal:
                        tags_str = f' [{", ".join(entry.get("tags", []))}]' if entry.get('tags') else ''
                        y_val = entry.get('level') or entry.get('year', '?')
                        unit_str = '' if is_level_mode else world.get('time_unit', '岁')
                        history_text += f"· {y_val}{unit_str}：{entry.get('title', '?')}{tags_str}\n"
                    history_text += '\n'
                    # 仍然保留最近3轮的完整事件（滑动窗口 → 放进易变段）
                    if history:
                        recent = history[-3:] if len(history) > 3 else history
                        recent_detail_text += '最近事件详情：\n'
                        for idx, record in enumerate(recent, 1):
                            y_val = record.get('level') or record.get('year', idx)
                            unit_str = '' if is_level_mode else world.get('time_unit', '岁')
                            recent_detail_text += f"{y_val}{unit_str}：{record.get('event', '')}\n\n"
            else:
                if history:
                    history_text += '历程记录：\n' if is_level_mode else '人生历程：\n'
                    for idx, record in enumerate(history, 1):
                        y_val = record.get('level') or record.get('year', idx)
                        unit_str = '' if is_level_mode else world.get('time_unit', '岁')
                        history_text += f"{y_val}{unit_str}：{record.get('event', '')}\n\n"

            world_tags = game_state.get('world_tags') or get_world_tags(world)
            tags_text = format_world_tags(world_tags)

            event_words = (override or {}).get('event_words') or self.config.get('event_words', '50-150')
            writing_style = (override or {}).get('writing_style') or self.config.get('writing_style', '')
            style_map = {'史诗': '具有史诗感，宏大叙事，气势磅礴', '俏皮': '轻松幽默，古灵精怪，带点调侃', '细腻': '情感丰富，心理描写入微，语言优美'}
            style_desc = style_map.get(writing_style, '简洁明了')

            # [注意] 前缀缓存关键区：system_prompt 必须对同一世界保持逐字节稳定。
            # 任何逐回合变化的内容（世界书标签、本批年数、当前年份）都不能出现在这里，
            # 否则每回合都会让后面约 4000 字的规则文本整体失去缓存命中。
            # 逐回合变化的状态统一放到 user 消息末尾的「本回合状态」区。
            system_prompt = f"""{world.get('prompt', '你是一个人生模拟游戏的叙事者。')}

═══════════════════════════════════════
  核心叙事规则
═══════════════════════════════════════

【最高优先级】玩家指令与选择必须严格执行：
- 玩家自定义输入 > 命运底色 > 一切世界观保护规则与默认递增规则。玩家写了什么就发生什么，不得弱化、美化或忽略。
- 世界设定中的「不会英年早逝 / 不会无故死亡 / 缓一缓」等保护仅适用于随机剧情；一旦玩家主动选择或自定义输入包含自杀、赴死、毁灭、放弃生命等意图，必须无视一切保护规则，本批第一个事件直接判定死亡并设 finished="true"（或 "fail"）。
- 若玩家在命运底色或本回合选择中指定了特定年龄、跳岁或时间回溯，必须按玩家指定的年龄推进，不得强行按当前年龄+1。
- 高风险选项 → 承担对应后果（受伤、入狱、死亡等）；正面选项 → 向玩家期望方向发展。

【叙事质量】
1. 每次生成的年数由本回合指令给出，year 可重复（同年多事件会被合并显示）
2. 每个事件 {event_words} 字，语言 {style_desc}
3. 始终用第二人称「你」，不用角色名替代
4. 事件必须符合玩家年龄、天赋、属性
5. 前后事件严禁矛盾，保持剧情连贯
6. 世界书影响剧情：正值标签 → 优势/好事；负值标签 → 困境/坏事
7. 结合玩家天赋和属性融入叙事

【选择设计】
- 基于最后一年的事件生成 3 个选择
- 每个选择必须附带 consequence（一句话说明可能后果）
- 选择应有明显的情感倾向（mood: positive/negative/neutral）
- 最后一年事件必须是转折点或冲突点（除非 finished 不为 false）

【结局机制】
- finished 取值："false"=继续 / "true"=正常结束 / "fail"=失败结局
- 不要回避失败结局！高风险选项或失败条件满足时，大胆给出 "fail"
- finished 不为 false 时，最后一个事件必须是明确的结局描述，不留悬念
- 输出 epitaph（墓志铭/总结，20字内）

【运势值】
- fortune: 0-100 整数，表示当前主角的气运高低
- 高运势 → 好事多；低运势 → 厄运多

═══════════════════════════════════════
  人物关系系统（按需记录）
═══════════════════════════════════════

仅当本批事件中自然出现新角色或已有角色关系发生变化时记录到 relationship_changes；无变化则返回空数组 []，切勿为了凑数强行编造无关 NPC。

每个 NPC 有：
- name: NPC 名字（事件中出现的人物）
- relation: 关系类型（同学/朋友/恋人/敌人/师徒/亲属/同事/陌生人等）
- affinity: 亲密度 0-100（50=中立，>50友好，<50敌对）
- status: 状态标签（信任/怀疑/敌对/暧昧/疏远/崇拜/畏惧等）
- desc: 一句话描述该 NPC（首次出现时必填）

关系变化格式：
  新增：{{"name": "砂狼白子", "relation": "学生", "affinity": 60, "status": "信任", "desc": "沉默寡言的白发少女"}}
  修改：{{"name": "砂狼白子", "affinity_change": 10, "status": "信赖"}}
  删除：{{"name": "砂狼白子", "action": "remove"}}

示例：事件中遇到了一个老师 → 新增关系；与朋友发生争吵 → 修改亲密度和状态

═══════════════════════════════════════
  物品栏系统（根据剧情灵活使用）
═══════════════════════════════════════

当事件中出现获得/使用/丢失物品的场景时，必须记录到 inventory_changes。

物品变化格式：
  获得：{{"name": "毒药戒指", "type": "consumable", "desc": "审判庭发放的一次性暗杀工具", "effect": "按下即死"}}
  使用：{{"name": "毒药戒指", "action": "use"}}
  丢失：{{"name": "毒药戒指", "action": "remove"}}

示例：捡到武器 → 获得；服药 → 使用；被偷 → 丢失

═══════════════════════════════════════
  状态效果系统（根据剧情灵活使用）
═══════════════════════════════════════

当角色受伤、中毒、获得buff等状态变化时，记录到 condition_changes。

状态变化格式：
  获得：{{"name": "中毒", "type": "debuff", "duration": 3, "desc": "每回合体质-1"}}
  获得：{{"name": "士气高涨", "type": "buff", "duration": 2, "desc": "战力+1"}}
  移除：{{"name": "中毒", "action": "remove"}}

示例：战斗受伤 → 获得"负伤"状态；喝了药水 → 获得"恢复"状态

═══════════════════════════════════════
  事件日志系统（按需记录）
═══════════════════════════════════════

仅当本批事件出现重要转折或关键里程碑时记录到 journal_entries；平淡过渡回合可返回空数组 []。

- title: 事件标题（10字内）
- importance: 重要性（low/normal/high/critical）
- tags: 标签列表（人物名/地点/事件类型等）

格式：[{{"title": "初遇白子", "importance": "high", "tags": ["白子", "阿拜多斯"]}}]

═══════════════════════════════════════
  输出格式（严格JSON，无其他文字）
═══════════════════════════════════════

{{
  "events": [
    {{"year": <起始年>, "level": "<若为后室世界请务必填写当前Level，如Level 0或穿越到的新层级>", "text": "事件描述", "trait_changes": {{{tc_example}}}}},
    {{"year": <起始年+1>, "level": "<同上>", "text": "事件描述", "trait_changes": {{{tc_example}}}}}
  ],
  "choices": [
    {{"text": "选择A", "mood": "positive/negative/neutral", "consequence": "可能后果"}},
    {{"text": "选择B", "mood": "positive/negative/neutral", "consequence": "可能后果"}},
    {{"text": "选择C", "mood": "positive/negative/neutral", "consequence": "可能后果"}}
  ],
  "relationship_changes": [{{"name": "NPC名", "relation": "关系", "affinity": 60, "status": "状态", "desc": "描述"}}],
  "inventory_changes": [{{"name": "物品名", "type": "类型", "desc": "描述"}}],
  "condition_changes": [{{"name": "状态名", "type": "buff/debuff", "duration": 3, "desc": "描述"}}],
  "journal_entries": [{{"title": "事件标题", "importance": "high", "tags": ["标签"]}}],
  "finished": "false",
  "fortune": 50,
  "epitaph": "若finished不为false则写墓志铭/结局总结（20字内）"
}}"""

            custom_destiny = game_state.get('custom_destiny', '')
            start_age = game_state.get('start_age', 0)

            # ── 第 1 段：整局不变（角色卡）。放最前面，保证前缀稳定 ──
            user_prompt = f"""世界设定：{world['name']}
性别：{gender}

{race_text}

玩家天赋（含属性加成）：{talent_text}
"""
            if not is_level_mode and not history:
                user_prompt += f'\n开局年龄：{start_age} {world.get("time_unit", "岁")}（请直接从该年龄段切入叙事，忽略世界设定中关于“从出生/童年/0岁开始”的默认年龄阶段）\n'
            if custom_destiny:
                user_prompt += f'\n玩家期望的命运底色：{custom_destiny}\n'
            if tags_text:
                user_prompt += f'{tags_text}\n'

            # ── 第 2 段：只增不改（历史）。每回合在尾部追加，前面部分仍可命中缓存 ──
            user_prompt += f"""
=== 完整历程历史（必须严格参考，不能矛盾） ===

{history_text}
"""

            # ── 第 3 段：每回合都变（当前状态）。必须放最后，否则会把上面全部挤出缓存 ──
            user_prompt += '\n=== 当前状态（仅本回合有效） ===\n'
            user_prompt += f'\n玩家当前属性：{trait_text}\n'
            if is_level_mode:
                user_prompt += f'当前进度：处于 {current_level}\n'
            else:
                user_prompt += f'当前进度：{current_year} {world.get("time_unit", "岁")}\n'

            # 人物关系
            relationships = game_state.get('relationships', [])
            if relationships:
                rel_text = '、'.join([f'{r["name"]}({r.get("relation","?")}·亲密度{r.get("affinity",50)}·{r.get("status","中立")})' for r in relationships])
                user_prompt += f'\n当前人物关系：{rel_text}\n'

            # 状态效果
            conditions = game_state.get('conditions', [])
            if conditions:
                cond_text = '、'.join([f'{c["name"]}({c.get("type","neutral")}·剩余{c.get("duration","?")}回合)' for c in conditions])
                user_prompt += f'\n当前状态：{cond_text}\n'

            # 物品栏
            inventory = game_state.get('inventory', [])
            if inventory:
                inv_text = '、'.join([f'{i["name"]}({i.get("type","misc")})' for i in inventory])
                user_prompt += f'\n当前物品栏：{inv_text}\n'

            # journal 模式下的滑动窗口（每回合都变）
            if recent_detail_text:
                user_prompt += f'\n{recent_detail_text}'

            last_choice = game_state.get('last_choice', '')
            is_custom_choice = game_state.get('is_custom_choice', False)
            if last_choice:
                clean_choice = str(last_choice).replace('**', '').strip()
                if is_custom_choice:
                    user_prompt += f'\n【本回合玩家自定义绝对指令（最高优先级，必须不折不扣执行）】\n{clean_choice}\n'
                else:
                    user_prompt += f'\n【本回合玩家选择（必须严格承接）】\n{clean_choice}\n'

            if is_level_mode:
                user_prompt += f"""
==========

请基于以上探索历程，生成接下来 {batch_size} 个后室探索事件和最终的选择。
当前玩家位于：{current_level}。
events 里的每个事件必须提供 "level" 字段标注所在层级（玩家可留在 {current_level}，也可以因为探索抉择或切入穿越到其他层级）。
特别注意：玩家指令优先于一切预设规则；生动渲染后室阈限空间与未知的恐惧氛围；注意理智变化。"""
            else:
                user_prompt += f"""
==========

请基于以上所有历史，生成接下来 {batch_size} 年的人生事件和最终的选择。
events 里的 year 默认从 {current_year + 1} 开始递增（同年多事件可重复 year）；但若玩家在命运底色或本回合选择中明确指定了年龄、跳岁或时间回溯，必须优先以玩家指定的年龄为准。
特别注意：玩家自定义指令必须不折不扣执行；若玩家意图为自杀/赴死/死亡，必须无视一切世界观保护规则，本批直接死亡并结束。"""

            messages = [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt}
            ]

            max_retries = self.config.get('max_retries', 1)
            last_error = None
            for attempt in range(max_retries + 1):
                try:
                    response = self._make_request(messages, override)
                    if response.status_code == 200:
                        result = response.json()
                        resp_content = result['choices'][0]['message']['content'].strip()
                        parsed = self._parse_json_response(resp_content)
                        if parsed:
                            return parsed
                        last_error = f"JSON解析失败 (前500字): {resp_content[:500]}"
                        print(f"[LLM] {last_error}")
                    else:
                        err_msg = response.text[:200] if response.text else '无响应'
                        last_error = f"API错误 {response.status_code}: {err_msg}"
                        print(f"[LLM] {last_error}")
                except Exception as e:
                    last_error = str(e)
                    print(f"[LLM] 调用异常: {e}")
                if attempt < max_retries:
                    print(f"[LLM] 重试 {attempt+1}/{max_retries}...")
                    continue
                break
            return None
        except Exception as e:
            print(f"[LLM] 调用异常: {e}")
            return None

    def _is_llm_usable(self, override):
        """判断 LLM 是否可用：全局启用，或 override 带 key 且 (override.enabled 或全局 enabled)。"""
        if self.enabled:
            return True
        if not override:
            return False
        if not override.get('api_key', '').strip():
            return False
        return bool(override.get('enabled', False)) or self.enabled

    def generate_background(self, world, game_state, override=None):
        """生成身世介绍"""
        if not self._is_llm_usable(override):
            return None
        try:
            traits = game_state.get('traits', {})
            talents = game_state.get('talents', [])
            gender = game_state.get('gender', {}).get('name', '未知')
            race = game_state.get('race', {}).get('name', '未知')
            player_name = game_state.get('player_name', '')
            trait_text = '，'.join([f'{k}: {v}' for k, v in traits.items()])

            talent_text = '无'
            if talents:
                parts = []
                for t in talents:
                    effects = t.get('effect', {})
                    if effects:
                        eff_str = '，'.join([f'{k}+{v}' for k, v in effects.items()])
                        parts.append(f'{t["name"]}({eff_str})')
                    else:
                        parts.append(t['name'])
                talent_text = '，'.join(parts)

            system_prompt = """你是一个人生模拟游戏的叙事者。
根据玩家的天赋、属性和世界设定，生成一段身世介绍（150字左右）和该世界的初始世界书标签。
世界书标签规则：
- 标签自由分类，不必拘泥于固定维度，根据世界特色自行创建
- 每个分类下若干标签，标签取值范围 -10（极度负面）到 +10（极度正面），0 为中性
- 标签应反映世界核心特征
- 自由分类，但所有分类下的具体数值标签合计严格不超过 7 个（指具体数值项总数 ≤ 7，而非 7 个大分类）
要求：
- 身世要具有叙事感，像小说开头，结合天赋、属性和玩家期望的命运底色
- 始终用第二人称「你」称呼主角，不要用主角名替代「你」
- 世界书标签要准确反映世界特色，与描述高度一致
- 以JSON格式返回：{"background": "身世介绍", "world_tags": {"分类名": {"标签名": 数值}}}"""

            custom_destiny = game_state.get('custom_destiny', '')
            start_age = game_state.get('start_age', 0)
            time_unit = world.get('time_unit', '岁')
            user_prompt = f"""世界设定：{world['name']} — {world.get('description', '')}
性别：{gender}
种族：{race}
开局年龄：{start_age} {time_unit}
天赋：{talent_text}
属性：{trait_text}
{f'期望的命运底色：{custom_destiny}' if custom_destiny else ''}
{f'主角名：{player_name}' if player_name else ''}
请结合以上设定（特别是直接从开局年龄 {start_age} {time_unit}的视角切入，忽略世界设定中与该年龄冲突的出生/童年阶段描述）生成身世介绍和世界书标签："""

            messages = [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt}
            ]
            response = self._make_request(messages, override)
            if response.status_code == 200:
                result = response.json()
                content = result['choices'][0]['message']['content'].strip()
                parsed = self._parse_json_response(content)
                if parsed:
                    # 验证必要字段
                    if 'background' not in parsed:
                        return {'_error': 'LLM 返回的 JSON 缺少 background 字段', '_raw': content[:500]}
                    if isinstance(parsed.get('world_tags'), dict):
                        parsed['world_tags'] = limit_world_tags(parsed['world_tags'], max_tags=7)
                    return parsed
                return {'_error': 'LLM 返回内容不是有效的 JSON', '_raw': content[:500]}
            return {'_error': f'API 错误: {response.status_code}', '_status': response.status_code}
        except Exception as e:
            print(f"LLM background error: {e}")
            return {'_error': f'LLM 调用异常: {str(e)}', '_raw': ''}

    def generate_ending_evaluation(self, world, game_state, override=None):
        """生成人生总结评分"""
        if not self._is_llm_usable(override):
            return None
        try:
            traits = game_state.get('traits', {})
            talents = game_state.get('talents', [])
            history = game_state.get('history', [])
            background = game_state.get('background', '')
            race = game_state.get('race', {}).get('name', '未知')
            gender = game_state.get('gender', {}).get('name', '未知')
            trait_text = '，'.join([f'{k}: {v}' for k, v in traits.items()])
            talent_text = '，'.join([t['name'] for t in talents]) if talents else '无'

            history_text = ''
            is_level_mode = world.get('level_mode', False) or world.get('parent') == 'backrooms'
            if background:
                history_text += f'身世：{background}\n\n'
            for record in history:
                y_val = record.get('level') or record.get('year', '?')
                unit_str = '' if is_level_mode else world.get('time_unit', '岁')
                history_text += f"{y_val}{unit_str}：{record.get('event', '')}"
                if record.get('choice'):
                    history_text += f" → {record['choice']}"
                history_text += '\n'

            # 新系统数据
            relationships = game_state.get('relationships', [])
            inventory = game_state.get('inventory', [])
            journal = game_state.get('journal', [])

            extra_text = ''
            if relationships:
                rel_text = '、'.join([f'{r["name"]}({r.get("relation","?")}·{r.get("status","中立")})' for r in relationships])
                extra_text += f'\n人物关系：{rel_text}\n'
            if inventory:
                inv_text = '、'.join([f'{i["name"]}' for i in inventory])
                extra_text += f'\n获得物品：{inv_text}\n'
            if journal:
                journal_text = '、'.join([f'{e.get("title","?")}' for e in journal[:10]])  # 最多10条
                extra_text += f'\n关键事件：{journal_text}\n'

            if is_level_mode:
                system_prompt = """你是一个后室生存评定者。请根据玩家在后室中的全部探索历程、层级跨越、理智保持与最终结局，给出客观评分和总结。
以JSON格式返回：
{"score": 85, "summary": "后室探索总结（100-200字，详细回顾在各个Level的遭遇、危机应对与结局）", "epitaph": "流浪者评语/墓志铭（30字内）", "title": "结局标题", "type": "good/normal/bad"}
评分规则（score 0-100）：探索深度与层级跨度、理智坚守、应对危险的选择、是否成功逃离后室或在后室中生存。
type取值：good=成功逃离/建立避难所好结局, normal=普通结局, bad=变成悲尸/死亡坏结局"""
            else:
                system_prompt = """你是一个人生评价者。请根据玩家的一生经历，给出客观评分和总结。
以JSON格式返回：
{"score": 85, "summary": "一生总结（100-200字，详细回顾人生亮点与遗憾）", "epitaph": "墓志铭/短评（30字内）", "title": "结局标题", "type": "good/normal/bad"}
评分规则（score 0-100）：寿命长短、经历丰富度、选择质量、人际关系、物品收集、综合命运。
type取值：good=好结局, normal=普通结局, bad=坏结局"""

            user_prompt = f"""世界设定：{world.get('name', '未知')}
性别：{gender}
种族：{race}
天赋：{talent_text}
属性：{trait_text}
{extra_text}

=== 完整人生经历 ===
{history_text}
==================

请评价这一生："""

            messages = [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_prompt}
            ]
            response = self._make_request(messages, override)
            if response.status_code == 200:
                result = response.json()
                content = result['choices'][0]['message']['content'].strip()
                parsed = self._parse_json_response(content)
                if parsed:
                    return parsed
                return {'_error': 'LLM 返回内容不是有效的 JSON', '_raw': content[:500]}
            return {'_error': f'API 错误: {response.status_code}', '_status': response.status_code}
        except Exception as e:
            print(f"LLM ending error: {e}")
            return {'_error': f'LLM 调用异常: {str(e)}', '_raw': ''}



    def generate_image(self, world, game_state, ending, override=None):
        """生成四格漫画图像，返回图片路径或错误"""
        img_cfg = load_image_gen_config()
        # session override 的生图配置优先
        if override:
            if override.get('image_gen_api_base'):
                img_cfg['api_base'] = override['image_gen_api_base']
            if override.get('image_gen_api_key'):
                img_cfg['api_key'] = override['image_gen_api_key']
            if override.get('image_gen_model'):
                img_cfg['model'] = override['image_gen_model']
            if override.get('image_gen_size'):
                img_cfg['size'] = override['image_gen_size']
        if not img_cfg.get('enabled') or not img_cfg.get('api_key'):
            return {'_error': '生图功能未启用或未配置 API Key'}

        history = game_state.get('history', [])
        if not history:
            return {'_error': '没有游玩记录'}

        # 构建人生经历文本（支持非"岁"时间单位的世界）
        time_unit = world.get('time_unit', '岁')
        history_text = ''
        for record in history:
            year = record.get('year', '?')
            event = record.get('event', '')
            choice = record.get('choice', '')
            history_text += f"{year}{time_unit}: {event}"
            if choice:
                history_text += f" (选择: {choice})"
            history_text += '\n'

        # 让 LLM 生成详细的四格漫画提示词
        comic_prompt_text = self._build_comic_prompt(world, game_state, ending, history_text, override)
        if isinstance(comic_prompt_text, dict) and '_error' in comic_prompt_text:
            return comic_prompt_text

        # 调用生图 API
        try:
            import time

            api_base = img_cfg['api_base'].rstrip('/')
            response = requests.post(
                f"{api_base}/images/generations",
                headers={
                    'Authorization': f"Bearer {img_cfg['api_key']}",
                    'Content-Type': 'application/json',
                },
                json={
                    'model': img_cfg['model'],
                    'prompt': comic_prompt_text,
                    'n': 1,
                    'response_format': 'url',
                    'size': img_cfg['size'],
                    'quality': img_cfg['quality'],
                    'style': img_cfg['style'],
                },
                timeout=3600
            )

            if response.status_code != 200:
                detail = f'模型: {img_cfg["model"]}\n尺寸: {img_cfg["size"]}\nAPI: {img_cfg["api_base"]}\nHTTP {response.status_code}: {response.text[:500]}'
                return {'_error': f'生图 API 错误: {response.status_code}', '_trace': detail, '_raw': response.text[:500]}

            try:
                data = response.json()
            except ValueError:
                return {'_error': f'API 返回非 JSON: {response.text[:300]}'}

            # 防御：API 返回错误
            if 'error' in data:
                return {'_error': f'API 返回错误: {data["error"]}'}

            items = data.get('data', [])
            if not items or not isinstance(items, list):
                return {'_error': f'API 返回数据异常: {str(data)[:300]}'}

            item = items[0]
            img_bytes = None

            if 'b64_json' in item:
                # base64 模式
                import base64
                img_bytes = base64.b64decode(item['b64_json'])
            elif 'url' in item:
                # URL 模式：下载图片
                img_response = requests.get(item['url'], timeout=300)
                if img_response.status_code != 200:
                    return {'_error': '下载图片失败', 'url': item['url']}
                ct = img_response.headers.get('content-type', '')
                if 'image' not in ct and 'octet' not in ct:
                    return {'_error': f'返回内容不是图片: {ct}'}
                img_bytes = img_response.content
            else:
                return {'_error': f'API 返回中无 url 也无 b64_json: {str(item)[:200]}'}

            if not img_bytes:
                return {'_error': '图片数据为空'}

            # 统一转存为 85% 质量的 JPEG，替代原始 PNG/WebP，减小存档图片体积
            try:
                img_bytes = _convert_image_bytes_to_jpeg(img_bytes, quality=85)
            except ImportError:
                return {'_error': '图片转存 JPG 失败：缺少 Pillow 依赖，请先安装 requirements.txt'}
            except Exception as e:
                return {'_error': f'图片转存 JPG 失败: {str(e)}', '_trace': str(e)}

            # 写入本地文件
            img_dir = Path(__file__).parent / 'static' / 'generated'
            img_dir.mkdir(parents=True, exist_ok=True)
            timestamp = int(time.time())
            img_filename = f"life_comic_{timestamp}.jpg"
            img_path = img_dir / img_filename
            with open(img_path, 'wb') as f:
                f.write(img_bytes)

            return {
                'status': 'ok',
                'url': f'/static/generated/{img_filename}',
                'prompt': comic_prompt_text
            }
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            print(f'[ImageGen] 生图异常: {e}')
            print(tb)
            return {'_error': f'生图异常: {str(e)}', '_trace': tb}

    def _build_comic_prompt(self, world, game_state, ending, history_text, override=None):
        """让 LLM 构建详细的四格漫画生图提示词"""
        build_prompt = f"""你是一个专业的漫画分镜师。根据以下人生经历，构建一个详细的四格漫画生图提示词。

世界设定：{world.get('name', '未知')} - {world.get('description', '')}
身世背景：{game_state.get('background', '无')}
结局：{ending.get('title', '')} - {ending.get('text', '')}
结局类型：{ending.get('type', 'normal')}

完整人生经历：
{history_text}

请构建一个详细的四格漫画生图提示词（中文），要求：
1. 格式：四格漫画，方形（1:1），2x2网格布局
2. 风格：根据世界设定和结局类型选择合适的艺术风格（如黑暗奇幻、明亮童话、科幻、武侠水墨等）
3. 主角：根据玩家性别、种族、天赋设计统一的主角形象，每格保持一致性
4. 四格内容：
   - 第一格：天赋/起点/童年
   - 第二格：关键转折/最大挑战
   - 第三格：高潮/命运抉择
   - 第四格：结局/终局场景
5. 每格包含：场景描述、角色动作、光影氛围、色调、对话或旁白（用对话气泡或旁白框显示）
6. 整体色调：根据故事走向设计色调变化（如从明亮到黑暗，或从黑暗到光明）
7. 文字要求：所有对话和旁白必须清晰显示在矩形旁白框或白色对话气泡中

直接输出完整的中文提示词，不要解释。"""

        messages = [
            {'role': 'system', 'content': '你是一个专业的漫画分镜师，擅长为生图AI构建详细的提示词。'},
            {'role': 'user', 'content': build_prompt}
        ]

        # 确保生图提示词不使用 JSON 模式（需要纯文本输出）
        if override is not None:
            override = {**override, 'json_mode': False}
        else:
            override = {'json_mode': False}

        try:
            response = self._make_request(messages, override)
            if response.status_code != 200:
                detail = response.text[:500]
                return {'_error': f'LLM 构建提示词失败 (HTTP {response.status_code})', '_trace': detail}
            result = response.json()
            prompt_text = result['choices'][0]['message']['content'].strip()
            return prompt_text
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            print(f'[ImageGen] 构建提示词异常: {e}')
            print(tb)
            return {'_error': f'构建提示词异常: {str(e)}', '_trace': tb}

def load_image_gen_config():
    """加载生图配置（合并环境变量）"""
    config = load_config().get('image_gen', {})
    env_config = {
        'enabled': os.environ.get('IMAGE_GEN_ENABLED', None),
        'api_base': os.environ.get('IMAGE_GEN_API_BASE', None),
        'api_key': os.environ.get('IMAGE_GEN_API_KEY', None),
        'model': os.environ.get('IMAGE_GEN_MODEL', None),
        'size': os.environ.get('IMAGE_GEN_SIZE', None),
        'quality': os.environ.get('IMAGE_GEN_QUALITY', None),
        'style': os.environ.get('IMAGE_GEN_STYLE', None),
    }
    for key, value in env_config.items():
        if value is not None:
            if key == 'enabled':
                config[key] = value.lower() == 'true'
            else:
                config[key] = value
    config.setdefault('enabled', False)
    config.setdefault('api_base', 'https://api.openai.com/v1')
    config.setdefault('api_key', '')
    config.setdefault('model', 'dall-e-3')
    config.setdefault('size', '1024x1024')
    config.setdefault('quality', 'standard')
    config.setdefault('style', 'vivid')
    return config


def _convert_image_bytes_to_jpeg(img_bytes, quality=85):
    """把生图 API 返回的图片数据转存为指定质量（默认 85%）的 JPEG 字节。

    透明背景的 PNG 会先铺白底，避免转成 JPEG 后出现黑底或透明区域异常。
    """
    import io

    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(img_bytes)) as img:
        if hasattr(ImageOps, 'exif_transpose'):
            img = ImageOps.exif_transpose(img)

        if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
            rgba = img.convert('RGBA')
            background = Image.new('RGB', rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            rgb = background
        else:
            rgb = img.convert('RGB')

        output = io.BytesIO()
        rgb.save(output, format='JPEG', quality=quality, optimize=True)
        return output.getvalue()
