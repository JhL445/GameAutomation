"""Offline editable HSM maps. Layouts select edges, profiles own IDs and sampling."""

from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

from apps.node_control import profile

OUT = Path(__file__).resolve().parents[1] / "docs/hsm"
GAMES = {
    "starrail": ("StarRail", "星铁"),
    "wuthering": ("Wuthering", "鸣潮"),
    "zzz": ("ZZZ", "绝区零"),
    "genshin": ("Genshin", "原神"),
    "nte": ("NTE", "异环"),
    "silverpalace": ("SilverPalace", "白银之城"),
}
PALETTE = {
    "event": ("#E3F1FC", "#22587B"),
    "periodic": ("#FFF0CC", "#885919"),
    "continuous": ("#DDF4EA", "#166755"),
    "stop": ("#FCE8E6", "#A43E42"),
    "task": ("#F1EEFC", "#5D4B91"),
    "exit": ("#EDF2F5", "#405368"),
}
INK = "#1B3045"
LINE = "#48647A"
FONT = "Microsoft YaHei UI"
W = 1400
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("xlink", XLINK)


def add(container, tag, **args):
    return ET.SubElement(container, tag, {k.replace("_", "-"): str(v) for k, v in args.items()})


class Map:
    def __init__(self, game, number, title, summary):
        slug, self.game = GAMES[game]
        self.file = f"{slug}-{number:02}"
        self.p = profile(game)
        self.number = number
        self.svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", width=str(W))
        self.bg = add(self.svg, "rect", width=W, fill="white")
        self.doc = ET.Element("mxfile", host="app.diagrams.net")
        self.model = add(add(self.doc, "diagram", name=title), "mxGraphModel", pageWidth=W, grid=0)
        self.root = add(self.model, "root")
        add(self.root, "mxCell", id=0)
        add(self.root, "mxCell", id=1, parent=0)

        self.boxes = {}
        self.y = 118
        self.label(44, 49, f"{self.game}   /   {title}", 33, INK, True)
        self.label(44, 93, summary, 20)
        if number:
            for i, (role, name) in enumerate(
                zip(PALETTE, ("事件", "周期", "连续", "异常", "任务", "出口"))
            ):
                x = 783 + 98 * i
                fill, stroke = PALETTE[role]
                self.rect(x, 32, 24, 21, fill, stroke)
                self.label(x + 32, 49, name, 18, stroke, True)
        else:
            self.label(1350, 47, "HSM    /    任务层", 21, LINE, True, "end")

    def vertex(self, x, y, w, h, style, value="", key=None):
        cell = add(
            self.root,
            "mxCell",
            id=key or f"tag-{len(self.root)}",
            vertex=1,
            parent=1,
            style=style + f";fontFamily={FONT};",
            value=value,
        )
        add(cell, "mxGeometry", x=x, y=y, width=w, height=h, **{"as": "geometry"})

    def rect(self, x, y, w, h, fill, stroke="none"):
        add(
            self.svg,
            "rect",
            x=x,
            y=y,
            width=w,
            height=h,
            rx=6,
            fill=fill,
            stroke=stroke,
            stroke_width=1.8,
        )
        self.vertex(
            x,
            y,
            w,
            h,
            f"rounded=1;arcSize=12;fillColor={fill};strokeColor={stroke};strokeWidth=1.8",
        )

    def label(self, x, y, text, size=19, color=LINE, bold=False, anchor="start"):
        t = add(
            self.svg,
            "text",
            x=x,
            y=y,
            fill=color,
            font_size=size,
            font_family=FONT,
            text_anchor=anchor,
            font_weight="bold" if bold else "normal",
        )
        t.text = text
        w = min(W - 8, sum(1 if ord(c) > 255 else 0.65 for c in text) * size + 16)
        left, align = {
            "start": (x, "left"),
            "middle": (x - w / 2, "center"),
            "end": (x - w, "right"),
        }[anchor]
        self.vertex(
            round(left),
            y - size - 4,
            round(w),
            size + 9,
            f"text;align={align};fontStyle={int(bold)};fontSize={size};fontColor={color};strokeColor=none;fillColor=none",
            text,
        )

    def box(self, key, x, y, w, h, title, info, color, link=None):
        fill, stroke = PALETTE[color]
        parent = self.svg
        if link:
            parent = ET.SubElement(
                parent, "a", {f"{{{XLINK}}}href": self.file[:-2] + link + ".svg"}
            )
        group = add(parent, "g", id=key)
        add(
            group,
            "rect",
            x=x,
            y=y,
            width=w,
            height=h,
            rx=13,
            fill=fill,
            stroke=stroke,
            stroke_width=2,
        )
        lines = []
        for txt, size, dy, bold in (
            (title, 24 if not self.number else 21, -5, True),
            (info, 18 if not self.number else 16, 24, False),
        ):
            size = min(
                size,
                int((w - 16) / max(1, sum(1 if ord(c) > 255 else 0.61 for c in txt))),
            )
            t = add(
                group,
                "text",
                x=x + w / 2,
                y=y + h / 2 + dy,
                text_anchor="middle",
                font_family=FONT,
                font_weight="bold" if bold else "normal",
                font_size=size,
                fill=stroke if not bold else INK,
            )
            t.text = txt
            lines.append(
                f'<span style="font-size:{size}px;color:{stroke}">'
                + (f"<b>{escape(txt)}</b>" if bold else escape(txt))
                + "</span>"
            )
        self.vertex(
            x,
            y,
            w,
            h,
            f"html=1;rounded=1;arcSize=20;strokeWidth=2;fillColor={fill};strokeColor={stroke}",
            "<br>".join(lines),
            key,
        )
        self.boxes[key] = (x, y, w, h)

    def arrow(self, a, b, label="", way=(), color=LINE, caption=None, ports=(0, 0)):
        x, y, w, h = self.boxes[a]
        u, v, s, t = self.boxes[b]
        start = (x + w / 2 + ports[0], y + h / 2)
        end = (u + s / 2 + ports[1], v + t / 2)

        def edge(point, toward, width, height):
            xx, yy = point
            dx, dy = toward[0] - xx, toward[1] - yy
            if dx and dy or not (dx or dy):
                raise ValueError((a, b, point, toward))
            return (
                xx + (width / 2 if dx > 0 else -width / 2) if dx else xx,
                yy + (height / 2 if dy > 0 else -height / 2) if dy else yy,
            )

        p0 = edge(start, way[0] if way else end, w, h)
        p1 = edge(end, way[-1] if way else start, s, t)
        pts = [p0, *way, p1]
        px, py = pts[-2]
        ex, ey = p1
        dx, dy = (ex - px) / max(1, abs(ex - px)), (ey - py) / max(1, abs(ey - py))
        coords = " ".join(f"{xx},{yy}" for xx, yy in pts)
        add(
            self.svg,
            "polyline",
            points=coords,
            fill="none",
            stroke=color,
            stroke_width=2.5,
            stroke_linejoin="round",
        )
        tip = [
            (ex, ey),
            (ex - 13 * dx + 6 * dy, ey - 13 * dy + 6 * dx),
            (ex - 13 * dx - 6 * dy, ey - 13 * dy - 6 * dx),
        ]
        add(
            self.svg,
            "polygon",
            points=" ".join(f"{xx},{yy}" for xx, yy in tip),
            fill=color,
        )
        style = (
            f"endArrow=block;rounded=0;strokeWidth=2.5;strokeColor={color};"
            f"exitX={(p0[0] - x) / w};exitY={(p0[1] - y) / h};entryX={(ex - u) / s};entryY={(ey - v) / t};"
        )
        e = add(
            self.root,
            "mxCell",
            id="edge-" + str(len(self.root)),
            edge=1,
            parent=1,
            source=a,
            target=b,
            style=style,
        )
        g = add(e, "mxGeometry", relative=1, **{"as": "geometry"})
        if way:
            arr = add(g, "Array", **{"as": "points"})
            for xx, yy in way:
                add(arr, "mxPoint", x=xx, y=yy)
        if label:
            if caption:
                self.label(*caption, label, 18, color, True, "middle")
            elif p0[0] == ex:
                self.label(ex + 12, (p0[1] + ey) / 2 + 6, label, 17, color, True)
            else:
                self.label((p0[0] + ex) / 2, ey - 11, label, 17, color, True, "middle")

    def section(self, title, note, rows, paths, *, visual=False, prefix=""):
        """Place a four-column subgraph. Repeated IDs are continuations, not new states."""
        self.rect(24, self.y, W - 48, 48, "#F1F5F8")
        self.label(45, self.y + 32, title, 22, INK, True)
        self.label(1350, self.y + 31, note, 18, LINE, False, "end")
        y = self.y + 70
        nodes = self.p.views if visual else self.p.tasks
        for r, row in enumerate(rows):
            for col, name in enumerate(row.split()):
                if name == "-":
                    continue
                key = prefix + name
                base = key.split("@")[0]
                n = nodes[base]
                role = n.mode.value if visual else "task"
                if base in {
                    "D1",
                    "D2",
                    "D3",
                    "D4",
                    "D5",
                    "D6",
                    "D8",
                    "D1.network",
                    "D4.full",
                    "B8",
                    "C8",
                    "A8",
                    "material.power",
                }:
                    role = "stop"
                elif not n.edges or "@" in key and key.endswith("@out"):
                    role = "exit"
                meta = base + (
                    f"  ·  {n.request.level} / {n.request.fps}" if n.request else "  ·  事件"
                )
                if key in self.boxes:
                    raise ValueError(f"Duplicate chart node {key}")
                self.box(key, 47 + 352 * col, y + 154 * r, 250, 86, n.title, meta, role)
        for path in paths:
            parts = path.split()
            for src, dest in zip(parts, parts[1:]):
                a = prefix + src.split(":")[0]
                b, _, name = dest.partition(":")
                b = prefix + b
                if b.split("@")[0] not in nodes[a.split("@")[0]].edges.values():
                    raise ValueError((self.file, a, b))
                self.arrow(a, b, name)
        self.y = y + len(rows) * 154 - 38

    def save(self, footer, height=None):
        height = height or self.y + 62
        self.label(44, height - 28, footer, 18)
        self.svg.set("height", str(height))
        self.svg.set("viewBox", f"0 0 {W} {height}")
        self.bg.set("height", str(height))
        self.model.set("pageHeight", str(height))
        OUT.mkdir(parents=True, exist_ok=True)
        for ext, tree in (("svg", self.svg), ("drawio", self.doc)):
            ET.indent(tree)
            ET.ElementTree(tree).write(
                OUT / f"{self.file}.{ext}", encoding="utf-8", xml_declaration=True
            )
        raster(self.file, height)


