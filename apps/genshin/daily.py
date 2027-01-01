"""Supervised Genshin daily. Each edge needs fresh evidence, never a proposed input."""

import re

from apps.field_routine import Review


def number(reason, key, maximum):
    values = re.findall(re.escape(key) + r"\s*[=:：]\s*([0-9]{1,3})(?![\d.])", reason)
    if len(values) == 1 and int(values[0]) <= maximum:
        return int(values[0])
    return None


def debit(before, after, price):
    return (
        type(before) is int
        and type(after) is int
        and type(price) is int
        and price in (20, 40)
        and 0 <= after < before <= 200
        and before - after == price
    )


def resin_plan(remaining, balance=200):
    """Estimate runs from the ordinary-resin budget. A plan cannot authorize a click."""
    count, tail = divmod(max(0, min(remaining, balance)), 40)
    return [40] * count + ([20] if tail >= 20 else [])


def plan_fields(reason):
    def one(key):
        matches = re.findall(key + r"\s*[=:：]\s*([^，,。；;\n]+)", reason)
        if len(matches) != 1:
            raise Review("unverified_" + key)
        return matches[0].strip()

    who = re.match(r"[\w·\-]{1,28}", one("角色"))
    stage = re.sub(r"^(?:炼武|精通|祝圣)秘境\s*[:：]?\s*", "", one("副本"))
    stage = re.match(r"[「『《]?([\w·\-]{1,28})", stage)
    if not who or not stage or stage[1] == "秘境":
        raise Review("unverified_plan")
    return who[0], stage[1]


def reuse_selection(previous, current):
    """A restart keeps a verified objective only. It never inherits permission to pay."""
    old = previous.get("selection") or {}
    if (
        not old
        or current.get("selection")
        or previous.get("mode") != "production"
        or previous.get("pending")
        or previous.get("daily")
        or previous.get("spent") != 0
        or previous.get("node") not in ("entry", "combat", "seek", "revive")
        or not previous.get("target_verified")
        or not current.get("target_verified")
        or any(
            not current.get(k) or current[k] != previous.get(k)
            for k in ("game", "account", "day", "target", "version", "recommendation")
        )
    ):
        return False
    try:
        name, stage = plan_fields(old.get("reason", ""))
    except Review:
        return False
    kind = old.get("kind")
    if (
        kind not in ("weapon", "talent", "artifact")
        or name != current["target"]
        or stage not in current["recommendation"].get(kind, [])
    ):
        return False
    current["selection"] = dict(old, stage=stage, source="same_day_verified")
    return True


