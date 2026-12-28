"""NTE city side tasks. Enter after target verification, before the pass."""

from visual_processing.games.nte_city import field, for_image, income_total, revenue
from ext_intf import LaunchError

from .agent import require

# Action constraints are independent of what a recorded attempt happened to show.
CITY_AFTER = {
    "check_guide": ("INDEX", "DAILY_DONE", "LOGIN_TASK", "DAILY20", "CITY_POINTS"),
    "cafe": ("CAFE",),
    "income_ack": ("INCOME_PAID",),
    "bond": ("BOND",),
    "enter": ("FIGHT",),
    "navigate": ("VICTORY", "LOOT"),
    "claim_80": ("GALLERY_REWARD",),
    "claim_40": ("GALLERY_REWARD",),
    "pass_tasks": ("TASKS_FINAL", "PASS_DONE"),
    "free_levels": ("PASS_RECEIPT", "PASS"),
}


def pair(port, read):
    return port.consensus(read)


def settled_income(port):
    """The shop counter animates on open. Refresh before any withdrawal intent."""
    for attempt in range(4):
        try:
            value = pair(port, revenue)
            if (
                value
                and pair(port, lambda im: field(for_image(im), (150, 459, 209, 479))) == "提取收益"
            ):
                return value
        except LaunchError as exc:
            if exc.code != "CONFLICTING_FRAMES":
                raise
        if attempt < 3:
            import time

            time.sleep(0.45)
            require(port.s.observe(6, expected=("CAFE",)) == "CAFE", "CAFE_PAGE")
    raise LaunchError("NO_INCOME", "未核实稳定的待提取收益")


def advance(port, action, move, *after):
    s = port.s
    port.report(action=action, city_phase=action)
    s.submit(action, move)
    return s.observe(90 if action == "inspect_gallery" else 6, expected=after)


def city_memory(previous, account, day, package):
    """Reuse the gift identity, never yesterday's inventory or task receipt."""
    if previous.get("account") != account or previous.get("game") != "nte":
        return {}
    if previous.get("day") == day:
        from .gallery import can_return_to_book

        # A closed client can only restart the first, entirely unpaid fight.
        # Re-read the guide and party, retaining the confirmed city receipts.
        require(
            not previous.get("pending")
            and not previous.get("spent")
            and (
                not previous.get("gallery_step")
                or (
                    previous.get("node") == "combat"
                    and can_return_to_book(previous)
                    and previous.get("package") == package
                )
            ),
            "RESUME_OR_REVIEW",
        )
    # Same-day receipts survive an update. Recheck gift identity on a changed
    # package without resetting the number already delivered.
    memory = {}
    confirmed = previous.get("present_result") or {}
    if (
        confirmed.get("name") == "妮夏"
        and confirmed.get("item") == "blue_bag"
        and (previous.get("present_review") or {}).get("choice") == "advance"
    ):
        memory["approved_present"] = {"name": "妮夏", "item": "blue_bag"}
    elif previous.get("approved_present"):
        memory["approved_present"] = previous["approved_present"]
    if previous.get("package") != package:
        memory.pop("approved_present", None)
    if previous.get("day") == day:
        for key in (
            "present_result",
            "present_count",
            "present_log",
            "income_confirmed",
            "income_received",
        ):
            if previous.get(key):
                memory[key] = previous[key]
    return memory


PRESENT_CAP = 3


def gift_count(state):
    # Old journals contained one receipt but no explicit per-day count.
    n = state.get("present_count", int(bool(state.get("present_result"))))
    require(type(n) is int and 0 <= n <= PRESENT_CAP, "BOND_UNVERIFIED")
    return n


def confirmed_present(old, now):
    return bool(
        old
        and now
        and old["name"] == now["name"]
        and old["item"] == now["item"]
        and all(old[k] - now[k] == 1 for k in ("stock", "left", "daily"))
        and min(now[k] for k in ("stock", "left", "daily")) >= 0
        and old["affinity"] != now["affinity"]
    )


def approve_present(port, candidate):
    s = port.s
    identity = {k: candidate[k] for k in ("name", "item")}
    if s.state.get("approved_present") == identity:
        return True
    if not s.supervisor or not s.supervisor.advisor:
        return False
    f = s.pair[-1]
    decision = s.supervisor.advisor.review(
        "nte",
        "world",
        "unknown",
        1,
        1,
        f,
        control={
            "episode": f.session_id,
            "state": "world.PRESENTS",
            "observed": "PRESENTS",
            "allowed": ["advance", "hold"],
            "targets": {"advance": ["PRESENTS"]},
            "detail": "首次赠礼复核。妮夏，库存第一行第三格蓝色包，笑脸偏好+400，普通赠礼次数可用，无无限标记，允许每天最多三件、每件核账后再送？若匹配选advance，scene=PRESENTS。禁止特殊礼物或批量。",
        },
    )
    port.report(present_review=decision)
    return bool(decision and decision["choice"] == "advance" and decision["scene"] == "PRESENTS")