def raster(name, height):
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer

    svg = QSvgRenderer(str(OUT / f"{name}.svg"))
    if not svg.isValid():
        raise ValueError(name)
    img = QImage(W * 2, height * 2, QImage.Format_RGB32)
    img.fill(Qt.white)
    painter = QPainter(img)
    svg.render(painter)
    painter.end()
    if not img.save(str(OUT / f"{name}.png")):
        raise OSError(name)


def master(game):
    z = game == "zzz"
    rail = game == "starrail"
    diagram = Map(
        game,
        0,
        "本地 IA 主状态机",
        "先核实四档日常，再按计划清电。驱动盘逐件回读，最后检查城募并刷新培养目标。"
        if z
        else "启动时并行规划。首次挑战前复核培养目标，换人则重选。同本重挑先核账，结束后再查行迹。"
        if game == "wuthering"
        else "用上轮培养快照并行规划。只在首次挑战前取答复，每批结算都回到日常复核。",
    )

    def box(key, col, y, title, detail, role="task"):
        diagram.box(
            key,
            56 + 480 * col,
            y,
            328,
            110,
            title,
            detail,
            role,
            key if key.isdigit() else None,
        )

    arrow = diagram.arrow
    if z:
        # Startup fans out. Only the local energy gate can enter either paid child.
        box("A1", 0, 210, "启动完整任务", "读取同一档案的上次培养快照", "event")
        box("01", 1, 137, "01   免费日常", "400 活跃 · 四档已领 · 保存结果")
        box(
            "plan",
            1,
            282,
            "Ext Agent   /   一次规划" if rail else "Ext Agent   /   养成规划",
            "养成分析 · 副本 · 筛选规则",
            "periodic",
        )
        box("select", 2, 210, "核实电量后冻结方案", "外部方案 → 成功历史 → 默认素材")
        arrow("A1", "01", "启动游戏", [(220, 192)], caption=(458, 180))
        arrow("A1", "plan", "异步请求", [(220, 337)], caption=(458, 325))
        arrow("01", "select", "日常已核实", [(1180, 192)], caption=(940, 180))
        arrow(
            "plan",
            "select",
            "选本时取答复",
            [(1100, 337)],
            caption=(935, 325),
            ports=(0, -80),
        )
        diagram.rect(26, 424, 1348, 405, "#F5F8FC")
        diagram.label(56, 463, "清电量养成", 23, INK, True)
        diagram.label(
            1100,
            463,
            "按冻结方案二选一。每场都核对实际扣电和产出。",
            18,
            LINE,
            False,
            "end",
        )
        box("budget", 2, 567, "电量与预算", "余额、单价、上限 → 场次", "event")
        box("02", 1, 492, "02   素材本", "实战模拟 · 材料数量")
        box("03", 1, 642, "03   驱动盘本", "区域巡防 · 新盘逐件复核")
        box("balance", 0, 567, "结算复核", "核对扣电 · 标记 · 剩余场次", "event")
        box("refresh", 0, 875, "退出前刷新", "F2 特训目标与状态 · 城募复核")
        box("archive", 1, 875, "State Monitor", "分开保存本轮结果和下轮快照", "event")
        box("A7", 2, 875, "结束本轮", "下次启动读取新快照", "continuous")
        arrow("select", "budget", ports=(58, 58))
        for key, y, label in (("02", 547, "素材"), ("03", 697, "驱动盘")):
            arrow("budget", key, label, [(1100, y)], caption=(940, y - 12), ports=(-80, 0))
            arrow(
                key,
                "balance",
                "核实产出",
                [(300, y)],
                caption=(460, y - 12),
                ports=(0, 80),
            )
        arrow(
            "balance",
            "budget",
            "素材本还有场次",
            [(220, 790), (1180, 790)],
            caption=(700, 780),
        )
        arrow("balance", "refresh", "结束或留盘", ports=(-80, -80), caption=(80, 831))
        arrow(
            "budget",
            "refresh",
            "不足一场或入场前电量不明",
            [(1260, 851), (300, 851)],
            ports=(80, 80),
            caption=(700, 843),
        )
        arrow("refresh", "archive", "核实或沿用")
        arrow("archive", "A7", "归档")
        foot = (
            "免费日常不刷本补分。完整任务不自动补电。未决扣费或标记先停手，未知新盘保留并结束批次。"
        )
    else:
        box("start", 0, 190, "当日记录核对", "核实账号档案、游戏日和未决动作", "event")
        box("skip", 0, 370, "跳过启动", "保留已核实的完成记录", "exit")
        box("01", 1, 190, "01   启动与入场", "本地登录 · 核实日赠与大世界")
        box(
            "plan",
            1,
            370,
            "Ext Agent   /   一次规划",
            "上轮快照 → 选本与遗器规则" if rail else "上轮快照 → 材料需求与副本",
            "periodic",
        )
        box(
            "02",
            2,
            190,
            "02   每日与奖励复核",
            "签到 · 每日实训 · 无名勋礼" if rail else "签到 · 活跃行迹 · 先补免费任务",
        )
        arrow("start", "skip", "已核实", ports=(-80, -80))
        arrow("start", "01", "需要执行")
        arrow(
            "start",
            "plan",
            "并行请求",
            [(300, 338), (700, 338)],
            caption=(492, 326),
            ports=(80, 0),
        )
        arrow("01", "02", "世界就绪")
        diagram.rect(50, 531, 1305, 216, "#F5F8FC")
        diagram.label(72, 571, "按任务缺口执行", 22, INK, True)
        diagram.label(
            915,
            571,
            "首次选本时冻结方案。没有及时答复就查成功历史和本地保底。"
            if rail
            else "首次选本核对目标再冻结。同条件复用，目标不明只做每日保底。",
            18,
            LINE,
            False,
            "end",
        )
        box(
            "03",
            2,
            600,
            "03   选本与预算",
            "周本优先级 · 次数 · 总价 · 来源" if rail else "无音区或材料本 · 波片 · 奖励份数",
        )
        box(
            "04",
            1,
            600,
            "04   " + ("好友助战与自动战斗" if rail else "编队、连招与战斗"),
            "核对支援位 · 周期观察" if rail else "连招库匹配 · 战斗时连续控制",
            "event",
        )
        box(
            "05",
            0,
            600,
            "05   " + ("结算与遗器筛选" if rail else "寻找宝箱与领奖"),
            "实付次数 · 逐件复核标记" if rail else "通关提示 · 宝箱方向 · 费用复核",
            "event",
        )
        arrow("02", "03", "仍有缺口", ports=(80, 80))
        arrow("plan", "03", "仅取一次", [(1100, 425)], caption=(952, 412), ports=(0, -80))
        arrow("03", "04", "预算通过")
        arrow("04", "05", "结算" if rail else "通关")
        arrow(
            "05",
            "02",
            "返回复核剩余任务",
            [(26, 655), (26, 137), (1180, 137)],
            caption=(700, 160),
        )
        box(
            "refresh",
            2,
            823,
            "退出前刷新",
            "目标 · 面板 · 六件已装备遗器" if rail else "电台复核后双帧确认目标与材料",
        )
        box("archive", 1, 823, "State Monitor", "分开保存本轮结果和下轮快照", "event")
        box("D7", 0, 823, "正常结束", "新目标与状态从下次启动生效", "continuous")
        arrow(
            "02",
            "refresh",
            "日常达标",
            [(1374, 245), (1374, 782), (1180, 782)],
            caption=(1271, 770),
        )
        arrow("refresh", "archive", "已核实")
        arrow("archive", "D7", "归档")
        foot = (
            "星铁   /   周一按同一份方案核对周本与普通本。混合掉落单独留证，实训五档核实后再查勋礼。"
            if rail
            else "鸣潮   /   无音区每份 60 波片，余烬终课每份 40。按行迹缺口重挑，五档齐后再查电台。"
        )
    # A shared handler keeps cross-cutting edges out of the normal path.
    offset = 370 if z else 325
    diagram.rect(26, offset + 651, 1348, 215, "#FFF6F4")
    diagram.label(56, offset + 689, "异常处理", 23, "#A43E42", True)
    diagram.label(
        1340,
        offset + 689,
        "所有执行中的任务都可中断。存在未决输入时禁止重发或继续消耗。",
        18,
        LINE,
        False,
        "end",
    )
    box(
        "interrupt",
        0,
        offset + 715,
        "中断或阻塞",
        "interrupted → D1    /    blocked → D4",
        "stop",
    )
    k = "04" if z else "06"
    box(
        k,
        1,
        offset + 715,
        k + "   状态自检与 Ext Agent",
        "保留步骤 · 只读核对新帧" if z else "新帧确认后回到可续接节点",
        "stop",
    )
    box(
        "D6",
        2,
        offset + 715,
        "停止并保留证据",
        "D6   /   等待复核" if z else "D6 → D8 → D9   /   异常归档",
        "stop",
    )
    arrow("interrupt", k, "分类处理", color="#A43E42")
    arrow(k, "D6", "无法确认", color="#A43E42")
    diagram.save(foot, offset + 932)


