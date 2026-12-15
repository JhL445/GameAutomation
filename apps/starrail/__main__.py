"""Run a local task decision with a JSON file or stdin. Never send input."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

from . import decide


def main():
    parser = argparse.ArgumentParser(description="星铁本地策略检查，不启动游戏或发出输入")
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--at", type=datetime.fromisoformat, help="模拟带时区的 ISO 时间")
    parser.add_argument("--dry-run", action="store_true", help="仅预览，不写入待处理反馈")
    args = parser.parse_args()
    try:
        raw = args.path.read_text(encoding="utf-8-sig") if args.path else sys.stdin.read()
        data = json.loads(raw)
        if not isinstance(data, dict) or "kind" not in data:
            raise ValueError("请输入含 kind 的单个星铁任务对象。")
        result = decide(data, now=args.at, **({"feedback_dir": None} if args.dry_run else {}))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8-sig")
    main()
