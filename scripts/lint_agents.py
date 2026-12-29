"""Offline consistency checks for project guides, game skills and the register."""

import re
import sys
from pathlib import Path

from apps.terra_context import CONTEXT_GAMES as GAMES, preflight
from apps.claude_guide import load_guide

ROOT = Path(__file__).resolve().parents[1]
GUIDE = "AGENTS.md"
REGISTER = "docs/Components.md"
DESIGN = "docs/Ext-Intf.md"
PHASES = {"计划中", "已调研", "迭代中", "部分实现", "阶段完成", "可选", "暂缓"}
LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def table(text, title, headers, errors):
    """Read one pipe table, preserving source line numbers for diagnostics."""
    started = False
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line.startswith("|"):
            if started:
                break
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line[1:].removesuffix("|"))]
        if not started:
            started = cells == headers
            continue
        if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            continue
        if len(cells) != len(headers):
            errors.append(f"{title}:{number} 应为 {len(headers)} 列，实际 {len(cells)} 列")
            continue
        for field, value in zip(headers, cells):
            if value in {"", "-", "—", "TODO"}:
                errors.append(f"{title}:{number} 缺少「{field}」")
        yield number, cells
    if not started:
        errors.append(f"{title} 找不到表头「{' / '.join(headers)}」")


def local_links(text):
    return [link for link in LINK.findall(text) if not re.match(r"\w+:", link)]


def lint(root=ROOT, *, games=GAMES):
    errors = []
    docs = {}
    skills = {f"skills/{game}/SKILL.md": game for game in games}
    names = {GUIDE, REGISTER, DESIGN, *skills}
    for pattern in ("*.md", "docs/*.md", "apps/*/README.md", "models/README.md"):
        names.update(p.relative_to(root).as_posix() for p in root.glob(pattern))
    for name in sorted(names):
        path = root / name
        if not path.is_file():
            errors.append(f"{name} 文件不存在")
            continue
        docs[name] = path.read_text(encoding="utf-8-sig")
        if not docs[name].strip():
            errors.append(f"{name} 文档为空")
        if name in skills:
            game = skills[name]
            if name not in local_links(docs.get(GUIDE, "")):
                errors.append(f"{GUIDE} 缺少游戏指南入口 {name}")
            header, sep, _ = docs[name].removeprefix("---\n").partition("\n---\n")
            if (
                not docs[name].startswith("---\n")
                or not sep
                or not re.search(rf"^name: *{re.escape(game)} *$", header, re.MULTILINE)
            ):
                errors.append(f"{name} 文件头的 name 应为 {game}")
            context = (root / "apps" / game / "ext_context.json").resolve()
            if not any(
                (path.parent / link.partition("#")[0]).resolve() == context
                for link in local_links(docs[name])
            ):
                errors.append(f"{name} 缺少对应的 apps/{game}/ext_context.json 链接")
        for number, line in enumerate(docs[name].splitlines(), 1):
            for link in local_links(line):
                filename, _, anchor = link.partition("#")
                target = path.parent / filename if filename else path
                if not target.exists():
                    errors.append(f"{name}:{number} 本地链接失效 {link}")
                elif anchor and target.suffix == ".md" and target.is_file():
                    content = target.read_text(encoding="utf-8-sig")
                    headings = {
                        re.sub(r"\s+", "-", h.strip().lower())
                        for h in re.findall(r"^#{1,6} +(.+)$", content, re.MULTILINE)
                    }
                    if f'id="{anchor}"' not in content and anchor not in headings:
                        errors.append(f"{name}:{number} 找不到显式锚点 {link}")
    if DESIGN not in docs or REGISTER not in docs:
        return errors

    modules = {}
    for number, (code, name, _, _) in table(
        docs[DESIGN], DESIGN, ["编号", "子模块", "提供的能力", "主要交付"], errors
    ):
        if code in modules:
            errors.append(f"{DESIGN}:{number} 重复编号 {code}")
        # The design table appends a Chinese translation to each English name.
        modules[code] = re.split(r"\s+(?=[\u4e00-\u9fff])", name, maxsplit=1)[0]
    if not modules:
        errors.append(f"{DESIGN} 缺少组件定义")

    headers = ["编号", "组件", "阶段", "责任边界", "主要使用方", "当前能力与验证", "下一项验收"]
    rows = list(table(docs[REGISTER], REGISTER, headers, errors))
    seen = set()
    consumers = {"用户", "脚本"} | {row[0] for _, row in rows}
    for number, (code, name, phase, _, users, progress, _) in rows:
        where = f"{REGISTER}:{number} [{code}]"
        if code in seen:
            errors.append(f"{where} 重复编号")
        seen.add(code)
        if code in modules:
            if modules[code] != name:
                errors.append(f"{where} 组件名称与设计不符，应对应 {modules[code]}")
        elif code.isdigit():
            errors.append(f"{where} 设计文档中没有该编号")
        if phase not in PHASES:
            errors.append(f"{where} 未知阶段「{phase}」，可选 {'、'.join(sorted(PHASES))}")
        if phase == "阶段完成" and not local_links(progress):
            errors.append(f"{where} 阶段完成需链接本地实现或验收依据")
        for user in users.split("、"):
            if user.strip() not in consumers:
                errors.append(f"{where} 找不到使用方「{user}」")
    for code in sorted(modules.keys() - seen):
        errors.append(f"{REGISTER} 缺少 {code} {modules[code]}")
    return errors


if __name__ == "__main__":
    # Windows pipes can default to a code page that cannot encode Chinese.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    from apps.screening_feedback import pending
    from apps.incidents import lines

    problems = lint()
    from apps.learning import CODES, pending as discoveries

    for row in discoveries():
        bucket = (
            "Ext Agent 发起复查"
            if row.get("plan", {}).get("state") == "after_primary"
            else ("设计复盘" if row.get("review") and row["owner"] == "design" else "学习留样")
        )
        print(
            bucket,
            row["game"],
            row["node"],
            row["key"],
            CODES[row["signal"]][1],
            row["subject"],
            row["decision"],
            row.get("reason", ""),
            "帧",
            row["first"]["frame_id"],
        )
    for row in pending():
        print("装备复盘", row["game"], *lines({"incidents": [row]}))
    for game in GAMES:
        try:
            info = preflight(game)
            guide = load_guide(game)
            print(
                game,
                info["entry"],
                info["terms"]["体力"],
                info["objective"],
                f"常驻规则 {guide.revision} ({len(guide.text)} 字符)",
            )
        except (KeyError, TypeError, OSError, ValueError) as exc:
            problems.append(f"{game} 上下文检查失败 {exc}")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        sys.exit(1)
    print("开发检查通过。游戏指南、上下文、组件台账和本地链接一致。")
