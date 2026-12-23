"""脱敏：识别正文中的敏感信息，替换为可还原的占位符。

两类来源：
- 系统内置：身份证、手机号、邮箱、银行卡、统一社会信用代码、护照、车牌、姓名；
  证件号一律做校验位 / Luhn 校验，校验不过就当作普通数字，减少误报。
- 用户词库：公司名、公司缩写、项目名等规则难以覆盖的词条。

同一原文值复用同一占位符；映射表随会话保存在本机数据库，供 Agent 回复后一键还原。
"""

from __future__ import annotations

import bisect
import json
import re
import sqlite3
from datetime import date

from . import indexer, store

SETTINGS_KEY = "redaction"
DEFAULT_SETTINGS = {
    # bracket：`【姓名1】`；plain：`姓名1`
    "placeholder_style": "bracket",
    # conservative：只认标签与称谓；standard：加 jieba 人名词性；manual：只认词库
    "name_mode": "standard",
    "detectors": {
        "id_card": True,
        "phone": True,
        "email": True,
        "bank_card": True,
        "uscc": True,
        "passport": True,
        "plate": True,
        "name": True,
    },
}
DETECTOR_LABELS = {
    "id_card": "身份证",
    "phone": "手机号",
    "email": "邮箱",
    "bank_card": "银行卡",
    "uscc": "统一社会信用代码",
    "passport": "护照",
    "plate": "车牌",
    "name": "姓名",
    "api_key": "密钥",
    "path": "路径",
}
# 两档外发脱敏预设：strict_pii 零语义损；full_entity 额外脱敏人名与自定义词库。
STRICT_PII_DETECTORS = {
    "id_card": True,
    "phone": True,
    "email": True,
    "bank_card": True,
    "uscc": True,
    "passport": True,
    "plate": False,
    "name": False,
    "api_key": True,
    "path": True,
}
FULL_ENTITY_DETECTORS = {
    **STRICT_PII_DETECTORS,
    "name": True,
    "plate": True,
}
REDACTION_PRESETS = ("strict_pii", "full_entity")
# 重叠时数值越小越优先：词库覆盖内置，证件类优先于银行卡（18 位身份证可能碰巧过 Luhn）。
PRIORITY = {
    "term": 0,
    "id_card": 1,
    "uscc": 2,
    "phone": 3,
    "email": 4,
    "passport": 5,
    "plate": 6,
    "bank_card": 7,
    "name": 8,
    "api_key": 9,
    "path": 10,
}
MAX_NAME_SCAN_CHARS = 200_000

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = "10X98765432"
_ID_PROVINCES = {
    "11", "12", "13", "14", "15", "21", "22", "23", "31", "32", "33", "34", "35",
    "36", "37", "41", "42", "43", "44", "45", "46", "50", "51", "52", "53", "54",
    "61", "62", "63", "64", "65", "71", "81", "82",
}
_USCC_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)

_ID_CARD_RE = re.compile(r"(?<![0-9A-Za-z.])(\d{17}[\dXx]|\d{15})(?![0-9A-Za-z])")
_PHONE_RE = re.compile(r"(?<![0-9A-Za-z.])(1[3-9]\d{9})(?![0-9A-Za-z])")
_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.-])")
_BANK_RE = re.compile(r"(?<![0-9A-Za-z.])(\d{16,19})(?![0-9A-Za-z])")
_USCC_RE = re.compile(r"(?<![A-Za-z0-9])([0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10})(?![A-Za-z0-9])")
_PASSPORT_RE = re.compile(r"(?<![A-Za-z0-9])([EG]\d{8})(?![A-Za-z0-9])")
_PLATE_RE = re.compile(
    r"(?<![A-Za-z0-9\u4e00-\u9fa5])([京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼]"
    r"[A-HJ-NP-Z][A-HJ-NP-Z0-9]{5})(?![A-Za-z0-9])"
)
_API_KEY_RE = re.compile(r"(?i)\b(?:sk|pk|rk|ghp|gho|ghs|xox[baprs])[-_][A-Za-z0-9_-]{6,}\b")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?:api[_-]?key|token|password|passwd|secret)\s*[:=]\s*[\"']?([A-Za-z0-9._\-]{6,})"
)
_WIN_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\[^\s\"'<>|，。；、]+")
_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9])/(?:Users|home|root|etc|var|private)/[^\s\"'<>|，。；、]+")
_LABELS = "姓名|联系人|负责人|作者|患者|申请人|法定代表人|法人代表|股东|董事|经理|主任|医生|教授|讲师|学生|教师|审核人|编制人|批准人|签字人|签名人|经办人|收件人|发件人"
_LABEL_RE = re.compile(r"(?:" + _LABELS + r")\s*[：:]\s*([\u4e00-\u9fa5]{2,6})")
_NAME_TAIL = "等的了是在和与及或由对从"
_TITLE_RE = re.compile(r"(?:先生|女士|老师|同志|医生|教授|主任|经理|总监|院长|校长|律师|博士|院士|师傅)")

