"""Bounded single-domain practice. No daily executor, reward collection or refill."""

import re
import time
from collections import Counter

from apps.combo_library import HUMAN, demonstrated
from apps.field_routine import Review
from dataset_paths import DATASET
from apps.genshin.stability import focus_scope
from ext_intf import FrameCapture, LaunchError
from ext_intf.control import Command, InputController
from ext_intf.feedback import validate_after
from ext_intf.reference import model_view, target_matches
from visual_processing.demonstration import Trace
from visual_processing.games.menu_ocr import for_image

GOAL = (
    "本轮只做一次单人副本练习，体力预算为零。禁止领奖、使用或补充体力、购买、"
    "用道具、日常、联机。仅导航，战斗和关卡确认由本地处理。若到结算或付费画面立即停止。"
)
NAV = {
    "wuthering": (
        "B6",
        "FIGHT",
        "进入沉心域无音区。索拉指南中找无音区，可用直接挑战，到影造圆庭编队页由本地接手。",
    ),
    "nte": (
        "plan",
        "GALLERY",
        "从大世界前往雕塑展馆 VI 卡带本的进入页。参考地图传送后靠近入口交互，不进入其他本。",
    ),
    "genshin": (
        "entry",
        "SOLO",
        "打开单人武器素材秘境断钢 IV 难度选择页，选中该项后停在单人挑战按钮前。",
    ),
}


def practice_goal(game, report):
    count = report.get("rounds", 1)
    if (
        game == "genshin"
        and report.get("practice_domain") == ["weapon", "断钢", "IV"]
        and count == 1
    ):
        # The handbook indexes the entrance, not the challenge inside.
        return (
            GOAL + "「断钢 IV」在至冬「妄念的创痕」，冒险之证按武器突破素材查入口名。"
            "入口名仅用于导航，到门内仍需核对炼武秘境断钢 IV。"
        )
    if game == "wuthering" and report.get("tacet_field"):
        return (
            GOAL + "仅测试" + report["tacet_field"] + "，禁止其他本或改选每日保底。"
            "可在前往后导航、免费传送、交互进入单人挑战。禁止与战利品交互。"
        )
    if game not in ("wuthering", "genshin") or count == 1:
        return GOAL
    method = (
        "允许本地从未领宝箱的退出框免费重挑。"
        if game == "wuthering"
        else "每场由本地确认未领退出，返回大世界后再进同一秘境。"
    )
    progress = (
        f"本轮共 {count} 场单人练习，已过 {len(report.get('clears', []))} 场，"
        f"当前第 {report.get('round', 1)} 场。" + method
    )
    return GOAL.replace("本轮只做一次单人副本练习，", progress)


def point(x, y):
    return ("click_element", (x - 6, y - 6, x + 6, y + 6))


def health(game, im):
    if game == "nte":
        from visual_processing.games.nte_city import health_check

        return health_check(im)
    if game == "wuthering":
        from visual_processing.games.wuthering_menu import active_health

        hp = active_health(im)
    else:
        text = for_image(im).read("practice.hp", (883, 994, 1040, 1025), pad=2, min_score=0.90)
        match = re.search(r"(?<!\d)(\d{1,6})/(\d{4,6})(?!\d)", text or "")
        hp = tuple(map(int, match.groups())) if match else None
    if hp and 0 <= hp[0] <= hp[1] and hp[1] > 0:
        if 10 * hp[0] <= 3 * hp[1]:
            return "low"
        return "full" if 100 * hp[0] >= 98 * hp[1] else "ok"
    return "unknown"


def guide_choice(v, im, goal):
    """Use the current goal and its unique badge. Caller checks the requested scope separately."""
    from apps.wuthering.strategy import resolve_tacet
    from visual_processing.games.wuthering_tacet import catalog

    if (v.target(im) or {}).get("name") != goal:
        return None
    stage, status = resolve_tacet(None, catalog(im))
    return stage if status in ("direct", "travel") else None


