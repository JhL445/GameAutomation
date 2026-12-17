"""Local, optional demo recorder. A presentation layer can only read these events."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

from dataset_paths import DATASET
from apps.sweep import GAMES

TRACE_ROOT = DATASET


def box(kind, rect, scale=1):
    """Normalize actual recognizer coordinates, never synthesize detections."""
    if rect and len(rect) == 4:
        x, y, r, b = (int(v * scale) for v in rect)
        if 0 <= x < r <= 1920 and 0 <= y < b <= 1080:
            return [kind, x, y, r, b]
    return None


def compact(regions):
    output = []
    for item in regions:
        if item and item not in output:
            output.append(item)
    return output


def rail_regions(obs):
    items = [box("UI", item.get("box_client")) for item in obs.elements]
    rois = []
    for item in obs.evidence.values():
        if not isinstance(item, dict):
            continue
        for line in item.get("lines", ()) if item.get("method") == "Windows.Media.Ocr" else ():
            items.append(box("OCR", line.get("box_client")))
        rois.append(box("ROI", item.get("roi_client")))
    return compact(items + rois)


def field_regions(model, scene, slot=None, facts=None):
    from visual_processing.games.field_tasks import COUNTERS

    keys = [scene]
    items = []
    if scene == "DAILY":
        keys = ["PAGE"]
        if facts:
            for field, (rect, _) in COUNTERS.get((model.game, model.version), {}).items():
                items.append(
                    box(
                        "OCR"
                        if facts.get(field) is not None and not facts.get("complete")
                        else "ROI",
                        rect,
                        2,
                    )
                )
    if scene == "BALANCE":
        rect = (682, 102, 739, 119) if model.game == "genshin" else (652, 19, 727, 45)
        items.append(box("OCR", rect, 2))
    if scene in ("PAY", "PAYMENT") and model.game == "wuthering":
        keys.extend(("SINGLE", "DOUBLE"))
    if scene == "FIGHT":
        keys = ["TIMER", "KILLS"] if model.game == "genshin" else ["CLOCK", "HUD", "FIGHT"]
    if slot:
        keys.insert(0, slot)
    for key in keys:
        items.extend(box("ROI", rect, 2) for rect, _ in model.templates.get(key, ()))
    return compact(items)


def zzz_regions(scene, facts=None):
    from visual_processing.games.zzz import CUES
    from visual_processing.games.zzz_simulator import AREAS, PARTY_AREAS

    if scene and scene.startswith("DISC_"):
        from visual_processing.games.zzz_disc import METERS, ROW, SCREENS
        from visual_processing.games.zzz_patrol import PatrolVision

        page = scene.removeprefix("DISC_")
        if page == "LIST" and type((facts or {}).get("row_y")) is int:
            dy = facts["row_y"] - 540
            return compact(box("ROI", (x * 2, y * 2 + dy, r * 2, b * 2 + dy)) for x, y, r, b in ROW)
        if page in ("DETAIL", "CHARGED"):
            cues = (
                ("rank", "level", "star", "new", "unmarked")
                if page == "DETAIL"
                else ("leader", "second", "third", "charge", "mission")
            )
            return compact(box("ROI", PatrolVision.samples[k][1], 2) for k in cues)
        items = [box("OCR", METERS[page])] if page in METERS else []
        items.extend(box("ROI", r, 2) for r in SCREENS.get(page, ())[1:])
        return compact(items)
    rects = CUES.get(scene) or AREAS.get(scene) or PARTY_AREAS.get(scene) or ()
    return compact(box("ROI", r, 2) for r in rects)


def bridge_regions(scene):
    from apps.sweep_routes import LOGIN, PRESETS, TRAINING

    if scene in LOGIN or scene in TRAINING or scene in PRESETS:
        return compact(box("ROI", r, 2) for r in (LOGIN | TRAINING | PRESETS)[scene][1:])
    return zzz_regions(scene) if scene == "EXP_4" else []


def metric(facts, slot=None):
    """Allow only short numeric facts in the streamed UI."""
    if type(slot) is int and 1 <= slot <= 4:
        return f"槽位 {slot}"
    if not isinstance(facts, dict):
        return ""
    runs, cost = facts.get("runs"), facts.get("cost")
    if type(runs) is int and 1 <= runs <= 6 and type(cost) is int and 0 < cost <= 300:
        return f"×{runs} · {cost} 开拓力"
    if type(facts.get("power")) is int and facts.get("cost") == 60:
        return f"电量 {facts['power']}"
    for key, title in (
        ("activity", "活跃"),
        ("engagement", "活跃"),
        ("resin_progress", "树脂"),
        ("power", "开拓力"),
    ):
        n = facts.get(key)
        if isinstance(n, dict):
            n = n.get("current")
        if type(n) is int and 0 <= n <= 9999:
            return f"{title} {n}"
    return ""


class Demo:
    """Mirror existing evidence by reference, and sample the gaps at the handoffs."""

    def __init__(self, run_id, send, root=TRACE_ROOT, *, games=tuple(GAMES)):
        self.games = tuple(games)
        self.run_id = run_id
        self.root = root
        self.folder = root / "demo" / run_id
        self.send = send
        self.game = self.last = self.pending = None
        self.error = False
        self.cancel = self.update = None
        self.keep = False
        self.uncertain_since = None
        self.seq = 0
        self.shown_ns = 0
        self.shots = []

    def __enter__(self):
        self.folder.mkdir(parents=True, exist_ok=False)
        self.stream = (self.folder / "events.jsonl").open("x", encoding="utf8")
        self.encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="demo-evidence")
        self.record(
            "begin",
            schema="gameautomation.demo.v1",
            run_id=self.run_id,
            order=self.games,
        )
        return self

    def __exit__(self, *_):
        self.encoder.shutdown(wait=True)
        self.error |= any(task.exception() is not None for task in self.shots)
        self.record("end", incomplete=self.error)
        self.stream.close()

    def record(self, kind, **data):
        self.seq += 1
        row = {
            "seq": self.seq,
            "ns": time.perf_counter_ns(),
            "game": self.game,
            "kind": kind,
            **data,
        }
        self.stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        if kind in ("result", "receipt", "plan", "end", "begin") or self.seq % 16 == 0:
            self.stream.flush()

    def review(self, reason, *, observe=False, frame=None):
        """A deadline keeps the window open. Never replay a command from the ticket."""
        if self.keep or not self.cancel or self.cancel.is_set():
            return "keep"
        ticket = f"{self.game}-{self.seq}"
        options = ("observe", "keep") if observe else ("next", "keep")
        request = {
            "run_id": self.run_id,
            "ticket": ticket,
            "options": options,
            "reason": reason,
        }
        if frame and frame.origin == "WGC" and frame.window.game == self.game:
            shot = self.folder / (ticket + ".png")
            frame.save_png(shot)
            request["sample"] = shot.name
        self.record("hold", **request)
        self.stream.flush()
        (self.folder / "hold.json").write_text(
            json.dumps(request, ensure_ascii=False), encoding="utf8"
        )
        self.update("保留窗口 · 等待外部复核 · " + str(reason)[:90])
        until = time.monotonic() + 180
        answer = "keep"
        response = self.folder / (ticket + ".json")
        while time.monotonic() < until and not self.cancel.wait(0.3):
            if response.exists():
                try:
                    reply = json.loads(response.read_text(encoding="utf8"))
                except (ValueError, OSError):
                    continue
                if (
                    isinstance(reply, dict)
                    and reply.get("run_id") == self.run_id
                    and reply.get("ticket") == ticket
                    and reply.get("action") in options
                ):
                    answer = reply["action"]
                    break
        self.keep = answer == "keep"
        self.record("reviewed", ticket=ticket, action=answer)
        self.update(
            {
                "keep": "保留窗口，暂停接力",
                "observe": "继续观察新画面",
                "next": "复核后接力",
            }[answer]
        )
        return answer

    def stop_requested(self):
        """Accept one bounded external signal, scoped to this run. No commands."""
        signal = self.folder / "stop.json"
        try:
            if not signal.is_file() or signal.stat().st_size > 2048:
                return False
            req = json.loads(signal.read_text(encoding="utf8"))
            return (
                isinstance(req, dict)
                and req.get("run_id") == self.run_id
                and req.get("action") == "stop"
            )
        except (ValueError, OSError):
            return False

    def select(self, game):
        if game not in self.games:
            raise ValueError("游戏不在本次录制队列中")
        if game != self.game:
            self.game = game
            self.last = self.pending = None
            self.shown_ns = 0

    def result(self, game, row):
        self.select(game)
        self.record("result", **row)
        if row["status"] in ("failed", "review", "blocked", "cancelled"):
            # Evidence only. Replaying an unconfirmed input is never a recovery.
            ticket = {
                "run_id": self.run_id,
                "game": game,
                **row,
                "last_observation": self.last,
                "unconfirmed": self.pending,
                "through_event": self.seq,
            }
            (self.folder / f"review-{game}.json").write_text(
                json.dumps(ticket, ensure_ascii=False, indent=2), encoding="utf8"
            )

    def show(self, force=False):
        now = time.perf_counter_ns()
        if not force and now - self.shown_ns < 125_000_000:
            return
        self.shown_ns = now
        view = self.last
        # No images, player text, raw OCR or file paths go to the HUD.
        self.send({**view, "boxes": view["boxes"][:5], "at": now})

    def observe(self, f, scene, regions, score=None, **private):
        w = f.window
        view = {
            "game": self.game,
            "session": f.session_id,
            "frame": f.frame_id,
            "captured": f.captured_ns,
            "hwnd": w.hwnd,
            "pid": w.pid,
            "monitor": w.monitor,
            "rect": w.client_rect,
            "foreground": w.is_foreground,
            "scene": scene or "UNKNOWN",
            "boxes": regions,
            "score": score,
            "metric": metric(private.get("facts"), private.get("slot")),
        }
        self.last = view
        self.record("observation", **view, **private)
        if self.game == "starrail" and scene == "UNKNOWN" and w.is_foreground:
            if self.uncertain_since is None:
                self.uncertain_since = f.captured_ns
            elif f.captured_ns - self.uncertain_since > 6_000_000_000:
                self.uncertain_since = f.captured_ns + 9_000_000_000
                path = self.folder / f"uncertain-{f.session_id}-{f.frame_id}.png"
                self.shots.append(self.encoder.submit(f.save_png, path))
                self.record("uncertain", sample=path.name)
        else:
            self.uncertain_since = None
        if w.is_foreground:
            self.show()

    def decide(self, frame, op, intent, target):
        self.pending = {
            "session": frame.session_id,
            "frame": frame.frame_id,
            "intent": intent,
            "operation": op,
            "target": box("ACT", target),
        }
        self.record("decision", **self.pending)
        if not self.last or (self.last["session"], self.last["frame"]) != (
            frame.session_id,
            frame.frame_id,
        ):
            self.observe(frame, "UNKNOWN", [])

    def receipt(self, data):
        self.record("receipt", **data)
        if not self.last or not self.pending or data.get("state") != "SENT":
            return
        for basis in (self.last, self.pending):
            if (data.get("session_id"), data.get("frame_id")) != (
                basis["session"],
                basis["frame"],
            ):
                return
        self.last.update(self.pending)
        self.last["sent"] = data["completed_ns"]
        self.pending = None
        if self.last["foreground"]:
            self.show(force=True)

    def __call__(self, kind, frame, **extra):
        if self.game not in self.games:
            return
        if frame is not None and (frame.window.game != self.game or frame.origin != "WGC"):
            return
        if kind == "journal":
            self.record(
                "journal",
                path=str(extra["path"].relative_to(self.root)),
                selection=extra["selection"],
            )
        elif kind == "recovery":
            self.record("recovery", frame=frame.frame_id, **extra)
            if self.update:
                self.update(f"本地恢复 · {extra['action']} · 第 {extra['attempt']} 次")
        elif kind == "recheck":
            self.record("recheck", frame=frame.frame_id, **extra)
            if self.update:
                self.update(f"本地复核 {extra['attempt']}/{extra['limit']} · {extra['reason']}")
        elif kind == "starrail":
            obs = extra["observation"]
            self.observe(
                frame,
                obs.scene,
                rail_regions(obs),
                facts=obs.facts,
                issues=obs.issues,
                ms=obs.elapsed_ms,
            )
        elif kind == "step":
            info = extra["info"]
            self.record("step", **info)
            if self.game == "starrail" and self.update:
                from apps.starrail.monitor import ACTIVITY

                intent = info.get("intent")
                if intent in ACTIVITY:
                    label = ACTIVITY[intent]
                    if intent in ("INCREASE_RUNS", "DECREASE_RUNS", "OPEN_TEAM") and self.last:
                        label += " · " + self.last.get("metric", "")
                    self.update(label)
            cmd = extra["command"]
            if cmd:
                self.decide(frame, cmd.operation, info["intent"], cmd.box_client)
        elif kind == "receipt":
            self.receipt(extra["data"])
        elif kind == "bridge":
            # Only confirmed transitions, never a blind recording of login forms.
            path = self.folder / f"{self.game}-{frame.session_id}-{frame.frame_id}.png"
            self.shots.append(self.encoder.submit(frame.save_png, path))
            self.observe(
                frame,
                extra["scene"],
                bridge_regions(extra["scene"]),
                sample=str(path.relative_to(self.root)),
            )
        elif kind == "field":
            scene = extra["scene"]
            self.observe(
                frame,
                scene,
                field_regions(**extra),
                slot=extra.get("slot"),
                facts=extra.get("facts"),
            )
        elif kind == "trace" and extra["game"] == self.game:
            event, data = extra["event"], extra["data"]
            if event == "begin":
                self.record(
                    "segment",
                    path=str(extra["segment"].relative_to(self.root)),
                    version=data.get("version"),
                )
            elif event == "prediction" and self.game == "zzz":
                name = data.get("scene")
                self.observe(
                    frame,
                    name,
                    zzz_regions(name, data.get("facts")),
                    score=data.get("score"),
                    facts=data.get("facts"),
                )
            elif event == "item_result" and self.game == "zzz":
                self.record("disc_item", **data)
                if self.update:
                    label = {"discard": "已弃置", "lock": "已锁定"}.get(
                        data.get("choice"), "留待复核"
                    )
                    self.update(f"第 {data['index']} 件驱动盘 · {label}")
            elif event == "decision":
                cmd = data["command"]
                self.decide(frame, cmd["operation"], data["intent"], cmd.get("box_client"))
            elif event == "receipt":
                self.receipt(data)