def planning(g):
    rail = g == "starrail"
    m = Map(
        g,
        1,
        "01   启动与并行规划",
        "A2 读取上次 Monitor 快照并发起一次规划请求。登录和每日不等待答复，首次选本时再核实。"
        if rail
        else "A2 从上次培养记录并行规划。当日相同条件的续跑复用方案。首次选本前用指南双帧核实，目标变化时重选。",
    )
    m.section(
        "启动检查",
        "已完成则保留归档。已知未决输入先转复核，禁止重发。",
        ["A1 A2 B1@out", "A7 A8 D6@out", "D7@out"],
        ["A1 A2:需核对 B1@out:已就绪", "A2 A8:失败 D6@out", "A1 A7:已完成 D7@out"],
    )
    m.section(
        "入场画面",
        (
            "进入游戏后检查月卡。领取后复核结果，未见弹窗需连续 5 秒稳定世界画面，地图名可缺失。"
            if rail
            else "世界 HUD 稳定 3 秒可通过。已点月卡需核回执，8 秒未决转复核，不重领。"
        ),
        (
            ["A2.entry A2.supply A2.gift A2.world", "- A2.world@skip"]
            if rail
            else ["A2.entry A2.monthly A2.gift A2.world", "- A2.world@skip"]
        ),
        (
            [
                "A2.entry A2.supply:入场 A2.gift:领取 A2.world:已关闭",
                "A2.supply A2.world@skip:稳定5秒",
            ]
            if rail
            else [
                "A2.entry A2.monthly:检查 A2.gift:领取 A2.world:已关闭",
                "A2.monthly A2.world@skip:稳定3秒",
            ]
        ),
        visual=True,
    )
    m.save(
        "出口    B1 → 02  日常复核     /     A3 → 03  首次需要挑战时才取答复     /     D6  记录异常。"
    )