def give_presents(port, scene, target):
    """Commit each receipt separately. A resumed send is always read-only first."""
    import time

    from visual_processing.games.nte_city import present

    s, report = port.s, port.report
    state = s.state
    while True:
        require(
            scene == "PRESENTS" and state.get("pending") in (None, "send_present"),
            "BOND_UNVERIFIED",
        )
        count = gift_count(state)
        if state.get("pending") == "send_present":
            old = state["present_before"]
            require(
                count < PRESENT_CAP
                and old["name"] == state.get("bond_target") == target.get("name"),
                "BOND_UNVERIFIED",
            )
            for _ in range(3):
                time.sleep(0.7)
                s.observe(6, expected=("PRESENTS",))
                try:
                    now = pair(port, lambda im: present(im, receipt=True))
                except LaunchError as exc:
                    if exc.code != "CONFLICTING_FRAMES":
                        raise
                    # Affinity animates. Repeat just the read within the current
                    # bounded verification loop, never the underlying gift.
                    report(present_resample=[f.frame_id for f in s.pair])
                    continue
                if confirmed_present(old, now):
                    proof = {
                        "before": old,
                        "after": now,
                        "frames": [f.frame_id for f in s.pair],
                        "session_id": s.pair[-1].session_id,
                    }
                    report(
                        present_result=now,
                        present_count=count + 1,
                        present_log=[*state.get("present_log", ()), proof],
                        approved_present={"name": now["name"], "item": now["item"]},
                        pending=None,
                    )
                    break
            require(not state.get("pending"), "BOND_UNVERIFIED")
            continue
        if count >= PRESENT_CAP:
            return scene
        candidate = pair(port, present)
        if (
            not candidate
            or candidate["name"] != state.get("bond_target")
            or candidate["name"] != target.get("name")
        ):
            report(present_skip="full_or_unavailable")
            return scene
        if not approve_present(port, candidate):
            report(present_skip="not_approved")
            return scene
        require(
            s.observe(6, expected=("PRESENTS",)) == "PRESENTS" and pair(port, present) == candidate,
            "BOND_UNVERIFIED",
        )
        report(pending="send_present", present_before=candidate)
        scene = advance(port, "send_present", (628, 426), "PRESENTS")


def missing_source(port, target):
    """Collect a route hint once, without offering a fallback from an unrelated screen."""
    from .strategy import request_plan, shortlist

    s = port.s
    advisor = getattr(getattr(s, "supervisor", None), "advisor", None)
    if not advisor or not s.pair or s.state.get("pending"):
        return
    payload = dict(
        day=s.state.get("day"),
        version=s.state.get("package"),
        snapshot=target,
        candidate={},
        farm=shortlist(target, {}),
    )
    answer = request_plan(advisor, payload, s.pair[-1], None, port.report)
    port.report(planning=advisor.records[-1], calibration_needed=True)
    require(not answer or answer["choice"] != "stop", "PLAN_STOPPED")


def check_party(port, scene, *, recovery=False):
    """Do not leave the world for another fight with a red or empty party slot."""
    from visual_processing.games.nte_city import party_health

    s = port.s
    require(scene in ("WORLD", "DOOR") and not s.state.get("pending"), "HEALTH_PENDING")
    hp = party_health(s.pair)
    port.report(party_hp=hp, active_hp=hp["active"])
    if hp["status"] == "full" or (not recovery and hp["status"] != "low"):
        return scene
    port.report(health_review="低血或血量未确认，前往电话亭免费恢复全队", heal_before=hp)
    scene = s.restore_party()
    after = party_health(s.pair)
    require(
        scene in ("WORLD", "DOOR")
        and after["status"] == "full"
        and after["session_id"] == hp.get("session_id")
        and after["frames"][0] > hp["frames"][-1],
        "HEAL_UNCONFIRMED",
    )
    port.report(
        party_hp=after, active_hp=after["active"], heal_after=after, health_review="全队血条已恢复"
    )
    return scene