_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛"
    "奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康"
    "伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席"
    "季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣"
    "贲邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴"
    "弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀"
    "蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴郁胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边"
    "扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄"
    "阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权"
    "逯盖益桓公"
)
_COMPOUND_SURNAMES = (
    "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫", "万俟", "闻人", "夏侯", "诸葛",
    "尉迟", "公羊", "赫连", "澹台", "皇甫", "宗政", "濮阳", "公冶", "太叔", "申屠", "公孙", "慕容",
    "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于", "司空", "闾丘", "子车", "亓官", "司寇", "巫马",
    "公西", "颛孙", "壤驷", "公良", "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐",
    "段干", "百里", "呼延", "东郭", "南门", "羊舌", "微生", "梁丘", "左丘", "东门", "西门", "第五",
)
_NON_NAMES = set(
    "我们 你们 他们 她们 咱们 自己 大家 人们 某人 对方 客户 用户 公司 单位 部门 项目 团队 小组 "
    "中心 学校 医院 银行 政府 法院 公安 老师 学生 医生 教授 主任 经理 总监 院长 校长 律师 博士 "
    "院士 先生 女士 同志 作者 编辑 审核 主编 记者 专家 领导 员工 人员 负责人 联系人 申请人 姓名 "
    "名字 全文 正文 附录 结论 摘要 目录 数据 样本 方法 结果 讨论 研究 分析 报告 论文 文献 参考 "
    "地址 电话 邮箱 日期 时间 单位 备注 说明 以上 以下 其中 目前 本次 本文 该项 该院 该公司".split()
)
# 常用名字用字：用来过滤 jieba 把「罗非鱼 / 白名单 / 荣誉 / 连接池」也标成 nr 的误报。
# 刻意不收「温、名、单、接、池、誉、非、鱼」等更常出现在普通名词里的字。
_GIVEN_CHARS = set(
    "伟芳娜敏静丽强磊军洋勇艳杰娟涛明超秀霞平刚桂英华玉兰凤云俊峰锋帆航舟波浩瀚淼焱垚犇"
    "宁欣怡婷雪琳晨浩宇轩然博文昊天嘉诚志健鹏飞龙鑫璐颖慧洁倩楠蕾薇莉莎迪凯瑞睿哲森林松"
    "柏桐楷樾栋梁楚格柯桓梅菊莲荷蓉芝芸茜茹萍红紫青子涵雨露冰清海江山川岩岭谷野田原牧歌"
    "诗书画琴棋雅韵音乐悦欢安康泰和顺兴旺富贵福寿喜双全美好佳良优贤德仁义礼智信忠孝勤俭"
    "朴真善毅坚立成学知远高深广新春夏秋冬朝阳月星辰光亮辉耀灿炜烨煜熙曦晗晴昭昱晟景晶莹"
    "玲珑珊珠珍琦瑜瑾璇琪瑶珂玥彤彩虹雯霏霖霜净纯素简舒怀思念亲情谊恩惠慈爱恭俭让行讷慕"
    "仰韶婉柔娴淑翠碧绿丹朱赤玄墨翰逸致中正大宏弘业勉振国建民邦定亦凡一诺可心儿小少三东西"
    "南北峻斌彬硕铭骁骏骐鹤麒麟妍姝娅媛嫣娇婵姗妮若茗萱蕊芊芃沁泠汐沅沐沛泓泽津洲浚浦渤"
    "溪满澜潇澄霄霆震晔昕晞暄暖琛赟琰瑄璟璞"
)
# 正文里的人名不会紧贴这些字；用于独立姓名行的边界判断。
_NAME_BOUNDARY = set("的了是在和与及或等说表指认称道队组让对从把被给同")
# 名字很少以这些方位 / 量词字结尾（“109 项中 108”这类会被误判成姓名）。
_NAME_TAIL_BLOCK = set("中上下内外前后时间方面处边里个条种类项次者性化度率量数")
# 只有出现在人称动词附近，才把 jieba 的 OOV 人名词性当真（避免“查原 / 向子 / 乐高”）。
_PERSON_PREV = set("是叫由让请找跟对给和与向")
_PERSON_NEXT = set("在将把对与和说表指认称道")
# 独立姓名行只在简历语境里成立：附近要出现联系方式 / 求职等信息，
# 否则「联想 / 荣耀 / 元素」这类列表项也会被当成姓名。
_RESUME_CUES = re.compile(
    r"电话|手机|邮箱|微信|联系方式|求职|简历|出生|籍贯|学历|教育|工作经历|项目经历|姓名")