def daily(g):
    rail = g == "starrail"
    m = Map(
        g,
        2,
        "02   每日与奖励复核",
        (
            "每轮联网核对当期签到名，按名称匹配活动。实训五档、勋礼、活动签到分别核账。"
            if rail
            else "活动列表无匹配时补查一次，名称不明交外部核对。返回行迹后双帧核验。"
        ),
    )
    m.section(
        "任务与刷新",
        "B2 首次有缺口进入 A3。已有冻结方案才可直接回到 B4。",
        [
            "B1 B2 B3 D7@out",
            "B4@out A3@out A9 D7@new",
            "- - D6@out B3@r" if rail else "B2@free B1@again D6@out B3@r",
        ],
        [
            "B1 B2:已查 B3:达标 D7@out:已刷新",
            "B2 A3@out:首次缺口",
            "B3 A9:目标变化 D7@new:下轮生效",
            "B3@r D6@out:无法核实",
        ]
        + ([] if rail else ["B2@free B1@again:免费补齐"]),
    )
    m.arrow(
        "B2",
        "B4@out",
        "已有方案",
        [(426, 329), (172, 329)],
        caption=(300, 317),
        ports=(-98, 0),
    )
    if rail:
        m.section(
            "实训与活动",
            "活动状态不明单独记录。先领实训奖励，双帧确认 500 与五档后再查勋礼。",
            [
                "A2.world B1.events B1.daily B1.gift",
                "B1.guide B1.daily@r B1.world B1.phone",
            ],
            [
                "A2.world B1.events B1.daily B1.gift",
                "B1.guide B1.daily@r B1.world:满五档 B1.phone",
            ],
            visual=True,
        )
        m.section(
            "委托与勋礼",
            "先从手机检查委托，领取后核实原派遣继续运行。返回手机用新帧检查勋礼入口。",
            ["B1.phone@r B1.missions B1.honor B1.back", "- B1.gift@r B1.daily@back"],
            [
                "B1.phone@r B1.missions B1.honor B1.back",
                "B1.missions B1.gift@r B1.daily@back",
            ],
            visual=True,
        )
    else:
        m.section(
            "行迹与电台",
            "签到确认活动后按七日格核账。行迹按实得积分与档位核实合领，五档齐再查电台。",
            [
                "A2.world B1.events A2.world@r B1.guide",
                "- A2.world@back B1.pass B1.daily",
            ],
            [
                "A2.world B1.events A2.world@r:返回 B1.guide B1.daily",
                "B1.daily B1.pass:满五档 A2.world@back",
            ],
            visual=True,
        )
    if rail:
        m.section(
            "旅情事记 · 免费签到",
            "列表匹配当期活动，领取后确认弹窗并复核原页。未匹配留记，未决领取不重发。",
            ["B1.phone@held B1.events@check B1.gift@signin B1.events@return"],
            ["B1.phone@held B1.events@check:查名 B1.gift@signin:领取 B1.events@return:复核"],
            visual=True,
        )
        m.section(
            "退出前 · 培养档案",
            "六个槽位齐全且面板前后相符才写入完整快照。",
            [
                "B1.back@exit A6.plan A6.character A6.equipped",
                "- A6.plan@check A6.character@check A6.equipped@last",
            ],
            [
                "B1.back@exit A6.plan A6.character A6.equipped",
                "A6.equipped@last A6.character@check A6.plan@check",
            ],
            visual=True,
        )
    else:
        m.section(
            "五档后返回世界",
            "任务一键领取后核经验，已勾选则直接查大众频道。免费奖励单独领取，只确认获得，不解锁付费频道。",
            ["B1.daily@done A2.world@hud B1.pass@radio A2.world@close"],
            ["B1.daily@done A2.world@hud:五档已领 B1.pass@radio:进入电台 A2.world@close:电台核实"],
            visual=True,
        )
        m.section(
            "退出前 · 培养档案",
            "休播需标题、说明与确认提示一致。退出终端后核对小地图及四个快捷图标。",
            ["B1.pass@exit A2.world@exit B1.guide@exit A6.target"],
            ["B1.pass@exit A2.world@exit B1.guide@exit A6.target"],
            visual=True,
        )
    m.save(
        "出口    A3 / B4 → 03  选本与预算     /     D7  正常归档     /     D6  待复核。未决操作禁止重发。"
    )


