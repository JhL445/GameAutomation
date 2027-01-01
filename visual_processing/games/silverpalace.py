"""Provisional menu anchors for Silver Palace. No coordinates or reward assumptions."""

import re
import unicodedata

GAME_SCHEMA = "silverpalace.observation.v2"

# Require a page heading AND a second, different cue. A navigation bar can
# contain multiple headings. Ambiguity is a useful sample for the next pass.
PAGES = {
    "DAILY": (
        ("城中漫游", "城中漫遊", "cityroaming"),
        ("足迹", "足跡", "steps", "待办事项"),
    ),
    "PROPERTY": (
        ("城市地产", "城市事务", "城市事務", "cityaffairs"),
        ("当前可领取", "领取收益", "房产证券", "房產證券", "propertyincome"),
    ),
    "TRIALS": (
        ("历练", "歷練", "detectivetrials"),
        ("行装整顿", "难度", "難度", "推荐等级", "difficulty"),
    ),
    "SETTLEMENT": (
        ("历练成功", "挑战成功", "挑戰成功", "challengecomplete"),
        ("再来一次", "退出历练", "再次挑战", "再次挑戰", "rechallenge", "退出挑战"),
    ),
    "PASS": (
        ("侦探行令", "偵探行令", "truthfinder'swarrant"),
        ("行录", "纪事", "行录纪事", "行錄紀事", "当日纪事", "當日紀事", "dailyrecord"),
    ),
    "MAIL": (
        ("信箱", "邮箱", "郵箱", "mailbox"),
        ("全部领取", "全部領取", "claimall", "无邮件", "暂无信件", "nomail"),
    ),
    "SIGN_IN": (("累计登录", "累計登入", "logindays"), ("签到", "簽到", "check-in")),
}
COUNTERS = {
    "steps": r"(?:当前足迹|當前足跡|足迹|足跡|steps)",
    "vitality": r"(?:精力|vitality)",
    "free_time": r"(?:空闲行程|空閒行程|freetime)",
}
CLAIM = {"领取", "領取", "一键领取", "全部领取", "全部領取", "claim", "claimall"}


def check_layout(frame):
    from ext_intf.reference import reference_frame

    reference_frame(frame)


def normalize(s):
    return "".join(unicodedata.normalize("NFKC", s).casefold().split())


def interpret(lines):
    """Parse labelled counters only. A task requirement is never a balance."""
    tokens = [(normalize(row.text), tuple(row.box_client)) for row in lines]
    matches = []
    evidence = []
    for scene, groups in PAGES.items():
        hits = [
            next(
                ((word, box) for word, box in tokens if any(t in word for t in group)),
                None,
            )
            for group in groups
        ]
        if all(hits):
            matches.append(scene)
            evidence.extend({"role": scene, "box": list(hit[1])} for hit in hits)
    issues = ["conflicting_anchors"] if len(matches) > 1 else []
    scene = matches[0] if len(matches) == 1 else "UNKNOWN"
    facts = {}
    for key, label in COUNTERS.items():
        if key == "steps" and scene != "DAILY":
            continue
        readings = set()
        for word, box in tokens:
            m = re.fullmatch(label + r":?(\d{1,4})/(\d{1,4})", word)
            if m:
                readings.add(tuple(map(int, m.groups())))
                evidence.append({"role": key, "box": list(box)})
        if len(readings) == 1:
            value, cap = next(iter(readings))
            if cap:  # Footprints can overflow the last tier.
                facts[key] = {"value": value, "limit": cap}
                continue
        if readings:
            issues.append("ambiguous_" + key)
    # This reports text only. Enabled state and individual tier receipts
    # require calibration on the user's actual client.
    if scene != "UNKNOWN":
        claims = [list(box) for word, box in tokens if word in CLAIM]
        if claims:
            facts["claim_text"] = True
            evidence.extend({"role": "claim_text", "box": box} for box in claims)
    return scene, facts, evidence, issues
