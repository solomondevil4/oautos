# This Python file uses the following encoding: utf-8
"""任务横幅边界的统一判定规则。

任务开始的横幅由 `module.logger.hr(title, level=0)` 打出, 固定三行:

    ════════════════════════════
    ─────────── RICHMAN ────────
    ════════════════════════════

统计 (`log_stats`) 与日志窗口 (`log_service`) 都按它切任务, 规则只在这里维护一份。
"""
import re

BOUNDARY_LINE_RE = re.compile(r"^═{15,}\s*$")
BOUNDARY_TITLE_RE = re.compile(r"^─{10,}\s*(?P<title>.*?)\s*─{10,}\s*$")


def is_task_boundary(lines: list[str], index: int) -> bool:
    """判断 `lines[index]` 是否是一条任务横幅的起始行。"""
    if index + 2 >= len(lines):
        return False
    return bool(
        BOUNDARY_LINE_RE.match(lines[index].strip())
        and BOUNDARY_TITLE_RE.match(lines[index + 1].strip())
        and BOUNDARY_LINE_RE.match(lines[index + 2].strip())
    )


def extract_boundary_title(line: str) -> str:
    """从横幅的标题行取任务标题, 取不到返回空串。"""
    matched = BOUNDARY_TITLE_RE.match(line.strip())
    return matched.group("title").strip() if matched else ""