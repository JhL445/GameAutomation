"""Bounded replenishment. Only the two reviewed free sources have an input path."""

from .agent import Step, require


def supply(port, kind):
    values = [port.s.vision.supply(port.counter, f.pixels, kind) for f in port.s.pair]
    require(
        len(values) == 2 and values[0] and values[0] == values[1] and type(values[0][0]) is int,
        "CHECK_STOCK",
    )
    return values[0]


def refill(port, scene, needed, report):
    require(
        scene in ("DOVE", "CLOCK", "COIN") and type(needed) is int and 0 < needed <= 200,
        "REFILL_CONTEXT",
    )

    def step(name, move, *after):
        result = port.perform(Step(name, move, after))
        require(result in after, "CHECK_REFILL_" + result)
        return result

    def open_panel():
        step("sources", (874, 35), "RESERVE")
        return supply(port, "RESERVE")

    def vial():
        step("choose_vial", (483, 225), "VIAL")
        return supply(port, "VIAL")

    before = port.balance(scene)
    require(type(before) is int and 0 <= before <= 360, "CHECK_BALANCE")
    for _ in range(5):
        if before >= needed:
            return before
        missing = needed - before
        stock, amount = open_panel()
        require(0 <= stock <= 2400, "INVALID_RESERVE")
        if stock:
            kind = "RESERVE"
            count = min(stock, missing)
            if amount != count:
                x = round(351 + 372 * (count - 1) / max(1, stock - 1))
                step("adjust", (max(351, min(723, x)), 390), kind)
                left, amount = supply(port, kind)
                require(
                    stock == left and type(amount) is int and abs(amount - count) <= 4,
                    "CHECK_SLIDER",
                )
                for _ in range(4):
                    if amount == count:
                        break
                    delta = 1 if amount < count else -1
                    step("adjust_one", (746 if delta > 0 else 330, 390), kind)
                    left, updated = supply(port, kind)
                    require(left == stock and updated == amount + delta, "CHECK_ADJUST")
                    amount = updated
            gain = count
        else:
            kind = "VIAL"
            stock, amount = vial()
            count, gain = 1, 60
        require(
            amount == count and 0 < count <= stock and before + gain <= 360,
            "REFILL_REVIEW",
        )
        report(
            pending="refill",
            refill_source=kind,
            stock_before=stock,
            quantity=count,
            balance=before,
        )
        step("use_supply", (631, 460), "RESTORED")
        step("close_supply", (480, 476), scene)
        after = port.balance(scene)
        require(
            type(after) is int and after - before in (gain, gain + 1),
            "CHECK_REFILL_BALANCE",
        )
        left, _ = open_panel()
        if kind == "VIAL":
            left, _ = vial()
        require(left == stock - count, "CHECK_DEBIT")
        step("cancel_supply", (324, 461), scene)
        report(pending=None, balance=after, stock_after=left)
        before = after
    require(before >= needed, "REFILL_LIMIT")
    return before
