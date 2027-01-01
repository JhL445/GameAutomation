"""Read-only Simplified Chinese Training Guide observations."""

import re

from .menu_ocr import for_image


def observe(im, key, probe, anchors, target=None):
    if key == "WORLD":
        return {"hud": True} if probe.match(im, "WORLD") else None
    l3 = for_image(im)

    def text(tag, box, darkness=None):
        ink = ("dark", darkness) if darkness else ("light", 184)
        return l3.line(tag, box, ink, score=0.82).strip()

    if key == "PAIMON":
        from ..navigation_badges import support

        if (anchors.match(im, "PAIMON", 0.84) or support("genshin", key, im)) and text(
            "guide", (572, 580, 760, 630)
        ) == "提升指南":
            return {"label": "提升指南"}
        return
    if text("title", (125, 19, 371, 81)) != "提升指南":
        return
    if key == "LIST":
        title = text("list", (634, 110, 954, 165), 177)
        count = re.fullmatch(r"培养计划角色列表[（(]([1-4])/4[）)]", title.replace(" ", ""))
        if not count:
            return
        # Only this row belongs to the selected plan. Do not fall through to
        # party members, even if their training flags also happen to be on.
        name = text("first_name", (783, 178, 1080, 230), 140)
        badge = l3.line("first_badge", (1577, 185, 1641, 223), ("light", 222), score=0.76)
        action = text("first_button", (1690, 218, 1790, 268))
        lv = text("first_level", (671, 277, 781, 311), 138)
        if (
            not re.fullmatch(r"[\u4e00-\u9fff·]{1,10}", name)
            or badge != "培养中"
            or action != "提升"
        ):
            return
        return {
            "source": "training_plan",
            "count": int(count[1]),
            "selected_position": 1,
            "name": name,
            "badge": badge,
            "level": lv if re.fullmatch(r"Lv\.\d{1,3}", lv) else None,
        }
    name = text("character", (766, 111, 1037, 157), 146)
    tab = text("artifact", (1359, 240, 1485, 287), 165)
    if name != target or tab != "圣遗物":
        return
    import numpy as np

    tabs = [
        ("WEAPON", 970),
        ("ARTIFACT", 1260),
        ("TALENT", 1560),
        ("LEVEL", 680),
    ]
    if (
        text("talent", (1654, 240, 1804, 288), 161) != "角色天赋"
        or text("level", (758, 241, 931, 288), 161) != "角色等级"
        or text("weapon", (1084, 239, 1210, 287), 161) != "武器"
    ):
        return
    # A light background identifies the selected training tab, not its grade.
    selected = [kind for kind, x in tabs if np.mean(im[252:274, x : x + 36, :3] > 246) > 0.83]
    if key == "DETAIL" and len(selected) == 1:
        return {"name": name, "selected": selected[0]}
    if selected != [key]:
        return
    result = {"name": name, "selected": key}
    if key == "LEVEL":
        source = text("via", (801, 449, 1105, 498), 151)
        status = text("status", (653, 371, 814, 412), 185)
        result["check_item"] = source == "冒险之证讨伐页签查看" and status == "材料不足"
    return result


def _ratio(im, box):
    from ..l3_ocr import recognizer

    x, y, r, b = box
    model = recognizer()
    if model is None:
        return None
    result = model.recognize(im[y:b, x:r, :3], compact=True)
    if not result.score or result.score < 0.88:
        return
    m = re.fullmatch(r"(\d{1,4})/([1-9]\d{0,3})", result.text.replace(" ", ""))
    if m:
        return [int(x) for x in m.groups()]


def rotating_domain(raw, kind):
    """Do not interpret a rotating label or a world drop as an open domain."""
    prefix = {"WEAPON": "炼武秘境", "TALENT": "精通秘境"}[kind]
    found = re.fullmatch(prefix + r"[:：]([\u4e00-\u9fff·]{1,12})(?:[（(]([^）)]+)[）)])?", raw)
    if not found:
        return None
    status = found[2] or "未核实"
    opened = None
    if status in ("今日开放", "当前开放", "已开放"):
        opened = True
    elif status in ("今日未开放", "暂未开放", "未开放", "今日不开放"):
        opened = False
    return {"stage": found[1], "status": status, "open": opened}