def city_receipt(port, previous, reader):
    """Score is the receipt. The first task can slide out between those two frames."""
    s = port.s
    expected = ("CITY_POINTS", "DAILY20", "LOGIN_TASK", "DAILY_DONE")
    for attempt in range(4):
        pair = s.pair
        a, b = [reader(f.pixels)[0] for f in pair]
        if type(a) is int and a == b and previous < a <= 100:
            return a
        if attempt < 2:
            s.observe(6, expected=expected)
            continue
        if attempt == 2 and getattr(s, "supervisor", None):
            s.recover_stall(s.gate.last.scene, expected, ["city_points"])
            continue
        break
    raise LaunchError("CHECK_CITY_POINTS", "领取后尚未核实积分变化，不重发")


def prepare(port, continuing):
    s, report = port.s, port.report
    state = s.state
    port.plan_evidence = {}
    s.vision.city = s.processor.prepare("nte").model.city = True
    if continuing:
        target = state["target"]
        scene = s.observe(
            12 if state.get("city_phase") == "inspect_gallery" else 6,
            expected=(
                "GALLERY",
                "MAP",
                "PHONE",
                "TYCOON",
                "CAFE",
                "INCOME",
                "INCOME_PAID",
                "GIFT_RECEIPT",
                "BOND",
                "ROSTER",
                "PRESENTS",
                "WORLD",
                "DOOR",
                "TAPE",
                "UNKNOWN_TARGET",
                "RECOMMENDED",
                "CITY_POINTS",
                "INDEX",
                "LOGIN_TASK",
                "DAILY20",
            ),
        )
    else:
        target = port.snapshot()
        require(target.get("name"), "CHECK_TARGET")
        report(node="world", target=target, city_phase="phone")
        scene = port.go("city_phone", "escape", "PHONE")
    if state.get("pending") == "city_points":
        from visual_processing.games.nte_city import points

        require(
            scene in ("CITY_POINTS", "DAILY20", "LOGIN_TASK", "DAILY_DONE"), "CHECK_CITY_POINTS"
        )
        updated = city_receipt(port, state["previous_activity"], points)
        report(pending=None, activity=updated)
        scene = s.observe(6, expected=("CITY_POINTS", "DAILY20", "LOGIN_TASK", "DAILY_DONE"))
    if not state.get("income_confirmed"):
        if state.get("pending") != "collect_income":
            if scene == "PHONE":
                scene = advance(port, "tycoon", (833, 233), "TYCOON")
            if scene == "TYCOON":
                scene = advance(port, "cafe", (318, 323), *CITY_AFTER["cafe"])
            require(scene == "CAFE", "CAFE_PAGE")
            amount = settled_income(port)
            report(income_before=amount, pending="collect_income")
            scene = advance(port, "collect_income", (177, 469), "INCOME", "GIFT_RECEIPT", "CAFE")
        require(scene == "INCOME", "INCOME_UNVERIFIED")

        paid = pair(port, income_total)
        require(paid and paid >= state["income_before"], "INCOME_UNVERIFIED")
        report(income_confirmed=paid, pending=None)
    if scene == "INCOME":
        scene = advance(port, "income_ack", (480, 457), *CITY_AFTER["income_ack"])
    if scene == "INCOME_PAID":
        value = pair(port, lambda im: field(for_image(im), (469, 307, 506, 321)))
        require(value == str(state["income_confirmed"]), "INCOME_UNVERIFIED")
        report(income_received=int(value))
        scene = advance(port, "income_close", (479, 477), "CAFE")
    if scene == "CAFE":
        scene = advance(port, "leave_cafe", "escape", "TYCOON", "PHONE")
    if scene == "TYCOON":
        scene = advance(port, "leave_tycoon", "escape", "PHONE")
    if scene == "PHONE" and gift_count(state) < PRESENT_CAP:
        scene = advance(port, "bond", (776, 382), *CITY_AFTER["bond"])
    if (
        scene == "BOND"
        and pair(port, lambda im: field(for_image(im), (496, 77, 583, 122))) != target["name"]
    ):
        scene = advance(port, "bond_roster", (914, 490), "ROSTER")
    if scene == "ROSTER":
        # Portrait position is only a navigation hint. Read the selected name again before giving access to gifts.
        slot = {"妮夏": (62, 262)}.get(target.get("name"))
        if slot:
            scene = advance(port, "choose_friend", slot, "BOND", "ROSTER")
    if scene in ("BOND", "ROSTER"):
        box = (496, 77, 583, 122) if scene == "BOND" else (562, 78, 680, 121)
        name = pair(port, lambda im: field(for_image(im), box))
        if name and name == target.get("name"):
            report(bond_target=name)
            scene = advance(port, "presents", (770 if scene == "BOND" else 835, 57), "PRESENTS")
    if (
        scene == "PRESENTS"
        and state.get("city_phase") == "presents"
        and not state.get("pending")
        and pair(port, lambda im: field(for_image(im), (496, 77, 583, 122)))
        == target.get("name")
        == "妮夏"
    ):
        scene = advance(port, "preview_present", (660, 267), "PRESENTS")
    if state.get("pending") == "send_present" or (
        scene == "PRESENTS" and state.get("city_phase") in ("preview_present", "send_present")
    ):
        scene = give_presents(port, scene, target)
    if scene in ("BOND", "ROSTER") and not state.get("present_result"):
        report(present_skip="target_not_confirmed")
    if scene == "ROSTER":
        scene = advance(port, "close_roster", "escape", "BOND", "PHONE")
    if scene == "PRESENTS":
        scene = advance(port, "leave_bond", "escape", "PHONE", "WORLD", "BOND")
    if scene == "BOND":
        scene = advance(port, "back_to_phone", "escape", "PHONE", "WORLD")
    if scene == "PHONE":
        scene = advance(port, "city_done", "escape", "WORLD", "DOOR")
    if scene in ("WORLD", "DOOR"):
        scene = check_party(port, scene)
        scene = advance(
            port,
            "check_guide",
            "nte_guide",
            *CITY_AFTER["check_guide"],
        )
    if scene == "CITY_POINTS":
        from visual_processing.games.nte_city import points

        for _ in range(4):
            score, title, progress, btn = pair(port, points)
            report(activity=score, first_task=title)
            if btn != "领取" or score is None or progress != "1/1":
                break
            require(not state.get("pending"), "CHECK_CITY_POINTS")
            report(pending="city_points", previous_activity=score)
            scene = advance(port, "city_points", (229, 414), "CITY_POINTS", "DAILY20", "LOGIN_TASK")
            updated = city_receipt(port, score, points)
            report(pending=None, activity=updated)
            scene = s.observe(6, expected=("CITY_POINTS", "DAILY20", "LOGIN_TASK", "DAILY_DONE"))
            if scene != "CITY_POINTS":
                break
    if scene == "DAILY_DONE":
        report(activity=100, boxes=5)
    return locate_gallery(port, scene, target)