def stage(g):
    rail = g == "starrail"
    m = Map(
        g,
        3,
        "03   选本与预算",
        "周一先核周本可领奖次数，再用同一方案分配剩余开拓力。每批核对总价与实际挑战次数。"
        if rail
        else "无音区优先。按培养目标生成候选，缺来源时由 Ext Agent 查攻略补充。按实际关卡核验费用。",
    )
    m.section(
        "冻结本轮方案",
        "只取一次答复。旧请求忽略，本轮答复不匹配则待复核。后续批次直接从 B4 开始。"
        if rail
        else "A3 同帧核波片和培养目标。换人后作废旧计划，重选一次最多等 15 秒。已付费的同本重挑不重新规划。",
        ["B2@in A3 A4 D6@bad", "B4@next A5 A6 B4@first", "- D6@none"],
        [
            "B2@in A3:首次缺口 A4:答复 A6:合法 B4@first:冻结",
            "A3 A5:未收到 A6:可用",
            "B2@in B4@next:已有方案",
            "A4 D6@bad:无效",
            "A5 D6@none:无保底",
        ],
    )
    m.section(
        "任务分支",
        "B7 费用和来源都核实后才能进编队。"
        if rail
        else "目标本未接通时优先可用无音区，其次材料本。Monitor 分列推荐本、实际本和保底原因。",
        ["B4 B5 B7 " + ("C1" if rail else "team") + "@out", "B6 B7@alt B8 D6@out"],
        [
            "B4 B5:"
            + ("周本" if rail else "声骸")
            + " B7 "
            + ("C1" if rail else "team")
            + "@out:通过",
            "B4 B6:" + ("普通" if rail else "材料") + " B7@alt B8:不明 D6@out",
            "B7 B8:不安全",
        ],
    )
    if rail:
        m.section(
            "关卡画面",
            "按分类位移向下查找历战余响。连续三次无进展或到达上限转复核。补给不用星琼。",
            ["B1.guide B5.weekly B7.stage C1.team", "B6.cavern B7.stage@r B7.refill"],
            [
                "B1.guide B5.weekly B7.stage C1.team",
                "B1.guide B6.cavern B7.stage@r",
                "B7.stage B7.refill B7.stage@r",
            ],
            visual=True,
        )
    else:
        m.section(
            "无音区与材料本入口",
            "按名称或唯一培养头像定位。只点同排直接挑战。前往单列，保留已验证的每日保底。",
            ["B1.daily B1.guide B5.tacet team.party", "B1.daily@alt B6.domain team.party@alt"],
            ["B1.daily B1.guide B5.tacet team.party", "B1.daily@alt B6.domain team.party@alt"],
            visual=True,
        )
    m.save(
        "出口    预算通过 → 04  编队与战斗      /      B8 → D6  停止并记录。副本选择与实际费用必须分别核实。"
    )