# SSH 克隆地址与文档示例邮箱不是个人信息，替换掉反而破坏文档。
_IGNORED_EMAILS = {
    "git@github.com", "git@gitlab.com", "git@bitbucket.org", "git@ssh.github.com",
}
_IGNORED_EMAIL_DOMAINS = (
    "example.com", "example.org", "example.net", "example.edu", "localhost",
)


# ---------------------------------------------------------------- 设置

def load_settings(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict):
            if stored.get("placeholder_style") in {"bracket", "plain"}:
                settings["placeholder_style"] = stored["placeholder_style"]
            if stored.get("name_mode") in {"conservative", "standard", "manual"}:
                settings["name_mode"] = stored["name_mode"]
            detectors = stored.get("detectors")
            if isinstance(detectors, dict):
                for key in settings["detectors"]:
                    if isinstance(detectors.get(key), bool):
                        settings["detectors"][key] = detectors[key]
    return settings


def public_settings(conn: sqlite3.Connection) -> dict:
    return load_settings(conn)


def update_settings(conn: sqlite3.Connection, payload: dict) -> dict:
    settings = load_settings(conn)
    style = payload.get("placeholder_style")
    if style is not None:
        if style not in {"bracket", "plain"}:
            raise ValueError("占位符风格必须是 bracket 或 plain")
        settings["placeholder_style"] = style
    mode = payload.get("name_mode")
    if mode is not None:
        if mode not in {"conservative", "standard", "manual"}:
            raise ValueError("姓名识别模式必须是 conservative、standard 或 manual")
        settings["name_mode"] = mode
    detectors = payload.get("detectors")
    if detectors is not None:
        if not isinstance(detectors, dict):
            raise ValueError("detectors 必须是对象")
        for key, value in detectors.items():
            if key not in settings["detectors"]:
                raise ValueError(f"未知的检测项：{key}")
            if not isinstance(value, bool):
                raise ValueError("检测项开关必须是布尔值")
            settings["detectors"][key] = value
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(settings, ensure_ascii=False)),
    )
    conn.commit()
    return settings


# ---------------------------------------------------------------- 词库

_TERM_LABEL_RE = re.compile(r"^[\u4e00-\u9fa5A-Za-z]{1,8}$")


