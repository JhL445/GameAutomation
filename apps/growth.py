"""One startup planning request and an account-scoped monitor for each game."""

import json
import re
from concurrent.futures import Future
from copy import deepcopy
from datetime import date
from hashlib import sha256
from threading import Thread
from time import sleep
from uuid import uuid4


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf8",
        )
        for attempt in range(4):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                if attempt == 3:
                    raise
                sleep(0.015)  # Windows may briefly hold the file open during a GUI refresh.
    finally:
        tmp.unlink(missing_ok=True)


def read(path):
    try:
        obj = json.loads(path.read_text(encoding="utf8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


DEFAULTS = {"starrail": "starrail", "wuthering": "local", "zzz": "default", "genshin": "local"}


def profile_id(game, account):
    if not isinstance(account, str) or not account.strip():
        raise ValueError("empty local profile")
    if account == DEFAULTS[game]:
        return "default"
    if game == "zzz":
        if not re.fullmatch("[a-z0-9_-]{1,32}", account):
            raise ValueError("invalid profile")
        return account
    return sha256(account.encode()).hexdigest()[:24]


class ProfileMonitor:
    """One writer per game lock. No merging across accounts, versions or targets."""

    def __init__(self, root, game, account, version):
        self.root, self.game, self.account, self.version = root, game, account, version
        self.folder = root / "monitor" / ("profile-" + profile_id(game, account))
        self.path = self.folder / "summary.json"
        self.schema = game + "-monitor/v1"

    def view(self):
        state = read(self.path)
        if (
            state.get("schema") == self.schema
            and state.get("version") == self.version
            and isinstance(state.get("snapshot"), dict)
            and isinstance(state.get("days"), list)
        ):
            return state
        return {
            "schema": self.schema,
            "game": self.game,
            "version": self.version,
            "snapshot": {},
            "days": [],
        }

    def refresh_snapshot(self, snapshot):
        """Manual refresh must not replace a completed day's task or history."""
        state = self.view()
        state["snapshot"] = deepcopy(snapshot)
        atomic(self.path, state)

    def update(self, run, *, snapshot=None, finalize=False):
        state = self.view()
        state.update(game=self.game, current=run)
        if snapshot is not None:
            state["snapshot"] = deepcopy(snapshot)
        if finalize:
            today = date.fromisoformat(run["day"])
            days = [
                d for d in state["days"] if 0 < (today - date.fromisoformat(d["day"])).days <= 7
            ]
            state["days"] = [run, *days]
        atomic(self.path, state)


class PlanningJob:
    """Freeze once at the first decision boundary. Late replies never change the plan."""

    def __init__(self, folder, request, provider=None, *, frame=None):
        self.request = deepcopy(request)
        self.folder = folder
        self.future = None
        self.status = "pending"
        self.frozen = None
        if provider is None:
            atomic(folder / "request.json", request)
            return
        future = self.future = Future()
        payload = deepcopy(request)

        def call():
            try:
                # Keep VI out of the serializable request, profile and cache key.
                result = provider(payload, frame=frame) if frame is not None else provider(payload)
                future.set_result(deepcopy(result))
            except Exception as exc:  # noqa: BLE001 - isolate optional provider
                future.set_exception(exc)

        Thread(target=call, name=f"{request['game']}-plan", daemon=True).start()

    def freeze(self):
        if self.status == "invalid":
            raise ValueError("invalid plan")
        if self.status != "pending":
            return deepcopy(self.frozen)
        self.status = "absent"
        if self.future is not None:
            if not self.future.done():
                self.status = "timeout"
                return None
            if self.future.exception() is not None:
                self.status = "unavailable"
                return None
            value = self.future.result()
        else:
            path = self.folder / "answer.json"
            if not path.exists():
                return None
            self.status = "invalid"
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if (
                isinstance(value, dict)
                and value.get("request_id")
                and value["request_id"] != self.request["request_id"]
            ):
                self.status = "absent"
                return None
        if value is None and self.future is not None:
            return None
        if not isinstance(value, dict) or any(
            k not in value or value[k] != self.request[k]
            for k in ("schema", "game", "request_id", "day", "version", "target")
        ):
            self.status = "invalid"
            raise ValueError("plan identity mismatch")
        self.status = "ready"
        self.frozen = deepcopy(value)
        return value


def request(monitor, day, snapshot, *, request_id=None, **extra):
    return dict(
        schema=monitor.game + "-plan/v1",
        game=monitor.game,
        request_id=request_id or uuid4().hex,
        version=monitor.version,
        day=day,
        target=snapshot.get("target"),
        snapshot=deepcopy(snapshot),
        **extra,
    )