def battle(g):
    if g == "starrail":
        m = Map(
            g,
            4,
            "04   好友助战与自动战斗",
            "先看能否直接互换。只有替补条件已确认，才允许移出末位并补入首位好友。",
        )
        m.section(
            "任务分支",
            "识别到支援已就位才开战。",
            ["C1 C2 C4 C5@out", "C3 C4@alt"],
            ["C1 C2:可互换 C4 C5@out:结算", "C1 C3:替补已核实 C4@alt"],
        )
        m.section(
            "支援画面",
            "同一编队界面，替换前后对应不同的节点。",
            [
                "C1.team C1.support C2.swap C4.team",
                "- C3.vacant C3.replace C4.team@alt",
            ],
            [
                "C1.team C1.support C2.swap C4.team",
                "C1.support C3.vacant C3.replace C4.team@alt",
            ],
            visual=True,
        )
        m.section(
            "战斗画面",
            "结果先出现时可以直接读取结算。",
            ["C4.team@r C4.auto C5.result"],
            ["C4.team@r C4.auto C5.result"],
            visual=True,
        )
        m.save("出口    C5 → 05  结算。无法验证换人或开战结果时停止输入，先核对画面。")
    else:
        m = Map(
            g,
            4,
            "04   编队、连招与战斗",
            "核对实际队伍、关卡和版本后查连招库。缺少已验证方案时才请外部 Agent 校准。",
        )
        m.section(
            "任务分支",
            "校准失败则暂停，不在未知队伍上试发操作。",
            ["team C1 C2 C4", "C8 C3 C2@r C4@r"],
            ["team C1 C2:命中 C4", "C1 C3:缺失 C2@r:已验证 C4@r", "C3 C8:不可用"],
        )
        m.section(
            "战斗画面",
            "无音区双帧确认仍在战斗可延长至 160 秒。通关停止出招，寻奖练习继续接近宝箱。",
            ["team.party C2.ready C2.start C4.fight", "- C4.interact C4.seek C4.echo"],
            [
                "team.party C2.ready C2.start C4.fight C4.echo",
                "C4.echo C4.seek C4.interact",
                "C2.start C4.seek:已通关",
            ],
            visual=True,
        )
        m.section(
            "开战前低血或战斗中倒下",
            "中枢恢复后逐位验证满血，再核对原副本、队伍和预算。普通挑战失败可免费重试。",
            [
                "C2.start@low C4.leave C4.revive B1.guide",
                "C4.fight@r C4.leave@r C4.revive@r B1.guide@r",
            ],
            [
                "C2.start@low C4.leave:低于三成 C4.revive:已退本 B1.guide:全队满血",
                "C4.fight@r C4.leave@r:零血或复苏 C4.revive@r:已退本 B1.guide@r:全队满血",
            ],
            visual=True,
        )
        m.save("出口    通关转 05 寻箱和领取。退本复苏不算通关，不计结算。")