def read_panel(im, kind):
    """Read full material rows only. A clipped row has no reliable count."""
    lines = for_image(im)
    if kind == "SOURCE":
        titles = list(lines.candidates(kind, (400, 96, 1700, 1010), ("light", 175)))
        if (
            len(titles) >= 2
            and "角色突破素材" in titles
            and re.fullmatch(r"[\u4e00-\u9fff]{2,14}", titles[0])
        ):
            return {"item": titles[0]}
        return {}
    if kind == "LEVEL":
        status = lines.line("status", (653, 371, 814, 412), ("dark", 185))
        result = {"missing": status == "材料不足"}
        if result["missing"]:
            result["amount"] = _ratio(im, (710, 515, 778, 539))
        return result
    if kind == "WEAPON":
        header = lines.line("weapon.header", (650, 300, 1035, 345), ("dark", 170))
        if header != "强化当前武器":
            return {"rows": [], "verified": False}
        name = lines.line("weapon.name", (777, 369, 1210, 412), ("dark", 170))
        level = lines.line("weapon.level", (673, 426, 757, 458), ("light", 185))
        goal = lines.line("weapon.goal", (1609, 396, 1677, 443), ("light", 178))
        rows = []
        # The weapon domain can follow several overworld materials. Keep the
        # domain and quantity tied to the same card even when the order varies.
        for i in range(4):
            y = 125 * i
            raw = lines.line(f"weapon.domain{i}", (801, 487 + y, 1230, 531 + y), ("dark", 170))
            domain = rotating_domain(raw, kind)
            if domain:
                rows.append({**domain, "amount": _ratio(im, (705, 553 + y, 787, 576 + y))})
        return {
            "verified": True,
            "name": name or None,
            "level": level if re.fullmatch(r"Lv\.\d{1,3}", level) else None,
            "goal": int(goal) if re.fullmatch(r"[1-9]\d?", goal) else None,
            "rows": rows,
        }
    if kind == "TALENT":
        rows = []
        for i, (box, qty, title) in enumerate(
            (
                ((801, 487, 1160, 531), (705, 553, 779, 576), (769, 370, 1101, 408)),
                ((809, 741, 1158, 784), (708, 802, 785, 827), (773, 623, 1153, 661)),
            )
        ):
            raw = lines.line(f"domain{i}", box, ("dark", 170))
            domain = rotating_domain(raw, kind)
            if not domain:
                continue
            rows.append(
                {
                    **domain,
                    "amount": _ratio(im, qty),
                    "skill": lines.line(f"skill{i}", title, ("dark", 170)),
                }
            )
        prerequisite = lines.line("gate", (1544, 346, 1738, 394), ("dark", 170))
        return {"rows": rows, "gate": prerequisite if "突破" in prerequisite else None}
    if kind != "ARTIFACT":
        raise ValueError(kind)
    words = list(lines.candidates("sets", (640, 298, 1844, 1034), ("dark", 187)))
    result = []
    pending = None
    for word in words:
        name = re.fullmatch(r"方案[一二三四1-4][:：]([\u4e00-\u9fff·]{2,16})[xX×]4", word)
        if word.startswith("方案"):
            pending = name[1] if name else None
        stage = re.search(r"祝圣秘境[:：]([\u4e00-\u9fff·]{1,12})」", word)
        if pending and stage:
            result.append({"set": pending, "stage": stage[1]})
            pending = None
    return {"sets": result, "sufficient": "已达可观水准" in words}


def snapshot(folder, report):
    """Replay paired captures from the verified run, never historical placeholders."""
    from hashlib import sha256

    from visual_processing.demonstration import events, load_image

    verified = report["verified"]
    if report.get("login") != "world_confirmed" or report.get("node") != "done":
        raise ValueError("training_incomplete")
    result = {}
    for node in ("LIST", "DETAIL", "WEAPON", "ARTIFACT", "TALENT", "LEVEL", "SOURCE"):
        if node in ("SOURCE", "WEAPON") and node not in verified:
            continue
        path = folder / node
        records = events(path)
        pair = [r for r in records if r["event"] == "frame"]
        if (
            len(pair) != 2
            or records[0]["game"] != "genshin"
            or records[0]["version"] != report["version"]
        ):
            raise ValueError("training_pair_missing")
        a, b = (e["frame"] for e in pair)
        if (
            a["session_id"] != b["session_id"]
            or b["frame_id"] != a["frame_id"] + 1
            or not 0 < b["captured_ns"] - a["captured_ns"] < 950_000_000
            or not all(e["frame"]["pid"] == report["owner"][0] for e in pair)
        ):
            raise ValueError("training_pair_changed")
        values = []
        for record in pair:
            if sha256((path / record["file"]).read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError("training_file_changed")
            im = load_image(path, record)
            if node != "SOURCE":
                fields = observe(im, node, None, None, result.get("name"))
                # v1 recorded the visible artifact label on every detail tab.
                # Re-detect the actual selection on both original images.
                legacy = node == "DETAIL" and verified[node] == {
                    "name": result.get("name"),
                    "tab": "圣遗物",
                }
                if not fields or (fields != verified[node] and not legacy):
                    raise ValueError("training_identity_changed_" + node)
                if node == "DETAIL" and fields["selected"] == "WEAPON":
                    fields = {**fields, "weapon": read_panel(im, "WEAPON")}
            values.append(read_panel(im, node) if node not in ("LIST", "DETAIL") else fields)
        if values[0] != values[1]:
            raise ValueError("training_conflict_" + node)
        if node == "LIST":
            result.update(values[0])
            result["observed"] = records[0]["utc"]
        elif node == "DETAIL":
            if "weapon" in values[0]:
                result["weapon"] = values[0]["weapon"]
            elif "selected" in verified[node] and "WEAPON" not in verified:
                raise ValueError("training_missing_weapon_panel")
        else:
            result[{"SOURCE": "material", "LEVEL": "ascension"}.get(node, node.lower())] = values[0]
    if not result.get("level") or not (
        result["artifact"]["sets"]
        or result["talent"]["rows"]
        or result.get("weapon", {}).get("rows")
    ):
        raise ValueError("training_fields_incomplete")
    return result