def locate_gallery(port, scene, target, *, returning=False):
    """Reuse only the guide/target route after healing. No daily claims or new plan."""
    s, report = port.s, port.report
    if scene in ("DAILY20", "INDEX", "LOGIN_TASK", "CITY_POINTS", "DAILY_DONE", "TASKS_EARNED"):
        checked = port.read_target()
        require(checked.get("name") == target.get("name"), "TARGET_CHANGED")
        scene = s.gate.last.scene
    if (
        scene == "UNKNOWN_TARGET"
        and pair(port, lambda im: field(for_image(im), (379, 392, 446, 419))) == "空幕推荐"
    ):
        scene = advance(port, "cassette_recommendation", (706, 399), "TAPE", "RECOMMENDED")
    if scene == "RECOMMENDED" and target.get("name"):
        from visual_processing.games.nte_city import recommended_tape
        from .strategy import GALLERY, TAPES

        recommendation = pair(port, recommended_tape)
        if not (
            recommendation
            and recommendation[0] in TAPES[GALLERY]
            and recommendation[1] == GALLERY[0]
        ):
            hint = dict(target, verified=False)
            if recommendation:
                hint.update(set=recommendation[0], location=recommendation[1])
            missing_source(port, hint)
            raise LaunchError("SOURCE_UNVERIFIED", "新卡带来源尚未核实")
        if returning:
            require(
                (target.get("set"), target.get("location")) == tuple(recommendation),
                "TARGET_CHANGED",
            )
        else:
            target = dict(target, set=recommendation[0], location=recommendation[1], verified=True)
            report(target=target)
        scene = advance(port, "inspect_gallery", (579, 431), "MAP", "GALLERY")
    if not (scene == "GALLERY" and target.get("location") == "雕塑展馆"):
        missing_source(port, target)
        raise LaunchError("SOURCE_UNVERIFIED", "需核实当前关卡")
    if returning:
        return scene
    from apps.terra import decision_window

    f = s.pair[-1]
    port.plan_evidence = {"frame": f, "frames": decision_window(f)}
    return dict(
        target,
        book_verified=True,
        preference="推荐卡带副本优先",
        energy=port.balance("GALLERY"),
    )
