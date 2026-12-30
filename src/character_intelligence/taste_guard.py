"""Deterministic anti-slop taste diagnostics and guidance for urban character authoring.

This module operationalizes the UrbanTasteGuard v3.0 Scene-First & Causal-Unity
algorithm over the existing Character Generation V2 pipeline without introducing
black-box numeric scores, altering frozen wire schemas, or replacing human
creative approval.

It separates:
1) Quiet post-generation deterministic slop probes (SLOP.*) used as safety nets;
2) Clean, non-prescriptive authoring craft principles grounded in actable scenes,
   spoken voice, causal unity, and the supplied world rules.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

TASTE_GUARD_VERSION = "urban-taste-guard/3.1"
TasteGuardStatus = Literal["CLEAR", "DESIGN_WARNING", "RESAMPLE_RECOMMENDED"]
TasteFindingSeverity = Literal["DESIGN_WARNING", "RESAMPLE_RECOMMENDED"]

# 1. Literal occupation-to-weapon/prop collapse pairs:
#    (domain_label, occupation_keywords, literal_prop_keywords)
_LITERAL_PROP_DOMAINS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "auction_or_real_estate",
        ("拍卖", "地产", "房产", "估价", "铺面评估", "不动产", "auction", "real estate"),
        ("拍卖槌", "木槌", "法槌", "测距仪", "卷尺", "gavel", "tape measure"),
    ),
    (
        "curator_or_director",
        ("策展", "导演", "制片", "片场", "拍摄", "剧组", "director", "curator", "producer"),
        ("场记板", "打板", "聚光灯箱", "导演椅", "clapperboard", "megaphone"),
    ),
    (
        "reviewer_or_tester",
        ("测评", "测试", "质检", "检验", "验收", "reviewer", "tester", "qa"),
        ("测试箱", "防爆测试箱", "检测仪", "标靶箱", "test box"),
    ),
    (
        "art_or_stationery_student",
        ("美术社", "美术生", "手账", "文具", "绘图", "插画", "art club", "illustrator"),
        ("胶带", "胶带王", "透明胶", "美工刀", "画笔", "彩铅", "橡皮擦", "masking tape"),
    ),
    (
        "accounting_or_bank_clerk",
        ("会计", "财务", "出纳", "记账", "银行职员", "精算", "accountant", "teller"),
        ("算盘", "计算器", "POS机", "点钞机", "abacus", "calculator"),
    ),
    (
        "radio_or_host",
        ("电台", "播音", "主播", "主持", "广播", "radio", "broadcaster", "streamer"),
        ("麦克风", "大喇叭", "话筒", "扩音器", "microphone", "bullhorn"),
    ),
    (
        "medical_or_nurse",
        ("医生", "护士", "医疗", "诊所", "急救员", "doctor", "nurse", "medic"),
        ("针筒", "注射器", "听诊器", "手术刀", "syringe", "stethoscope"),
    ),
    (
        "chef_or_bakery",
        ("厨师", "主厨", "甜品师", "烘焙", "厨娘", "chef", "baker"),
        ("菜刀", "擀面杖", "打蛋器", "chef knife", "rolling pin"),
    ),
    ("awning_craft", ("棚务", "雨棚", "街市修补", "棚务手艺人"), ("棚布", "遮雨棚", "补丁布", "帆布")),
    ("sound_editing", ("剪辑员", "录音", "声库", "拾音"), ("废旧磁带", "磁带", "录音带", "磁包", "耳机线", "喇叭")),
    ("municipal_inspection", ("巡检员", "桥面", "市政养护", "失物招领"), ("桥缝", "失物", "护栏", "井盖", "路牌", "检修箱")),
    ("street_sports", ("街头运动", "运动员", "学生滑板"), ("滑板", "跳绳", "秒表", "护膝", "普通球拍")),
    ("delivery_or_courier", ("配送", "骑手", "外卖", "快递", "速递", "跑腿"), ("反光腰包", "外卖箱", "配送箱", "快递袋", "保温箱", "货架")),
    ("livestream_or_stage_tech", ("直播间", "直播", "编舞", "代打", "主播"), ("追光杆", "补光灯", "自拍杆", "三脚架", "提词器")),
    (
        "emergency_or_safety_control",
        ("应急", "强袭", "破拆", "安全中心", "处置组", "处置员", "处置队", "稳定干预", "特殊侦察", "救援", "封控", "防卫", "巡护", "emergency", "responder", "containment"),
        (
            "警戒带", "安全线", "安全线卷带", "隔离带", "反光背心", "工作服", "磨损工作服", "工装服",
            "保温杯", "灭火器", "警戒线", "封锁带",
            "测振浮标", "测振仪", "地形读取仪", "压力表盘", "压电晶片", "破拆锤", "勘测仪", "测绘仪",
        ),
    ),
)

# 2. Ephemeral internet / social-media buzzwords that cheapen urban tone
_INTERNET_BUZZWORDS: tuple[str, ...] = (
    "网红街",
    "网红",
    "打卡点",
    "打卡",
    "热搜",
    "种草",
    "拔草",
    "社恐",
    "社交恐怖分子",
    "社牛",
    "一星差评",
    "五星好评",
    "流量密码",
    "内卷",
    "摸鱼打工人",
    "霸总",
    "颜值爆表",
    "反差萌",
    "yyds",
    "绝绝子",
    "显眼包",
    "电子榨菜",
    "精神状态领先",
)

# 3. Formulaic binary contrast templates ("表面A，实际B")
_FORMULAIC_CONTRAST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"表面(?:上)?[^。！？\n]{2,36}(?:实际(?:上)?|实则|私下却|背地里却)"),
    re.compile(r"看似[^。！？\n]{2,36}(?:实则|其实|实际(?:上)?|却)"),
    re.compile(r"嘴上[^。！？\n]{2,30}(?:心里(?:却)?|实际(?:上)?|背地里)"),
    re.compile(r"外表[^。！？\n]{2,30}(?:内心(?:却)?|实际(?:上)?|骨子里)"),
    re.compile(r"(?:说话|态度|神情|平时|平日|出勤)[^。！？\n]{1,18}[，,、]?(?:出手|下手|做起事)却"),
    re.compile(r"(?:擅长|习惯|宁愿|抢着|总在)[^。！？\n]{2,26}[，,]?却(?:在自己的生活|死活不肯|长期容忍|对[^。！？\n]{1,16}抗拒|屡屡)"),
    re.compile(r"\bon the surface\b.{3,50}\b(?:actually|in reality|deep down)\b", re.IGNORECASE),
)

_AI_PITCH_CLICHE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"玩家会想要(?:的是)?(?:一个|一位|这样)"),
    re.compile(r"(?:她|他)的(?:故事张力|核心张力|日常锚点)在于[:：]?"),
    re.compile(r"构成一个行走的.{1,8}剪影"),
)
_MECHANICAL_WEAPON_NAME_RE = re.compile(r"^[\u4e00-\u9fff]{2,6}·[\u4e00-\u9fff]{2,4}$")

# 4. Slogan / skit-catchphrase combat packaging
_SLOGAN_COMBAT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:一槌)?成交[！!]"),
    re.compile(r"\b(?:Action|NG|Cut)\s*[！!]", re.IGNORECASE),
    re.compile(r"测试不通过[，,]?\s*报废[！!]"),
    re.compile(r"(?:报废|下班啦|打卡成功|好评返现|五星好评)[！!]"),
)

# 5. Mundane realism trap signals vs high-contrast anime visual/emotional anchors
_MUNDANE_WORKPLACE_SIGNALS: tuple[str, ...] = (
    "写字楼",
    "签合同",
    "打卡机",
    "考勤",
    "报销",
    "合租",
    "房租",
    "通勤",
    "绩效",
    "加班",
    "工位",
    "白领",
    "文员",
    "劳务",
    "工作日志",
    "流程表",
    "会议纪要",
    "周报",
    "物业",
)
_VISUAL_OR_EMOTIONAL_ANCHOR_SIGNALS: tuple[str, ...] = (
    "礼服",
    "剪影",
    "高定",
    "哥特",
    "机能",
    "耳尾",
    "兽征",
    "尾巴",
    "角",
    "鳞",
    "泪痣",
    "挑染",
    "铃铛",
    "长镰",
    "手杖剑",
    "护臂刃",
    "图鉴",
    "珠宝匣",
    "金匣",
    "伴生",
    "洋伞",
    "黑金",
    "绯红",
    "鎏金",
    "影",
    "冰晶",
    "炸毛",
    "撒娇",
    "偏爱",
    "非卖品",
    "silhouette",
    "asymmetrical",
    "motif",
    "scarf",
    "coat",
    "cloak",
    "blade",
    "scythe",
    "parasol",
    "casket",
)

# 6. Abstract personality adjectives vs concrete scene/object signals
_ABSTRACT_ADJECTIVES: tuple[str, ...] = (
    "冷静",
    "优雅",
    "可靠",
    "温柔",
    "毒舌",
    "傲娇",
    "高冷",
    "神秘",
    "热情",
    "开朗",
    "聪明",
    "敏锐",
    "细心",
    "沉稳",
    "果断",
    "负责",
    "独立",
    "坚强",
    "善良",
    "幽默",
    "腹黑",
    "冷酷",
    "阳光",
    "帅气",
    "可爱",
    "calm",
    "elegant",
    "reliable",
    "mysterious",
    "sharp",
    "gentle",
    "stoic",
)
_CONCRETE_SCENE_CUES: tuple[str, ...] = (
    "手里",
    "蹲",
    "拎",
    "敲",
    "递",
    "拽",
    "掏",
    "翻",
    "踩",
    "披",
    "挂",
    "抱",
    "抽",
    "拔",
    "躲",
    "塞",
    "缝",
    "戴",
    "口袋",
    "暗袋",
    "账本",
    "硬币",
    "筹码",
    "咖啡机",
    "甜品",
    "路线图",
    "出口",
    "影子",
    "雨",
    "门",
    "伞",
    "匣",
    "铃铛",
    "手套",
    "镜子",
    "笔记本",
    "名片",
    "门票",
    "钥匙",
    "外套",
    "茶杯",
    "楼梯",
    "天台",
    "柜台",
    "窗口",
    "递给",
    "摊开",
    "合上",
    "推开",
    "按住",
    "撕下",
    "拧开",
    "擦掉",
    "摘下",
    "tests",
    "holds",
    "wears",
    "carries",
    "reaches",
)

# 7. Pop-culture / sitcom high-collision personal names (searchability & distinctiveness risk)
_POP_CULTURE_COLLISION_NAMES: Mapping[str, str] = {
    "penny": "《生活大爆炸》高频主役名（Penny）",
    "佩妮": "《生活大爆炸》高频主役译名（Penny）",
    "sheldon": "《生活大爆炸》高频主役名（Sheldon）",
    "谢尔顿": "《生活大爆炸》高频主役译名（Sheldon）",
    "leonard": "《生活大爆炸》高频主役名（Leonard）",
    "howard": "《生活大爆炸》高频主役名（Howard）",
    "raj": "《生活大爆炸》高频主役名（Raj）",
    "monica": "《老友记》高频主役名（Monica）",
    "rachel": "《老友记》高频主役名（Rachel）",
    "chandler": "《老友记》高频主役名（Chandler）",
    "joey": "《老友记》高频主役名（Joey）",
    "hermione": "《哈利·波特》高频主役名（Hermione）",
    "barbie": "强品牌／流行文化符号名（Barbie）",
    "芭比": "强品牌／流行文化符号名（Barbie）",
    "elsa": "《冰雪奇缘》强绑定角色名（Elsa）",
    "艾莎": "《冰雪奇缘》强绑定角色译名（Elsa）",
    "walter": "《绝命毒师》高频主役名（Walter）",
}

# Action verb + scene/object noun roots that turn a name into a literal skill label (e.g. "录街")
_TASK_ACTION_NAME_PREFIXES: frozenset[str] = frozenset(
    {"录", "测", "封", "破", "侦", "查", "守", "清", "控", "拆", "修", "扫", "巡", "护", "探"}
)
_TASK_OBJECT_NAME_SUFFIXES: frozenset[str] = frozenset(
    {"街", "巷", "门", "墙", "音", "声", "线", "点", "网", "区", "楼", "桥", "桩", "匣"}
)
_JOB_HABIT_PERSONALITY_TERMS: tuple[str, ...] = (
    "现场", "勘查", "破拆", "承重", "门缝", "方位", "封锁", "采集", "监听",
    "锚音", "听点", "退路", "行动前", "队里", "队员", "职责", "规程", "协同",
    "掩体", "闸口", "底噪", "声纹", "冲桩", "出警", "执勤", "收队", "疏散",
)
_OFF_DUTY_TEMPERAMENT_CUES: tuple[str, ...] = (
    "毒舌", "嘴硬", "贪吃", "甜食", "嗜睡", "睡懒觉", "臭美", "记仇", "吹牛",
    "八卦", "怕麻烦", "占便宜", "糊弄", "摆烂", "胜负欲", "护短", "恶趣味",
    "傲娇", "自恋", "赌", "讨价还价", "斤斤计较", "发脾气", "笑眯眯", "阴阳怪气",
    "爱面子", "财迷", "挑食", "蹭饭", "犯懒", "坏笑", "戏精", "嚣张", "狡黠",
    "毒辣", "吐槽", "抠门", "偷懒", "撒娇", "炸毛", "嫌弃", "斗嘴", "赖床",
    "夜宵", "打牌", "喝茶", "逛街", "发薪", "砍价", "虚荣", "小气", "嘴馋",
    "讲究", "仪式感", "较真", "洁癖", "守时", "体面", "收藏", "固执", "怕生",
    "念旧", "认死理", "执拗", "自律", "慢热", "守旧", "好强", "礼貌", "强迫症",
    "职业荣誉", "程序洁癖", "资格自豪", "同侪竞争", "家族期待", "技艺传承", "师门",
    "体面克制", "个人准则", "自己的准则", "做人准则", "坚守的准则",
)

# 8. Web-novel / faction-or-element word-root splicing cues
_WEB_NOVEL_SPLICED_ROOTS: frozenset[str] = frozenset(
    {"影", "煞", "鸦", "烬", "霜", "焰", "冥", "渊", "魅", "噬", "霄", "穹", "沧", "溟", "玄", "狱"}
)

# Game-system labels belong in structured metadata, never in diegetic prose.
_META_GAME_TERMINOLOGY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9])(?:A|S)\s*级", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])(?:SSR|SR)(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?:五星|四星)(?!级酒店)|(?:稀有度|卡池|抽卡|限定\s*UP|T0)(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?:前台\s*主\s*C|后台\s*副\s*C|前台输出|后台挂件|主\s*C|副\s*C)", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])(?:main_dps|sub_dps|DPS)(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?:倍率|命座|圣遗物|毕业面板)"),
    re.compile(r"(?:成了|成为|晋升为|此后.{0,4}成了).{0,6}(?:前台|后台)(?!接待|登记|服务)", re.IGNORECASE),
    re.compile(r"\b(?:faction|division|business_unit)_[a-z0-9_]+\b", re.IGNORECASE),
)
_HOSPITALITY_FRONT_DESK_CONTEXTS = (
    "酒店前台", "宾馆前台", "旅馆前台", "前台接待", "前台登记", "大厅前台", "大厅接待",
)


def evaluate_in_world_meta_game_text(
    fields: Mapping[str, object],
) -> tuple["TasteGuardFinding", ...]:
    """Detect game-system labels accidentally written into in-world prose."""

    findings: list[TasteGuardFinding] = []
    for field_path, raw_value in fields.items():
        text = _flatten_text(raw_value)
        if not text:
            continue
        hospitality_context = any(term in text for term in _HOSPITALITY_FRONT_DESK_CONTEXTS)
        hits = tuple(dict.fromkeys(
            match.group(0)
            for pattern in _META_GAME_TERMINOLOGY_PATTERNS
            for match in pattern.finditer(text)
            if not (
                hospitality_context
                and ("前台" in match.group(0) or "后台" in match.group(0))
                and not re.search(r"(?:[AS]\s*级|主\s*C|副\s*C|输出|挂件)", match.group(0), re.IGNORECASE)
            )
        ))
        if hits:
            findings.append(TasteGuardFinding(
                rule_id="SLOP.META_GAME_TERMINOLOGY_LEAK",
                severity="RESAMPLE_RECOMMENDED",
                field_path=field_path,
                message=(
                    "戏外游戏评级、内部组织 ID 或战斗槽位术语进入戏内档案正文；"
                    "请改为符合世界观的正式组织名与职务战术描述，并将系统标签或 ID 留在结构化元数据中。"
                ),
                matched_terms=hits,
            ))
    return tuple(findings)


# Ignore generic organization suffixes when deriving roots from the supplied hint.
_FACTION_SUFFIXES = ("股份有限公司", "有限责任公司", "有限公司", "研究中心", "事务所", "合作社", "联合会", "集团", "中心", "公司", "组织", "协会", "银行", "传媒", "控股")


def _faction_core(hint: str) -> str:
    core = _cjk_chars(hint.strip())
    for suffix in _FACTION_SUFFIXES:
        if core.endswith(suffix):
            core = core[:-len(suffix)]
            break
    return core if len(core) >= 2 else ""


@dataclass(frozen=True)
class TasteGuardFinding:
    """One deterministic, inspectable anti-slop diagnostic finding."""

    rule_id: str
    severity: TasteFindingSeverity
    field_path: str
    message: str
    matched_terms: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "field_path": self.field_path,
            "message": self.message,
            "matched_terms": list(self.matched_terms),
        }


@dataclass(frozen=True)
class TasteGuardReport:
    """Structured anti-slop evaluation report without black-box numeric scores."""

    subject_kind: str
    subject_id: str
    status: TasteGuardStatus
    findings: tuple[TasteGuardFinding, ...]
    version: str = TASTE_GUARD_VERSION

    @property
    def triggered_rules(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item.rule_id for item in self.findings))

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "subject_kind": self.subject_kind,
            "subject_id": self.subject_id,
            "status": self.status,
            "triggered_rules": list(self.triggered_rules),
            "findings": [item.to_dict() for item in self.findings],
        }


def _normalize_name_token(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip()
    return re.sub(r"[\s·•・._-]+", "", text).casefold()


def _extract_name_tokens(name: str) -> tuple[str, ...]:
    cleaned = unicodedata.normalize("NFKC", name or "").strip()
    if not cleaned:
        return ()
    tokens = [
        part.strip().casefold()
        for part in re.split(r"[\s/()（）·•・,，]+", cleaned)
        if part.strip()
    ]
    compact = _normalize_name_token(cleaned)
    if compact and compact not in tokens:
        tokens.append(compact)
    return tuple(dict.fromkeys(tokens))


def _cjk_chars(text: str) -> str:
    return "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")


# Legal standard syllables are enumerated: a Cartesian product of initials and
# finals would admit impossible spellings and increase false positive warnings.
_PINYIN_SYLLABLES = frozenset("""
a ai an ang ao ba bai ban bang bao bei ben beng bi bian biao bie bin bing bo bu
ca cai can cang cao ce cen ceng cha chai chan chang chao che chen cheng chi chong chou chu chua chuai chuan chuang chui chun chuo ci cong cou cu cuan cui cun cuo
da dai dan dang dao de dei deng di dia dian diao die ding diu dong dou du duan dui dun duo
e ei en eng er fa fan fang fei fen feng fo fou fu
ga gai gan gang gao ge gei gen geng gong gou gu gua guai guan guang gui gun guo
ha hai han hang hao he hei hen heng hong hou hu hua huai huan huang hui hun huo
ji jia jian jiang jiao jie jin jing jiong jiu ju juan jue jun
ka kai kan kang kao ke ken keng kong kou ku kua kuai kuan kuang kui kun kuo
la lai lan lang lao le lei leng li lia lian liang liao lie lin ling liu lo long lou lu luan lun luo lv lve
ma mai man mang mao me mei men meng mi mian miao mie min ming miu mo mou mu
na nai nan nang nao ne nei nen neng ni nian niang niao nie nin ning niu nong nou nu nuan nun nuo nv nve
o ou pa pai pan pang pao pei pen peng pi pian piao pie pin ping po pou pu
qi qia qian qiang qiao qie qin qing qiong qiu qu quan que qun
ran rang rao re ren reng ri rong rou ru ruan rui run ruo
sa sai san sang sao se sen seng sha shai shan shang shao she shei shen sheng shi shou shu shua shuai shuan shuang shui shun shuo si song sou su suan sui sun suo
ta tai tan tang tao te teng ti tian tiao tie ting tong tou tu tuan tui tun tuo
wa wai wan wang wei wen weng wo wu
xi xia xian xiang xiao xie xin xing xiong xiu xu xuan xue xun
ya yan yang yao ye yi yin ying yo yong you yu yuan yue yun
za zai zan zang zao ze zei zen zeng zha zhai zhan zhang zhao zhe zhei zhen zheng zhi zhong zhou zhu zhua zhuai zhuan zhuang zhui zhun zhuo zi zong zou zu zuan zui zun zuo
""".split())
_PINYIN_SURNAME_SYLLABLES = frozenset("qi su min lin shen lu gu wen jiang chen zhou tang xu ye bai xia ji han cheng yu xiao zhao song gao he wu sun ma feng dong yuan fu cai wei xue yan pan du dai zhong tian ren fan fang shi yao tan liao jin kong cui qin hou shao meng long wan duan lei qian yin chang qiao gong".split())
_ROMANCE_NAME_PAIRS = ("晚棠", "知微", "清欢", "星辞", "语嫣", "若雪", "初夏", "墨尘", "夜寒", "洛璃", "慕雪", "倾城", "沉渊")



def _pinyin_syllable_counts(word: str) -> frozenset[int]:
    """Return possible complete syllable counts; this does not establish pronunciation."""
    counts: list[set[int]] = [set() for _ in range(len(word) + 1)]
    counts[0].add(0)
    for start in range(len(word)):
        for end in range(start + 1, min(len(word), start + 6) + 1):
            if word[start:end] in _PINYIN_SYLLABLES:
                counts[end].update(count + 1 for count in counts[start] if count < 4)
    return frozenset(counts[-1])


def _mechanical_romanization(text: str) -> bool:
    """Flag a Chinese name paired with pinyin-shaped words for human review."""
    match = re.match(r"^\s*([\u4e00-\u9fff]{2,4})\s*(?:[/／]|[（(]|\s)\s*([A-Za-z]+)(?:\s+([A-Za-z]+))?\s*[）)]?(?:\s|$|[，,：:])", text)
    if not match or not match.group(3):
        return False
    words = [match.group(2).lower(), match.group(3).lower()]
    target = len(match.group(1))
    return any(
        words[index] in _PINYIN_SURNAME_SYLLABLES
        and target - 1 in _pinyin_syllable_counts(words[1 - index])
        for index in (0, 1)
    )


def _status_from_findings(findings: Sequence[TasteGuardFinding]) -> TasteGuardStatus:
    if any(item.severity == "RESAMPLE_RECOMMENDED" for item in findings):
        return "RESAMPLE_RECOMMENDED"
    if findings:
        return "DESIGN_WARNING"
    return "CLEAR"


def evaluate_character_name_taste(
    name: str,
    *,
    context_text: str = "",
    faction_hint: str = "",
    field_path: str = "name",
) -> tuple[TasteGuardFinding, ...]:
    """Check one candidate display name for sitcom collisions and word-root splicing.

    Findings are always non-blocking DESIGN_WARNING signals; human reviewers and
    `naming_design.py` hard identity checks retain final authority.
    """

    cleaned = unicodedata.normalize("NFKC", name or "").strip()
    if not cleaned:
        return ()

    findings: list[TasteGuardFinding] = []
    tokens = _extract_name_tokens(cleaned)

    pop_hits: list[str] = []
    for token in tokens:
        if token in _POP_CULTURE_COLLISION_NAMES:
            pop_hits.append(f"{token}（{_POP_CULTURE_COLLISION_NAMES[token]}）")
    if pop_hits:
        findings.append(
            TasteGuardFinding(
                rule_id="SLOP.POP_CULTURE_NAME_COLLISION",
                severity="DESIGN_WARNING",
                field_path=field_path,
                message=(
                    "候选名命中强美剧／流行文化高频出戏人名，存在可搜索性与辨识度串台风险："
                    + "；".join(pop_hits)
                ),
                matched_terms=tuple(pop_hits),
            )
        )

    cjk = _cjk_chars(cleaned)
    if _mechanical_romanization(cleaned):
        findings.append(TasteGuardFinding(
            rule_id="SLOP.MECHANICAL_ROMANIZATION",
            severity="DESIGN_WARNING",
            field_path=field_path,
            message="中文名后附拼音形态的双语标签；请人工核对是否只是机械标注。",
            matched_terms=(cleaned,),
        ))
    # A standalone image or stage name is not a surname + formulaic given name.
    if len(cjk) == 3 and cjk[1:] in _ROMANCE_NAME_PAIRS:
        findings.append(TasteGuardFinding(
            rule_id="SLOP.ROMANCE_NAME_IMAGERY",
            severity="DESIGN_WARNING",
            field_path=field_path,
            message="姓名包含密集诗意字根；请人工比较都市口语感与辨识度。",
            matched_terms=(cjk,),
        ))
    combined_context = f"{faction_hint} {context_text}".strip()
    spliced_reasons: list[str] = []

    if len(cjk) == 2:
        if all(ch in _WEB_NOVEL_SPLICED_ROOTS for ch in cjk):
            spliced_reasons.append(f"双字均落入高频网文玄幻词根（{cjk}）")
        if any(ch in _WEB_NOVEL_SPLICED_ROOTS for ch in cjk) and any(
            marker in combined_context
            for marker in ("暗黑", "野性", "冷酷", "杀手", "复仇", "冰霜", "火焰", "阴影", "鸦")
        ):
            hit_roots = "".join(ch for ch in cjk if ch in _WEB_NOVEL_SPLICED_ROOTS)
            if hit_roots and f"双字均落入高频网文玄幻词根（{cjk}）" not in spliced_reasons:
                spliced_reasons.append(f"疑似将外貌／属性标签直拼进双字名（词根：{hit_roots}）")
        faction_core = _faction_core(faction_hint)
        if faction_core and any(ch in faction_core for ch in cjk):
            matched_root = "".join(ch for ch in cjk if ch in faction_core)
            spliced_reasons.append(
                f"疑似直接从所属组织“{faction_hint}”截字拼接（字根：{matched_root}）"
            )
        if ("野性" in combined_context or "狂野" in combined_context) and "野" in cjk:
            spliced_reasons.append("疑似直接将性格标签“野”拼入双字名")
        if (
            cjk[0] in _TASK_ACTION_NAME_PREFIXES
            and cjk[1] in _TASK_OBJECT_NAME_SUFFIXES
            and cjk[0] in combined_context
            and cjk[1] in combined_context
        ):
            spliced_reasons.append(f"疑似将职责动词与场地词直白拼成姓名（{cjk}）")

    if spliced_reasons:
        findings.append(
            TasteGuardFinding(
                rule_id="SLOP.WORD_ROOT_SPLICING_NAME",
                severity="DESIGN_WARNING",
                field_path=field_path,
                message=(
                    "候选名存在网文词根或组织／标签机械拼字倾向，请按 naming_rules.yaml 核对真实社会来源："
                    + "；".join(dict.fromkeys(spliced_reasons))
                ),
                matched_terms=tuple(dict.fromkeys(spliced_reasons)),
            )
        )

    return tuple(findings)


_NEGATED_PROP_CLAUSE_RE = re.compile(
    r"(?:不取|不要|不用|不穿|不拿|不靠|不做|不是|并非|而非|远离|避开|避免|拒绝|摒弃|抛弃|摆脱|脱离)"
    r"[^，。；;,.!?！？\n]*",
    flags=re.IGNORECASE,
)


def _strip_negated_prop_clauses(text: str) -> str:
    """Ignore negated self-audit phrases so stating what an outfit avoids does not false-positive."""

    return _NEGATED_PROP_CLAUSE_RE.sub(" ", text)


def _check_literal_prop_collapse(
    occupation_text: str,
    medium_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    occ_lower = occupation_text.casefold()
    med_lower = _strip_negated_prop_clauses(medium_text).casefold()
    if not occ_lower.strip() or not med_lower.strip():
        return None
    for domain, occ_terms, prop_terms in _LITERAL_PROP_DOMAINS:
        occ_hits = [term for term in occ_terms if term.casefold() in occ_lower]
        prop_hits = [term for term in prop_terms if term.casefold() in med_lower]
        if occ_hits and prop_hits:
            return TasteGuardFinding(
                rule_id="SLOP.LITERAL_PROP_COLLAPSE",
                severity="RESAMPLE_RECOMMENDED",
                field_path=field_path,
                message=(
                    f"检测到职业工具一阶直译塌缩（{domain}：职业“{occ_hits[0]}”直接放大为“{prop_hits[0]}”）。"
                    "请改为跨界异质物件、体量反差器物或伴生异象造物，避免少儿绘本式工牌放大。"
                ),
                matched_terms=(occ_hits[0], prop_hits[0]),
            )
    return None


def _check_internet_buzzwords(
    named_texts: Mapping[str, str],
) -> tuple[TasteGuardFinding, ...]:
    findings: list[TasteGuardFinding] = []

    for path, text in named_texts.items():
        if not text:
            continue
        folded = text.casefold()
        hits = tuple(term for term in _INTERNET_BUZZWORDS if term.casefold() in folded)
        if hits:
            severity: TasteFindingSeverity = (
                "RESAMPLE_RECOMMENDED" if len(hits) >= 2 else "DESIGN_WARNING"
            )
            findings.append(
                TasteGuardFinding(
                    rule_id="SLOP.INTERNET_BUZZWORD_DRIFT",
                    severity=severity,
                    field_path=path,
                    message=(
                        "检测到短期互联网／网红热词，易造成廉价都市感与快速过时："
                        + "、".join(hits)
                        + "。请改写为具体物件、动作或耐看的城市生活切片。"
                    ),
                    matched_terms=hits,
                )
            )
    return tuple(findings)


def _check_formulaic_contrast(
    named_texts: Mapping[str, str],
) -> tuple[TasteGuardFinding, ...]:
    findings: list[TasteGuardFinding] = []
    for path, text in named_texts.items():
        if not text:
            continue
        matches = [
            match.group(0)
            for pattern in _FORMULAIC_CONTRAST_PATTERNS
            for match in pattern.finditer(text)
        ]
        if matches:
            findings.append(
                TasteGuardFinding(
                    rule_id="SLOP.FORMULAIC_CONTRAST_TEMPLATE",
                    severity="DESIGN_WARNING",
                    field_path=path,
                    message=(
                        "检测到公式化“表面A、实际B”二段式塑料反差模板。"
                        "建议改用同一核心执念驱动的双尺度张力或具体可演微场景呈现反差。"
                    ),
                    matched_terms=tuple(matches[:3]),
                )
            )
    return tuple(findings)


def _check_slogan_combat_packaging(
    combat_texts: Mapping[str, str],
) -> tuple[TasteGuardFinding, ...]:
    findings: list[TasteGuardFinding] = []
    for path, text in combat_texts.items():
        if not text:
            continue
        matches = [
            match.group(0)
            for pattern in _SLOGAN_COMBAT_PATTERNS
            for match in pattern.finditer(text)
        ]
        if matches:
            findings.append(
                TasteGuardFinding(
                    rule_id="SLOP.SLOGAN_COMBAT_PACKAGING",
                    severity="DESIGN_WARNING",
                    field_path=path,
                    message=(
                        "检测到小品口号式战斗玩梗包装："
                        + "、".join(dict.fromkeys(matches))
                        + "。请改为依靠尺度错位、权限语境或事件后果制造张力。"
                    ),
                    matched_terms=tuple(dict.fromkeys(matches)),
                )
            )
    return tuple(findings)


def _check_ai_pitch_cliche(
    named_texts: Mapping[str, str],
    *,
    weapon_name: str = "",
) -> tuple[TasteGuardFinding, ...]:
    findings: list[TasteGuardFinding] = []
    for path, text in named_texts.items():
        if not text:
            continue
        hits = tuple(dict.fromkeys(
            match.group(0)
            for pattern in _AI_PITCH_CLICHE_PATTERNS
            for match in pattern.finditer(text)
        ))
        if hits:
            findings.append(
                TasteGuardFinding(
                    rule_id="SLOP.AI_PITCH_CLICHE",
                    severity="DESIGN_WARNING",
                    field_path=path,
                    message=(
                        "检测到 AI 推销解说腔或模板化结语（"
                        + "、".join(hits)
                        + "）；请改用角色本身的动作、对话或具体城市场景切入。"
                    ),
                    matched_terms=hits,
                )
            )
    cleaned_weapon_name = weapon_name.strip()
    if cleaned_weapon_name and _MECHANICAL_WEAPON_NAME_RE.match(cleaned_weapon_name):
        findings.append(
            TasteGuardFinding(
                rule_id="SLOP.AI_PITCH_CLICHE",
                severity="DESIGN_WARNING",
                field_path="weapon_design.name",
                message=(
                    f"武器名“{cleaned_weapon_name}”采用机械“XX·XX”双段拼接格式；"
                    "建议改用更凝练、有记忆点的单体称呼或物象名。"
                ),
                matched_terms=(cleaned_weapon_name,),
            )
        )
    return tuple(findings)


def _check_mundane_realism_trap(
    full_text: str,
    visual_and_hook_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    folded_full = full_text.casefold()
    folded_visual = visual_and_hook_text.casefold()
    mundane_hits = tuple(
        term for term in _MUNDANE_WORKPLACE_SIGNALS if term.casefold() in folded_full
    )
    anchor_hits = tuple(
        dict.fromkeys(
            term for term in _VISUAL_OR_EMOTIONAL_ANCHOR_SIGNALS if term.casefold() in folded_visual
        )
    )
    # Require at least two distinct visual/emotional anchor cues so a single
    # cosmetic keyword (e.g. hair dye alone) cannot exempt a mundane workplace shell.
    if len(mundane_hits) >= 2 and len(anchor_hits) < 2:
        return TasteGuardFinding(
            rule_id="SLOP.MUNDANE_REALISM_TRAP",
            severity="RESAMPLE_RECOMMENDED",
            field_path=field_path,
            message=(
                "检测到写实职场剧降维倾向（高频出现办公／流程词："
                + "、".join(mundane_hits[:4])
                + "），但缺少多维度的第一眼二次元视觉母题或直击玩家的情感／萌点钩子。"
            ),
            matched_terms=mundane_hits[:4],
        )
    return None


def _check_adjective_stacking(
    hook_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    if not hook_text.strip():
        return None
    folded = hook_text.casefold()
    adj_hits = tuple(term for term in _ABSTRACT_ADJECTIVES if term.casefold() in folded)
    scene_hits = tuple(term for term in _CONCRETE_SCENE_CUES if term.casefold() in folded)
    if len(adj_hits) >= 3 and not scene_hits:
        return TasteGuardFinding(
            rule_id="SLOP.ADJECTIVE_STACKING_NO_SCENE",
            severity="DESIGN_WARNING",
            field_path=field_path,
            message=(
                "人物卖点堆砌了多个抽象性格形容词（"
                + "、".join(adj_hits[:4])
                + "），但缺乏具体物件、地点或可演动作微场景。"
            ),
            matched_terms=adj_hits[:4],
        )
    return None


def _check_job_habit_as_personality(
    personality_text: str,
    *,
    field_path: str = "personality",
) -> TasteGuardFinding | None:
    """Flag personalities dominated by shift duties or ability mechanics with no off-duty voice."""
    if len(_cjk_chars(personality_text)) < 24:
        return None
    job_hits = _hits(personality_text, _JOB_HABIT_PERSONALITY_TERMS)
    temperament_hits = _hits(personality_text, _OFF_DUTY_TEMPERAMENT_CUES)
    if len(job_hits) >= 3 and not temperament_hits:
        return TasteGuardFinding(
            rule_id="SLOP.JOB_HABIT_AS_PERSONALITY",
            severity="DESIGN_WARNING",
            field_path=field_path,
            message=(
                "检测到人物性格条目几乎全由执勤习惯、现场作业或能力操作充数（"
                + "、".join(job_hits[:4])
                + "），脱掉制服和武器后缺少鲜明脾气、偏好、怪癖或说话态度。"
            ),
            matched_terms=job_hits[:4],
        )
    return None


def _read_mapping_or_attr(obj: object, key: str, default: Any = "") -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _flatten_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        return " ".join(part for part in (_flatten_text(v) for v in value.values()) if part)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return " ".join(part for part in (_flatten_text(v) for v in value) if part)
    if hasattr(value, "to_dict"):
        return _flatten_text(value.to_dict())
    return str(value).strip()


# These are textual evidence of specific failure patterns, not a judgement of
# aesthetic quality. Require combinations so a single ordinary prop is not a ban.
_SCRAP_TERMS = ("补丁棚布", "补丁布", "废旧磁带", "桥缝失物", "捡来的杂物", "拾荒", "废品", "遗言", "街头哭声", "失物", "棚布")
_MELANCHOLY_TERMS = ("含泪", "哭声", "舍不得", "珍贵", "悲伤", "悲情", "苦情", "遗言", "沉重", "失去", "回忆", "记忆")
_COLLECTION_TERMS = ("收集", "珍藏", "收藏", "囤", "捡", "失物", "录音", "磁带", "棚布", "旧物", "记忆")
_EXPEND_TERMS = ("烧光", "烧掉", "烧成", "撕碎", "清空", "砸光", "砸出去", "砸出", "耗尽", "消耗", "一次性", "脱壳", "燃尽")
_NPC_TERMS = ("外包高架巡检员", "外包巡检员", "街道棚务手艺人", "棚务手艺人", "后勤杂工", "拾荒者", "市政杂工")
_BANNER_TERMS = ("高定", "礼服", "不对称", "剪影", "机能服", "长镰", "刀刃", "剑", "魅惑", "狡黠", "张扬", "自信", "叛逆", "灵动", "华丽", "锋利", "挑染", "兽征", "礼帽")

# Real-world gig-economy, blue-collar shift, livestream fill-in, or stock lab-coat job shells
# that make a playable gacha character read as an ordinary worker wearing an anime jacket.
_GIG_AND_CLERK_CORE_TERMS = (
    "配送骑手",
    "夜班配送",
    "外卖骑手",
    "外卖小哥",
    "外卖员",
    "快递员",
    "速递员",
    "跑腿",
    "代驾",
    "送餐",
    "分拣员",
    "直播间",
    "直播代打",
    "编舞兼代打",
    "带货主播",
    "探店博主",
    "外包高架巡检员",
    "高架桥巡检员",
    "外包巡检员",
    "棚务手艺人",
    "地铁安检员",
    "调度员",
    "物业管理员",
    "行政文员",
    "后勤杂工",
)
_STOCK_LAB_SCHOLAR_ROLE_TERMS = ("研究员", "实验员", "科研人员", "学者")
_STOCK_LAB_CLICHE_TERMS = ("实验衫", "白大褂", "实验室数据", "学术对手", "重力操控", "重力立场", "重力场", "学术生态")

# Gothic / Victorian stage-costume / creepy porcelain-doll OOC cues that break
# contemporary urban-fantasy grounding (swings into medieval/1999/horror costume drama).
_FANTASY_COSTUME_OOC_TERMS = (
    "古堡贵族", "中世纪骑士", "中世纪宫廷", "巫师长袍", "精灵王冠", "吸血鬼斗篷",
    "古堡礼裙", "魔法师长袍", "宫廷铠甲", "魔法杖", "魔法阵",
)
# Penalise a bare tag inventory, not the presence of particular fashion choices.
_ACCESSORY_LIST_ITEM = re.compile(
    r"(?:靴|裙|夹克|外套|耳机|手套|项链|腰链|银链|墨镜|发夹|发带|长袜|双马尾|丸子头|挑染|金属扣|披风|耳坠|礼服)$"
)
_CIVIC_HELPER_ROLE_TERMS = (
    "见证人",
    "陪同",
    "收尾人",
    "调解员",
    "事务助手",
    "街道管理员",
    "居委会",
)
_MUNDANE_NPC_PROP_TERMS = (
    "签字夹",
    "录音笔",
    "资料包",
    "折叠马灯",
    "马灯",
    "文件袋",
    "登记簿",
    "公章",
    "手电筒",
    "警戒带",
    "安全线卷带",
    "保温杯",
    "反光背心",
    "磨损工作服",
)
_CONCEPTUAL_MEDIUM_SIGNALS = (
    "异象",
    "异常生命",
    "伴生",
    "构装",
    "刃",
    "刀",
    "剑",
    "镰",
    "枪",
    "铳",
    "伞",
    "匣",
    "图鉴",
    "引路人",
    "袖扣",
    "残痕",
    "影子",
    "霜",
)


def _hits(text: str, terms: Sequence[str]) -> tuple[str, ...]:
    return tuple(term for term in terms if term in text)


def _check_mundane_npc_prop_shell(
    identity_text: str,
    visual_and_gameplay: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    role_hits = _hits(identity_text, _CIVIC_HELPER_ROLE_TERMS)
    prop_hits = _hits(_strip_negated_prop_clauses(visual_and_gameplay), _MUNDANE_NPC_PROP_TERMS)
    if role_hits and prop_hits and not _hits(visual_and_gameplay, _CONCEPTUAL_MEDIUM_SIGNALS):
        matched = tuple(dict.fromkeys((*role_hits[:2], *prop_hits[:3])))
        return TasteGuardFinding(
            rule_id="SLOP.MUNDANE_NPC_PROP_SHELL",
            severity="RESAMPLE_RECOMMENDED",
            field_path=field_path,
            message=(
                "检测到角色滑向“生活剧情 NPC + 写实日用杂物”平庸外壳（"
                + "、".join(matched)
                + "），缺少可玩角色所需的概念化异象兵器或伴生存在感。"
            ),
            matched_terms=matched,
        )
    return None


def _check_cosplay_tag_stacking(
    named_fields: Mapping[str, str],
) -> TasteGuardFinding | None:
    for field_path, text in named_fields.items():
        if not text:
            continue
        parts = [part.strip() for part in re.split(r"[、，,；;|/+]", text.strip("。 .")) if part.strip()]
        hits = tuple(dict.fromkeys(part for part in parts if len(part) <= 7 and _ACCESSORY_LIST_ITEM.search(part)))
        if len(hits) >= 5 and len(hits) == len(parts):
            return TasteGuardFinding(
                rule_id="SLOP.COSPLAY_TAG_STACKING",
                severity="RESAMPLE_RECOMMENDED",
                field_path=field_path,
                message=(
                    "检测到单段角色描述堆砌过多二次元立绘／穿搭词条（"
                    + "、".join(hits[:5])
                    + "）。好角色靠少而准的个人物件与可演神态立住，而非词条堆叠。"
                ),
                matched_terms=hits[:5],
            )
    return None


def _check_fantasy_costume_ooc(
    full_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    ooc_hits = _hits(_strip_negated_prop_clauses(full_text), _FANTASY_COSTUME_OOC_TERMS)
    if not ooc_hits or (len(ooc_hits) == 1 and ooc_hits[0] in ("魔法杖", "魔法阵")):
        return None
    severity: TasteFindingSeverity = "RESAMPLE_RECOMMENDED"
    return TasteGuardFinding(
        rule_id="SLOP.FANTASY_COSTUME_OOC_DRIFT",
        severity=severity,
        field_path=field_path,
        message=(
            "造型整体指向异世界戏服（" + "、".join(ooc_hits[:4]) + "），检查其与都市设定的联系。"
        ),
        matched_terms=ooc_hits[:4],
    )


def _check_gig_or_clerk_job_core(
    identity_text: str,
    supporting_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    combined = f"{identity_text} {supporting_text}"
    gig_hits = _hits(identity_text, _GIG_AND_CLERK_CORE_TERMS) or _hits(
        supporting_text,
        ("配送骑手", "夜班配送", "外卖骑手", "外卖小哥", "直播间", "直播代打", "编舞兼代打", "高架桥巡检员", "棚务手艺人"),
    )
    if gig_hits:
        return TasteGuardFinding(
            rule_id="SLOP.GIG_ECONOMY_OR_CLERK_JOB_CORE",
            severity="RESAMPLE_RECOMMENDED",
            field_path=field_path,
            message=(
                "检测到现实零工／蓝领／直播代打／基层市政工种直接充当核心角色身份（"
                + "、".join(gig_hits[:4])
                + "）。严禁按阵营字面含义生成“穿动漫外套的外卖员、直播代打或巡检员”；"
                "请先确立高辨识度二次元风格奇观与魅力灵魂，最后才把阵营作为城市保护色或登场舞台。"
            ),
            matched_terms=gig_hits[:4],
        )
    lab_role_hits = _hits(identity_text, _STOCK_LAB_SCHOLAR_ROLE_TERMS)
    lab_cliche_hits = _hits(combined, _STOCK_LAB_CLICHE_TERMS)
    if lab_role_hits and len(lab_cliche_hits) >= 2:
        matched = tuple(dict.fromkeys((*lab_role_hits[:2], *lab_cliche_hits[:3])))
        return TasteGuardFinding(
            rule_id="SLOP.GIG_ECONOMY_OR_CLERK_JOB_CORE",
            severity="RESAMPLE_RECOMMENDED",
            field_path=field_path,
            message=(
                "检测到陈旧“白大褂／实验衫＋通用超能力实验”学院工具人模板（"
                + "、".join(matched)
                + "），既偏离设定中有界个人能力的边界，也缺少抽卡角色鲜活魅力。"
            ),
            matched_terms=matched,
        )
    return None


WORKWEAR_SHELL_RULE = "SLOP.BLUECOLLAR_WORKWEAR_SHELL"

# Un-designed industrial repair props. These are evidence of a labour-shell
# concept, not a ban on workwear as fashion: a styled silhouette or a conceptual
# medium exempts the candidate. "工装" alone is deliberately excluded because a
# redesigned uniform is a valid aesthetic.
_BLUECOLLAR_WORKWEAR_TERMS = (
    "焊渣",
    "焊缝",
    "焊枪",
    "焊接",
    "改锥",
    "螺丝刀",
    "扳手",
    "管钳",
    "绝缘胶带",
    "电工胶布",
    "劳保",
    "安全帽",
    "砂纸",
    "钳工",
    "机修",
    "车床",
    "电烙铁",
    "旧锅具", "烟屑", "弹药箱", "引信", "粉笔", "旧运动队", "作训外套", "射击外套",
    "训练靴", "体校教官", "奖牌扣坠", "旧运动队服",
    "退役射手", "退役运动员", "旧队服", "护目镜", "儿童贴纸", "安全哨", "小旗", "宣讲员", "辅导员",
    "号码布", "边角料", "缝补", "防火围裙", "围裙", "后厨", "掌勺", "修表学徒", "薄茧",
)


def _check_bluecollar_workwear_shell(
    identity_text: str,
    design_text: str,
    *,
    field_path: str,
) -> TasteGuardFinding | None:
    """Flag a blue-collar repair shell that has no designed silhouette or medium.

    WHY: a concept like "welding-spatter overalls, insulating tape, old
    screwdriver" passed every earlier rule because it is neither a domestic prop
    shell nor a gig-economy job core. Yet it reads as an ordinary worker in an
    anime jacket and cannot carry a playable banner character.
    """

    text = _strip_negated_prop_clauses(f"{identity_text} {design_text}")
    hits = _hits(text, _BLUECOLLAR_WORKWEAR_TERMS)
    worn = re.search(r"烧痕.{0,5}工装|磨白.{0,8}腕带|褪色.{0,12}护目镜|旧改锥|粉笔.{0,6}(?:划|画|标|记)", text)
    if worn:
        hits = (worn.group(), *hits)
    # Count combinations across identity, hook and visual, not job titles alone.
    coat = re.search(r"白大褂|实验衫", text)
    stationery = re.search(r"手账|批注|别.{0,8}支.{0,6}笔", text)
    if coat and stationery:
        hits = (*hits, coat.group(), stationery.group())
    medal = re.search(r"奖牌.{0,6}扣坠", text)
    if medal and medal.group() not in hits:
        hits = (*hits, medal.group())
    if not worn and len(hits) < 2:
        return None
    # A lone 影, 角, 枪 or 异象 also occurs in ordinary job and equipment text.
    styled = _hits(text, ("高定", "礼服", "不对称剪裁", "立体裁剪", "解构", "漆皮", "燕尾", "悬浮裙摆"))
    medium = _hits(text, ("伴生", "悬浮刃", "影镰", "构装", "手杖剑", "镜翼", "光翼", "浮游", "具现化"))
    if styled or medium:
        return None
    return TasteGuardFinding(
        rule_id=WORKWEAR_SHELL_RULE,
        severity="RESAMPLE_RECOMMENDED",
        field_path=field_path,
        message=(
            "人物造型仍由普通岗位、训练或宣讲用品主导（"
            + "、".join(hits[:4])
            + "），既无风格化廓形也无概念化媒介。请重做人物外壳，"
            "让它先具备抽卡角色的辨识度与魅力，再谈职业身份。"
        ),
        matched_terms=hits[:4],
    )


def _concept_failure_findings(
    concept_id: str,
    identity: str,
    visual: str,
    hook: str,
    gameplay: str,
    text: str,
) -> list[TasteGuardFinding]:
    findings: list[TasteGuardFinding] = []
    gig_finding = _check_gig_or_clerk_job_core(
        identity,
        f"{visual} {hook} {text}",
        field_path=f"{concept_id}.one_line_identity",
    )
    if gig_finding is not None:
        findings.append(gig_finding)
    ooc_finding = _check_fantasy_costume_ooc(
        f"{identity} {visual}",
        field_path=f"{concept_id}.visual_anchor",
    )
    if ooc_finding is not None:
        findings.append(ooc_finding)
    cosplay_finding = _check_cosplay_tag_stacking(
        {
            f"{concept_id}.visual_anchor": visual,
            f"{concept_id}.one_line_identity": identity,
        }
    )
    if cosplay_finding is not None:
        findings.append(cosplay_finding)
    npc_prop_finding = _check_mundane_npc_prop_shell(
        identity,
        f"{visual} {gameplay} {hook}",
        field_path=f"{concept_id}.visual_anchor",
    )
    if npc_prop_finding is not None:
        findings.append(npc_prop_finding)
    workwear_finding = _check_bluecollar_workwear_shell(
        identity,
        f"{visual} {gameplay} {hook}",
        field_path=f"{concept_id}.visual_anchor",
    )
    if workwear_finding is not None:
        findings.append(workwear_finding)
    scrap = _hits(text, _SCRAP_TERMS)
    melancholy = _hits(text, _MELANCHOLY_TERMS)
    expend = _hits(text, _EXPEND_TERMS)
    if scrap and (melancholy or expend):
        findings.append(TasteGuardFinding(
            rule_id="SLOP.ARTHOUSE_SCRAP_COLLAPSE",
            severity="RESAMPLE_RECOMMENDED" if melancholy and expend else "DESIGN_WARNING",
            field_path=f"{concept_id}.gameplay_fantasy",
            message="旧物或拾荒意象与苦情或耗尽式战斗叠加；检查是否陷入苦情拾荒美学。",
            matched_terms=tuple(dict.fromkeys((*scrap, *melancholy, *expend))),
        ))
    occupations = _hits(identity, _NPC_TERMS)
    if occupations and not _hits(f"{visual} {hook}", _BANNER_TERMS):
        findings.append(TasteGuardFinding(
            rule_id="SLOP.LOW_BANNER_APPEAL_NPC_DRIFT",
            severity="DESIGN_WARNING",
            field_path=f"{concept_id}.visual_anchor",
            message="功能性路人身份缺少可识别的时装、动作或个性线索；需人工检查抽卡吸引力。",
            matched_terms=occupations,
        ))
    return findings


BIAS_REPETITION_RULE = "SLOP.SET_BIAS_RULE_REPETITION"
_BIAS_BOOST = "SLOP.BIAS_AS_JOB_BOOST"
_BIAS_UNSEEN = "SLOP.INVISIBLE_BIAS"
# Read the seed rule itself. A glowing accessory in another field cannot
# supply the missing outward consequence of a purely internal advantage.
_INTERNAL_GAIN = re.compile(
    r"步序|反应窗口|额外反应|预判|提前半拍|感知.{0,10}反馈|(?:看穿|暴露|读出|识别).{0,12}意图"
    r"|(?:仅|只有)(?:自己|本人|她|他)(?:可|能)|命中率|反应速度|攻击力提升|心理推演|读心般|感知到反馈"
)
_VISIBLE_EVENT = re.compile(
    r"影子.{0,12}(?:错位|脱离|独立|分裂|折返)|(?:声音|声律|回声).{0,10}(?:凝|结晶|实体)"
    r"|悬空|浮空|燃烧.{0,5}(?:刻线|残痕)|具现|凝成|凝固|折叠空间|倒流|可击碎|肉眼可见"
    r"|(?:地面|空中|墙面|身后|脚下).{0,8}(?:浮现|翻起|裂开|结晶|升起)|光轨|残像|光刃|实体化"
)
_BIAS_SCENE = "SLOP.SCENE_LOCKED_BIAS"
_SINGLE_MOTIF = "SLOP.SINGLE_MOTIF_COLLAPSE"

# Evidence of a repeated activity across independent fields, not a ban on
# particular jobs, media or visual styles. Do not match generic action verbs.
_ACTIVITY_MOTIFS = (
    r"游泳|潜水|下潜|水下|入水|划水|蹼泳|脚蹼|泳池|泳衣|泳线|憋气",
    r"录音|听录|录制|重放|回放|声纹|拾音|音轨|打点|口述史",
    r"木工|木匠|台锯|刨削|锯切|打磨|刃口|劈砍",
    r"测绘|测量|勘测|测距|测振|标尺|经纬仪",
    r"长跑|短跑|赛跑|奔跑|跑步|冲刺|起跑|跑道",
)
_SCENE_LOCK = re.compile(
    r"(?:离水|出水|离开水域|脱离墙面|离开掩体)[^。；]{0,32}?(?:失效|消退|消失|恢复常态)"
    r"|(?:必须|只有|只能|仅能|只限于|必须依靠)[^。；\n]{0,18}?(?:入水|水下|水体|天然水域|现有墙壁|建筑裂纹|特定掩体)"
    r"|(?:同一地点|同处地点|同一位置)[^。；\n]{0,10}?(?:一天|当日|每日)只能"
    r"|(?:起手|触发|发动)[^。；\n]{0,18}?徒步(?:完整)?走(?:一?遍|过)"
)
_SKILL_GAIN = re.compile(r"更快|更稳|更准|更省力|更持久|更精准|更高效|更稳定|提升.{0,5}(?:速度|精度|稳定性)")


def _bias_findings(
    rule: str, identity: str, field: str, *, seed: bool,
) -> list[TasteGuardFinding]:
    """Flag restrictive activation or routine proficiency, never reject Canon."""
    if not rule:
        return []
    findings = []
    if seed and (gain_signal := _INTERNAL_GAIN.search(rule)):
        external = "，".join(
            part for part in re.split(r"[，。；,;]", rule)
            if not re.search(r"(?:仅|只有)(?:她|他|自己|本人)(?:能|可)|脑海中|心中浮现|不会|没有|无法|并未|不可见", part)
        )
        if not _VISIBLE_EVENT.search(external):
            findings.append(TasteGuardFinding(
                _BIAS_UNSEEN, "RESAMPLE_RECOMMENDED", field,
                "只有感知或时机收益。先写旁观者看得见的反常变化，让同一异象参与打击。",
                (gain_signal.group(),),
            ))
    lock = _SCENE_LOCK.search(rule)
    if lock and not re.search(r"无需入水|离水后仍|空场也能|陆地上也能|不依赖地形", rule):
        findings.append(TasteGuardFinding(
            _BIAS_SCENE, "DESIGN_WARNING", field,
            "检查核心效果是否被场地锁死；若定位为主输出，说明普通战场如何自主发动并兑现输出。",
            (lock.group(),),
        ))
    gain = _SKILL_GAIN.search(rule)
    # A boost can be incidental to a genuinely separate observable effect.
    independent = re.search(
        r"轨迹.{0,8}(?:折返|回放|重现)|迟滞|延迟重演|倒流|反转|转移|互换|重定向"
        r"|(?:敌人|目标|对手|听到.{0,8}的人).{0,10}(?:更难|无法|不能|失去|被迫)",
        rule,
    )
    if gain and not independent:
        # Reuse the existing profession/tool pairs as evidence, without
        # treating every appearance of the tool as a separate violation.
        tool = _check_literal_prop_collapse(identity, rule, field_path=field)
        evidence = tool.matched_terms if tool else ()
        if not evidence:
            for motif in _ACTIVITY_MOTIFS:
                action = re.search(motif, rule)
                if action and re.search(motif, identity):
                    evidence = (action.group(),)
                    break
        if evidence:
            findings.append(TasteGuardFinding(
                _BIAS_BOOST, "RESAMPLE_RECOMMENDED" if seed else "DESIGN_WARNING", field,
                "偏置可能只强化本职操作。说明正常训练无法产生的可见结果，以及它如何改变对手的选择。",
                (*evidence, gain.group()),
            ))
    return findings


def evaluate_concept_seed_taste(seed: object) -> TasteGuardReport:
    """Evaluate a thin CharacterConceptSeedV2 (or provider dict) against SLOP.* probes."""

    concept_id = str(_read_mapping_or_attr(seed, "concept_id", "unknown_concept"))
    one_line_identity = _flatten_text(_read_mapping_or_attr(seed, "one_line_identity", ""))
    dramatic_axis = _flatten_text(_read_mapping_or_attr(seed, "dramatic_axis", ""))
    contradiction = _flatten_text(_read_mapping_or_attr(seed, "character_contradiction", ""))
    player_hook = _flatten_text(_read_mapping_or_attr(seed, "player_hook", ""))
    relationship_axis = _flatten_text(_read_mapping_or_attr(seed, "relationship_axis", ""))
    gameplay_fantasy = _flatten_text(_read_mapping_or_attr(seed, "gameplay_fantasy", ""))
    visual_anchor = _flatten_text(_read_mapping_or_attr(seed, "visual_anchor", ""))
    differentiation = _flatten_text(_read_mapping_or_attr(seed, "differentiation_basis", ()))

    named_texts = {
        f"{concept_id}.one_line_identity": one_line_identity,
        f"{concept_id}.dramatic_axis": dramatic_axis,
        f"{concept_id}.character_contradiction": contradiction,
        f"{concept_id}.player_hook": player_hook,
        f"{concept_id}.relationship_axis": relationship_axis,
        f"{concept_id}.gameplay_fantasy": gameplay_fantasy,
        f"{concept_id}.visual_anchor": visual_anchor,
        f"{concept_id}.differentiation_basis": differentiation,
    }
    bias_text = _flatten_text(_read_mapping_or_attr(seed, "bias_rule", ""))
    findings = _bias_findings(
        bias_text,
        one_line_identity, f"{concept_id}.bias_rule", seed=True,
    )
    diegetic_seed_fields = {
        path: value
        for path, value in named_texts.items()
        if not path.endswith(".gameplay_fantasy")
    }
    diegetic_seed_fields[f"{concept_id}.bias_rule"] = bias_text
    findings.extend(evaluate_in_world_meta_game_text(diegetic_seed_fields))
    explicit_name = re.search(r"(?:姓名|角色名|代号)\s*[:：]\s*([\u4e00-\u9fff]{2,4})", one_line_identity)
    if _mechanical_romanization(one_line_identity) or explicit_name:
        findings.append(TasteGuardFinding(
            rule_id="SLOP.PREMATURE_CONCEPT_NAME",
            severity="DESIGN_WARNING",
            field_path=f"{concept_id}.one_line_identity",
            message="概念方向疑似提前给出正式姓名；应交由命名阶段独立提出。",
            matched_terms=(one_line_identity,),
        ))

    prop_finding = _check_literal_prop_collapse(
        f"{one_line_identity} {dramatic_axis}",
        f"{visual_anchor} {gameplay_fantasy}",
        field_path=f"{concept_id}.visual_anchor",
    )
    if prop_finding is not None:
        findings.append(prop_finding)

    findings.extend(_concept_failure_findings(
        concept_id,
        one_line_identity,
        visual_anchor,
        player_hook,
        gameplay_fantasy,
        " ".join(named_texts.values()),
    ))
    findings.extend(_check_internet_buzzwords(named_texts))
    findings.extend(
        _check_formulaic_contrast(
            {
                f"{concept_id}.character_contradiction": contradiction,
                f"{concept_id}.player_hook": player_hook,
                f"{concept_id}.one_line_identity": one_line_identity,
            }
        )
    )
    findings.extend(
        _check_ai_pitch_cliche(
            {
                f"{concept_id}.player_hook": player_hook,
                f"{concept_id}.one_line_identity": one_line_identity,
                f"{concept_id}.visual_anchor": visual_anchor,
            }
        )
    )
    findings.extend(
        _check_slogan_combat_packaging(
            {
                f"{concept_id}.gameplay_fantasy": gameplay_fantasy,
                f"{concept_id}.player_hook": player_hook,
            }
        )
    )
    mundane_finding = _check_mundane_realism_trap(
        " ".join(named_texts.values()),
        f"{visual_anchor} {player_hook}",
        field_path=f"{concept_id}.visual_anchor",
    )
    if mundane_finding is not None:
        findings.append(mundane_finding)

    adj_finding = _check_adjective_stacking(
        f"{one_line_identity} {player_hook}",
        field_path=f"{concept_id}.player_hook",
    )
    if adj_finding is not None:
        findings.append(adj_finding)

    return TasteGuardReport(
        subject_kind="concept_seed",
        subject_id=concept_id,
        status=_status_from_findings(findings),
        findings=tuple(findings),
    )


ORIGIN_CONVERGENCE_RULE = "SLOP.SET_GRASSROOTS_ORIGIN_CONVERGENCE"

# Origin needs a formation or recruitment cue. A scene in a neighborhood,
# a gig on the side, or a streetwear aesthetic says nothing about upbringing.
_GRASSROOTS_ORIGIN = re.compile(
    r"(?:草根|草莽|街区|街头|街坊|市井|零工|散工|临时工|跑腿|野路子)(?:家庭)?(?:出身|起家|起步|底子|背景)"
    r"|(?:出身(?:于|自)?|生长在|长于|自幼流落|出身[：:]\s*)(?:老|旧)?(?:街区|街头|市井|草根|草莽|零工)"
    r"|(?:街区|街头|市井|街巷)(?:里|中)?(?:长大|成长|摸爬滚打)"
    r"|(?:街区|街头|街坊|零工|散工|临时工|跑腿|草根|草莽)(?:里|中)?(?:被[^，。；,;！？\n]{0,10}?)?"
    r"(?:(?:临时|破格)?(?:收编|招安|特招|招募入队)|破格招募)"
    r"|(?:临时收编的|从)(?:街区|街头)(?:混混|零工|散工|跑腿|草根|草莽)"
    r"|(?:靠|从|曾经?做|原是|原本是)(?:打|接|做)?(?:零工|散工|临时工)(?:为生|糊口|谋生|起家|做起|转正|起步)"
    r"|(?:小?饭馆|后厨|夜宵摊|早餐摊|早点摊|大排档|小摊|修表行|钟表行|修车行|修理铺|五金店|杂货铺|裁缝铺|老字号)"
    r"(?:里|中|上|做)?(?:长大|成长|掌勺|学徒|修表学徒|打杂|看店|谋生|糊口|过日子|起家|接班)"
    r"|(?:入队前|加入前|此前|曾|原是|原本是)[^，。；,;！？\n]{0,20}?(?:做|当|在[^，。；,;！？\n]{0,14}?)(?:修表学徒|学徒|掌勺|帮厨|跑堂|摊主|小工|零工|散工)"
    r"|(?:街区|街头|市井)(?:草根|草莽)|草莽英雄|草根逆袭"
)
_ORIGIN_DISCLAIMER = re.compile(
    r"并非|而非|不是|非$|不要|避免|禁止|排除|拒绝|不必|不要求|不得|不靠|无需|不限定|不限于|不应|未被"
    r"|不希望|不允许|不能|不想|不需要|不再|不局限"
)


def grassroots_origin_evidence(text: str) -> tuple[str, ...]:
    """Collect affirmative origin markers within clauses, never across fields."""
    terms = []
    for clause in re.split(r"[，。；,;！？\n]", text):
        match = _GRASSROOTS_ORIGIN.search(clause)
        if not match or _ORIGIN_DISCLAIMER.search(clause[:match.start()]):
            continue
        if re.match(r"的(?:队友|同事|搭档|朋友|对手|导师|学生|邻居)", clause[match.end():]):
            continue
        terms.append(match.group())
    return tuple(dict.fromkeys(terms))


def requires_grassroots_origin(text: str, *, generation_note: bool = False) -> bool:
    """Suggestions and counterexamples must not suppress a set-level retry."""
    for clause in re.split(r"[，。；,;！？\n]", text):
        if re.search(r"可以|也可|不限|可选|例如|任选|或者|偏好|优先|建议|不强制|不限定|允许|其中一个|最多一个|仅一个", clause):
            continue
        if generation_note and not re.search(r"必须|一律|限定|仅限|只招|只能|均为|均需|要求|出身锁定", clause):
            continue
        if grassroots_origin_evidence(clause) or re.fullmatch(
            r"\s*(?:(?:出身|成长来源|成长通道)\s*[:：]\s*(?:街区|零工|草根|草莽)|草根|草莽)\s*", clause
        ):
            return True
    return False


MECHANIC_OVERLAP_RULE = "SLOP.SET_ACTION_LOOP_OVERLAP"
HISTORY_GAP_RULE = "SLOP.PERSONAL_HISTORY_UNCLEAR"
SOCIAL_OVERLAP_RULE = "SLOP.SET_SOCIAL_CONTEXT_UNCLEAR"
FRICTION_RULE = "SLOP.RELATIONSHIP_NO_FRICTION"
EQUIPMENT_SOURCE_RULE = "SLOP.EQUIPMENT_SOURCE_UNGROUNDED"

# Only operation-template overlap and missing personal history spend the single
# bounded resample; social, friction and equipment notes stay review signals.
# Direction review stays advisory: spending the bounded resample here would add a
# provider call, which this route must not do. The Selector reads the same
# findings inside its existing call, and the Web adapter exposes them to a human.
_REVIEW_SEVERITY: dict[str, str] = {}

# Rules that describe the candidate set rather than one seed. Web adapters expose
# these so a human can see why a batch reads as one template.
DIRECTION_REVIEW_RULES = frozenset(
    {
        MECHANIC_OVERLAP_RULE,
        HISTORY_GAP_RULE,
        SOCIAL_OVERLAP_RULE,
        FRICTION_RULE,
        EQUIPMENT_SOURCE_RULE,
    }
)

# Review notes that must not change a candidate's CLEAR/DESIGN_WARNING status.
# They are surfaced separately so a batch can be read for friction and equipment
# provenance without pretending the seed itself failed.
DIRECTION_NOTE_RULES = frozenset({FRICTION_RULE, EQUIPMENT_SOURCE_RULE})


def direction_notes(
    seeds: Sequence[object], *, brief: str = "", origin_locked: bool = False
) -> tuple[tuple[str, str, str, str, tuple[str, ...]], ...]:
    """Return friction and equipment provenance notes for human review."""

    return tuple(
        item
        for item in _direction_review(seeds, brief, origin_locked)
        if item[1] in DIRECTION_NOTE_RULES
    )

# Player-facing operation signatures. These describe what the player does in
# order, independent of the medium, element or naming of the effect, so three
# differently themed kits can still be recognised as one operational template.
_LOOP_BUILD = re.compile(r"生成|凝成|烧出|刻下|留下|铺设|放置|标记|留痕|布下|叠加|召出|预埋")
_LOOP_SPEND = re.compile(r"击碎|踢碎|引爆|消耗|回收|扯断|引燃|震碎|引动|收缩")
_LOOP_BURST = re.compile(r"爆发|爆炸|炸开|换位|位移|冲击|回溯|交换|突进|点名|收割")
_LOOP_GUARD = re.compile(r"格挡|招架|闪避|承伤|受击|硬抗|吸伤|挡下")
_LOOP_COUNTER = re.compile(r"反击|反打|反制|反攻|反弹|转化|吸取|回复|转成")
_LOOP_DASH = re.compile(r"冲刺|突进|位移|翻滚|换位|追逐|追击|折返|跃迁")
_LOOP_SUSTAIN = re.compile(r"持续|叠加|累积|维持|不断|连续|循环|铺场")
_LOOP_SUMMON = re.compile(r"召唤|召出|伴生|指挥|召唤物|随行|部署单位")
_LOOP_PRESSURE = re.compile(r"压制|压迫|推进|横扫|清场|强攻|推走|顶开")
_FRICTION_TERMS = re.compile(
    r"反对|争执|分歧|不肯|失约|代价|失手|结怨|冲突|拉扯|戒备|嫌弃|不满|吵架|"
    r"较劲|防备|试探|顶撞|冷战|拖累|吃过亏|记恨"
)
_PERSONAL_GEAR_TERMS = re.compile(
    r"礼服|高定|礼装|风衣|机能|制服|改装|工装|队服|便服|剪裁|机能装|私服|定制服"
)
_EQUIPMENT_AUTHORITY_TERMS = re.compile(
    r"配发|认证|工程部|许可|报备|批准|制式|规范|装备部|适配审查|授权"
)


def _action_loop(seed: object) -> tuple[str, ...]:
    """Classify the ordered player operation, ignoring medium and effect names.

    Returns one or more signatures. Empty means the text does not describe an
    operation chain well enough to compare, which must not create evidence.
    """

    play = _flatten_text(_read_mapping_or_attr(seed, "gameplay_fantasy", ""))
    bias = _flatten_text(_read_mapping_or_attr(seed, "bias_rule", ""))
    text = f"{bias} {play}"
    if not play:
        return ()
    loops: list[str] = []

    build = _LOOP_BUILD.search(bias) or _LOOP_BUILD.search(play)
    spend = _LOOP_SPEND.search(play)
    if build and spend:
        burst = _LOOP_BURST.search(play[spend.start():])
        loops.append("build_then_spend" if burst else "build_then_spend_flat")
    if _LOOP_GUARD.search(text) and _LOOP_COUNTER.search(text):
        loops.append("block_then_counter")
    dash_hits = len(_LOOP_DASH.findall(play))
    if dash_hits >= 2:
        loops.append("reposition_chain")
    elif dash_hits == 1 and _LOOP_SUSTAIN.search(play):
        loops.append("reposition_chain")
    if _LOOP_SUMMON.search(text):
        loops.append("summon_command")
    if not spend and _LOOP_PRESSURE.search(play) and _LOOP_SUSTAIN.search(play):
        loops.append("sustain_pressure")
    return tuple(dict.fromkeys(loops))


def _mechanism_review(seeds: Sequence[object]):
    """Yield shared operation signatures as reviewable evidence."""

    groups: dict[str, list[str]] = {}
    for seed in seeds:
        key = str(_read_mapping_or_attr(seed, "concept_id", "unknown_concept"))
        for loop in _action_loop(seed):
            groups.setdefault(loop, []).append(key)
    for loop, members in groups.items():
        unique = tuple(dict.fromkeys(members))
        if len(unique) < 2:
            continue
        for key in unique:
            yield key, MECHANIC_OVERLAP_RULE, "gameplay_fantasy", (
                f"遮去介质后操作链相同（{loop}）：先做同类布置、再以同类方式兑现。"
                "请比较三人的决策时机、失败后果与风险承担，而不是更换异象外观。"
            ), (loop, *unique)


def _direction_review(seeds: Sequence[object], brief: str, origin_locked: bool):
    """Collect advisory evidence only. Never spend another Search call on these hints."""
    career_only = []
    friction_gaps = []
    equipment_gaps = []
    history_requested = re.search(r"前史|出身|身世|过去的生活|加入前|进入.{0,14}之前", brief)
    for seed in seeds:
        key = str(_read_mapping_or_attr(seed, "concept_id", "unknown_concept"))
        relation = _flatten_text(_read_mapping_or_attr(seed, "relationship_axis", ""))
        if relation and not _FRICTION_TERMS.search(relation):
            friction_gaps.append(key)
        visual = _flatten_text(_read_mapping_or_attr(seed, "visual_anchor", ""))
        history = " ".join(
            _flatten_text(_read_mapping_or_attr(seed, field, ""))
            for field in ("dramatic_axis", "one_line_identity", "differentiation_basis")
        )
        if _PERSONAL_GEAR_TERMS.search(visual) and not _EQUIPMENT_AUTHORITY_TERMS.search(
            f"{visual} {history}"
        ):
            equipment_gaps.append(key)
        if not history_requested:
            continue
        story = " ".join(_flatten_text(_read_mapping_or_attr(seed, field, "")) for field in (
            "one_line_identity", "dramatic_axis", "character_contradiction",
            "relationship_axis", "player_hook", "differentiation_basis",
        ))
        past = re.search(r"曾经?|当年|过去|从前|此前|少年|童年|从小|长大|退役|出身|转行|毕业|原本|前竞技|入.{1,3}前|之前|以前|旧队友", story)
        choice = re.search(r"选择|放弃|离开|拒绝|违背|放下|辞去|退出|不肯|宁可|决定|重返|转投|主动|瞒着|舍弃", story)
        if not past or not choice:
            missing = tuple(label for label, match in (("过往生活", past), ("私人取舍", choice)) if not match)
            yield key, HISTORY_GAP_RULE, "dramatic_axis", "核对前史中未读出的证据，勿用任职经历代替个人选择。", missing
        # A shared employer alone says nothing about class. Flag only a lack of
        # distinguishing evidence when multiple stories rely on career ties.
        if not origin_locked and re.search(r"同学|同事|同行|队友|队里|队内|技术往来|同僚|同侪|同窗|搭档|监测员", story):
            if not re.search(
                r"家庭|家境|家人|生计|资助|债|继承|抚养|养家|赞助|收入|谋生|寄居|人脉|名望|声誉|失去|圈外|亲属|故乡"
                r"|家族|世交|派系|师门|上下级|竞逐|旧部|盟友|立场分歧|委托方|赌约",
                story,
            ):
                career_only.append(key)
    yield from _mechanism_review(seeds)
    if len(set(career_only)) > 1:
        for key in career_only:
            yield key, SOCIAL_OVERLAP_RULE, "relationship_axis", "多条线索集中于同业关系，比较原有资源、依赖与退出代价。", tuple(career_only)
    if len(set(friction_gaps)) == len(seeds) and seeds:
        for key in friction_gaps:
            yield key, FRICTION_RULE, "relationship_axis", (
                "三条关系的描述都没有出现分歧、代价或难以解决的牵连；"
                "关系容易只剩互相欣赏。请核对是否至少有一条真实摩擦。"
            ), tuple(friction_gaps)
    if len(set(equipment_gaps)) > 1:
        for key in equipment_gaps:
            yield key, EQUIPMENT_SOURCE_RULE, "visual_anchor", (
                "个人化装备缺少配发、认证或定制授权的依据；"
                "按阵营 Canon 核对这套外观凭什么被允许，不要凭空补批准事实。"
            ), tuple(equipment_gaps)


def evaluate_concept_seed_set_taste(
    seeds: Sequence[object], *, origin_locked: bool = False, brief: str = "",
) -> dict[str, TasteGuardReport]:
    """Evaluate all candidate concept seeds and return keyed reports by concept_id."""

    reports: dict[str, TasteGuardReport] = {}
    origins: dict[str, tuple[str, ...]] = {}
    bias_groups: dict[str, set[str]] = {}
    templates: list[tuple[str, tuple[str, ...]]] = []
    heavy: list[tuple[str, tuple[str, ...]]] = []
    paperwork_cliche: list[tuple[str, tuple[str, ...]]] = []
    for seed in seeds:
        report = evaluate_concept_seed_taste(seed)
        reports[report.subject_id] = report
        # Ignore missing legacy fields. Preserve numbers, negation and word
        # order so distinct triggers are not collapsed by a bag-of-words test.
        bias = _flatten_text(_read_mapping_or_attr(seed, "bias_rule", ""))
        key = unicodedata.normalize("NFKC", bias).casefold().rstrip("。.!！")
        key = re.sub(r"\s+", " ", key).strip()
        if key:
            bias_groups.setdefault(key, set()).add(report.subject_id)
        fields = [_flatten_text(_read_mapping_or_attr(seed, field, "")) for field in (
            "one_line_identity", "dramatic_axis", "character_contradiction", "player_hook",
            "relationship_axis", "gameplay_fantasy", "visual_anchor", "differentiation_basis",
        )]
        text = " ".join(fields)
        paperwork_hits = tuple(
            dict.fromkeys(
                re.findall(r"复盘|批注|备注栏|派单|考核|末位|交接单|嗓门最大", text)
            )
        )
        if len(paperwork_hits) >= 2:
            paperwork_cliche.append((report.subject_id, paperwork_hits))
        if len(seeds) == 3 and not origin_locked:
            evidence = grassroots_origin_evidence("\n".join(fields))
            if evidence:
                origins[report.subject_id] = evidence
        collection = _hits(text, _COLLECTION_TERMS)
        expend = _hits(text, _EXPEND_TERMS)
        melancholy = _hits(text, _MELANCHOLY_TERMS)
        if collection and expend and (melancholy or _hits(text, _SCRAP_TERMS)):
            templates.append((report.subject_id, tuple(dict.fromkeys((*collection, *expend, *melancholy)))))
        if melancholy and (len(melancholy) >= 2 or _hits(text, _SCRAP_TERMS)):
            heavy.append((report.subject_id, melancholy))
    # Shared consumable narrative requires at least two candidates; the mood
    # condition requires every one of the three candidates to supply evidence.
    affected = dict(templates if len(templates) >= 2 else ())
    if len(paperwork_cliche) >= 2:
        for cid, hits in paperwork_cliche:
            affected[cid] = tuple(dict.fromkeys((*affected.get(cid, ()), *hits)))
    if len(seeds) == 3 and len(heavy) == 3:
        affected.update(heavy)
    if len(seeds) == 3 and all(report.status != "CLEAR" for report in reports.values()):
        for report in reports.values():
            if report.subject_id not in affected:
                top_terms = tuple(
                    dict.fromkeys(
                        term
                        for finding in report.findings
                        for term in finding.matched_terms
                    )
                )
                affected[report.subject_id] = top_terms or (report.status,)
    for concept_id, evidence in affected.items():
        report = reports[concept_id]
        finding = TasteGuardFinding(
            rule_id="SLOP.SET_STRUCTURAL_ISOMORPHISM",
            severity="DESIGN_WARNING",
            field_path=f"{concept_id}.candidate_set",
            message="候选集整体缺乏明显跳脱的动作原型或审美张力区分；检查角色基调、驱动与视觉差异。",
            matched_terms=evidence,
        )
        findings = (*report.findings, finding)
        reports[concept_id] = TasteGuardReport(report.subject_kind, report.subject_id, _status_from_findings(findings), findings)
    # Count distinct candidates, not mentions. Leave the unrelated third seed
    # and the existing structural-isomorphism warning policy intact.
    if len(origins) >= 2:
        for concept_id, evidence in origins.items():
            report = reports[concept_id]
            finding = TasteGuardFinding(
                rule_id=ORIGIN_CONVERGENCE_RULE,
                severity="RESAMPLE_RECOMMENDED",
                field_path=f"{concept_id}.candidate_set.origin",
                message="多名候选重复草根成长或街区收编路径。保留有依据的方向，区分其余候选的成长通道。",
                matched_terms=evidence,
            )
            findings = (*report.findings, finding)
            reports[concept_id] = TasteGuardReport(
                report.subject_kind, report.subject_id, _status_from_findings(findings), findings
            )
    for group in bias_groups.values():
        if len(group) < 2:
            continue
        for concept_id in group:
            report = reports[concept_id]
            finding = TasteGuardFinding(
                BIAS_REPETITION_RULE, "RESAMPLE_RECOMMENDED", f"{concept_id}.bias_rule",
                "多个候选复用了同一偏置规则，需要区分实际改变的现象与行动后果。",
                tuple(sorted(group)),
            )
            findings = (*report.findings, finding)
            reports[concept_id] = TasteGuardReport(
                report.subject_kind, concept_id, _status_from_findings(findings), findings
            )
    for key, rule, field, message, evidence in _direction_review(seeds, brief, origin_locked):
        if rule in DIRECTION_NOTE_RULES:
            continue
        report = reports[key]
        # Operation-template overlap and missing personal history are what the
        # user explicitly asked to fix, so they spend the existing single
        # bounded resample instead of staying invisible advisories.
        finding = TasteGuardFinding(
            rule,
            _REVIEW_SEVERITY.get(rule, "DESIGN_WARNING"),
            f"{key}.{field}",
            message,
            evidence,
        )
        findings = (*report.findings, finding)
        reports[key] = TasteGuardReport(
            report.subject_kind, key, _status_from_findings(findings), findings
        )
    return reports


def evaluate_character_draft_taste(draft: object) -> TasteGuardReport:
    """Evaluate a CharacterDraft, CharacterDraftProposalV1, or Canon character dict."""

    raw_name = _read_mapping_or_attr(draft, "name", "")
    if isinstance(raw_name, Mapping):
        display_name = _flatten_text(raw_name.get("display_name", ""))
        localized = _flatten_text(
            raw_name.get("localized_name", {}).get("value", "")
            if isinstance(raw_name.get("localized_name"), Mapping)
            else ""
        )
        aliases = _flatten_text(raw_name.get("aliases", ()))
        name_for_check = " / ".join(part for part in (display_name, localized) if part)
    else:
        display_name = _flatten_text(raw_name)
        aliases = ""
        name_for_check = display_name

    subject_id = str(
        _read_mapping_or_attr(draft, "draft_id", "")
        or _read_mapping_or_attr(draft, "id", "")
        or display_name
        or "character_draft"
    )

    basic_profile = _read_mapping_or_attr(draft, "basic_profile", None)
    occupation = _flatten_text(
        basic_profile.get("occupation", "")
        if isinstance(basic_profile, Mapping)
        else _read_mapping_or_attr(draft, "occupation", "")
    )
    social_role = _flatten_text(_read_mapping_or_attr(draft, "social_role", ""))
    workplace = _flatten_text(
        basic_profile.get("workplace_or_school", "") if isinstance(basic_profile, Mapping) else ""
    )
    faction_hint = _flatten_text(
        _read_mapping_or_attr(draft, "faction_id", "")
        or (
            _read_mapping_or_attr(draft, "identity", {}).get("faction_id", "")
            if isinstance(_read_mapping_or_attr(draft, "identity", None), Mapping)
            else ""
        )
    )

    weapon_design = _read_mapping_or_attr(draft, "weapon_design", None)
    weapon_text = _flatten_text(weapon_design)
    design_pitch = _flatten_text(_read_mapping_or_attr(draft, "design_pitch", ""))
    character_hook = _flatten_text(_read_mapping_or_attr(draft, "character_hook", ""))
    personality = _flatten_text(_read_mapping_or_attr(draft, "personality", ""))
    phenotype = _flatten_text(_read_mapping_or_attr(draft, "phenotype", ""))
    visual_direction = _flatten_text(_read_mapping_or_attr(draft, "visual_direction", ""))
    life_text = _flatten_text(_read_mapping_or_attr(draft, "life", ""))
    background = _flatten_text(_read_mapping_or_attr(draft, "background", ""))
    story_hook = _flatten_text(_read_mapping_or_attr(draft, "story_hook", ""))
    ability = _flatten_text(
        _read_mapping_or_attr(draft, "ability_concept", "")
        or _read_mapping_or_attr(draft, "ability", "")
    )
    combat = _flatten_text(_read_mapping_or_attr(draft, "combat", ""))

    named_texts = {
        "name": f"{name_for_check} {aliases}".strip(),
        "occupation": f"{occupation} {social_role} {workplace}".strip(),
        "design_pitch": design_pitch,
        "character_hook": character_hook,
        "personality": personality,
        "visual_direction": visual_direction,
        "life": life_text,
        "background": background,
        "story_hook": story_hook,
        "weapon_design": weapon_text,
        "ability": ability,
        "combat": combat,
    }
    findings = _bias_findings(ability, occupation, "ability_concept", seed=False)
    for motif in _ACTIVITY_MOTIFS:
        hits = [re.search(motif, text) for text in (occupation, ability, visual_direction, personality, weapon_text)]
        if all(hits):
            findings.append(TasteGuardFinding(
                _SINGLE_MOTIF, "DESIGN_WARNING", "personality",
                "职业、能力、外形、性格和装备共享同一意象。检查是否还有独立的私人选择与审美。",
                tuple(dict.fromkeys(hit.group() for hit in hits if hit)),
            ))
            break
    findings.extend(evaluate_in_world_meta_game_text({
        "occupation": occupation,
        "social_role": social_role,
        "design_pitch": design_pitch,
        "personality": personality,
        "background": background,
        "story_hook": story_hook,
        "ability_concept": ability,
        "knowledge_scope": _read_mapping_or_attr(draft, "knowledge_scope", ""),
        "visual_direction": visual_direction,
        "weapon_design": weapon_text,
        "relationship_ideas": _read_mapping_or_attr(draft, "relationship_ideas", ()),
    }))

    findings.extend(
        evaluate_character_name_taste(
            name_for_check,
            context_text=f"{occupation} {social_role} {workplace} {background} {design_pitch} {story_hook} {ability}",
            faction_hint=faction_hint,
            field_path="name",
        )
    )

    prop_finding = _check_literal_prop_collapse(
        f"{occupation} {social_role} {workplace} {life_text}",
        f"{weapon_text} {ability} {combat} {visual_direction} {aliases}",
        field_path="weapon_design" if weapon_text else "ability",
    )
    if prop_finding is not None:
        findings.append(prop_finding)

    gig_finding = _check_gig_or_clerk_job_core(
        f"{occupation} {social_role} {design_pitch}",
        f"{workplace} {character_hook} {visual_direction} {ability} {combat}",
        field_path="occupation" if occupation else "design_pitch",
    )
    if gig_finding is not None:
        findings.append(gig_finding)

    ooc_finding = _check_fantasy_costume_ooc(
        f"{phenotype} {visual_direction}" if visual_direction else design_pitch,
        field_path="visual_direction" if visual_direction else "design_pitch",
    )
    if ooc_finding is not None:
        findings.append(ooc_finding)

    cosplay_finding = _check_cosplay_tag_stacking(
        {
            "design_pitch": design_pitch,
            "character_hook": character_hook,
            "visual_direction": visual_direction,
        }
    )
    if cosplay_finding is not None:
        findings.append(cosplay_finding)
    npc_prop_finding = _check_mundane_npc_prop_shell(
        f"{occupation} {social_role}",
        f"{weapon_text} {ability} {combat} {visual_direction}",
        field_path="weapon_design" if weapon_text else "design_pitch",
    )
    if npc_prop_finding is not None:
        findings.append(npc_prop_finding)
    workwear_finding = _check_bluecollar_workwear_shell(
        f"{occupation} {social_role}",
        f"{weapon_text} {ability} {combat} {visual_direction}",
        field_path="weapon_design" if weapon_text else "design_pitch",
    )
    if workwear_finding is not None:
        findings.append(workwear_finding)

    findings.extend(_check_internet_buzzwords(named_texts))
    findings.extend(
        _check_formulaic_contrast(
            {
                "design_pitch": design_pitch,
                "character_hook": character_hook,
                "personality": personality,
                "story_hook": story_hook,
            }
        )
    )
    weapon_name = _flatten_text(_read_mapping_or_attr(weapon_design, "name", "")) if weapon_design else ""
    findings.extend(
        _check_ai_pitch_cliche(
            {
                "design_pitch": design_pitch,
                "character_hook": character_hook,
                "visual_direction": visual_direction,
            },
            weapon_name=weapon_name,
        )
    )
    findings.extend(
        _check_slogan_combat_packaging(
            {
                "weapon_design": weapon_text,
                "ability": ability,
                "combat": combat,
                "design_pitch": design_pitch,
            }
        )
    )

    mundane_finding = _check_mundane_realism_trap(
        " ".join(named_texts.values()),
        f"{phenotype} {visual_direction} {weapon_text} {design_pitch} {character_hook}",
        field_path="design_pitch" if design_pitch else "character_hook",
    )
    if mundane_finding is not None:
        findings.append(mundane_finding)

    hook_source = design_pitch or character_hook
    adj_finding = _check_adjective_stacking(
        hook_source,
        field_path="design_pitch" if design_pitch else "character_hook",
    )
    if adj_finding is not None:
        findings.append(adj_finding)

    job_personality_finding = _check_job_habit_as_personality(personality)
    if job_personality_finding is not None:
        findings.append(job_personality_finding)

    return TasteGuardReport(
        subject_kind="character_draft",
        subject_id=subject_id,
        status=_status_from_findings(findings),
        findings=tuple(findings),
    )


def build_anti_slop_concept_search_guidance(*, compact: bool = False) -> dict[str, Any]:
    """Return calm Scene-First + Playable-Anomaly craft guidance for Concept Search."""

    if compact:
        return {
            "scene_anchors": (
                "可从私人偏好、性格锋芒、专业决策、组织内部博弈、社交摩擦或街区生活切入；"
                "一幕生活场景不决定人物出身，前史与背景可简略留白，不必强补入队前谋生履历。"
            ),
            "causal_consistency": (
                "人物的不同侧面可以各有来源；检查它们在同一具体场景中能否成立。"
            ),
        }

    return {
        "version": TASTE_GUARD_VERSION,
        "authoring_method": "scene_first_causal_unity",
        "naming_craft_principles": (
            "避开高置信言情模板堆砌和机械『中文名 / 拼音』标签，但不因姓名字数或语言本身排斥正常姓名；"
            "音韵创作、音译、单名与概念名可直接作为唯一正式本名；艺名或代号也可独立成为主称呼，无需补造法定真名；"
            "候选可全用这些方式，依据人物语境比较，不设传统姓氏保底项；"
            "不编造词源，并避免与现有角色或参考名单碰撞。"
        ),
        "urban_fashion_and_weapon_craft": (
            "先看 authoritative_canon 中目标组织的社会层级、职责、生成原则（generation_note）与避坑（avoid_default_roles），"
            "让概念、穿搭廓形与武器格调忠于该组织生态；改良制式、机能潮服、礼装、剪裁风衣或街头穿搭皆可按 Canon 采用。"
            "做脱制服性格检查：人物需有超出作业流程的个人动机、偏好、关系或说话方式，但冷静、克制、专业自持均可成为真实性格。"
            "三套候选应在人格、动机、表达与社交关系上有真实差异，不要求回避某种气质，也不套用固定生活示例；前史与背景可简略或留白，无需编造入队前营生。"
            "街区草根只是选项，绝非默认或兜底。避免平庸劳保、小业学徒/后厨围裙、旧队服号码布拼贴与零工模板，也不以测量检测仪器直作武器，"
            "并保留『XX·XX』双段武器名或能力动词+地点直拼姓名等既有风险提示。"
        ),
        "diegetic_prose_boundary": (
            "A/S grades, rarity, stars, SSR/SR, banners, pulling, main/sub DPS, "
            "frontline/backline slots, multipliers, constellations, relics, T0 and internal entity IDs "
            "(faction_008, division_022) are out-of-universe metadata. Keep them only in structured "
            "rarity/combat_role_profile metadata; never write them into character text and always write "
            "the exact official organization and place names from authoritative_canon without inventing parent agencies."
        ),
        "core_inversion_principle": (
            "Job-Stripped Personality First: check for individual motive, preference, relationship or voice beyond job procedure; "
            "calmness, restraint and professional discipline remain valid when individualized. "
            "Avoid reducing the person to task commands, or using '玩家会想要的是一个……' and '说话慢、出手却极狠' template clichés."
        ),
        "orthogonal_synthesis_rules": [
            "1. Organization-Fitting Moment & Voice: 私人偏好、专业决策、组织内部博弈、体制日常反差、社交摩擦与街区生活同等可演；用当下选择和语气呈现个性，场景不等于出身，前史可简略留白。",
            "2. Causal Consistency Without Sameness: facets may have independent origins and nonfunctional interests; keep facts compatible without repeating one trait across fields or forcing every interest into combat.",
            "3. Organization-Fit Design: use reference_precedent and signature_medium for contrast. Match silhouette and conceptual medium to Canon. Redesigned uniforms, formalwear, tailored coats, functional fashion and streetwear are all valid. Reject generic workwear or gig-worker templates and literal measurement-tool weapons.",
            "4. Faction Ecology & Temperament: read authoritative_canon.items in importance order, including generation_note and avoid_default_roles. Differentiate the 3 seeds across personality, motives, voice and social relationships without requiring opposite temperaments or excluding calm, restrained and professional characters.",
            "5. Unconstrained Playable Baseline: when the request is open, make a distinctive playable concept that fits the supplied Canon and has a clear personality, design and dramatic purpose; do not impose a default occupation, fashion category, lifestyle or temperament.",
        ],
        "disallowed_slop_patterns": [
            "SLOP.ROMANCE_NAME_IMAGERY",
            "SLOP.MECHANICAL_ROMANIZATION",
            "SLOP.PREMATURE_CONCEPT_NAME",
            "SLOP.JOB_HABIT_AS_PERSONALITY",
            "SLOP.AI_PITCH_CLICHE",
            "SLOP.META_GAME_TERMINOLOGY_LEAK",
            "SLOP.MUNDANE_NPC_PROP_SHELL",
            WORKWEAR_SHELL_RULE,
            "SLOP.COSPLAY_TAG_STACKING",
            "SLOP.FANTASY_COSTUME_OOC_DRIFT",
            "SLOP.GIG_ECONOMY_OR_CLERK_JOB_CORE",
            "SLOP.ARTHOUSE_SCRAP_COLLAPSE",
            "SLOP.LOW_BANNER_APPEAL_NPC_DRIFT",
            "SLOP.SET_STRUCTURAL_ISOMORPHISM",
            ORIGIN_CONVERGENCE_RULE,
            BIAS_REPETITION_RULE, _BIAS_BOOST, _BIAS_UNSEEN, _BIAS_SCENE, _SINGLE_MOTIF,
            "SLOP.LITERAL_PROP_COLLAPSE",
            "SLOP.INTERNET_BUZZWORD_DRIFT",
            "SLOP.FORMULAIC_CONTRAST_TEMPLATE",
            "SLOP.MUNDANE_REALISM_TRAP",
            "SLOP.SLOGAN_COMBAT_PACKAGING",
            "SLOP.ADJECTIVE_STACKING_NO_SCENE",
        ],
    }


def build_anti_slop_concept_selection_guidance(*, compact: bool = False) -> dict[str, Any]:
    """Return the four Scene-First counterfactual taste probes for Concept Selection."""

    if compact:
        return {
            "version": TASTE_GUARD_VERSION,
            "counterfactual_probes": [
                {
                    "id": "actable_scene_and_voice_test",
                    "question": "撤掉任务和道具，她还会主动做什么？谁会因此亲近她或跟她闹别扭？用具体选择支持 selection_reasons。",
                },
                {
                    "id": "causal_unity_test",
                    "question": "交叉看身世、脾气、爱好、造型和偏置：换掉岗位是否全要重写？区分本人主动认同的审美与工作步骤换词复述，后者即使 CLEAR 也在 tradeoffs 说明。",
                },
                {
                    "id": "restrained_craft_test",
                    "question": "先比较登场剪影、个人审美与异象媒介的视觉冲击。华丽本身不扣分；只换头衔的写实职业壳即使机制完整也应降序。",
                },
                {
                    "id": "five_year_shelf_life_test",
                    "question": "对照既有角色，换序换头衔后是否仍重复同一履历与性格？同等适配时优先带来新人物关系的方向。",
                },
            ],
        }

    return {
        "version": TASTE_GUARD_VERSION,
        "counterfactual_probes": [
            {
                "id": "actable_scene_and_voice_test",
                "question": "Strip away her badge, sub-unit, mission, and weapon completely and place her in a 30-second everyday dialogue scene: does she still have a sharp, memorable off-duty personality, appetite, flaw, and spoken posture — OR do her traits reduce to 'how seriously she works on shift'?",
            },
            {
                "id": "causal_unity_test",
                "question": "Are the character's different facets fact-compatible while retaining distinct origins and nonfunctional interests? If the job changed, what private desire, choice and relationship would survive? Distinguish personal taste from work procedures echoed across fields, even for CLEAR seeds.",
            },
            {
                "id": "restrained_craft_test",
                "question": "Can a grounded wearable silhouette and memorable conceptual combat medium avoid costume stacking, unrelated fantasy and mundane utility-prop NPC drift?",
            },
            {
                "id": "five_year_shelf_life_test",
                "question": "Beside the existing roster and without ephemeral slang, does this character remain grounded, distinctive and memorable five years from now?",
            },
        ],
    }


class UrbanTasteGuardValidator:
    """Emit review warnings and block game-system labels in diegetic prose."""

    validator_id = "urban_taste_guard"
    dimension = "urban_taste_guard"

    def validate(self, context: Any) -> Iterable[Any]:
        from agents.evaluation.models import EvaluationFinding

        draft = getattr(context, "draft", None)
        if draft is None:
            return ()
        report = evaluate_character_draft_taste(draft)
        return tuple(
            EvaluationFinding(
                validator_id=self.validator_id,
                code=item.rule_id,
                severity="error" if item.rule_id == "SLOP.META_GAME_TERMINOLOGY_LEAK" else "warning",
                blocking=item.rule_id == "SLOP.META_GAME_TERMINOLOGY_LEAK",
                stage="taste_guard",
                field_path=item.field_path,
                message=f"[{item.severity}] {item.message}",
            )
            for item in report.findings
        )