class Daily:
    """The adapter owns the controller. This ledger also runs on recorded observations."""

    def __init__(self, report, checkpoint, screen=None):
        self.screen = screen
        self.r, self.checkpoint = report, checkpoint

    def run(self, step):
        r = self.r

        def visit(node, expected, goal, **details):
            r["node"] = node
            self.checkpoint()
            answer = step(node, expected.split(), {"goal": goal, **details})
            if answer["scene"] not in expected.split():
                raise Review("unexpected_destination")
            r["events"].append({"node": node, **answer})
            self.checkpoint()
            return answer

        closeout = r.get("closeout_only", False)
        if closeout and r.get("pending") != "commission":
            raise Review("missing_commission")
        if r.get("seek_remaining"):
            remaining = r.pop("seek_remaining")
            if (
                closeout
                or r.get("pending")
                or r["spent"]
                or not r.get("seek_origin")
                or not 20 <= remaining <= min(120, r["budget"])
            ):
                raise Review("invalid_seek_context")
            remaining = self.farm(visit, remaining, cleared=True)
            if remaining >= 20:
                r["budget_exhausted"] = True
                r["review"].append("resin_shortfall")
            visit("world", "WORLD", "从结算退出秘境回到大世界，禁止重复领取和补充树脂。")
        if not closeout and r.get("signin", "unchecked") == "unchecked":
            signin = visit(
                "signin",
                "SIGNIN_DONE NO_SIGNIN SIGNIN_UNCERTAIN",
                "仅核对一次当期国服签到。入口不明最多联网查询一次。看不到明确的当日签到入口，"
                "立即 rejoin SIGNIN_UNCERTAIN 跳过。禁止翻页或逐项试活动。明确签到才领取。",
                server_day=r["day"],
                version=r["version"],
            )
            r["signin"] = signin["scene"]
        while True:
            daily = visit(
                "daily",
                "DAILY_DONE" if closeout else "DAILY_DONE NEED_RESIN DAILY_SHORTFALL",
                "已提交委托兑换，仅复核到账，禁止重领、进本或支付。核实委托4/4和额外奖励后报 DAILY_DONE。"
                if closeout
                else "打开冒险之证(field_guide)委托页。可直接找任意城市凯瑟琳用历练点合领委托与额外奖励，"
                "在附近直接交互，否则按手册领取奖励定位协会。派遣由委托核实后的独立步骤处理，勿领等阶奖励。"
                "处理回执再回看。只有同时确认4/4和额外奖励已领才报 DAILY_DONE，"
                "不足需消耗树脂报 NEED_RESIN 并在 reason 写 进度=数字 (0..120)。"
                "已耗120仍不足且无可领报 DAILY_SHORTFALL。",
            )
            if daily["scene"] == "DAILY_DONE":
                if r.get("pending"):
                    raise Review("unconfirmed_commission")
                r["daily"] = True
                break
            if daily["scene"] != "NEED_RESIN":
                raise Review("encounter_points_shortfall")
            progress = number(daily["reason"], "进度", 120)
            if progress is None or progress >= 120:
                raise Review("commission_progress_unverified")
            remaining = min(120 - progress, r["budget"] - r["spent"])
            if remaining < 20 or r.get("budget_exhausted"):
                raise Review("daily_budget")
            if r.get("require_points"):
                visit("daily", "POINTS_READY", "核实足够的长效历练点，未确认则保留现场。")
            if not r.get("selection"):
                self.choose(visit)
            # Stay in the chosen domain. An actual balance and price must be
            # observed before every payment, including on a re-challenge.
            remaining = self.farm(visit, remaining)
            if remaining >= 20:
                r["review"].append("resin_shortfall")
            visit("world", "WORLD", "从结算退出秘境回到大世界，禁止重复领取和补充树脂。")
            if remaining >= 20:
                # Recheck once even if we could not fund another run.
                r["budget_exhausted"] = True

        # Keep commissions final even when an optional expedition is unavailable.
        # A handbook-only completion must not start another trip to the guild.
        if (
            not closeout
            and (r.get("guild_visit") or r.get("commission_receipt"))
            and not r.get("expedition_result")
        ):
            from .expedition import GOAL, OUTCOMES

            answer = visit("expedition", OUTCOMES, GOAL)
            r["expedition_result"] = answer["scene"]
            if answer["scene"] == "EXPEDITION_UNCERTAIN":
                r["review"].append("expedition_unverified")
            self.checkpoint()

        bp = visit(
            "pass",
            "PASS_TASKS_DONE PASS_CAPPED PASS_ENDED",
            "从世界用 genshin_pass 检查纪行。先领任务经验。满级仅免查经验，仍核免费等级奖励。"
            "确认本期已结束才能报 PASS_ENDED。",
        )
        r["battle_pass"] = bp["scene"]
        if bp["scene"] == "PASS_ENDED":
            r["pass_rewards"] = "ended"
        else:
            r["pass_rewards"] = visit(
                "pass",
                "PASS_REWARDS_DONE",
                "查看纪行等级奖励，领取所有可领免费及已解锁奖励，关闭弹窗复核。禁止购买。",
            )["scene"]
        visit("world", "WORLD", "关闭菜单回到大世界。确认后系统结束本轮。")
        r["stop"] = "finish"
        self.checkpoint()

    def choose(self, visit):
        r = self.r
        choices = r.get("recommendation") or {}
        options = {k: choices.get(k, []) for k in ("weapon", "talent", "artifact")}
        # A freshly verified guide already made the choice. Avoid a second model
        # request and preserve the exact scope that supplied the equipment rules.
        if (
            r.get("strategy_source") == "Claude"
            and choices.get("kind") == "artifact"
            and not choices.get("open_weapon")
            and not choices.get("open_talent")
            and choices.get("stage") in options["artifact"]
        ):
            from .screening import bound

            picked = dict(
                kind="artifact",
                stage=choices["stage"],
                source="login",
                reason=f"角色={r.get('target')}，副本={choices['stage']}，提升指南复核",
            )
            if bound(dict(r, selection=picked)):
                r["selection"] = picked
                self.checkpoint()
                return
        selected = visit(
            "plan",
            "WEAPON TALENT ARTIFACT",
            "核对提升指南首位培养目标和今天开放的秘境，可联网查机制。武器缺口且开放优先，其次天赋缺口且开放，"
            "否则推荐圣遗物。必要时进指南自己核实。reason 必须含 角色=名字，副本=名称，及依据。"
            "填具体秘境或指南候选名，不要支付。",
            target=r.get("target"),
            candidates=options,
            recommendation=choices.get("stage"),
            server_day=r["day"],
        )
        who, stage = plan_fields(selected["reason"])
        if r.get("target_verified") and who != r.get("target"):
            raise Review("training_target_changed")
        r["target"] = who
        r["selection"] = {
            "stage": stage,
            "kind": selected["scene"].lower(),
            "source": "Claude",
            "reason": selected["reason"],
        }
        self.checkpoint()

    def farm(self, visit, remaining, *, cleared=False):
        r = self.r
        while remaining >= 20:
            if r.get("balance_after", 200) < 20:
                break
            target = r["selection"]["stage"]
            r["planned_costs"] = resin_plan(remaining, r.get("balance_after", 200))
            if (
                not cleared
                and r.get("spent")
                and not r.get("recovered_party")
                and (r.get("party_at_tree") or {}).get("status") == "low"
                and r["party_at_tree"].get("settlement") == r["spent"]
            ):
                # The already paid batch is final. Leave instead of selecting
                # another challenge, then require full HP before navigating back.
                visit("world", "WORLD", "已核账，队伍低血，退出秘境回到大世界。")
                visit("revive", "HEALED", PREVENTIVE_HEAL, target=target, retry=True)
                r.update(
                    recovered_party=True,
                    health_recheck=True,
                    preventive_heals=r.get("preventive_heals", 0) + 1,
                )
                self.checkpoint()
            challenge = (
                {"scene": "CLEAR"}
                if cleared
                else visit(
                    "entry",
                    "START FIGHT CLEAR LOW_RESIN DOWN",
                    "按目标单人进本，优先在结算点再次挑战。未开战先到红色钥匙交互范围再报 START，"
                    "已开战报 FIGHT，已通关报 CLEAR。发现阵亡报 DOWN。普通树脂不足20报 LOW_RESIN。禁支付、联机、购买。",
                    target=target,
                    kind=r["selection"]["kind"],
                    remaining=remaining,
                    planned_costs=r["planned_costs"],
                    repeat=bool(r["spent"] and not r.get("recovered_party")),
                )
            )
            if challenge["scene"] == "LOW_RESIN":
                break
            scene = challenge["scene"]
            if scene in ("START", "FIGHT"):
                scene = visit(
                    "combat",
                    "CLEAR DOWN LOW_HP",
                    "完成当前秘境战斗，确认挑战达成后再进入领奖。开战前低血报 LOW_HP。阵亡、复苏框或失败报 DOWN，禁止消费。",
                    start=scene,
                    target=target,
                )["scene"]
            if scene == "LOW_HP":
                # A preventive visit is not a death and cannot reset retries.
                retry = not r.get("health_recheck")
                visit("revive", "HEALED", PREVENTIVE_HEAL, target=target, retry=retry)
                r.update(
                    recovered_party=True,
                    health_recheck=True,
                    preventive_heals=r.get("preventive_heals", 0) + 1,
                )
                self.checkpoint()
                if not retry:
                    raise Review("health_recheck_limit")
                continue
            if scene == "DOWN":
                # Limit retries, not free evacuation. Even the final defeat
                # must return the player to safety before stopping.
                retries = r.get("defeat_retries", 0)
                retry = retries < 2
                goal = HEAL + (
                    "恢复后由本地重进原秘境。"
                    if retry
                    else "末次恢复，只补满全队并留在大世界，禁止重进。"
                )
                visit("revive", "HEALED", goal, target=target, retry=retry)
                r["restores"] = r.get("restores", 0) + 1
                r["recovered_party"] = True
                if not retry:
                    self.checkpoint()
                    raise Review("healed_retry_limit")
                r["defeat_retries"] = retries + 1
                continue
            r.pop("party_at_tree", None)
            offer = visit(
                "seek",
                "TREE LOW_RESIN",
                "接近地脉古树并交互，到普通树脂领取选择页停下。不得支付。"
                "reason 按画面写 树脂=数字，费用=数字。预算与余额允许时优先40树脂双倍，否则20。禁止浓缩或补充。",
                remaining=remaining,
                target=target,
                resume_clear=cleared,
            )
            cleared = False
            if offer["scene"] == "LOW_RESIN":
                break
            before = number(offer["reason"], "树脂", 200)
            price = number(offer["reason"], "费用", 40)
            if before is None or price not in (20, 40) or price > min(before, remaining):
                raise Review("unverified_resin_offer")
            r["planned_costs"] = [price, *resin_plan(remaining - price, before - price)]
            r["balance_before"], r["price"] = before, price
            visit(
                "pay",
                "SUBMITTED",
                "仅用 control 点击已核实价格对应的普通树脂领取按钮一次。"
                "不要使用其他物品，不要 rejoin。价格或余额已变则保留。",
                balance=before,
                price=price,
                target=target,
            )
            if r.get("pending") != "resin":
                raise Review("missing_submit_receipt")
            loot = visit(
                "drops",
                "LOOT",
                "普通树脂指令已发。仅核对本次实际掉落及扣后余额。"
                "不能重发支付或修改装备。reason 必须含 树脂=扣后数字。有结算才报 LOOT。",
                balance_before=before,
                price=price,
            )
            after = number(loot["reason"], "树脂", 200)
            if not debit(before, after, price):
                raise Review("resin_mismatch")
            r.update(
                balance_after=after, pending=None, spent=r["spent"] + price, recovered_party=False
            )
            if r.get("party_at_tree"):
                r["party_at_tree"]["settlement"] = r["spent"]
            r.pop("health_recheck", None)
            remaining -= price
            r["planned_costs"] = resin_plan(remaining, after)
            self.checkpoint()
            if self.screen and r["selection"].get("kind") == "artifact":
                # Screening never owns the payment cursor, even when interrupted.
                self.screen()
        return remaining


PREVENTIVE_HEAL = (
    "开战前队伍血量不足。若已进本请退出未领挑战。免费传送七天神像补满四人。"
    "禁止使用物品、购买、领取或消耗树脂。全员恢复后 rejoin HEALED，交还本地，勿自行进本。"
)


HEAL = (
    "已发现阵亡。取消道具复苏，先退出秘境再从大世界开地图，传送到附近七天神像复活并补满全队。"
    "已在大世界则直接找神像。禁止食物、购买或扣费。逐步操作，重新看到全队存活且血条已补满才 rejoin HEALED。"
)
