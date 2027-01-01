"""Read-only local ZZZ task controllers. No capture, input binding, or live receipts."""

import json
from dataclasses import dataclass

from apps.action_retry import ActionRetry
from apps.node_control import Workflow
from ext_intf.launch import LaunchError
from visual_processing.games.zzz_patrol import Disc
from visual_processing.levels.zzz import ROLES, VERSION

from .agent import Policy as DailyPolicy
from .build import SUNBRINGER, assess
from .disc_sweep import BUTTONS, COST, verify_power
from .patrol import patrol_combo, same_detail
from .simulator import Policy as MaterialPolicy


@dataclass(frozen=True)
class Proposal:
    intent: str
    operation: str
    point: tuple | None = None

    @property
    def box(self):
        if self.point is None:
            return None
        x, y = self.point
        return [x - 4, y - 4, x + 4, y + 4]


def policy(base, model):
    from visual_processing.weights import MODELS

    custom = base / model / "policy.json"
    path = (
        custom
        if custom.is_file()
        else MODELS / "zzz" / {"model-v1": "daily.json", "model-simulator-v3": "team.json"}[model]
    )
    data = json.loads(path.read_text(encoding="utf8"))
    if data["version"] != VERSION:
        raise ValueError("unsupported policy version")
    return data


class Daily:
    def __init__(self, base):
        self.agent = DailyPolicy(policy(base, "model-v1")["rules"])
        self.done = False
        self.claimed = False
        self.awaiting_tab = False
        self.interactions = {}
        self.counter = None
        self.feedback = None
        self.login_retry = self.login_offer = None
        self.login_prompt = None
        self.shortcut_at = None
        self.cafe_clicks = self.cafe_at = 0

    def resolve_shortcut(self, o):
        """Bind a world F to the last acknowledged free blind-box shortcut only."""
        if (
            self.shortcut_at is None
            or self.agent.last != "DAILY_200"
            or self.agent.expected != {"BOX_COUNTER"}
            or o.scene != "WORLD"
            or o.facts.get("interact_ready") is not True
            or o.issues
            or o.confidence.scene != "high"
            or o.confidence.reasons
            or not 1_500_000_000 <= o.frame.captured_ns - self.shortcut_at <= 60_000_000_000
        ):
            return
        # Preserve the VP reading in the log. The next shop screen still has
        # to pass its own checks. F is the only new input this permits.
        o.scene = "BOX_COUNTER"
        o.facts.update(source_scene="WORLD", counter_ready=True)
        o.confidence.fields["counter_ready"] = "high"

    def same_prompt(self, o):
        return (
            self.login_retry is not None
            and self.login_retry.action == o.scene
            and self.login_prompt == o.facts.get("login_prompt")
        )

    def late_monthly(self):
        return self.awaiting_tab and self.agent.accepts("MONTHLY")

    def world_return(self, scene):
        if scene in {
            "STORE_COUNTER",
            "CAFE_COUNTER",
            "BOX_COUNTER",
        } and self.agent.last in {None, "READY", "MONTHLY"}:
            return self.agent.accepts("WORLD")
        return (self.agent.last, scene) in {
            ("COFFEE_REWARD", "CAFE_COUNTER"),
            ("SOLD", "BOX_COUNTER"),
            ("OPENED", "STORE_COUNTER"),
        } and self.agent.accepts("WORLD")

    def propose(self, o):
        self.feedback = None
        if o.scene in {"ENTRY", "READY"}:
            prompt = o.facts.get("login_prompt")
            if self.same_prompt(o):
                if not prompt:
                    return None
                result = self.login_retry.confirmed_pair(o.frame.captured_ns)
                if result != "wait":
                    self.feedback = self.login_retry.evidence()
                if result != "retry":
                    return None
                # Retry only the validated, previously accepted navigation.
                return self.login_offer
            if self.login_retry and self.login_retry.action == o.scene:
                if (self.login_prompt, prompt) != ("点击登录", "点击进入游戏"):
                    return None
        if o.scene == self.agent.last == "CAFE_DIALOG" and o.facts.get("cafe_continue") is True:
            if 0 < self.cafe_clicks < 3 and o.frame.captured_ns - self.cafe_at >= 900_000_000:
                return self.cafe_offer
            return None
        if o.facts.get("counter_ready") is False:
            return None
        if self.world_return(o.scene):
            return Proposal("open_daily", "f2")
        if o.scene == self.agent.last and o.scene in self.interactions:
            count, _ = self.interactions[o.scene]
            rule = self.agent.rules[o.scene]
            # One extra F only after reacquiring the SAME bright, interactive
            # counter with a fresh pair. No clicks, purchases or claims.
            if (
                self.counter
                and self.counter.action == o.scene
                and o.facts.get("counter_ready") is True
                and rule["operation"] == "interact"
            ):
                # LocalAgent already verified adjacent frames and identical facts.
                result = self.counter.confirmed_pair(o.frame.captured_ns)
                if result != "wait":
                    self.feedback = self.counter.evidence()
                if count == 1 and result == "retry":
                    return Proposal(rule["intent"], "interact")
        if o.scene == "MONTHLY" and "WORLD" in self.agent.used and not self.late_monthly():
            return None
        if o.scene in {"F2_COMBAT", "F2_TARGETS"}:
            if self.awaiting_tab:
                return Proposal("select_daily_tab", "click_element", (986, 180))
            return None
        decision = self.agent.decide(o)
        if decision is None:
            return None
        if decision.operation == "finish":
            self.done = True
        return Proposal(
            decision.intent,
            decision.operation,
            tuple(decision.point) if decision.point else None,
        )

    def sent(self, o, action, at):
        if o.scene == "CAFE_DIALOG" and action.intent == "next_dialog":
            self.cafe_clicks += 1
            self.cafe_offer, self.cafe_at = action, at
        self.shortcut_at = at if o.scene == "DAILY_200" and action.intent == "go_lottery" else None
        if o.scene in {"ENTRY", "READY"}:
            if self.same_prompt(o):
                self.login_retry.sent(at)
                return
            self.login_retry = ActionRetry("zzz", o.scene, at)
            self.login_prompt = o.facts.get("login_prompt")
            self.login_offer = action
        else:
            self.login_retry = None
        if o.scene == "ENTRY" and o.facts.get("login_prompt") == "点击登录":
            # A login click can lead directly to READY, or back to the same
            # cabinet with a new enter-game prompt and the region still visible.
            self.agent.expected = {"ENTRY", "READY"}
            return
        if (
            o.scene in {"CAFE_COUNTER", "BOX_COUNTER", "STORE_COUNTER"}
            and action.operation == "interact"
        ):
            count, _ = self.interactions.get(o.scene, (0, None))
            if count:
                self.counter.sent(at)
            else:
                self.counter = ActionRetry("zzz", o.scene, at)
            self.interactions[o.scene] = (count + 1, at)
        else:
            self.counter = None
        if self.world_return(o.scene) and action.operation == "f2":
            from types import SimpleNamespace

            o = SimpleNamespace(scene="WORLD", facts={})
        self.awaiting_tab = o.scene == "WORLD"
        if o.scene in {"F2_COMBAT", "F2_TARGETS"}:
            return  # Same expected daily destinations, no second tab click.
        self.agent.advance(o)
        if o.scene == "DAILY_FULL":
            self.claimed = True


