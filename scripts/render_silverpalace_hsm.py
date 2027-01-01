"""Use the shared diagram style and verify draft edges against the profile."""


def draw(chart):
    m = chart(
        "silverpalace",
        0,
        "本地 IA 主状态机 · 城中漫游与历练",
        "回放只生成意图，练习停在交互提示。独立每日按精力预算核账后再挑战。",
    )
    m.section(
        "01   入场与免费奖励",
        "卡面与月卡回执分开。大世界 HUD 稳定后可跳过，浏览活动不能证明签到或收信。",
        ["A1 login world extras", "- - daily@start daily@after"],
        ["A1 login world extras:可选 daily@after:核对或延后", "world daily@start:直接查看"],
    )
    m.section(
        "02   核对足迹",
        "核对地产和任务缺口。足迹允许溢出，五档勾选后查纪事、行录与奖励回执。",
        [
            "property plan daily rewards",
            "daily@income entry pass daily@receipt",
            "- combat@end end -",
        ],
        [
            "daily plan:缺口 property:房产 daily@income",
            "plan entry:历练 combat@end",
            "daily rewards:可领 daily@receipt:回读或延后",
            "daily pass:已核清 end",
        ],
    )
    m.section(
        "03   历练与结算",
        "按热能与重击提示循环。走过发光点后双帧确认翻向再短退。重挑前核账。",
        ["entry@in combat seek settle", "- settle@direct entry@repeat daily@back"],
        [
            "entry@in combat seek:需接近 settle:提示或接回",
            "combat settle@direct:直接结算",
            "settle daily@back:回读",
            "settle@direct entry@repeat:重挑",
        ],
    )
    m.section(
        "04   证据不足",
        "保存不确定帧，外部标注不能替代真实回执。",
        ["plan@gap D4 D1 D6"],
        ["plan@gap D4:未知", "D1 D4:仍不明", "D1 D6:停止"],
    )
    m.save("离线验收    画面驱动决策，人工按键只用于校准和评分。重挑不重算预算。")
