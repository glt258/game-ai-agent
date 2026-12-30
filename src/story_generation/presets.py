"""Built-in Along Street quest presets for Story Generation V1."""

from __future__ import annotations

from typing import Any

PRESET_BRIEFS: dict[str, dict[str, Any]] = {
    "premiere_rescue": {
        "brief_id": "preset_premiere_rescue",
        "title_hint": "返场快门",
        "quest_type": "commission_side",
        "premise_prompt": (
            "新河区一场深夜试映会临时失控，场馆内的镜面与宣传灯箱开始按异常节拍强行重演危险戏码。"
            "玩家协理人接单进场，与夜莺、帕菲联手在限定时间内救人并切断异象闭环。"
        ),
        "district_or_setting": "新河区",
        "featured_character_ids": ["char_launch_003", "char_launch_002"],
        "support_character_ids": ["char_launch_001"],
        "forbidden_character_ids": ["char_launch_004", "char_launch_005"],
        "faction_ids": ["faction_004", "faction_007"],
        "include_player_protagonist": True,
        "require_anomaly": True,
        "require_bias_mechanics": True,
        "no_canon_ship_pairing": True,
        "max_in_world_timespan": "同一夜晚连续约 10 分钟",
        "target_scene_count": 4,
        "target_playtime_minutes": 8,
        "tone_keywords": ["都市奇幻", "高张力动作任务", "利落反差"],
        "immutable_constraints": [
            "主角没有具名定式，不能复制他人偏置",
            "禁止写角色间官配或暧昧绑定",
            "不能把本次局部异象写成全球统一怪物物种",
        ],
    },
    "nanzhan_audit": {
        "brief_id": "preset_nanzhan_audit",
        "title_hint": "拒赔回执",
        "quest_type": "commission_side",
        "premise_prompt": (
            "南栈街区一家老修表行发生离奇赔付纠纷：屋里所有停摆的旧表在同一分钟倒走，"
            "凡被写进理赔单的物件都会复现出损毁前的状态。玩家与维斯珀、唐栖进场核验真假并处理异象。"
        ),
        "district_or_setting": "南栈街区",
        "featured_character_ids": ["char_launch_006", "char_launch_001"],
        "support_character_ids": [],
        "forbidden_character_ids": ["char_launch_004", "char_launch_005"],
        "faction_ids": ["faction_003", "faction_006", "faction_007"],
        "include_player_protagonist": True,
        "require_anomaly": True,
        "require_bias_mechanics": True,
        "no_canon_ship_pairing": True,
        "max_in_world_timespan": "同一傍晚至深夜，不超过 3 小时",
        "target_scene_count": 4,
        "target_playtime_minutes": 10,
        "tone_keywords": ["都市怪谈", "核验推理", "制度摩擦"],
        "immutable_constraints": [
            "协理事务所与衡信保险各自独立，均无行政执法权",
            "禁止写角色间官配或恋爱线",
        ],
    },
}