def settlement(g):
    if g == "starrail":
        m = Map(
            g,
            5,
            "05   结算与遗器筛选",
            "确认本批扣费和新掉落。已装备、已标记或规则未知的物品保持原样，只对可判定的新遗器设标记。",
        )
        m.section(
            "任务分支",
            "周本核实扣费、次数减一与下场 30 点后按预算续战。混合掉落保留。普通本缺格复核三组双帧。",
            ["C4@again C5 C6 B1@out", "- C7 C5@r"],
            ["C5 C6:已核实 B1@out:返回", "C5 C7:有新遗器 C5@r:已核对", "C5 C4@again:周本续战"],
        )
        m.section(
            "结算画面",
            "完美胚子锁定，其余按已确认策略标弃。必须回读标记。",
            [
                "C5.result C7.item C5.marked C6.leave",
                "C7.item@next C5.marked@more B1.daily C6.world",
                "C5.result@partial C6.leave@skip B1.daily@after",
            ],
            [
                "C5.result C7.item C5.marked C6.leave C6.world B1.daily",
                "C5.marked@more C7.item@next:下一件",
                "C5.result@partial C6.leave@skip:整批保留 B1.daily@after:复查",
            ],
            visual=True,
        )
        m.save("出口    已核实结算后回到每日复核。按实际次数扣预算，未决费用或标记必须保留现场。")
    else:
        m = Map(
            g,
            5,
            "05   寻找宝箱与领奖",
            "通关后按宝箱方向接近。寻奖练习双帧看到「F 领取奖励」即免费离场，不按 F。",
        )
        m.section(
            "画面切换",
            "F 对齐领取奖励才交互。无音区单倍 60、双倍 120，材料本 40 或 80。扣费后不重发。",
            [
                "C4.fight C4.seek C4.interact C4.cost",
                "- C6.free C6.world C5.result",
                "- - - C2.start@again",
            ],
            [
                "C4.fight C4.seek C4.interact C4.cost C5.result C6.world",
                "C4.seek C6.free:免费 C6.world",
                "C5.result C2.start@again:无音区重挑",
            ],
            visual=True,
        )
        m.section(
            "任务分支",
            "双帧核账后，同本优先重挑并重验起手。换本、收尾或读数不明先回行迹。",
            ["- C2@again", "C4 C5 C6 B1@out", "C6@free C7 C6@r"],
            [
                "C4 C5:有结算 C6:收尾 B1@out",
                "C4 C6@free:免费离场",
                "C5 C2@again:重挑",
                "C5 C7:声骸 C6@r",
            ],
        )
        m.save("出口    C6 → B1  回到 02。未见结算和扣费证据时，不把通关或免费离场记作已领取。")


def recover(g):
    z = g == "zzz"
    rail = g == "starrail"
    m = Map(
        g,
        4 if z else 6,
        ("04" if z else "06") + "   状态自检与 Ext Agent 恢复",
        "普通节点可因中断转入 D1，因阻塞转入 D4。存在未决输入时只核实结果，不重发动作。",
    )
    if z:
        m.section(
            "外部复核与恢复",
            "免费活动弹窗逐层关闭后回原节点。城募领取未决只核账，确认奖励后还要回等级页核对。",
            ["D1 D2 D6", "D4 D6@r"],
            ["D1 D2:复查 D6:失败", "D4 D6@r:留证"],
        )
        m.section(
            "可恢复的日常画面",
            "只在确认街区且尚未发出 F2 时打开手册。作战页和目标页只切换标签，四档奖励单独核实。",
            [
                "daily.WORLD daily.F2_COMBAT daily.DONE",
                "daily.WORLD@r daily.F2_TARGETS daily.DONE@r",
            ],
            [
                "daily.WORLD daily.F2_COMBAT:打开手册 daily.DONE:四档已领",
                "daily.WORLD@r daily.F2_TARGETS:打开手册 daily.DONE@r:四档已领",
            ],
            visual=True,
        )
        m.save(
            "出口    保留现场或报告 D6。仅启动期可重启本轮实例，最多 3 次。任何阶段都禁止重复提交。"
        )
        return
    m.section(
        "可恢复异常",
        (
            "连续冲突或超时交外部复核。恢复需新证据，重启受实例身份和预算限制。"
            if rail
            else "登录期可重启本轮实例，最多 3 次。战斗超时只观察通关证据，未核实波片扣费时禁止再次领取。"
        ),
        (
            ["D1 D2 D3 B1@out", "D3@loc D6 D6@r", "B1@local"]
            if rail
            else ["D1 D2 D3 B1@out", "- D6 D6@r"]
        ),
        [
            "D1 D2:" + ("重启" if rail else "暂停") + " D3:恢复 B1@out:已核实",
            "D2 D6:失败",
            "D3 D6@r:未解决",
        ]
        + (["D1 D3@loc:重新定位 B1@local:已核实", "D3@loc D6:保留"] if rail else []),
    )
    m.section(
        "阻塞与归档",
        "D7 和 D8 分开记录正常结束与异常退出。",
        ["D4 D5 D6@log D8", "- D7 D9@out D9"],
        ["D4 D5 D6@log D8 D9", "D7 D9@out"],
    )
    if g == "wuthering":
        m.section(
            "战后独立复核",
            "图标方向只用于寻奖。出现领取提示才交互，核对余额和倍率后支付，扣费与结算分别验证。",
            ["C4.seek C4.interact C4.cost C5.result"],
            ["C4.seek C4.interact:靠近 C4.cost:交互 C5.result:核对"],
            visual=True,
        )
    if rail:
        m.section(
            "异常画面",
            "异常建议不能代替游戏回执。未决领取、扣费或标记时只保留现场并报告。",
            ["D1.network A2.entry - D4.full"],
            ["D1.network A2.entry"],
            visual=True,
        )
    m.save("出口    D3 → B1  重新核对每日和预算      /      D9  归档并结束。异常证据留给后续复盘。")