def named_tacet_entry(v, im, target, selected):
    """Bind a free trial to an exact guide row before admitting the arena."""
    from visual_processing.games import wuthering_tacet as vp
    from apps.wuthering.tacet import unclaimed, leave_prompt

    if v.arena(im) == "tacet" and v.read(im)[0] == "FIGHT":
        if selected and v.party(im, hud=True) == HUMAN["tacet"].slots:
            return "FIGHT", None
        return "UNVERIFIED_ARENA", None
    if v.match(im, "WORLD", 0.82):
        if selected:
            return "TRAVEL_WORLD", None
        if v.slot(im) in (2, 3) and v.party(im, hud=True) is None:
            return "OPENER", ("field_1", None)
        return "WORLD", ("field_guide", None)
    if not selected and v.match(im, "PAGE"):
        return "GUIDE", point(74, 328)
    if v.match(im, "GUIDE", 0.82):
        rows = vp.catalog(im)
        if rows:
            matches = [r for r in rows if r["stage"] == target]
            if len(matches) != 1:
                return "TARGET_MISSING", None
            row = matches[0]
            if row["action"] == "直接挑战":
                return "TACET", point(*row["point"])
            if not selected and row["action"] == "前往":
                return "TRAVEL", point(*row["point"])
            return "TRAVEL_GUIDE", None
        if selected:
            return "TRAVEL_GUIDE", None
        if vp.category(v, im):
            return "TACET_TAB", point(370, 774)
        return "GUIDE", point(74, 328)
    if selected and vp.formation(v, im, HUMAN["tacet"].slots):
        return "TEAM", point(1730, 985)
    if not selected and (unclaimed(v, im) or leave_prompt(im)):
        # A former instance's free retry would start the wrong encounter.
        return "PREVIOUS_INSTANCE", None
    return "UNKNOWN", None


def wu_entry(v, im):
    from apps.wuthering.tacet import unclaimed, leave_prompt, stranded_form

    if unclaimed(v, im):
        return "CHEST", ("escape", None)
    if leave_prompt(im):
        return "FREE_RETRY", point(641, 678)
    if stranded_form(v, im):
        return "STRANDED_FORM", ("escape", None)
    if v.arena(im) == "tacet" and v.read(im)[0] == "FIGHT":
        return "FIGHT", None
    if v.match(im, "WORLD", 0.82):
        if v.slot(im) in (2, 3) and v.party(im, hud=True) is None:
            return "OPENER", ("field_1", None)
        return "WORLD", ("field_guide", None)
    from visual_processing.games.wuthering_tacet import category, direct_button

    if category(v, im):
        go = direct_button(im, HUMAN["tacet"].stage)
        return ("TACET", point(*go)) if go else ("GUIDE", point(369, 775))
    o = for_image(im)
    if o.read("practice.team", (177, 66, 677, 119)) == "影造圆庭·凝率" and (
        o.read("practice.start", (1640, 956, 1820, 1018)) or ""
    ).endswith("启挑战"):
        return "TEAM", point(1730, 985)
    for y in (901, 733):
        if (
            o.read(f"practice.zone{y}", (851, y - 28, 1127, y + 31)) == "沉心域无音区"
            and o.read(f"practice.enter{y}", (1640, y - 32, 1820, y + 30)) == "直接挑战"
        ):
            return "TACET", point(1730, y)
    if v.match(im, "GUIDE", 0.82):
        return "GUIDE", point(74, 328)
    return "UNKNOWN", None


def nte_entry(v, im, *, healing=False):
    from visual_processing.games.nte_city import gallery

    scene = v.read(im)
    if scene == "FIGHT" and v.team(im) and v.fresh(im):
        return "FIGHT", None
    if scene == "GALLERY" and gallery(im):
        return "GALLERY", point(1552, 986)
    if scene == "DEFEAT" and healing:
        return scene, None
    if scene in ("PAY", "VICTORY", "LOOT", "GALLERY_REWARD", "DEFEAT"):
        raise Review("practice_settlement")
    if scene in ("DOOR", "WORLD"):
        return scene, None
    return "UNKNOWN", None


def practice_domain(report):
    from visual_processing.games.genshin_domain import DOMAIN_LABELS

    request = report.get("practice_domain")
    if request is None:
        return "weapon", "断钢", "IV"
    if (
        report.get("mode") != "practice"
        or report.get("budget") != 0
        or report.get("pending")
        or report.get("steel_mode") != "macro"
        or not isinstance(request, (tuple, list))
        or len(request) != 3
        or not all(isinstance(x, str) for x in request)
        or request[0] not in DOMAIN_LABELS
        or not re.fullmatch(r"[一-鿿·]{1,16}", request[1])
        or request[2] not in ("I", "II", "III", "IV")
    ):
        raise Review("invalid_practice_domain")
    return tuple(request)


def gen_entry(s, im):
    from visual_processing.games.genshin_domain import entry_screen

    kind, target, level = practice_domain(s.r)
    cue = entry_screen(im, kind)
    if cue and cue.kind == "SOLO" and cue.value == (target, level):
        return "SOLO", None
    if s.probe.match(im, "WORLD"):
        return "WORLD", None
    return "UNKNOWN", None