class Material:
    """One approved HIA preset. Match the party and enforce library delays."""

    def __init__(self, base):
        p = policy(base, "model-simulator-v3")
        self.agent = MaterialPolicy(p["rules"], p.get("opener", ()), p.get("team") is True)
        self.done = False
        self.gate = 0
        self.first = None
        self.rewards = None

    def propose(self, o):
        scene = o.scene
        a = self.agent
        now = o.frame.captured_ns
        if a.phase == "EXIT":
            self.done = bool(self.rewards) and scene in ("EXP_4", "CHECK_POWER")
            return None
        if now < self.gate:
            return None
        if scene == "YIXUAN_TEAM" and a.phase == "YIXUAN_TEAM":
            slots = tuple(o.facts.get("party") or ())
            if not a.combo:
                a.bind(VERSION, slots)
            elif slots != a.combo.battle.slots:
                raise ValueError("changed HIA team during energy check")
        if scene in ROLES and (
            not a.combo or self.first is None or now - self.first < 1_250_000_000
        ):
            return None
        if scene == "MATERIAL_CLEAR" and not o.facts.get("materials"):
            return None
        if scene in ("EXP_4", "YIXUAN_TEAM") and o.facts.get("power_check") is not True:
            return None
        command = a.next_action(scene, o.facts.get("ultimate_ready"))
        if command:
            op, box = command
            point = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2) if box else None
            return Proposal(scene, op, point)
        return None

    def sent(self, o, action, at):
        self.agent.advance(o.scene, action.operation)
        if o.scene == "MATERIAL_CLEAR":
            self.rewards = o.facts["materials"]
        if o.scene in ROLES:
            self.gate = at + int(self.agent.delay * 1e9)