def zzz():
    from apps.zzz.nodes import ROUTES

    m = Map(
        "zzz",
        1,
        "01   免费日常",
        "按 O 查签到，再查邮箱。NEW 只辅助定位页签，按活跃和档位核实进度。",
    )
    m.section(
        "入场与手册",
        "登录按阶段和提示核对，原提示最多补点两次。F2 落在作战或目标页时转入日常。",
        ["ENTRY READY WORLD F2_COMBAT", "- MONTHLY WORLD@r DONE", "- - F2_TARGETS DONE@t"],
        [
            "ENTRY READY WORLD F2_COMBAT",
            "READY MONTHLY WORLD@r DONE:已领完",
            "F2_COMBAT DONE:已领完",
            "WORLD@r F2_TARGETS DONE@t:已领完",
        ],
        visual=True,
        prefix="daily.",
    )
    for i, (route, name, tip) in enumerate(
        zip(
            ROUTES[2:6],
            [
                "初始活跃   /   咖啡",
                "200 活跃   /   免费盲盒",
                "300 活跃   /   录像店",
                "400 活跃   /   验收",
            ],
            [
                "传送和制作动画期间等待，确认奖励后回街区。",
                "传送后等亮屏和 F 双帧，再与吼吼先生交互。核对免费次数与售罄状态。",
                "检查昨日经营、宣传员与录像带，开店后回到世界。",
                "400 且四档已领才保存每日。动画已过时直接核实两帧，不重发领取。",
            ],
        )
    ):
        chain = [f"{s}@{i}-{n}" for n, s in enumerate(route.split())]
        rows = []
        for j in range(0, len(chain), 4):
            row = chain[j : j + 4]
            row += ["-"] * (4 - len(row))
            rows.append(" ".join(row[::-1] if j % 8 else row))
        m.section(name, tip, rows, [" ".join(chain)], visual=True, prefix="daily.")
    m.section(
        "完整任务 · 选本",
        "A1 并行请求规划，日常已核实才取答复。无及时答复时查历史和本地保底。",
        ["A1 routine select hia@out", "- - patrol@out"],
        [
            "A1 routine:并行启动 select:四档已核实 hia@out:素材",
            "select patrol@out:驱动盘",
        ],
    )
    m.section(
        "完整任务 · 刷新",
        "余额不足或入场前电量未明均跳过。F2 目标三组仍读不清时保留旧快照。",
        ["select@low refresh A7", "balance refresh@r A7@r"],
        [
            "select@low refresh:不足一场 A7:已归档",
            "balance refresh@r:批次结束 A7@r:已归档",
        ],
    )
    m.save("出口    完整任务由主状态机分派副本后统一收尾。仅日常入口不消耗电量。")
    m = Map(
        "zzz",
        2,
        "02   素材本",
        "入口为已授权的单场素材本预设。检查电量和实际队伍，匹配已验证连招，结算时核对材料数量。",
    )
    m.section(
        "单场实战模拟",
        "两次核实出战电量。换人间隔不足只等候，结算核对素材和返回余额。",
        ["preset team fight result", "preset@r power team@r"],
        ["preset team fight result", "team power:待核实 preset@r", "power team@r"],
        visual=True,
        prefix="material.",
    )
    m.save("出口    单场结算后回到主状态机核算预算。双帧余额或素材数量缺失时暂停。")
    m = Map(
        "zzz",
        3,
        "03   驱动盘本",
        "入口为已授权巡防。核实目标关卡、单价、电量和实际编队。只处理本轮结算的新盘。",
    )
    m.section(
        "选本与出战",
        "列表未打开时复读特训行。仅同目标、驱动盘、关卡与单价一致才可改走前往。",
        [
            "training list transfer stage",
            "- result opening team",
            "training@backup transfer@backup stage@backup -",
        ],
        [
            "training list transfer stage team opening result",
            "training@backup transfer@backup:备用前往 stage@backup",
        ],
        visual=True,
        prefix="disc.",
    )
    m.section(
        "逐件回读",
        "槽位残缺时双阈值复核标题和主词条。两组一致才建议标记，三组仍未读全则保留。",
        [
            "result@r detail marked result@back",
            "stage@r result@next opening@r",
            "result@exit card stage@final",
        ],
        [
            "result@r detail marked result@back",
            "result@r stage@r:退出",
            "result@next opening@r:再战",
            "result@exit card:退出后获赠 stage@final:仅确认",
        ],
        visual=True,
        prefix="disc.",
    )
    m.section(
        "未读全的新盘",
        "仅保留未改动的新盘。回到同一结算页，核对掉落、扣电和剩余场次。未决标记不能再战。",
        ["detail@unread result@held stage@meter", "- opening@continue -"],
        [
            "detail@unread result@held:保留原样 stage@meter:不足一场",
            "result@held opening@continue:足额再战",
        ],
        visual=True,
        prefix="disc.",
    )
    m.save("出口    同批扣电已核实且余额不足一场，核对新盘后完成。未决标记或扣费先复核。")
    recover("zzz")


def render(games=None):
    from PyQt5.QtGui import QFontDatabase, QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication(["hsm"])
    if FONT not in QFontDatabase().families():
        raise RuntimeError(f"Missing font for Chinese labels: {FONT}")
    for game in games or GAMES:
        if game == "silverpalace":
            from scripts.render_silverpalace_hsm import draw

            draw(Map)
            continue
        if game in ("genshin", "nte"):
            from scripts.render_field_hsm import draw

            draw(Map, game)
            continue
        master(game)
        if game == "zzz":
            zzz()
        else:
            for fn in (planning, daily, stage, battle, settlement, recover):
                fn(game)
    return app


if __name__ == "__main__":
    render()