class Practice:
    def __init__(self, profile, w, folder, sup, report, guard, save):
        self.p, self.w, self.folder, self.sup = profile, w, folder, sup
        self.owner = (w.pid, w.hwnd, w.process_started)
        self.r, self.guard, self.save = report, guard, save
        self.game = profile.game
        self.serial = 0
        self.sup.context.update(
            mode="practice", intent=practice_goal(self.game, self.r), budget=0, pending=None
        )

    def stage(self, name):
        self.guard()
        self.r.update(node=name)
        self.save()

    def frame(self, cam):
        stalls = 0
        for _ in range(16):
            self.guard()
            try:
                f = cam.read()
            except LaunchError as exc:
                if self.game != "wuthering" or exc.code != "FRAME_TIMEOUT" or stalls >= 2:
                    raise
                # FrameCapture invalidates its source and pauses DisplaySafety
                # for two seconds. Never substitute an old frame or replay input.
                stalls += 1
                self.r.setdefault("capture_stalls", []).append(
                    dict(node=self.r.get("node"), last=self.r.get("segment"), attempt=stalls)
                )
                self.save()
                time.sleep(2.1)
                continue
            w = f.window
            if not (
                (w.pid, w.hwnd, w.process_started) == self.owner
                and w.game == self.game
                and f.origin == "WGC"
                and not w.is_minimized
                and w.window_mode == "fullscreen_like"
                and model_view(f)
                and target_matches(w, self.p.monitor)
            ):
                raise LaunchError("UNSAFE_WINDOW", "练习窗口或焦点变化")
            if getattr(self, "focus", None) and not self.focus.admit(f):
                continue
            if not w.is_foreground:
                raise LaunchError("UNSAFE_WINDOW", "练习窗口或焦点变化")
            if f.input_ready:
                return f
        raise Review("missing_practice_frame")

    def assist(self, cam, ctrl, f, trace, scene, healing):
        node, goal, detail = NAV[self.game]
        if self.game == "genshin":
            from visual_processing.games.genshin_domain import DOMAIN_LABELS

            kind, target, level = practice_domain(self.r)
            detail = (
                f"仅导航到{DOMAIN_LABELS[kind]}秘境「{target}」{level}，"
                "已在门口直接交互。选好难度停在单人挑战页，由 LA 核对。禁止领树脂奖励、购买和更换目标。"
            )
        if self.game == "wuthering" and self.r.get("tacet_field"):
            node = "B5.tacet"
            detail = (
                "当前为指定无音区零波片练习。"
                + (
                    "已核准并点击目标行的" + self.r["tacet_entry"] + "。"
                    if self.r.get("tacet_entry")
                    else "还未点击指定行，回到索拉指南无音清剿列表由 LA 选本。"
                )
                + "根据截图用 control 单步导航，含地图、传送、接近和开启本次挑战。"
                "如有上次未领副本，放弃未领后退出，不能重挑。加载中 wait。"
                "明确进入目标战斗再交还 FIGHT，禁止领奖、消耗波片或替换副本。"
            )
        if healing:
            node, goal = "revive", "WORLD"
            detail = (
                "仅退出挑战，传送到电话亭免费恢复全队状态，禁止使用复活道具。"
                "确认已满血再 rejoin WORLD。"
            )
        self.sup.record(node, scene, detail)
        window = self.sup.window(node)
        window.enable(ctrl, trace=trace)
        if not window.ask(
            f,
            "unknown",
            scene=scene,
            expected=(goal,),
            attempts=3,
            level="L3",
            trace=trace,
            detail={
                "goal": practice_goal(self.game, self.r) + detail,
                "last": self.r.get("navigation"),
                "step": self.serial,
            },
        ):
            raise Review("practice_navigation_" + str(self.sup.disposition or "unavailable"))
        for _ in range(24):
            if window.admit(self.frame(cam)):
                result = window.gate.result
                self.r["navigation"] = {k: result.get(k) for k in ("choice", "scene", "command")}
                return result.get("choice") == "rejoin" and result.get("scene") == goal
        raise Review("practice_navigation_unconfirmed")

    def check_genshin_party(self, session, cam):
        """Require a fresh stationary world pair on every entry, including after healing."""
        from visual_processing.games.genshin_domain import party_health

        self.r.pop("opener_hp", None)
        self.r.update(health="unknown", party_hp={"status": "unknown"})
        for attempt in range(12):
            a, b = self.frame(cam), self.frame(cam)
            if (
                b.frame_id != a.frame_id + 1
                or not 0 < b.captured_ns - a.captured_ns < 1_300_000_000
            ):
                continue
            hp = {"status": "unknown"}
            if all(session.probe.match(f.pixels, "WORLD") for f in (a, b)):
                hp = party_health(session.model, (a, b))
            if hp["status"] == "unknown" and attempt < 11:
                continue
            trace = session.trace("preflight")
            trace.record(a)
            trace.record(b)
            item = dict(round=self.r["round"], segment=self.r["segment"], **hp)
            trace.append("party_health", stage="world_before_entry", **item)
            self.r.setdefault("pre_entry", []).append(item)
            self.r.update(health=hp["status"], party_hp=hp)
            self.save()
            if hp["status"] in ("ok", "low"):
                return hp["status"]
            break
        raise Review("unverified_practice_world_health")

    def navigate(self, model, *, healing=False):
        self.stage("heal" if healing else "entry")
        identify = {"genshin": gen_entry, "wuthering": wu_entry, "nte": nte_entry}[self.game]
        named = self.game == "wuthering" and self.r.get("tacet_field")
        if named:
            self.r.pop("tacet_entry", None)

            def identify(v, im):
                return named_tacet_entry(v, im, named, self.r.get("tacet_entry"))

        if healing:
            if self.game != "nte":
                raise Review("unexpected_heal_route")

            def identify(v, im):
                return nte_entry(v, im, healing=True)

        attempts = Counter()
        misses = assists = 0
        sent = None
        entered = None
        healed = False
        with (
            FrameCapture(self.p, reference_1080=True, shared=True, fps=4) as cam,
            InputController(self.p, allow_elevation=True) as ctrl,
            focus_scope(self, ctrl, self.game == "genshin"),
        ):
            if self.game == "genshin" and self.r.get("steel_mode") == "macro":
                if self.check_genshin_party(model, cam) == "low":
                    return "LOW"
            for _ in range(125):
                a, b = self.frame(cam), self.frame(cam)
                if (
                    b.frame_id != a.frame_id + 1
                    or not 0 < b.captured_ns - a.captured_ns < 1_300_000_000
                ):
                    continue
                if sent:
                    validate_after(*sent, a)
                    sent = None
                state, action = identify(model, b.pixels)
                if state != "UNKNOWN" and identify(model, a.pixels) != (state, action):
                    continue
                if named and self.r.get("seek_goal") and state in ("TRAVEL", "TACET"):
                    choices = [guide_choice(model, f.pixels, self.r["seek_goal"]) for f in (a, b)]
                    if choices != [named, named]:
                        state, action = "TARGET_MISMATCH", None
                    else:
                        self.r["target_choice"] = choices[0]
                if state in ("WORLD", "DOOR", "OPENER", "CHEST") or (
                    state == "FIGHT" and self.game == "wuthering" and entered is None
                ):
                    if self.game == "nte":
                        from visual_processing.games.nte_city import party_health

                        self.r["party_hp"] = party_health((a, b))
                        hp = self.r["party_hp"]["status"]
                    elif self.game == "genshin" and self.r.get("steel_mode") == "macro":
                        from visual_processing.games.genshin_domain import party_health

                        self.r["party_hp"] = party_health(model.model, (a, b))
                        hp = self.r["party_hp"]["status"]
                    else:
                        hp = health(self.game, b.pixels)
                        if hp == "low" and health(self.game, a.pixels) != "low":
                            continue
                    self.r["health"] = hp
                    if hp == "low" and not healing:
                        state, action = "LOW", None
                if healing:
                    if state in ("WORLD", "DOOR") and healed and self.r["health"] == "full":
                        return "HEALED"
                    action = None
                if not action and state not in ("LOW", "FIGHT", "SOLO"):
                    misses += 1
                    if entered is not None:
                        # The challenge may already have started. No more blind menu actions.
                        if time.monotonic() - entered < 35:
                            continue
                        raise Review("practice_arena_unverified")
                    if misses < 3:
                        continue
                misses = 0
                self.serial += 1
                label = f"entry-{self.serial:03}"
                self.r.update(segment=label, scene=state, frame_id=b.frame_id)
                trace = Trace(
                    self.folder / label, self.game, source="local", version=self.r["version"]
                )
                trace.record(a)
                trace.record(b)
                trace.append(
                    "practice",
                    scene=state,
                    hp=self.r.get("health"),
                    healing=healing,
                    stage=self.r.get("stage"),
                    entry=self.r.get("tacet_entry"),
                )
                self.save()
                if not healing and state in ("LOW", "FIGHT", "SOLO"):
                    return state
                if state == "FREE_RETRY" and not (attempts["CHEST"] or attempts["STRANDED_FORM"]):
                    raise Review("practice_missing_unclaimed_origin")
                if action and attempts[state] < 2 and entered is None:
                    attempts[state] += 1
                    self.guard()
                    receipt = trace.send(ctrl, Command.for_frame(b, *action), "practice." + state)
                    if receipt.state != "SENT":
                        raise Review("practice_input_uncertain")
                    sent = receipt, b
                    self.sup.record("entry", state, action[0])
                    self.r["navigation"] = state
                    if named and state in ("TRAVEL", "TACET"):
                        self.r["tacet_entry"] = "前往" if state == "TRAVEL" else "直接挑战"
                        self.save()
                    if state in ("TEAM", "GALLERY", "FREE_RETRY"):
                        entered = time.monotonic()
                    time.sleep(1.25 if state != "GUIDE" else 1.7)
                elif entered is None and assists < 20:
                    assists += 1
                    healed = self.assist(cam, ctrl, b, trace, state, healing)
                    time.sleep(0.85)
                else:
                    raise Review("practice_navigation_limit")
        raise Review("practice_navigation_timeout")

    def wuthering(self):
        from apps.field_live import LivePort
        from apps.sweep_routes import login

        port = LivePort(self.game, self.folder, self.guard)
        port.supervisor, port.advisor = self.sup, self.sup.advisor
        if port.owner != self.owner:
            raise Review("wrong_instance")
        combo = demonstrated(HUMAN["tacet"])
        port.practice = True
        arrival = login(port, self.guard)
        self.r["arrival"] = arrival or "WORLD"
        if arrival in ("PRACTICE_DEFEAT", "PRACTICE_REVIVE") or self.r.get("restore_first"):
            self.recover_wu(port, "restore_first")
        count = self.r.get("rounds", 1)
        self.r["clears"] = []
        for index in range(count):
            if index:
                time.sleep(2)
            self.r["round"] = index + 1
            self.sup.context["intent"] = practice_goal(self.game, self.r)
            self.run_wu_round(port, combo, index)
            self.save()
        if self.r.get("seek_goal"):
            return self.find_wu_reward(port)
        return "CLEAR"

    def find_wu_reward(self, port):
        from apps.field_route import traverse
        from apps.wuthering.tacet_daily import Claim, leave_practice

        if (
            self.r["budget"]
            or self.r.get("spent") != 0
            or self.r["pending"]
            or len(self.r["clears"]) != 1
            or self.r.get("target_choice") != self.r["tacet_field"]
        ):
            raise Review("unverified_practice_clear")
        self.stage("C4.seek")
        self.sup.context.update(
            intent="零波片练习，通关后只接近宝箱，看到 F 领取奖励后交回 IN_RANGE。禁止 F、领取或支付。"
        )
        start = time.monotonic()
        # Only borrow the movement reader. Never enter the CLAIM transaction.
        claim = Claim(port.model, None, 1)
        locate = claim.seek

        def move(im, i):
            step = locate(im, i)
            if step and step not in (
                ("IN_RANGE", None),
                ("CHEST", "field_left"),
                ("CHEST", "field_right"),
                ("CHEST", "field_walk"),
            ):
                raise Review("practice_not_movement")
            return step

        move.quick = claim.quick
        frame = traverse(
            self.p,
            self.owner,
            port.model,
            [("CHEST", None)] * 15,
            self.folder / "seek",
            decide=move,
            supervisor=self.sup,
            guard=self.guard,
        )
        self.r.update(
            reward_found=True,
            seek_s=round(time.monotonic() - start, 2),
            reward_frame=dict(session_id=frame.session_id, frame_id=frame.frame_id),
        )
        self.stage("C6.free")
        leave_practice(port, self.sup, self.guard)
        self.r["left_arena"] = True
        return "CLEAR_EXIT"

    def run_wu_round(self, port, combo, index):
        from apps.wuthering.reflex import TACET_LIMIT, rescue
        from apps.wuthering.tacet import DEFAULT_MODE

        prefix = "" if index == 0 else f"round-{index + 1}-"
        for attempt in range(2):
            state = self.navigate(port.model)
            if state == "FIGHT":
                self.stage("combat")
                start = time.monotonic()
                name = f"{prefix}fight-{attempt}"
                try:
                    if rescue(
                        self.p,
                        self.owner,
                        port.model,
                        combo,
                        self.folder / name,
                        limit=TACET_LIMIT,
                        guard=self.guard,
                        supervisor=self.sup,
                        tacet_mode=self.r.get("tacet_mode", DEFAULT_MODE),
                    ):
                        self.r["clears"].append(
                            dict(folder=name, combat_s=round(time.monotonic() - start, 2))
                        )
                        return
                    raise Review("practice_clear_unconfirmed")
                except LaunchError as exc:
                    if exc.code != "REVIVE_REQUIRED":
                        raise
            if attempt:
                raise Review("practice_revive_limit")
            self.recover_wu(port, prefix + "revive")

    def recover_wu(self, port, name):
        from apps.wuthering.revive import restore

        self.stage("revive")
        self.sup.context["intent"] = (
            "本轮免费练习，全队先到中枢信标免费复苏。副本内请退出，不拿奖励，"
            "不使用道具。世界地图选可恢复的中枢信标并传送，看到抵达后 rejoin PARTY_RESTORED，"
            "由本地逐位切人核满血。"
        )
        restore(self.p, self.owner, port.model, self.folder / name, self.sup, self.guard, None)
        self.sup.context["intent"] = practice_goal(self.game, self.r)
        self.r["restored"] = True

    def genshin(self):
        from apps.genshin.live_daily import Session

        s = Session(self.p, self.owner, self.folder, self.sup, self.r, self.guard, self.save)
        s.login()
        self.r["clears"] = []
        for i in range(self.r.get("rounds", 1)):
            self.r.update(
                round=i + 1,
                combat_s=None,
                stop=None,
                reward_found=False,
                seek_s=None,
                tree_moves=0,
                tree_scans=0,
                pullbacks=0,
                setup_s=None,
            )
            self.sup.context["intent"] = practice_goal(self.game, self.r)
            self.run_steel_round(s)
            if (
                self.r["stop"] != "returned_without_claim"
                or not self.r["combat_s"]
                or self.r.get("pending")
            ):
                raise Review("unverified_steel_exit")
            result = dict(round=i + 1, combat_s=self.r["combat_s"], exit=self.r["segment"])
            if self.r.get("steel_mode") == "macro":
                result.update(
                    before_entry=self.r["pre_entry"][-1], before_start=self.r.get("opener_hp")
                )
            if self.r.get("track_tree"):
                result.update(
                    {
                        k: self.r[k]
                        for k in (
                            "reward_found",
                            "seek_s",
                            "tree_moves",
                            "tree_scans",
                            "pullbacks",
                            "setup_s",
                        )
                    }
                )
            self.r["clears"].append(result)
            self.save()
        return "CLEAR_EXIT"

    def run_steel_round(self, s):
        from apps.genshin.daily import HEAL, PREVENTIVE_HEAL
        from apps.genshin.vision_policy import COMBAT
        from scripts.genshin_practice import trial

        macro = self.r.get("steel_mode") == "macro"
        for attempt in range(2):
            down = False
            if self.navigate(s) == "SOLO":
                self.stage("combat")
                try:
                    with (
                        FrameCapture(
                            self.p,
                            reference_1080=True,
                            shared=True,
                            realtime=macro,
                            fps=COMBAT.fps if macro else 4,
                        ) as cam,
                        InputController(self.p, allow_elevation=True) as ctrl,
                        focus_scope(s, ctrl),
                    ):
                        trial(s, cam, ctrl, seek=bool(self.r.get("track_tree")))
                    return
                except Review as exc:
                    if str(exc) not in ("practice_down", "practice_low_hp"):
                        raise
                    down = str(exc) == "practice_down"
            self.stage("revive")
            healed = s.step(
                "revive", ["HEALED"], {"goal": GOAL + (HEAL if down else PREVENTIVE_HEAL)}
            )
            if healed.get("scene") != "HEALED":
                raise Review("practice_heal_unconfirmed")
            self.r["restored"] = True
            if down or attempt:
                raise Review("practice_recovered_stop")

    def verify_gallery_return(self, port, target, *, recovery=True):
        from apps.nte.city import CITY_AFTER, advance, check_party, locate_gallery
        from visual_processing.games.nte_city import gallery_vi

        s = port.s
        s.guard = self.guard
        self.stage("heal")
        check_party(port, s.gate.last.scene, recovery=recovery)
        hp = self.r["party_hp"]
        if (
            hp["status"] not in ("full", "ok")
            or (recovery and hp["status"] != "full")
            or self.r.get("pending")
        ):
            raise Review("practice_heal_unconfirmed")
        self.r.update(restored=bool(self.r.get("heal_after")), health=hp["status"])
        self.stage("plan")
        scene = advance(
            port, "check_guide", "nte_guide", *CITY_AFTER["check_guide"], "TASKS_EARNED"
        )
        scene = locate_gallery(port, scene, target, returning=True)
        if scene != "GALLERY" or not port.consensus(gallery_vi):
            raise Review("practice_unverified_book")
        balance = port.balance(scene)
        if type(balance) is not int or not 0 <= balance <= 360:
            raise Review("practice_unverified_energy")
        self.r.update(balance=balance, verified_level="VI", spent=0)
        return scene

    def gallery_cycles(self, port, target):
        from dataclasses import replace
        from apps.nte.battle import fight
        from apps.nte.city import check_party
        from visual_processing.games.nte_city import party_health

        r, s = self.r, port.s
        if (
            not r.get("gallery_practice")
            or r.get("budget") != 0
            or r.get("pending")
            or r.get("mode") != "practice"
            or r.get("spent") != 0
            or (
                r["rounds"] not in (2, 3)
                and not (
                    r["rounds"] == 1
                    and r.get("track_souvenir")
                    and r.get("payment_allowed") is False
                )
            )
        ):
            raise Review("gallery_practice_scope")
        # This instance can only leave an unclaimed souvenir. Daily sessions still
        # require the PAY screen and a reconciled receipt to advance.
        loc = s.gate.locator
        views = loc.config.views.copy()
        views["seek.LOOT"] = replace(
            views["seek.LOOT"],
            edges={dest: dest for dest in ("world.WORLD", "entry.DOOR", "seek.FREE_EXIT")},
        )
        loc.config = replace(loc.config, views=views)
        last_balance = None
        for n in range(1, r["rounds"] + 1):
            self.guard()
            r.update(round=n, scene=s.gate.last.scene, action="check_party", gallery_step="book")
            self.sup.context.update(round=n, rounds=r["rounds"])
            hp = party_health(s.pair)
            prior = r["clears"][-1] if r["clears"] else {}
            low = hp["status"] == "low" or prior.get("health") == "low"
            top_up = (
                not r.get("track_souvenir")
                and n == r["rounds"]
                and hp["status"] == "ok"
                and not r.get("restored")
            )
            reason = "low" if low else "preventive" if top_up else hp["status"]
            self.verify_gallery_return(
                port, target, recovery=low or top_up or hp["status"] == "unknown"
            )
            if last_balance is not None and r["balance"] < last_balance:
                raise Review("practice_energy_changed")
            last_balance = r["balance"]
            r["events"].append(
                dict(
                    round=n,
                    before=hp,
                    trigger=reason,
                    after=r["party_hp"],
                    balance=last_balance,
                    book=r.get("trace_point"),
                )
            )
            r.update(gallery_step="arena", scene="GALLERY", action="enter")
            self.stage("entry")
            s.submit("enter", (776, 493))
            scene = s.observe(
                12 if last_balance < 40 else 90, expected=("FIGHT", "FREE_ENTRY"), opening=True
            )
            if scene == "FREE_ENTRY":
                if last_balance >= 40 or r["budget"] != 0 or r.get("pending"):
                    raise Review("practice_entry_scope_changed")
                r.update(scene=scene, action="free_enter")
                self.save()
                s.submit("free_enter", (570, 350))
                scene = s.observe(90, expected=("FIGHT",), opening=True)
            r.update(scene=scene, action="fight")
            self.stage("combat")

            def progress(scene):
                r.update(
                    scene=scene, action="navigate" if scene == "VICTORY" else "stop_at_souvenir"
                )
                self.stage("seek")

            scene = fight(
                s,
                scene,
                HUMAN["gallery"].stage,
                HUMAN["gallery"].difficulty,
                on_scene=progress,
                stop_at_souvenir=True,
            )
            if (
                scene != "LOOT"
                or s.gate.last.scene != "LOOT"
                or s.gate.last.facts.get("interaction_prompt") is not True
                or r.get("pending")
            ):
                raise Review("practice_souvenir_missing")
            health = r["party_hp"]
            result = dict(
                round=n,
                health=health["status"],
                slots=health["slots"],
                frames=health["frames"],
                souvenir=r.get("trace_point"),
            )
            r.update(scene="LOOT", action="practice_exit", health=health["status"])
            self.stage("leave")
            s.submit("practice_exit", "escape")
            scene = s.observe(4, expected=("WORLD", "DOOR", "FREE_EXIT"))
            if scene == "FREE_EXIT":
                from visual_processing.games.nte_city import free_exit_prompt

                if (
                    r.get("pending")
                    or r.get("budget") != 0
                    or not r.get("gallery_practice")
                    or not port.consensus(free_exit_prompt)
                ):
                    raise Review("practice_unverified_exit_prompt")
                result["exit_prompt"] = r.get("trace_point")
                r.update(scene=scene, action="confirm_practice_exit")
                self.save()
                s.submit("confirm_practice_exit", (579, 356))
                from .nte.live import observe_return

                scene = observe_return(s, 18, ("WORLD", "DOOR"))
            if scene not in ("WORLD", "DOOR") or r.get("pending"):
                raise Review("practice_unverified_exit")
            result.update(exit=scene, returned=r.get("trace_point"))
            r["clears"].append(result)
            r.update(scene=scene, action="exited")
            self.save()
        if r["clears"][-1]["health"] == "low" or party_health(s.pair)["status"] == "low":
            self.stage("heal")
            check_party(port, scene, recovery=True)
            r.update(health=r["party_hp"]["status"], restored=True)
        return "CLEAR_EXIT"

    def nte(self):
        from apps.nte.agent import Login
        from apps.nte.live import Live
        from apps.nte.session import Session
        from apps.nte.lineup import reviewed_portraits, bind_gallery_hud
        from apps.nte.battle import fight
        from visual_processing.processor import VisualProcessor
        from visual_processing.games.nte_growth import GrowthVision

        root = DATASET / "nte"
        v = GrowthVision(root)
        v.city = True
        v.portraits = reviewed_portraits(v, root, "1.6.8")
        bind_gallery_hud([v], root)
        vp = VisualProcessor()
        adapter = vp.prepare("nte")
        adapter.model.city = True
        cycles = self.r.get("gallery_practice")
        if self.r.get("nte_restore") or cycles:
            from apps.growth import read
            from dataset_paths import PROJECT
            from scripts.nte_daily import game_day

            previous = read(PROJECT / "state" / "nte" / "latest.json")
            target = previous.get("target") or {}
            if (
                previous.get("pending")
                or previous.get("day") != game_day()
                or previous.get("gallery_step") != "done"
                or not target.get("book_verified")
                or target.get("location") != HUMAN["gallery"].stage
                or not target.get("name")
            ):
                raise Review("practice_missing_settled_target")
            self.sup.context["practice_goal"] = (
                "只检查四人血量，必要时使用电话亭免费恢复，回原目标雕塑展馆 VI "
                "入口即结束。禁止进本、领奖、消耗体力或使用道具。"
            )
            if cycles:
                self.sup.context["practice_goal"] = (
                    "零体力练习，LA 经指南进雕塑展馆 VI，通关后找到纪念品即退出。"
                    "必要时协助确认放弃本场奖励、传送电话亭免费恢复全队。不领取、不补体力、不用道具。"
                )
                for model in (v, adapter.model, adapter.arena):
                    model.gallery_practice = True
                    model.city, model.portraits = True, v.portraits
                if not v.portraits or not bind_gallery_hud([v, adapter.model, adapter.arena], root):
                    raise Review("practice_missing_gallery_hud")
            self.sup.context["intent"] = self.sup.context["practice_goal"]
            self.r["target"] = target
        owner = (*self.owner, self.w.monitor, self.w.display_key)
        v.coin_combo = demonstrated(HUMAN["gallery"])
        with (
            FrameCapture(self.p, reference_1080=True, shared=True, fps=20, realtime=True) as cam,
            InputController(self.p, allow_elevation=True) as ctrl,
        ):
            s = Session(cam, ctrl, v, owner, self.folder / "login", processor=vp, state=self.r)
            s.supervisor = self.sup

            def report(**fields):
                self.r.update(fields)
                if self.r.get("nte_restore") or cycles:
                    self.save()

            port = Live(s, report)
            if port.login(Login()) != "ready":
                raise Review("practice_login_retry")
            if cycles:
                return self.gallery_cycles(port, target)
            if self.r.get("nte_restore"):
                return self.verify_gallery_return(port, target)
        for attempt in range(2):
            if self.navigate(v) == "FIGHT":
                self.stage("combat")
                with (
                    FrameCapture(
                        self.p, reference_1080=True, shared=True, fps=20, realtime=True
                    ) as cam,
                    InputController(self.p, allow_elevation=True) as ctrl,
                ):
                    s = Session(cam, ctrl, v, owner, self.folder / f"fight-{attempt}", state=self.r)
                    s.guard, s.supervisor, s.use_demonstrations = self.guard, self.sup, True
                    scene = s.observe(15, expected=("FIGHT",), opening=True)
                    scene = fight(s, scene, "雕塑展馆", "VI", combat_only=True)
                    if scene in ("VICTORY", "LOOT"):
                        return scene
                    if scene != "DEFEAT":
                        raise Review("practice_unverified_" + str(scene))
            if attempt or self.navigate(v, healing=True) != "HEALED":
                raise Review("practice_heal_unconfirmed")
            self.r["restored"] = True
