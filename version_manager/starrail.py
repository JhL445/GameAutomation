"""Read HoYoPlay's mainland China Star Rail installation and release branch."""

from __future__ import annotations

from configparser import ConfigParser, Error
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

GAME_ID = "64kMb5iAWu"
BIZ = "hkrpg_cn"
URL = (
    "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameBranches"
    f"?launcher_id=jGHBHlcOq1&game_ids%5B%5D={GAME_ID}"
)
MAX_BYTES = 256 * 1024


def number(tag):
    if not isinstance(tag, str) or not re.fullmatch(
        r"[1-9][0-9]{0,4}\.[0-9]{1,5}\.[0-9]{1,5}", tag
    ):
        raise ValueError("版本号格式无法确认")
    return tuple(map(int, tag.split(".")))


def installed(executable: Path):
    if executable.name.lower() != "starrail.exe" or not executable.is_file():
        raise ValueError("未找到星铁主程序")
    config = ConfigParser(interpolation=None)
    try:
        with executable.with_name("config.ini").open(encoding="utf-8-sig") as stream:
            config.read_file(stream)
        general = config["General"]
        tag = general["game_version"]
    except (OSError, Error, UnicodeError, KeyError) as exc:
        raise ValueError("未能读取星铁 config.ini 的 game_version") from exc
    if (
        general.get("channel") != "1"
        or general.get("sub_channel") != "1"
        or general.get("cps") != "mihoyo"
        or BIZ not in general.get("uapc", "")
    ):
        raise ValueError("无法核实星铁国服官服渠道")
    number(tag)
    return tag


def fetch():
    # No credentials, account ID, device ID, installation path or local version.
    request = Request(URL, headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    with urlopen(request, timeout=5) as response:
        if response.status != 200 or response.geturl() != URL:
            raise ValueError("版本服务响应异常")
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("版本清单超出大小限制")
    return json.loads(raw)


def releases(payload):
    """Only the production tag can make an update mandatory."""
    if type(payload.get("retcode")) is not int or payload["retcode"] != 0:
        raise ValueError("版本服务未返回成功状态")
    branches = payload["data"]["game_branches"]
    matches = [
        row for row in branches if row["game"]["id"] == GAME_ID and row["game"]["biz"] == BIZ
    ]
    if len(matches) != 1 or matches[0]["main"]["branch"] != "main":
        raise ValueError("未找到唯一的星铁官服正式分支")
    row = matches[0]
    latest = row["main"]["tag"]
    number(latest)
    # Missing or malformed optional data cannot invalidate a verified main tag.
    pre = row.get("pre_download")
    if "pre_download" in row and pre is None:
        return latest, False, None
    tag = pre.get("tag") if isinstance(pre, dict) else None
    try:
        if number(tag) > number(latest):
            return latest, True, tag
    except ValueError:
        pass
    return latest, None, None