def _term_row(row) -> dict:
    return {
        "term_id": row["term_id"],
        "library_id": row["library_id"],
        "label": row["label"],
        "term": row["term"],
        "case_sensitive": bool(row["case_sensitive"]),
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_terms(conn: sqlite3.Connection, *, enabled_only: bool = False) -> dict:
    sql = ("SELECT term_id, library_id, label, term, case_sensitive, enabled,"
           " created_at, updated_at FROM redaction_terms")
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY created_at DESC, term_id DESC"
    rows = conn.execute(sql).fetchall()
    return {"items": [_term_row(row) for row in rows]}


def _clean_term(payload: dict) -> dict:
    term = str(payload.get("term") or "").strip()
    label = str(payload.get("label") or "").strip()
    if not term:
        raise ValueError("词条不能为空")
    if len(term) > 100:
        raise ValueError("词条不能超过 100 个字符")
    if not _TERM_LABEL_RE.match(label):
        raise ValueError("类型名只能是 1–8 个汉字或字母")
    return {
        "term": term,
        "label": label,
        "case_sensitive": bool(payload.get("case_sensitive", False)),
    }


def add_terms(conn: sqlite3.Connection, items: list[dict]) -> dict:
    cleaned = [_clean_term(item) for item in items]
    if not cleaned:
        raise ValueError("没有可添加的词条")
    now = store.now_iso()
    added: list[dict] = []
    with conn:
        for item in cleaned:
            existing = conn.execute(
                "SELECT term_id FROM redaction_terms WHERE lower(term) = lower(?)"
                " AND label = ?", (item["term"], item["label"])).fetchone()
            if existing is not None:
                continue
            term_id = store.new_id("rtm")
            conn.execute(
                "INSERT INTO redaction_terms (term_id, library_id, label, term,"
                " case_sensitive, enabled, created_at, updated_at)"
                " VALUES (?, NULL, ?, ?, ?, 1, ?, ?)",
                (term_id, item["label"], item["term"],
                 1 if item["case_sensitive"] else 0, now, now),
            )
            added.append({"term_id": term_id, **item, "enabled": True})
    conn.commit()
    return {"added": added, "count": len(added)}


def update_term(conn: sqlite3.Connection, term_id: str, payload: dict) -> dict:
    row = conn.execute(
        "SELECT term_id FROM redaction_terms WHERE term_id = ?", (term_id,)).fetchone()
    if row is None:
        raise KeyError("词条不存在")
    fields: dict = {}
    if payload.get("term") is not None or payload.get("label") is not None:
        current = conn.execute(
            "SELECT term, label FROM redaction_terms WHERE term_id = ?", (term_id,)).fetchone()
        cleaned = _clean_term({
            "term": payload.get("term", current["term"]),
            "label": payload.get("label", current["label"]),
        })
        fields.update(cleaned)
    if payload.get("case_sensitive") is not None:
        fields["case_sensitive"] = 1 if payload["case_sensitive"] else 0
    if payload.get("enabled") is not None:
        fields["enabled"] = 1 if payload["enabled"] else 0
    if not fields:
        raise ValueError("没有需要更新的字段")
    fields["updated_at"] = store.now_iso()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    conn.execute(
        f"UPDATE redaction_terms SET {assignments} WHERE term_id = ?",
        (*fields.values(), term_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT term_id, library_id, label, term, case_sensitive, enabled,"
        " created_at, updated_at FROM redaction_terms WHERE term_id = ?", (term_id,)).fetchone()
    return _term_row(row)


def delete_term(conn: sqlite3.Connection, term_id: str) -> dict:
    row = conn.execute(
        "SELECT term_id FROM redaction_terms WHERE term_id = ?", (term_id,)).fetchone()
    if row is None:
        raise KeyError("词条不存在")
    conn.execute("DELETE FROM redaction_terms WHERE term_id = ?", (term_id,))
    conn.commit()
    return {"deleted": term_id}


# ---------------------------------------------------------------- 校验

def valid_id_card(value: str) -> bool:
    if len(value) not in {15, 18} or value[:2] not in _ID_PROVINCES:
        return False
    if len(value) == 15:
        try:
            date(int("19" + value[6:8]), int(value[8:10]), int(value[10:12]))
        except ValueError:
            return False
        return True
    try:
        birth = date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
    except ValueError:
        return False
    today = date.today()
    if birth.year < 1900 or birth > today:
        return False
    total = sum(int(value[index]) * _ID_WEIGHTS[index] for index in range(17))
    return _ID_CHECK[total % 11] == value[17].upper()


def luhn(value: str) -> bool:
    if not value.isdigit() or not 16 <= len(value) <= 19:
        return False
    total = 0
    for index, char in enumerate(reversed(value)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _bank_prefix_ok(value: str) -> bool:
    """只认常见卡组织 BIN，避免把时间戳、推文 ID、大整数当成银行卡。"""
    if value.startswith("62") or value[0] == "4":
        return True
    if value[:2] in {"34", "37", "35"}:
        return True
    if value[:2].isdigit() and 51 <= int(value[:2]) <= 55:
        return True
    return value.startswith("6011") or value.startswith("65")


def valid_uscc(value: str) -> bool:
    if len(value) != 18 or any(char not in _USCC_CHARS for char in value):
        return False
    # 登记管理部门 + 机构类别：常见前缀只有 11/12/13/19、51/52/53/59、9x、Yx，
    # 用来挡掉碰巧通过校验位的普通长数字（如 Erlang 大整数）。
    if value[0] not in "159Y":
        return False
    if value[0] == "9":
        if value[1] not in "123456789":
            return False
    elif value[1] not in "1239":
        return False
    total = sum(_USCC_CHARS.index(value[index]) * _USCC_WEIGHTS[index] for index in range(17))
    check = 31 - total % 31
    if check == 31:
        check = 0
    return _USCC_CHARS[check] == value[17]


def _is_name_word(word: str) -> bool:
    if not 2 <= len(word) <= 4:
        return False
    if not all("\u4e00" <= char <= "\u9fa5" for char in word):
        return False
    if word in _NON_NAMES:
        return False
    if word[-1] in _NAME_TAIL:
        return False
    # 四字姓名基本是复姓（欧阳 / 司马…），否则多半是短语。
    if len(word) == 4:
        return word[:2] in _COMPOUND_SURNAMES
    if word[0] in _SURNAMES:
        return True
    return word[:2] in _COMPOUND_SURNAMES


def _looks_like_name(word: str) -> bool:
    """姓氏 + 常用名字用字；比单纯「姓氏开头」更抗普通名词误报。"""
    if not _is_name_word(word):
        return False
    if word[-1] in _NAME_TAIL_BLOCK:
        return False
    surname_len = 2 if word[:2] in _COMPOUND_SURNAMES else 1
    if len(word) <= surname_len:
        return False
    return all(char in _GIVEN_CHARS for char in word[surname_len:])


def _name_after_label(run: str) -> tuple[str, int] | None:
    """从「姓名：」后面的连续汉字里挑出人名（优先短名，遇称谓再放长）。"""
    for length in range(2, min(4, len(run)) + 1):
        candidate = run[:length]
        if not _is_name_word(candidate):
            continue
        rest = run[length:]
        if not rest or _TITLE_RE.match(rest) or rest[0] in "的了是在和与及或":
            return candidate, length
    return None


def _name_from_title(text: str, end: int) -> tuple[int, int] | None:
    """称谓之前的名字：取不超过 4 个字的、以姓氏开头的最长后缀。"""
    window = text[max(0, end - 4): end]
    for length in range(min(4, len(window)), 1, -1):
        candidate = window[-length:]
        if _looks_like_name(candidate):
            return end - length, end
    return None


# ---------------------------------------------------------------- 检测

def _add(matches: list[dict], start: int, end: int, kind: str, value: str) -> None:
    matches.append({
        "start": start,
        "end": end,
        "kind": kind,
        "value": value,
        "priority": PRIORITY[kind],
    })


def _detect_terms(text: str, terms: list[dict]) -> list[dict]:
    matches: list[dict] = []
    for term in terms:
        if not term.get("enabled", True):
            continue
        needle = term["term"]
        if not needle:
            continue
        flags = 0 if term.get("case_sensitive") else re.IGNORECASE
        head = needle[0]
        tail = needle[-1]
        prefix = r"(?<![A-Za-z0-9])" if head.isascii() and (head.isalnum() or head == "_") else ""
        suffix = r"(?![A-Za-z0-9])" if tail.isascii() and (tail.isalnum() or tail == "_") else ""
        pattern = re.compile(prefix + re.escape(needle) + suffix, flags)
        for found in pattern.finditer(text):
            matches.append({
                "start": found.start(),
                "end": found.end(),
                "kind": "term",
                "value": found.group(0),
                "priority": PRIORITY["term"],
                "label": term["label"],
            })
    return matches


def detect(text: str, *, settings: dict | None = None,
           terms: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """返回互不重叠的命中列表（按位置排序）与警告。"""
    settings = settings or DEFAULT_SETTINGS
    terms = terms or []
    detectors = settings.get("detectors") or DEFAULT_SETTINGS["detectors"]
    warnings: list[str] = []
    matches = _detect_terms(text, terms)

    if detectors.get("id_card", True):
        for found in _ID_CARD_RE.finditer(text):
            if valid_id_card(found.group(1)):
                _add(matches, found.start(1), found.end(1), "id_card", found.group(1))
    if detectors.get("uscc", True):
        for found in _USCC_RE.finditer(text):
            if valid_uscc(found.group(1)):
                _add(matches, found.start(1), found.end(1), "uscc", found.group(1))
    if detectors.get("phone", True):
        for found in _PHONE_RE.finditer(text):
            _add(matches, found.start(1), found.end(1), "phone", found.group(1))
    if detectors.get("email", True):
        for found in _EMAIL_RE.finditer(text):
            value = found.group(1)
            lowered = value.lower()
            domain = lowered.rsplit("@", 1)[-1]
            if lowered in _IGNORED_EMAILS or any(
                    domain == item or domain.endswith("." + item)
                    for item in _IGNORED_EMAIL_DOMAINS):
                continue
            _add(matches, found.start(1), found.end(1), "email", value)
    if detectors.get("passport", True):
        for found in _PASSPORT_RE.finditer(text):
            _add(matches, found.start(1), found.end(1), "passport", found.group(1))
    if detectors.get("plate", True):
        for found in _PLATE_RE.finditer(text):
            _add(matches, found.start(1), found.end(1), "plate", found.group(1))
    if detectors.get("bank_card", True):
        for found in _BANK_RE.finditer(text):
            value = found.group(1)
            if not luhn(value) or not _bank_prefix_ok(value):
                continue
            # DOI 后缀（10.1080/02687039608248419）经常碰巧通过 Luhn，不能当银行卡。
            window = text[max(0, found.start(1) - 32):found.start(1)]
            if re.search(r"10\.\d{4,9}/\S*$", window):
                continue
            _add(matches, found.start(1), found.end(1), "bank_card", value)

    if detectors.get("api_key", False):
        for found in _API_KEY_RE.finditer(text):
            _add(matches, found.start(), found.end(), "api_key", found.group(0))
        for found in _SECRET_ASSIGN_RE.finditer(text):
            _add(matches, found.start(1), found.end(1), "api_key", found.group(1))
    if detectors.get("path", False):
        for found in _WIN_PATH_RE.finditer(text):
            _add(matches, found.start(), found.end(), "path", found.group(0))
        for found in _UNIX_PATH_RE.finditer(text):
            _add(matches, found.start(), found.end(), "path", found.group(0))

    if detectors.get("name", True):
        mode = settings.get("name_mode", "standard")
        if mode in {"conservative", "standard"}:
            for found in _LABEL_RE.finditer(text):
                picked = _name_after_label(found.group(1))
                if picked is not None:
                    candidate, length = picked
                    _add(matches, found.start(1), found.start(1) + length, "name", candidate)
            for found in _TITLE_RE.finditer(text):
                span = _name_from_title(text, found.start())
                if span is not None:
                    start, end = span
                    _add(matches, start, end, "name", text[start:end])
        if mode == "standard":
            _detect_standalone_names(text, matches)
            if len(text) > MAX_NAME_SCAN_CHARS:
                warnings.append("正文超过 20 万字，已跳过人名词性识别；可用词库补充姓名。")
            else:
                _detect_names_by_pos(text, matches)

    return _resolve_overlaps(matches), warnings


def _detect_names_by_pos(text: str, matches: list[dict]) -> None:
    try:
        import jieba
        import jieba.posseg as pseg
    except Exception:  # noqa: BLE001 - 缺少 jieba 时退回标签 / 称谓策略
        return
    jieba.initialize()
    cursor = 0
    for word, flag in pseg.cut(text):
        if not word:
            continue
        index = text.find(word, cursor)
        if index < 0:
            continue
        cursor = index + len(word)
        if flag != "nr" or not _looks_like_name(word):
            continue
        # jieba 会把「许可 / 王朝 / 宁可 / 叶子」这类常用词也标成 nr：
        # 词频较高的条目当作普通词跳过；OOV 人名再要求出现在人称动词附近。
        freq = jieba.dt.FREQ.get(word) or 0
        if freq >= 20:
            continue
        previous = text[index - 1] if index > 0 else ""
        following = text[index + len(word):]
        if (previous not in _PERSON_PREV
                and following[:1] not in _PERSON_NEXT
                and not _TITLE_RE.match(following)):
            continue
        _add(matches, index, index + len(word), "name", word)


def _detect_standalone_names(text: str, matches: list[dict]) -> None:
    """简历 / 签名里的独立姓名行：整行只有 2–4 个汉字、像人名，且附近有简历语境。"""
    lines = text.splitlines(keepends=True)
    offset = 0
    for index, line in enumerate(lines):
        content = line.strip()
        if (2 <= len(content) <= 4
                and all("\u4e00" <= char <= "\u9fa5" for char in content)
                and _looks_like_name(content)
                and _RESUME_CUES.search("".join(lines[max(0, index - 2):index + 3]))):
            start = offset + line.find(content)
            _add(matches, start, start + len(content), "name", content)
        offset += len(line)


def _resolve_overlaps(matches: list[dict]) -> list[dict]:
    """按（优先级、长度、位置）贪心选取互不重叠的命中。"""
    ordered = sorted(matches, key=lambda item: (
        item["priority"], -(item["end"] - item["start"]), item["start"]))
    accepted: list[dict] = []
    starts: list[int] = []
    for item in ordered:
        index = bisect.bisect_left(starts, item["start"])
        conflict = False
        if index > 0 and accepted[index - 1]["end"] > item["start"]:
            conflict = True
        if not conflict and index < len(accepted) and accepted[index]["start"] < item["end"]:
            conflict = True
        if conflict:
            continue
        accepted.insert(index, item)
        starts.insert(index, item["start"])
    return sorted(accepted, key=lambda item: item["start"])


# ---------------------------------------------------------------- 替换

def _placeholder(label: str, number: int, style: str) -> str:
    return f"【{label}{number}】" if style == "bracket" else f"{label}{number}"


def apply(text: str, *, settings: dict | None = None,
          terms: list[dict] | None = None) -> dict:
    settings = settings or DEFAULT_SETTINGS
    style = settings.get("placeholder_style", "bracket")
    matches, warnings = detect(text, settings=settings, terms=terms)

    counters: dict[str, int] = {}
    mapping_by_value: dict[tuple[str, str], dict] = {}
    mapping: list[dict] = []
    pieces: list[str] = []
    last = 0
    stats_by_type: dict[str, dict] = {}
    bumped = False

    for item in matches:
        label = item.get("label") or DETECTOR_LABELS[item["kind"]]
        key = (label, item["value"])
        entry = mapping_by_value.get(key)
        if entry is None:
            number = counters.get(label, 0) + 1
            candidate = _placeholder(label, number, style)
            while candidate in text or any(
                    other["placeholder"] == candidate for other in mapping):
                bumped = True
                number += 1
                candidate = _placeholder(label, number, style)
            counters[label] = number
            entry = {
                "placeholder": candidate,
                "value": item["value"],
                "type": label,
                "number": number,
                "count": 0,
            }
            mapping_by_value[key] = entry
            mapping.append(entry)
        entry["count"] += 1
        pieces.append(text[last:item["start"]])
        pieces.append(entry["placeholder"])
        last = item["end"]
        stat = stats_by_type.get(label)
        if stat is None:
            stat = {"type": label, "count": 0}
            stats_by_type[label] = stat
        stat["count"] += 1
    pieces.append(text[last:])

    if bumped:
        warnings.append("正文里已存在与占位符相同的内容，编号已自动后移。")

    return {
        "redacted_text": "".join(pieces),
        "mapping": mapping,
        "stats": list(stats_by_type.values()),
        "total": len(matches),
        "warnings": warnings,
        "style": style,
    }


def preset_settings(preset: str = "strict_pii", *, placeholder_style: str = "bracket") -> dict:
    if preset not in REDACTION_PRESETS:
        raise ValueError(f"未知脱敏预设：{preset}")
    detectors = FULL_ENTITY_DETECTORS if preset == "full_entity" else STRICT_PII_DETECTORS
    return {
        "placeholder_style": placeholder_style if placeholder_style in {"bracket", "plain"} else "bracket",
        "name_mode": "standard",
        "detectors": dict(detectors),
    }


def apply_preset(
    text: str,
    *,
    preset: str = "strict_pii",
    terms: list[dict] | None = None,
    placeholder_style: str = "bracket",
) -> dict:
    """按分级预设执行脱敏：strict_pii 不碰人名/公司名/项目名/术语；full_entity 额外覆盖人名与自定义词库。"""
    settings = preset_settings(preset, placeholder_style=placeholder_style)
    use_terms = list(terms or []) if preset == "full_entity" else []
    result = apply(text, settings=settings, terms=use_terms)
    result["preset"] = preset
    return result


def build_prompt(labels: list[str]) -> str:
    types = "、".join(labels) if labels else "姓名、公司、证件号码"
    return (
        "你正在处理一份已经脱敏的文档。文中形如【姓名1】【身份证1】的占位符代表真实的人名、"
        "机构名或证件号码。\n\n"
        "请严格遵守以下规则：\n"
        "1. 引用占位符时必须原样保留，包括【】符号、类型名称与编号；不得翻译、缩写、改写、"
        "拆分、合并、替换或删除。\n"
        "2. 不要猜测、推断或还原占位符背后的真实信息。\n"
        "3. 需要指代人物、机构或证件时直接使用占位符，不要额外解释。\n\n"
        f"本次出现的占位符类型：{types}。\n\n"
        "This document has been redacted. Placeholders such as 【姓名1】 or 【公司1】 "
        "stand for real names, organizations, or identifiers. Keep every placeholder "
        "exactly as written (including brackets, label, and number). Do not translate, "
        "abbreviate, rewrite, split, merge, or replace them, and do not guess or restore "
        "the underlying values."
    )


def restore_text(text: str, mapping: list[dict], style: str = "bracket") -> dict:
    if not mapping:
        raise ValueError("该会话没有可还原的映射")
    effective = style
    # Agent 常会去掉【】：括号格式但回复里已经没有括号时，退回纯文本匹配。
    if style == "bracket" and "【" not in text:
        effective = "plain"

    lookup: dict[str, dict] = {}
    alternatives: list[str] = []
    for item in sorted(mapping, key=lambda entry: -len(entry["placeholder"])):
        label = re.escape(item["type"])
        number = str(item["number"])
        if effective == "bracket":
            pattern = r"【\s*" + label + r"\s*" + number + r"\s*】"
        else:
            pattern = label + r"\s*" + number + r"(?!\d)"
        alternatives.append(pattern)
        lookup[f'{item["type"]}{item["number"]}'] = item

    replaced = 0

    def repl(match: re.Match) -> str:
        nonlocal replaced
        key = re.sub(r"[\s【】]", "", match.group(0))
        entry = lookup.get(key)
        if entry is None:
            return match.group(0)
        replaced += 1
        return entry["value"]

    pattern = re.compile("|".join(alternatives))
    restored = pattern.sub(repl, text)

    unknown: list[str] = []
    known_numbers = {(item["type"], item["number"]) for item in mapping}
    if effective == "bracket":
        for found in re.finditer(r"【\s*([^【】]{1,20}?)\s*】", restored):
            inner = re.sub(r"\s", "", found.group(1))
            if not any(inner == f"{label}{number}" for label, number in known_numbers):
                unknown.append(found.group(0))
    else:
        for label in {item["type"] for item in mapping}:
            for found in re.finditer(re.escape(label) + r"\s*(\d+)", restored):
                if (label, int(found.group(1))) not in known_numbers:
                    unknown.append(found.group(0))

    return {
        "restored_text": restored,
        "replaced": replaced,
        "unknown_placeholders": unknown,
    }


# ---------------------------------------------------------------- 会话

def create_session(conn: sqlite3.Connection, *, title: str, location_id: str | None,
                   source_chars: int, mapping: list[dict], prompt: str) -> dict:
    session_id = store.new_id("rsn")
    created_at = store.now_iso()
    conn.execute(
        "INSERT INTO redaction_sessions (session_id, title, location_id, source_chars,"
        " mapping, prompt, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (session_id, title, location_id, source_chars,
         json.dumps(mapping, ensure_ascii=False), prompt, created_at),
    )
    conn.commit()
    return {
        "session_id": session_id,
        "title": title,
        "location_id": location_id,
        "source_chars": source_chars,
        "created_at": created_at,
        "mapping": mapping,
        "prompt": prompt,
    }


def get_session(conn: sqlite3.Connection, session_id: str) -> dict:
    row = conn.execute(
        "SELECT session_id, title, location_id, source_chars, mapping, prompt, created_at"
        " FROM redaction_sessions WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise KeyError("脱敏会话不存在")
    return {
        "session_id": row["session_id"],
        "title": row["title"],
        "location_id": row["location_id"],
        "source_chars": row["source_chars"],
        "created_at": row["created_at"],
        "mapping": json.loads(row["mapping"]),
        "prompt": row["prompt"],
    }


def list_sessions(conn: sqlite3.Connection, limit: int = 50) -> dict:
    rows = conn.execute(
        "SELECT session_id, title, location_id, source_chars, created_at,"
        " json_array_length(mapping::json) AS item_count"
        " FROM redaction_sessions ORDER BY created_at DESC, session_id DESC LIMIT ?",
        (max(1, min(limit, 200)),),
    ).fetchall()
    return {"items": [
        {
            "session_id": row["session_id"],
            "title": row["title"],
            "location_id": row["location_id"],
            "source_chars": row["source_chars"],
            "item_count": row["item_count"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]}


def delete_session(conn: sqlite3.Connection, session_id: str) -> dict:
    row = conn.execute(
        "SELECT session_id FROM redaction_sessions WHERE session_id = ?",
        (session_id,)).fetchone()
    if row is None:
        raise KeyError("脱敏会话不存在")
    conn.execute("DELETE FROM redaction_sessions WHERE session_id = ?", (session_id,))
    conn.commit()
    return {"deleted": session_id}


# ---------------------------------------------------------------- 入口

def redact(conn: sqlite3.Connection, *, text: str | None = None,
           location_id: str | None = None, title: str | None = None) -> dict:
    if not text and not location_id:
        raise ValueError("请提供要脱敏的文本或文件")
    source_chars = 0
    if location_id:
        document = indexer.location_text(conn, location_id, 1_000_000)
        text = document["text"]
        source_chars = document["chars"]
        title = title or document["name"]
    text = text or ""
    if not text.strip():
        raise ValueError("没有可脱敏的正文")
    settings = load_settings(conn)
    terms = list_terms(conn, enabled_only=True)["items"]
    result = apply(text, settings=settings, terms=terms)
    stats_labels = [item["type"] for item in result["stats"]]
    prompt = build_prompt(stats_labels)
    session = create_session(
        conn,
        title=(title or "粘贴文本")[:80],
        location_id=location_id,
        source_chars=source_chars or len(text),
        mapping=result["mapping"],
        prompt=prompt,
    )
    return {
        "session_id": session["session_id"],
        "title": session["title"],
        "created_at": session["created_at"],
        "source_chars": session["source_chars"],
        "redacted_text": result["redacted_text"],
        "stats": result["stats"],
        "total": result["total"],
        "mapping": result["mapping"],
        "prompt": prompt,
        "warnings": result["warnings"],
        "style": result["style"],
    }


def restore(conn: sqlite3.Connection, session_id: str, text: str) -> dict:
    if not text.strip():
        raise ValueError("请粘贴 Agent 的回复内容")
    session = get_session(conn, session_id)
    settings = load_settings(conn)
    result = restore_text(text, session["mapping"], settings["placeholder_style"])
    return {"session_id": session_id, **result}