class Patrol:
    """One authorized budget. Each result, new item and mark needs its own evidence."""

    def __init__(self, budget):
        if type(budget) is not int or not COST <= budget <= 300:
            raise ValueError("explicit patrol budget required")
        self.budget = budget
        self.phase = "DONE"
        self.list_requested = None
        self.done = False
        self.runs = 0
        self.power = None
        self.slots = None
        self.index = 0
        self.item = None
        self.mark = None
        self.history = []
        self.verified = None
        self.rounds = []
        self.needs_review = False
        self.keep = False
        self.unreadable = []
        self.mark_waits = []
        self.card_closed = False
        self.rules = None
        self.lookup_enabled = False
        self.lookup_needed = None
        self.lookup_attempted = set()
        self.audit = []

    def wait_mark(self, old, new):
        # A delayed highlight is not a second opportunity to submit the mark.
        # A different item or the opposite mark goes straight to the veto.
        if not self.item or new.scene != "DISC_DETAIL":
            return False
        if not all(same_detail(self.item, Disc(**o.facts["disc"])) for o in (old, new)):
            return False
        if not self.mark_waits or old.frame.frame_id > self.mark_waits[-1]:
            self.mark_waits.append(new.frame.frame_id)
        return len(self.mark_waits) < 3

    def defer_unreadable(self, old, new):
        """Leave one identified, untouched item after three disjoint L3 pairs."""
        if (
            self.phase != "DETAIL"
            or not self.rounds
            or not self.slots
            or self.index >= len(self.slots)
            or self.item
            or self.mark
            or any(
                o.detail != "L3"
                or o.facts.get("attributes")
                or set(o.issues) != {"disc_attributes_unreadable"}
                for o in (old, new)
            )
        ):
            return None
        d = Disc(**new.facts["disc"])
        if d.mark != "new" or d.lines not in (3, 4):
            return None
        if (self.verified and not same_detail(self.verified[0], d)) or (
            self.unreadable and not same_detail(self.unreadable[0][0], d)
        ):
            raise ValueError("conflicting disc identity")
        if not self.unreadable or old.frame.frame_id > self.unreadable[-1][1]:
            self.unreadable.append((d, new.frame.frame_id))
        if len(self.unreadable) >= 3:
            self.needs_review = True
            self.audit.append(
                dict(
                    batch=self.runs,
                    index=self.index + 1,
                    series=d.series,
                    lines=d.lines,
                    fields={},
                    frame=new.frame.frame_id,
                    decision="review",
                    reason="unreadable",
                    mark_after=None,
                )
            )
            return Proposal("back_to_rewards", "escape")
        return None

    def inspect(self, drops):
        if (
            self.phase == "RESULT"
            and self.slots
            and self.slots == drops
            and self.index < len(drops)
        ):
            i = self.index
            return Proposal(
                f"inspect_{i}",
                "click_element",
                (1384 + 126 * (i % 4), 490 + 160 * (i // 4)),
            )
        return None

    def propose(self, o):
        f = o.facts
        scene = o.scene.removeprefix("DISC_")
        if scene == "TRAINING" and self.phase == "LIST" and self.list_requested is not None:
            # Only a stalled list navigation can take this once. This route
            # may open the stage, never start combat or select auto-battle.
            if (
                3_000_000_000 <= o.frame.captured_ns - self.list_requested <= 12_000_000_000
                and (f.get("training") or {}).get("target") == SUNBRINGER.target
                and f["training"].get("stage") == SUNBRINGER.stage
                and f.get("training_link")
                == {"kind": "disc", "stage": SUNBRINGER.stage, "cost": COST}
            ):
                return Proposal("DISC_TARGET_LINK", "click_element", (1476, 652))
            return None
        if scene == "CARD":
            # Only the verified post-FINISH card popup. Never follow the
            # neighbouring event link, dismiss a choice or acknowledge twice.
            if (
                o.scene == "DISC_CARD"
                and self.phase == "STAGE"
                and self.rounds
                and self.slots
                and self.index == len(self.slots)
                and not self.item
                and not self.card_closed
            ):
                return Proposal("ack_patrol_card", "click_element", (1125, 730))
            return None
        if scene != self.phase and not (self.phase == "TRANSFER" and scene == "STAGE"):
            return None
        if scene == "DONE":
            if f.get("engagement") != 400 or f.get("rewards_claimed") is not True:
                return None
            scene = "DAILY"
        if scene == "LIST":
            if f.get("cost") == COST and type(f.get("row_y")) is int:
                return Proposal("DISC_LIST", "click_element", (1462, f["row_y"]))
            return None
        if scene in ("STAGE", "TEAM", "RESULT"):
            if f.get("power_readback_only") and not (
                scene == "STAGE"
                and self.runs
                and self.rounds
                and self.power is not None
                and len(self.rounds) == self.runs
                and self.rounds[-1][1] == self.power
                and self.item is None
                and self.mark is None
                and (self.slots is None or self.index == len(self.slots))
            ):
                return None
            if f.get("cost") != COST or type(f.get("power")) is not int:
                return None
            if self.power is not None:
                verify_power(
                    self.power,
                    f["power"],
                    COST if scene == "RESULT" and self.slots is None else 0,
                )
            if scene == "STAGE" and self.runs:
                self.done = True
                return None
            if scene != "RESULT" and (f["power"] < COST or self.budget < COST):
                return None
        if scene == "CHARGED":
            combo = patrol_combo(SUNBRINGER, tuple(f["party"]), VERSION)
            return Proposal("opening_attack", combo.steps[0][1])
        if scene == "RESULT":
            slots = f.get("drops")
            if not slots or slots != list(range(len(slots))) or len(slots) >= 8:
                return None
            if self.slots is None:
                self.rounds.append((self.power, f["power"]))
                self.runs += 1
                self.budget -= COST
                self.slots = slots
                self.power = f["power"]
            if slots != self.slots:
                raise ValueError("changed drop list")
            if self.index < len(slots):
                return self.inspect(slots)
            # An unreadable *untouched* disc is deferred after an acknowledged
            # return to this same reward list. It cannot authorize a mark, but
            # it does not invalidate a separately confirmed energy receipt.
            if self.item is not None or self.mark is not None:
                return None
            resolved = not self.needs_review or "review" in self.history
            scene = "AGAIN" if resolved and min(f["power"], self.budget) >= COST else "FINISH"
        if scene == "DETAIL":
            d = Disc(**f["disc"])
            if self.unreadable:
                if not same_detail(self.unreadable[0][0], d):
                    raise ValueError("conflicting disc identity")
                self.unreadable.clear()
            if self.item:
                if (
                    not same_detail(self.item, Disc(d.series, d.lines, "new", d.fingerprint))
                    or d.mark != self.mark
                ):
                    raise ValueError("mark or disc identity mismatch")
                return Proposal("back_to_rewards", "escape")
            if d.mark != "new":
                raise ValueError("pre-existing mark")
            attrs = f.get("attributes", {})
            if not attrs:
                return None
            if self.verified is None:
                self.verified = (d, attrs, o.frame.frame_id)
                return None
            item, fields, number = self.verified
            if not same_detail(d, item) or attrs != fields:
                raise ValueError("conflicting disc details")
            if o.frame.frame_id < number + 2:
                return None
            choice, why = assess(SUNBRINGER, d, rules=self.rules, **attrs)
            if (
                self.lookup_enabled
                and self.phase == "DETAIL"
                and self.slots
                and self.index < len(self.slots)
                and d.series not in self.lookup_attempted
                and why in ("no_criteria", "missing_priority")
            ):
                from apps.gear_research import disc_offer

                self.lookup_needed = disc_offer(SUNBRINGER, d, attrs, self.rules)
                if self.lookup_needed:
                    self.lookup_attempted.add(d.series)
                    return None
            self.audit.append(
                dict(
                    batch=self.runs,
                    index=self.index + 1,
                    series=d.series,
                    lines=d.lines,
                    fields=attrs,
                    frame=o.frame.frame_id,
                    decision=choice,
                    reason=why,
                    mark_after=None,
                )
            )
            if choice == "review":
                self.keep = why in ("off_main_keep", "policy_hold", "variable_main_keep")
                self.needs_review |= not self.keep
                return Proposal("back_to_rewards", "escape")
            return Proposal(
                choice,
                "click_element",
                (656, 858) if choice == "discard" else (726, 858),
            )
        if scene in BUTTONS:
            return Proposal("DISC_" + scene, "click_element", BUTTONS[scene])
        return None

    def sent(self, o, action, at):
        intent = action.intent
        self.list_requested = at if intent == "DISC_TRAINING" else None
        if intent == "ack_patrol_card":
            self.card_closed = True
        elif intent.startswith("inspect_"):
            self.phase = "DETAIL"
            self.verified = None
            self.unreadable.clear()
        elif intent in ("discard", "lock"):
            self.item = Disc(**o.facts["disc"])
            self.mark = intent
            self.mark_waits.clear()
        elif intent == "back_to_rewards":
            if self.audit and self.mark:
                latest = self.audit[-1]
                if (
                    latest["batch"] == self.runs
                    and latest["index"] == self.index + 1
                    and latest["decision"] == self.mark
                    and latest.get("mark_after") is None
                ):
                    latest.update(mark_after=self.mark, receipt_frame=o.frame.frame_id)
            self.history.append(self.mark or ("keep" if self.keep else "review"))
            self.keep = False
            self.item = self.mark = self.verified = None
            self.index += 1
            self.phase = "RESULT"
        else:
            if intent in {"DISC_TEAM", "DISC_STAGE", "DISC_AGAIN", "DISC_FINISH"}:
                self.power = o.facts["power"]
            if intent == "DISC_AGAIN":
                self.index = 0
                self.slots = None
            self.phase = {
                "DISC_DAILY": "TRAINING",
                "DISC_TRAINING": "LIST",
                "DISC_LIST": "TRANSFER",
                "DISC_TARGET_LINK": "TRANSFER",
                "DISC_TRANSFER": "STAGE",
                "DISC_STAGE": "TEAM",
                "DISC_TEAM": "CHARGED",
                "opening_attack": "RESULT",
                "DISC_AGAIN": "CHARGED",
                "DISC_FINISH": "STAGE",
            }[intent]


class LocalAgent:
    """Evaluate a pair of fresh frames. Only a matching receipt advances a proposal."""

    def __init__(self, base, route="daily", *, budget=None):
        self.workflow = Workflow("zzz")
        self.workflow.signal({"daily": "daily", "material": "materials", "disc": "patrol"}[route])
        self.route = route
        self.controller = {
            "daily": lambda: Daily(base),
            "material": lambda: Material(base),
            "disc": lambda: Patrol(budget),
        }[route]()
        self.previous = None
        self.offer = None
        self.reason = None

    def observe(self, o, location):
        self.offer = None
        if self.workflow.current != self.route or self.reason:
            return None
        if location.status in ("external_review", "blocked"):
            self.reason = "external_review"
            return None
        if location.status == "stale":
            self.previous = None
            return None
        f = o.frame
        loc = self.workflow.locator
        if (
            f.window.game != "zzz"
            or loc.session != (f.origin, f.session_id)
            or (loc.frame_id, loc.at) != (f.frame_id, f.captured_ns)
            or (location.node is not None and location.node != loc.current)
        ):
            self.offer = self.previous = None
            raise ValueError("observation does not match the current locator")
        if (
            not location.node
            or location.status not in ("enter", "tick", "hold", "partial")
            or not (
                location.node.startswith(self.route + ".")
                or (self.route == "disc" and location.node == "daily.DONE")
            )
        ):
            self.previous = None
            return None
        if self.route == "material" and o.scene == ROLES[0] and self.controller.first is None:
            self.controller.first = o.frame.captured_ns
        old = self.previous
        self.previous = o
        if old is None:
            return None
        if old.issues or o.issues:
            # Partial evidence only permits read-only inspection or returning
            # without a mark. It never authorizes spending or a gear change.
            if (
                self.route == "disc"
                and location.node == "disc.detail"
                and location.status == "partial"
                and stable(old, o, "disc")
            ):
                try:
                    proposal = self.controller.defer_unreadable(old, o)
                except ValueError as exc:
                    self.reason = str(exc)
                    return None
                if proposal:
                    self.offer = (o, proposal)
                return proposal
            if (
                self.route == "disc"
                and location.node == "disc.result"
                and set(old.issues + o.issues) == {"power_unreadable"}
                and stable(old, o, "inspect")
            ):
                proposal = self.controller.inspect(o.facts.get("drops"))
                if proposal:
                    self.offer = (o, proposal)
                return proposal
            return None
        if not stable(old, o, self.route):
            return None
        if self.route == "daily" and self.controller.same_prompt(o):
            if old.frame.captured_ns < self.controller.login_retry.next_ns:
                return None
        if self.route == "daily" and o.scene in self.controller.interactions:
            counter = self.controller.counter
            if counter and counter.action == o.scene and old.frame.captured_ns < counter.next_ns:
                # Both halves of the pair must follow the grace period.
                return None
        try:
            if self.route == "disc" and self.controller.wait_mark(old, o):
                return None
            proposal = self.controller.propose(o)
        except (LaunchError, ValueError) as exc:
            self.reason = getattr(exc, "code", str(exc))
            return None
        if self.controller.done:
            self.workflow.signal("verified")
        elif proposal:
            self.offer = (o, proposal)
        return proposal

    def confirm(self, receipt):
        if not self.offer:
            raise ValueError("no current proposal")
        o, p = self.offer
        if receipt.get("action") != ("reviewed_click" if p.point else p.operation):
            raise ValueError("receipt operation mismatch")
        if (o.frame.frame_id, o.frame.captured_ns) != (
            self.workflow.locator.frame_id,
            self.workflow.locator.at,
        ):
            raise ValueError("stale proposal")
        self.workflow.locator.after_input(receipt)
        self.controller.sent(o, p, receipt["completed_ns"])
        self.previous = self.offer = None


def stable(old, new, route):
    a, b = old.frame, new.frame
    if (
        a.session_id != b.session_id
        or old.scene != new.scene
        or a.window.display_key != b.window.display_key
        or a.window != b.window
        or a.origin != b.origin
        or b.frame_id <= a.frame_id
    ):
        return False
    gap = b.captured_ns - a.captured_ns
    adjacent = b.frame_id == a.frame_id + 1
    # Combat can skip an intermediate frame. A slow menu or reward pair at
    # 2–3 FPS must instead be adjacent, with the same window and facts.
    if route == "material" and (new.scene in ROLES or not adjacent):
        if not 0 < gap <= 150_000_000:
            return False
    elif not adjacent or not 0 < gap < 1_000_000_000:
        return False
    if route == "inspect":
        return old.facts.get("drops") == new.facts.get("drops")
    if new.scene in ("ENTRY", "READY"):
        return (
            old.detail == new.detail == "L3"
            and new.facts.get("login_prompt") in {"点击登录", "点击进入游戏"}
            and old.facts.get("login_prompt") == new.facts.get("login_prompt")
        )
    if new.scene == "BOX_COUNTER":
        return old.facts.get("counter_ready") == new.facts.get("counter_ready")
    if new.scene == "DISC_DETAIL":
        return same_detail(Disc(**old.facts["disc"]), Disc(**new.facts["disc"])) and old.facts.get(
            "attributes"
        ) == new.facts.get("attributes")
    if new.scene == "WORLD":
        return True  # pulsing HUD notification is not an action prerequisite
    return old.facts == new.facts
