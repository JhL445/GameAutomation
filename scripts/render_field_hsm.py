"""Field-game HSM layouts. Map.section validates every drawn subgraph edge."""


def draw(map_type, game):
    n = game == "nte"
    m = map_type(
        game,
        0,
        "本地 IA 主状态机",
        "入口核实阵容，胜利后找纪念品并逐场对账。预算用完只走积分、五档和赏令收尾。"
        if n
        else "先核对版本与标定。手册区分未完成和已领页面，树脂进度、委托与额外奖励各自核实。",
    )

    def box(k, col, row, name, note, color="task"):
        m.box(
            k,
            52 + 467 * col,
            156 + 189 * row,
            348,
            104,
            name,
            note,
            color,
            k if k.isdigit() else None,
        )

    box(
        "begin",
        0,
        0,
        "进入游戏",
        "登录重连独立计时" if n else "版本检查 · 登录 · 空月回执",
        "event",
    )
    box(
        "01",
        1,
        0,
        "01    每日与领取",
        "活跃 100 · 五档已领" if n else "委托四份 · 额外奖励",
    )
    box(
        "finish",
        2,
        0,
        "核对通行证后归档",
        "赏令完成不能证明每日完成" if n else "独立记录纪行任务与等级奖励",
        "exit",
    )
    box(
        "02",
        1,
        1,
        "02    养成与进本",
        "来源 · 体力 · 补充对账" if n else "目标 · 预算 · 秘境与编队",
    )
    box(
        "03",
        1,
        2,
        "03    战斗与结算",
        "方向标 · 交互 · 普通体力" if n else "古树 · 普通树脂 · 余额差",
        "continuous",
    )
    box("check", 2, 2, "返回每日复核", "支付已核实，重新读取进度", "periodic")
    box("local", 0, 1, "本地复核", "保留状态与回执，再读双帧", "periodic")
    box(
        "error",
        0,
        2,
        "暂停并记录",
        "满包或未决扣费禁止重试" if n else "已扣费但进度未明禁止再刷",
        "stop",
    )
    m.arrow("begin", "01", "就绪")
    m.arrow("01", "finish", "已领取")
    m.arrow("01", "02", "有缺口")
    m.arrow("02", "03", "已核对")
    m.arrow("03", "check", "已结算")
    m.arrow(
        "check",
        "01",
        "重读",
        ((1085, 296), (772, 296)),
        ports=(-75, 79),
        caption=(929, 284),
    )
    m.arrow("02", "local", "存疑")
    m.arrow("local", "error", "仍未解决", color="#A43E42")
    m.arrow(
        "local",
        "01",
        "已恢复",
        ((226, 284), (598, 284)),
        ports=(0, -95),
        caption=(412, 273),
    )
    m.save(
        "编号可打开子图。所有步骤共用左侧复核分支。实测范围见开发记录，离线回放不发出游戏输入。",
        728,
    )

    m = map_type(
        game,
        1,
        "01   入场、每日与领取",
        "先核对每日完成证据，再进入通行证收尾。动画、切页和重读不产生领取凭证。",
    )

    def group(title, note, rows, paths, view=True):
        m.section(title, note, rows, paths, visual=view)

    if n:
        group(
            "任务层",
            "初始赏令页仅用作导航。领取积分后还要查看五档。",
            ["A1 login world daily", "done pass daily@again boxes"],
            ["A1 login world daily boxes:可领", "boxes daily@again pass:已核实 done"],
            False,
        )
        group(
            "入场与活动",
            "未见月卡时要有稳定世界界面。活动不明单独记录。",
            [
                "login.ENTRY login.MONTHLY login.MONTHLY_RECEIPT world.WORLD",
                "- world.PHONE@direct world.GIFTS_DONE world.PHONE@exit",
                "world.PHONE world.EVENT_UNKNOWN world.GIFT_RECEIPT -",
            ],
            [
                "login.ENTRY login.MONTHLY login.MONTHLY_RECEIPT world.WORLD",
                "world.PHONE world.EVENT_UNKNOWN world.GIFT_RECEIPT world.GIFTS_DONE",
                "world.PHONE@direct world.GIFTS_DONE world.PHONE@exit world.WORLD",
            ],
        )
        group(
            "日常入口",
            "入口附近打开指南也可直达登录积分或活跃页。领取后回读缺口。",
            [
                "daily.PASS daily.TASKS_READY daily.TASKS_OPEN daily.LOGIN_TASK",
                "- daily.LOGIN_TASK@near entry.DOOR daily.DAILY20",
            ],
            [
                "daily.PASS daily.TASKS_READY daily.TASKS_OPEN daily.LOGIN_TASK daily.DAILY20",
                "entry.DOOR daily.DAILY20",
                "entry.DOOR daily.LOGIN_TASK@near",
            ],
        )
        group(
            "打完返回",
            "预算已结清时禁止重新进本。奖励动画消失后核实五档，再进入赏令。",
            [
                "daily.TASKS_RETURN boxes.TASKS_EARNED boxes.BOXES boxes.PRIZES",
                "- pass.PASS_DONE pass.TASKS_FINAL daily.DAILY_DONE",
            ],
            [
                "daily.TASKS_RETURN boxes.TASKS_EARNED boxes.BOXES boxes.PRIZES daily.DAILY_DONE pass.TASKS_FINAL pass.PASS_DONE"
            ],
        )
        group(
            "异常",
            "仅登录连续重连满 60 秒可评估重登，最多三次。满包立即停。",
            ["D1 D2 login@retry -", "D4 D6 - -"],
            ["D1 D2:重连 login@retry:就绪", "D1 D4:未决", "D2 D6:失败"],
            False,
        )
        group(
            "需单独判断的画面",
            "重连不代表普通加载。满包不能触发自动清理。",
            ["D1.RECONNECT D4.FULL"],
            [],
        )
    else:
        group(
            "任务层",
            "有可领取项先领，等进度变化再复核。",
            ["A1 world daily reward", "- done pass daily@again"],
            ["A1 world daily reward:可领", "reward daily@again pass:核实 done"],
            False,
        )
        group(
            "活动、委托与纪行",
            "双阈值复核委托分数。定位按钮和四个灰礼盒同时确认，再按树脂进度判断缺口。",
            ["world.WORLD daily.BOOK daily.DAILY pass.PASS", "world.SIGNIN world.MENU"],
            [
                "world.WORLD daily.BOOK daily.DAILY pass.PASS",
                "world.WORLD world.SIGNIN world.MENU",
            ],
        )
        group(
            "委托进度分支",
            "左侧定位按钮不表示可领取。实际挑战还需校准版本、可用历练点与树脂余额。",
            ["daily.BOOK@recheck daily.DAILY@count entry.DOMAINS@need", "- pass.PASS@done"],
            [
                "daily.BOOK@recheck daily.DAILY@count entry.DOMAINS@need:有缺口",
                "daily.DAILY@count pass.PASS@done:全部已领",
            ],
        )
        group(
            "异常",
            "重读超限交外部复核。未明扣费不重发，未校准版本仅做只读检查。",
            ["D4 D1 D6"],
            ["D1 D4:未决", "D1 D6:不安全"],
            False,
        )
        group("中断提示", "停发战斗输入，确认状态后再恢复。", ["D4.ABORT D4.EXIT"], [])
    m.save("任务层只消费核实事件。箭头展示主路径，可选活动和通行证缺少证据时分别记录。")

    m = map_type(
        game,
        2,
        "02   培养目标与进本",
        "保留本轮已核实方案。启动缺少可用方案时查历史和固定保底，入场仍需核对版本、关卡及预算。",
    )
    if n:
        group(
            "任务层",
            "体力不足先核对备用，再核对道具库存。",
            ["daily@plan plan entry supply", "- - combat entry@again"],
            ["daily@plan plan entry supply", "supply entry@again combat"],
            False,
        )
        group(
            "培养页",
            "材料和卡带来源独立。无法核对目标就停止该方案。",
            [
                "plan.INDEX plan.TARGET plan.TOTAL plan.OLIVE",
                "plan.UNKNOWN_TARGET entry.CLOCK plan.TAPE entry.DOVE",
            ],
            [
                "plan.INDEX plan.TARGET plan.TOTAL plan.OLIVE entry.DOVE",
                "plan.TOTAL plan.TAPE entry.CLOCK",
                "plan.INDEX plan.UNKNOWN_TARGET",
            ],
        )
        group(
            "资源本",
            "门口双帧核对四人头像。首位变化必须命中版本、阵容与副本一致的已验证连招。",
            [
                "plan.MATERIALS entry.MAP entry.ARRIVED entry.DOOR",
                "- - entry.COIN entry.BOOK",
            ],
            ["plan.MATERIALS entry.MAP entry.ARRIVED entry.DOOR entry.BOOK entry.COIN"],
        )
        group(
            "补充体力",
            "复核库存和实际增加量。未确认时禁止再补。",
            [
                "entry.DOVE@refill supply.RESERVE supply.VIAL",
                "- supply.RESTORED entry.DOVE@return",
            ],
            [
                "entry.DOVE@refill supply.RESERVE supply.VIAL",
                "supply.RESERVE supply.RESTORED entry.DOVE@return",
            ],
        )
    else:
        group(
            "任务层",
            "按当前树脂进度计算缺口。历练点假设不写入观测。",
            ["daily@plan plan entry combat"],
            ["daily@plan plan:缺口 entry combat"],
            False,
        )
        group(
            "培养页",
            "目标和实战编队分开识别。",
            ["plan.PAIMON plan.LIST plan.TALENT plan.LEVEL"],
            ["plan.PAIMON plan.LIST plan.TALENT plan.LEVEL"],
        )
        group(
            "秘境导航",
            "难度选中后核对阵容，再匹配本地连招库。",
            [
                "daily.DAILY@entry entry.DOMAINS entry.GUIDE_ACTIVE entry.DOMAINS@selected",
                "entry.LEVELS entry.INTERACT entry.DOOR entry.MAP",
                "entry.TEAM entry.LEY entry.INSIDE entry.START",
            ],
            [
                "daily.DAILY@entry entry.DOMAINS entry.GUIDE_ACTIVE entry.DOMAINS@selected entry.MAP entry.DOOR entry.INTERACT entry.LEVELS entry.TEAM entry.LEY entry.INSIDE entry.START"
            ],
        )
    m.save("关卡、角色或预算冲突时暂停进入副本。固定保底也必须通过相同的证据检查。")

    m = map_type(
        game,
        3,
        "03   战斗、寻奖与结算",
        "通关后停发连招。只在交互提示出现后进入支付页，未决领取不得重发。",
    )
    group(
        "任务层",
        "有本批新装备时独立判定，未知产出保留。",
        ["combat@in seek pay drops", "- - daily@paid daily@items"],
        ["combat@in seek pay drops daily@items", "pay daily@paid:已对账"],
        False,
    )
    if n:
        group(
            "纪念品",
            "方向标被遮挡时暂停移动。交互提示的优先级高于寻路。",
            ["combat.FIGHT seek.VICTORY seek.LOOT pay.PAY"],
            ["combat.FIGHT seek.VICTORY seek.LOOT pay.PAY"],
        )
        group(
            "结算分支",
            "核对倍率与普通体力扣减，允许一次自然恢复。双份回执确认后才可续战。",
            [
                "pay.SINGLE pay.PAY@resource pay.DOUBLE",
                "pay.DOVE40 pay.PAY@material pay.DOVE80",
                "- pay.DROPS drops.DETAIL",
            ],
            [
                "pay.PAY@resource pay.SINGLE",
                "pay.PAY@resource pay.DOUBLE",
                "pay.PAY@material pay.DOVE40",
                "pay.PAY@material pay.DOVE80",
                "pay.PAY@material pay.DROPS drops.DETAIL",
            ],
        )
        group(
            "资源本续战与收尾",
            "同一方案内逐笔核账。余额未明不得重领，预算已用完只做免费收尾。",
            [
                "combat.FIGHT@again pay.DOUBLE@ok world.WORLD@back daily.PASS@check",
                "- - pay.SINGLE@ok",
            ],
            [
                "pay.DOUBLE@ok combat.FIGHT@again:有预算",
                "pay.DOUBLE@ok world.WORLD@back:本批结束 daily.PASS@check:查任务",
                "pay.SINGLE@ok world.WORLD@back:本批结束",
            ],
        )
    else:
        group(
            "古树与结算",
            "结算画面不能替代树脂余额复核。",
            [
                "combat.FIGHT combat.CLEAR seek.SEEK seek.TREE",
                "- drops.ARTIFACT pay.LOOT pay.RESIN",
            ],
            ["combat.FIGHT combat.CLEAR seek.SEEK seek.TREE pay.RESIN pay.LOOT drops.ARTIFACT"],
        )
    m.save("每批都要核对实际余额，返回每日后重新读取进度。战斗和导航的 FPS 是采样目标。")
