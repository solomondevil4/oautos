# This Python file uses the following encoding: utf-8
from __future__ import annotations

import asyncio
from collections import OrderedDict
import copy
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from module.logger import logger
from module.server.log_boundary import (
    BOUNDARY_LINE_RE as _EQ_LINE_RE,
    BOUNDARY_TITLE_RE as _TITLE_LINE_RE,
    extract_boundary_title,
    is_task_boundary,
)

PROJECT_ROOT = Path.cwd().resolve()
LOG_ROOT = (PROJECT_ROOT / "log").resolve()
POLL_INTERVAL_SECONDS = 1.0
HISTORICAL_CACHE_MAX_ENTRIES = 256
# 跨天续接：日志按自然日轮转，任务不会在 0 点结束
CARRY_OVER_ENABLED = True
_LOG_FILE_RE = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2})_(?P<script>.+)\.txt$")

_TIMESTAMP_RE = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s+\|")
_TASK_LINE_RE = re.compile(r"\[Task\]\s+(?P<task>[A-Za-z0-9_]+)\s+\(")
_EQ_TITLE_LINE_RE = re.compile(r"^═{10,}\s+(?P<title>.*?)\s+═{10,}\s*$")
_TASK_ENDED_RE = re.compile(r"^(?P<title>.+?)\s+task ended\b", re.IGNORECASE)
# script.py 在任务 run() 返回后打的收尾行，才是任务真正的结束时刻。
_SCHEDULER_END_TASK_RE = re.compile(r"Scheduler:\s*End task\s+`(?P<title>[^`]+)`", re.IGNORECASE)
_BATTLE_TITLES = {
    "GENERAL BATTLE START",
    "DUEL BATTLE",
}
_START_TITLE = "START"
_SIX_REALMS_TITLE = "SIXREALMS"
_SIX_REALMS_TASK_NAMES = {
    "MOONSEA": "MoonSea",
    "PEACOCKKINGDOM": "PeacockKingdom",
    "PUREBUDDHA": "PureBuddha",
}


@dataclass
class BattleState:
    start_time: datetime | None = None
    last_time: datetime | None = None


@dataclass
class TaskRunState:
    name: str
    start_time: datetime | None = None
    last_time: datetime | None = None
    battle_count: int = 0
    battle_total_duration_seconds: float = 0.0


@dataclass
class RuntimeState:
    saw_start_boundary: bool = False
    pre_start_first: datetime | None = None
    region_last: datetime | None = None
    session_start: datetime | None = None
    total_duration: float = 0.0


@dataclass
class HistoricalStatsCacheEntry:
    expires_at: datetime
    payload: dict[str, Any]
    signature: tuple[int, int] = (0, 0)


class LogStatsParser:
    def __init__(self) -> None:
        self.summary: dict[str, dict[str, Any]] = {}
        self.runtime = RuntimeState()
        self._pending_task_name: str | None = None
        self._pending_task_start_name: str | None = None
        self._pending_battle_start = False
        self._active_task: TaskRunState | None = None
        self._active_battle: BattleState | None = None
        self._six_realms_active = False
        self._six_realms_start_time: datetime | None = None
        self._six_realms_last_time: datetime | None = None

    def consume_lines(self, lines: list[str]) -> None:
        index = 0
        total = len(lines)
        while index < total:
            line = lines[index].rstrip("\r\n")

            if self._is_task_boundary(lines, index):
                title = self._extract_boundary_title(lines[index + 1])
                self._handle_task_boundary(title)
                index += 3
                continue

            equal_title = self._extract_equal_boundary_title(line)
            if equal_title is not None and self._handle_equal_boundary(equal_title):
                index += 1
                continue

            if self._is_battle_boundary(line):
                if not self._six_realms_active:
                    self._handle_battle_boundary()
                index += 1
                continue

            self._consume_regular_line(line)
            index += 1

    def snapshot(self, script_name: str = "", tail_lines: list[str] | None = None) -> dict[str, Any]:
        parser = copy.deepcopy(self)
        if tail_lines:
            parser.consume_lines(tail_lines)
        parser._close_active_battle()
        parser._close_active_task()

        tasks = parser._build_tasks_payload()
        return {
            "script_name": script_name,
            "total_runtime_seconds": parser._current_total_runtime(),
            "total_task_run_count": sum(task["run_count"] for task in tasks.values()),
            "total_battle_count": sum(
                0 if task["battle"] is None else int(task["battle"]["count"])
                for task in tasks.values()
            ),
            "tasks": tasks,
        }

    @classmethod
    def parse_lines(cls, lines: list[str], script_name: str = "") -> dict[str, Any]:
        parser = cls()
        parser.consume_lines(lines)
        return parser.snapshot(script_name=script_name)

    @classmethod
    def parse_lines_with_carry(
        cls,
        lines: list[str],
        carry_lines: list[str],
        day_start: datetime,
        script_name: str = "",
    ) -> dict[str, Any]:
        """解析某天日志，并用前一天尾部内容做跨天状态续接。

        Args:
            lines: 当天日志的全部行。
            carry_lines: 前一天最后一个任务边界到文件末尾的行。
            day_start: 当天 00:00。
            script_name: 脚本名。

        Returns:
            与 `parse_lines` 同构的统计结果。
        """
        parser = cls()
        if carry_lines:
            parser.consume_lines(carry_lines)
            parser._carry_over_to(day_start)
        parser.consume_lines(lines)
        return parser.snapshot(script_name=script_name)

    def _carry_over_to(self, day_start: datetime) -> None:
        """把继承来的状态裁剪到 `day_start`，只保留「哪个任务在跑」。"""
        self.summary = {}
        self.runtime = RuntimeState()

        if self._active_task is not None:
            if self._active_task.start_time is not None and self._active_task.start_time < day_start:
                self._active_task.start_time = day_start
            self._active_task.battle_count = 0
            self._active_task.battle_total_duration_seconds = 0.0

        if self._active_battle is not None:
            start_time = self._active_battle.start_time
            if start_time is not None and start_time < day_start:
                # 跨午夜的那次战斗归属开始日
                self._active_battle = None
                self._pending_battle_start = False

        if self._six_realms_start_time is not None and self._six_realms_start_time < day_start:
            self._six_realms_start_time = day_start

    @staticmethod
    def _is_task_boundary(lines: list[str], index: int) -> bool:
        return is_task_boundary(lines, index)

    @classmethod
    def last_boundary_index(cls, lines: list[str]) -> int:
        """返回最后一个任务边界（三行横幅）的起始行号；没有边界时返回 0。"""
        for index in range(len(lines) - 3, -1, -1):
            if cls._is_task_boundary(lines, index):
                return index
        return 0

    @staticmethod
    def _extract_boundary_title(line: str) -> str:
        return extract_boundary_title(line)

    @staticmethod
    def _extract_equal_boundary_title(line: str) -> str | None:
        matched = _EQ_TITLE_LINE_RE.match(line.strip())
        if not matched:
            return None
        title = matched.group("title").strip()
        return title or None

    @staticmethod
    def _extract_timestamp(line: str) -> datetime | None:
        s = line.lstrip()
        if (
            len(s) >= 24
            and s[4] == "-"
            and s[7] == "-"
            and s[10] == " "
            and s[13] == ":"
            and s[16] == ":"
            and s[19] == "."
            and "|" in s[23:32]
        ):
            try:
                return datetime(
                    int(s[0:4]),
                    int(s[5:7]),
                    int(s[8:10]),
                    int(s[11:13]),
                    int(s[14:16]),
                    int(s[17:19]),
                    int(s[20:23]) * 1000,
                )
            except ValueError:
                pass
        matched = _TIMESTAMP_RE.match(s)
        if not matched:
            return None
        return datetime.strptime(matched.group("ts"), "%Y-%m-%d %H:%M:%S.%f")

    @staticmethod
    def _extract_task_ended_title(line: str) -> str | None:
        message = line.rsplit("|", 1)[-1].strip()
        matched = _TASK_ENDED_RE.match(message)
        return matched.group("title").strip() if matched else None

    @staticmethod
    def _extract_scheduler_end_title(line: str) -> str | None:
        message = line.rsplit("|", 1)[-1].strip()
        matched = _SCHEDULER_END_TASK_RE.search(message)
        return matched.group("title").strip() if matched else None

    @staticmethod
    def _is_battle_boundary(line: str) -> bool:
        matched = _TITLE_LINE_RE.match(line.strip())
        if not matched:
            return False
        return matched.group("title").strip().upper() in _BATTLE_TITLES

    @staticmethod
    def _normalize_title(title: str) -> str:
        return re.sub(r"\s+", "", title).upper()

    @classmethod
    def _is_six_realms_title(cls, title: str) -> bool:
        return cls._normalize_title(title) == _SIX_REALMS_TITLE

    @classmethod
    def _format_six_realms_task_name(cls, title: str) -> str:
        stripped = re.sub(r"\s+", " ", title.strip())
        normalized = cls._normalize_title(stripped)
        if normalized in _SIX_REALMS_TASK_NAMES:
            return _SIX_REALMS_TASK_NAMES[normalized]
        return stripped.title() if stripped.isupper() else stripped

    def _handle_task_boundary(self, title: str) -> None:
        self._close_active_battle()
        self._close_active_task()
        self._reset_six_realms_state()
        if title.upper() == _START_TITLE:
            self._handle_start_boundary()
            self._pending_task_start_name = None
            return
        if self._is_six_realms_title(title):
            self._six_realms_active = True
            self._pending_task_name = None
            self._pending_task_start_name = None
            return
        self._pending_task_start_name = self._pending_task_name or title
        self._pending_task_name = None

    def _handle_equal_boundary(self, title: str) -> bool:
        if not self._six_realms_active:
            return False

        task_name = self._format_six_realms_task_name(title)
        if self._active_task is None:
            self._active_task = TaskRunState(
                name=task_name,
                start_time=self._six_realms_start_time,
                last_time=self._six_realms_last_time,
            )
        elif self._normalize_title(self._active_task.name) != self._normalize_title(task_name):
            self._close_active_battle()
            self._close_active_task()
            self._active_task = TaskRunState(
                name=task_name,
                start_time=self._six_realms_start_time,
                last_time=self._six_realms_last_time,
            )

        self._close_active_battle()
        self._pending_battle_start = True
        return True

    def _reset_six_realms_state(self) -> None:
        self._six_realms_active = False
        self._six_realms_start_time = None
        self._six_realms_last_time = None

    def _handle_start_boundary(self) -> None:
        runtime = self.runtime
        if not runtime.saw_start_boundary:
            runtime.saw_start_boundary = True
            runtime.total_duration = self._append_duration(
                runtime.total_duration,
                runtime.pre_start_first,
                runtime.region_last,
            )
        else:
            runtime.total_duration = self._append_duration(
                runtime.total_duration,
                runtime.session_start,
                runtime.region_last,
            )
        runtime.session_start = None
        runtime.region_last = None

    def _handle_battle_boundary(self) -> None:
        self._close_active_battle()
        if self._active_task is not None:
            self._pending_battle_start = True

    def _consume_regular_line(self, line: str) -> None:
        matched = _TASK_LINE_RE.search(line)
        if matched:
            self._pending_task_name = matched.group("task").strip()

        ts = self._extract_timestamp(line)
        if ts is None:
            return

        self._consume_runtime_timestamp(ts)
        self._consume_six_realms_timestamp(ts)

        if self._pending_task_start_name:
            self._active_task = TaskRunState(name=self._pending_task_start_name, start_time=ts, last_time=ts)
            self._pending_task_start_name = None
        elif self._active_task is not None:
            if self._active_task.start_time is None:
                self._active_task.start_time = ts
            self._active_task.last_time = ts

        if self._pending_battle_start and self._active_task is not None:
            self._active_battle = BattleState(start_time=ts, last_time=ts)
            self._pending_battle_start = False
        elif self._active_battle is not None:
            self._active_battle.last_time = ts

        task_ended_title = self._extract_task_ended_title(line)
        if task_ended_title is not None:
            self._handle_task_ended(task_ended_title)

        scheduler_end_title = self._extract_scheduler_end_title(line)
        if scheduler_end_title is not None:
            self._handle_scheduler_task_end(scheduler_end_title, ts)

    def _consume_runtime_timestamp(self, ts: datetime) -> None:
        runtime = self.runtime
        runtime.region_last = ts
        if not runtime.saw_start_boundary:
            if runtime.pre_start_first is None:
                runtime.pre_start_first = ts
            return
        if runtime.session_start is None:
            runtime.session_start = ts

    def _consume_six_realms_timestamp(self, ts: datetime) -> None:
        if not self._six_realms_active:
            return
        if self._six_realms_start_time is None:
            self._six_realms_start_time = ts
        self._six_realms_last_time = ts

    def _handle_task_ended(self, title: str) -> None:
        if not self._six_realms_active or self._active_task is None:
            return
        if self._normalize_title(title) != self._normalize_title(self._active_task.name):
            return
        self._close_active_battle()

    def _handle_scheduler_task_end(self, title: str, ts: datetime) -> None:
        """用调度器的收尾行给任务时长收口。

        任务时长原本是 [start_time, last_time]，而 last_time 会一路刷新到**下一个任务
        边界出现**为止，于是「本任务真正跑完 → 下一个任务开始」之间的空闲（等待、
        切配置、脚本间隙）也被算进本任务。

        `Scheduler: End task` 是 script.py 里 `self.run(...)` 返回之后打的，代表任务
        真实结束时刻，用它钉住 last_time 即可把空闲排除在外。
        """
        if self._active_task is None:
            return
        if self._normalize_title(title) != self._normalize_title(self._active_task.name):
            return
        self._active_task.last_time = ts
        self._close_active_battle()
        self._close_active_task()

    def _close_active_battle(self) -> None:
        if self._active_task is None or self._active_battle is None:
            self._active_battle = None
            self._pending_battle_start = False
            return

        start_time = self._active_battle.start_time
        end_time = self._active_battle.last_time
        if start_time is not None and end_time is not None and end_time >= start_time:
            duration = round((end_time - start_time).total_seconds(), 3)
            self._active_task.battle_count += 1
            self._active_task.battle_total_duration_seconds = round(
                self._active_task.battle_total_duration_seconds + duration,
                3,
            )

        self._active_battle = None
        self._pending_battle_start = False

    def _close_active_task(self) -> None:
        if self._active_task is None:
            self._pending_task_start_name = None
            return

        start_time = self._active_task.start_time
        end_time = self._active_task.last_time
        if start_time is None or end_time is None or end_time < start_time:
            self._active_task = None
            self._pending_task_start_name = None
            return

        duration = round((end_time - start_time).total_seconds(), 3)
        task_data = self.summary.setdefault(
            self._active_task.name,
            {
                "run_count": 0,
                "total_duration_seconds": 0.0,
                "battle_count": 0,
                "battle_total_duration_seconds": 0.0,
                "runs": [],
            },
        )
        task_data["run_count"] += 1
        task_data["total_duration_seconds"] = round(task_data["total_duration_seconds"] + duration, 3)
        task_data["battle_count"] += self._active_task.battle_count
        task_data["battle_total_duration_seconds"] = round(
            task_data["battle_total_duration_seconds"] + self._active_task.battle_total_duration_seconds,
            3,
        )
        task_data["runs"].append(
            {
                "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                "end_time": end_time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                "duration_seconds": duration,
                "battle": self._build_battle_payload(
                    self._active_task.battle_count,
                    self._active_task.battle_total_duration_seconds,
                ),
            }
        )

        self._active_task = None
        self._pending_task_start_name = None

    def _build_tasks_payload(self) -> dict[str, dict[str, Any]]:
        cleaned_tasks: dict[str, dict[str, Any]] = {}
        for task_name, task_data in self.summary.items():
            cleaned_tasks[task_name] = {
                "run_count": int(task_data.get("run_count", 0)),
                "total_duration_seconds": round(float(task_data.get("total_duration_seconds", 0.0)), 3),
                "battle": self._build_battle_payload(
                    int(task_data.get("battle_count", 0)),
                    float(task_data.get("battle_total_duration_seconds", 0.0)),
                ),
                "runs": task_data.get("runs", []),
            }
        return cleaned_tasks

    def _current_total_runtime(self) -> float:
        runtime = self.runtime
        if runtime.saw_start_boundary:
            total_duration = self._append_duration(runtime.total_duration, runtime.session_start, runtime.region_last)
        else:
            total_duration = self._append_duration(0.0, runtime.pre_start_first, runtime.region_last)
        return round(total_duration, 3)

    @staticmethod
    def _build_battle_payload(count: int, total_duration_seconds: float) -> dict[str, Any] | None:
        if count <= 0:
            return None
        return {
            "count": int(count),
            "avg_duration_seconds": round(total_duration_seconds / count, 3),
        }

    @staticmethod
    def _append_duration(total_duration: float, start_time: datetime | None, end_time: datetime | None) -> float:
        if start_time is None or end_time is None or end_time < start_time:
            return total_duration
        return round(total_duration + (end_time - start_time).total_seconds(), 3)


@dataclass
class TodayLogCache:
    day: str
    path: Path
    position: int = 0
    signature: tuple[int, int] = (0, 0)
    parser: LogStatsParser = field(default_factory=LogStatsParser)
    tail_lines: list[str] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)


class LogStatsService:
    def __init__(self) -> None:
        self._today_cache: dict[str, TodayLogCache] = {}
        self._historical_cache: OrderedDict[tuple[str, str], HistoricalStatsCacheEntry] = OrderedDict()
        self._cache_lock = threading.RLock()

    @staticmethod
    def _normalize_script_name(script_name: str) -> str:
        name = str(script_name or "").strip()
        return name.split("_", 1)[0] if "_" in name else name

    def build_stats(self, script_name: str, target_day: date) -> dict[str, Any]:
        normalized = self._normalize_script_name(script_name)
        with self._cache_lock:
            if target_day == date.today():
                return self._build_today_stats(normalized)
            return self._build_historical_stats(normalized, target_day)

    def list_available_dates(self, script_name: str) -> dict[str, Any]:
        normalized = self._normalize_script_name(script_name)
        dates: set[str] = set()
        if LOG_ROOT.exists():
            for path in LOG_ROOT.iterdir():
                if not path.is_file():
                    continue

                matched = _LOG_FILE_RE.match(path.name)
                if not matched:
                    continue

                day_text = matched.group("day")
                try:
                    date.fromisoformat(day_text)
                except ValueError:
                    continue

                if matched.group("script") != normalized:
                    continue
                dates.add(day_text)

        return {
            "script_name": normalized,
            "dates": sorted(dates, reverse=True),
        }

    async def stream_events(self, script_name: str, target_day: date):
        normalized = self._normalize_script_name(script_name)
        snapshot = await asyncio.to_thread(self.build_stats, normalized, target_day)
        yield self._encode_sse("snapshot", snapshot)

        last_signature = self._today_log_signature(normalized)
        last_snapshot = copy.deepcopy(snapshot)
        while True:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            current_signature = self._today_log_signature(normalized)
            if current_signature == last_signature:
                continue
            last_signature = current_signature
            current_snapshot = await asyncio.to_thread(self.build_stats, normalized, target_day)
            payload = self._build_update_payload(normalized, last_snapshot, current_snapshot)
            if payload is None:
                continue
            last_snapshot = copy.deepcopy(current_snapshot)
            yield self._encode_sse("update", payload)

    def _build_historical_stats(self, script_name: str, target_day: date) -> dict[str, Any]:
        """历史日期统计，纯内存 LRU 缓存（按文件签名自动失效，不落盘）。"""
        cache_key = (script_name, target_day.isoformat())
        path = self._log_path(script_name, target_day)
        prev_path = self._log_path(script_name, target_day - timedelta(days=1))
        signature = (self._file_signature(path), self._file_signature(prev_path))

        cached = self._historical_cache.get(cache_key)
        if cached is not None and cached.signature == signature:
            self._historical_cache.move_to_end(cache_key)
            return copy.deepcopy(cached.payload)

        payload = self._parse_log_file(path)
        self._historical_cache[cache_key] = HistoricalStatsCacheEntry(
            expires_at=datetime.max,
            payload=copy.deepcopy(payload),
            signature=signature,
        )
        self._historical_cache.move_to_end(cache_key)
        while len(self._historical_cache) > HISTORICAL_CACHE_MAX_ENTRIES:
            self._historical_cache.popitem(last=False)
        return payload

    def warmup_recent(self, days: int = 7) -> int:
        """后台预热最近若干天内存在日志的历史统计到内存缓存。"""
        if not LOG_ROOT.exists():
            return 0
        today = date.today()
        cutoff = today - timedelta(days=max(1, days))
        targets: list[tuple[date, str]] = []
        for path in LOG_ROOT.iterdir():
            if not path.is_file():
                continue
            matched = _LOG_FILE_RE.match(path.name)
            if not matched:
                continue
            try:
                day = date.fromisoformat(matched.group("day"))
            except ValueError:
                continue
            if cutoff <= day < today:
                targets.append((day, matched.group("script")))
        targets.sort(key=lambda item: item[0], reverse=True)
        warmed = 0
        for day, script_name in targets:
            try:
                self.build_stats(script_name, day)
                warmed += 1
            except Exception:
                continue
        return warmed

    @staticmethod
    def _file_signature(path: Path) -> tuple[int, int]:
        """返回文件的 (size, mtime_ns)，文件不存在时为 (0, 0)。"""
        try:
            stat = path.stat()
        except OSError:
            return (0, 0)
        return (int(stat.st_size), int(stat.st_mtime_ns))

    def _build_today_stats(self, script_name: str) -> dict[str, Any]:
        cache = self._refresh_today_cache(script_name)
        return copy.deepcopy(cache.snapshot)

    def _build_update_payload(
        self,
        script_name: str,
        previous_snapshot: dict[str, Any],
        current_snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        previous_tasks = previous_snapshot.get("tasks", {}) if isinstance(previous_snapshot, dict) else {}
        current_tasks = current_snapshot.get("tasks", {}) if isinstance(current_snapshot, dict) else {}

        changed_tasks: dict[str, Any] = {}
        for task_name, task_data in current_tasks.items():
            if previous_tasks.get(task_name) != task_data:
                changed_tasks[task_name] = task_data

        removed_tasks = sorted(name for name in previous_tasks.keys() if name not in current_tasks)

        totals_changed = any(
            previous_snapshot.get(field) != current_snapshot.get(field)
            for field in ("total_runtime_seconds", "total_task_run_count", "total_battle_count")
        )
        if not totals_changed and not changed_tasks and not removed_tasks:
            return None

        return {
            "script_name": script_name,
            "total_runtime_seconds": current_snapshot.get("total_runtime_seconds", 0),
            "total_task_run_count": current_snapshot.get("total_task_run_count", 0),
            "total_battle_count": current_snapshot.get("total_battle_count", 0),
            "changed_tasks": changed_tasks,
            "removed_tasks": removed_tasks,
        }

    def _parse_log_file(self, path: Path) -> dict[str, Any]:
        script_name = self._extract_script_name_from_path(path)
        if not path.exists():
            return self._empty_stats(script_name)

        day_start = self._day_start_of(path)
        carry_lines = self._carry_over_lines(path)
        with path.open("r", encoding="utf-8", errors="ignore") as file:
            lines = file.readlines()
        return self._parse_lines(
            lines, script_name=script_name, carry_lines=carry_lines, day_start=day_start
        )

    @staticmethod
    def _day_start_of(path: Path) -> datetime | None:
        """从日志文件名解析出该文件所属自然日的 00:00。"""
        matched = _LOG_FILE_RE.match(path.name)
        if not matched:
            return None
        try:
            return datetime.combine(date.fromisoformat(matched.group("day")), datetime.min.time())
        except ValueError:
            return None

    def _carry_over_lines(self, path: Path) -> list[str]:
        """取前一天日志「最后一个任务边界 → EOF」的行用于预热。

        反向按块读尾部曾试过，但块首半行会让起点偏移，故整份读入再切。

        Args:
            path: 当天日志文件路径。

        Returns:
            预热用行；无前一天文件时为空列表。
        """
        if not CARRY_OVER_ENABLED:
            return []
        day_start = self._day_start_of(path)
        if day_start is None:
            return []

        prev_path = path.with_name(
            f"{(day_start.date() - timedelta(days=1)).isoformat()}_{self._extract_script_name_from_path(path)}.txt"
        )
        if not prev_path.exists():
            return []

        try:
            with prev_path.open("r", encoding="utf-8", errors="ignore") as file:
                prev_lines = file.readlines()
        except OSError as exc:
            logger.warning(f"Carry-over read failed for {prev_path.name}: {exc}")
            return []

        start = LogStatsParser.last_boundary_index(prev_lines)
        return prev_lines[start:]

    @staticmethod
    def _extract_script_name_from_path(path: Path) -> str:
        parts = path.stem.split("_", 1)
        return parts[1] if len(parts) == 2 else path.stem

    @staticmethod
    def _parse_lines(
        lines: list[str],
        script_name: str = "",
        carry_lines: list[str] | None = None,
        day_start: datetime | None = None,
    ) -> dict[str, Any]:
        if carry_lines and day_start is not None:
            payload = LogStatsParser.parse_lines_with_carry(
                lines, carry_lines, day_start, script_name=script_name
            )
        else:
            payload = LogStatsParser.parse_lines(lines, script_name=script_name)
        return {
            "script_name": payload.get("script_name", script_name),
            "total_runtime_seconds": round(float(payload.get("total_runtime_seconds", 0.0)), 3),
            "total_task_run_count": int(payload.get("total_task_run_count", 0)),
            "total_battle_count": int(payload.get("total_battle_count", 0)),
            "tasks": payload.get("tasks", {}),
        }

    def _today_log_signature(self, script_name: str) -> tuple[int, int]:
        today_file = self._today_log_path(script_name)
        if not today_file.exists():
            return (0, 0)
        stat = today_file.stat()
        return (int(stat.st_size), int(stat.st_mtime_ns))

    @staticmethod
    def _log_path(script_name: str, target_day: date) -> Path:
        return LOG_ROOT / f"{target_day.isoformat()}_{script_name}.txt"

    def _today_log_path(self, script_name: str) -> Path:
        return self._log_path(script_name, date.today())

    def _refresh_today_cache(self, script_name: str) -> TodayLogCache:
        today = date.today().isoformat()
        today_file = self._today_log_path(script_name)
        cache = self._today_cache.get(script_name)

        if cache is not None and cache.day != today:
            cache = None

        if not today_file.exists():
            empty_cache = self._new_today_cache(today, today_file, script_name)
            self._today_cache[script_name] = empty_cache
            return empty_cache

        stat = today_file.stat()
        signature = (int(stat.st_size), int(stat.st_mtime_ns))
        if cache is not None and cache.path == today_file and cache.signature == signature:
            return cache

        should_reset = (
            cache is None
            or cache.path != today_file
            or stat.st_size < cache.position
        )
        if should_reset:
            cache = self._new_today_cache(today, today_file, script_name)

        with today_file.open("r", encoding="utf-8", errors="ignore") as file:
            if cache.position > 0:
                file.seek(cache.position)
            new_lines = file.readlines()
            cache.position = file.tell()

        merged_lines = cache.tail_lines + new_lines
        confirmed_lines, cache.tail_lines = self._split_confirmed_lines(merged_lines)
        if confirmed_lines:
            cache.parser.consume_lines(confirmed_lines)

        cache.signature = signature
        cache.snapshot = cache.parser.snapshot(script_name=script_name, tail_lines=cache.tail_lines)
        self._today_cache[script_name] = cache
        return cache

    def _new_today_cache(self, today: str, today_file: Path, script_name: str) -> TodayLogCache:
        """新建当天增量缓存，并完成跨天状态续接。"""
        parser = LogStatsParser()
        day_start = self._day_start_of(today_file)
        carry_lines = self._carry_over_lines(today_file)
        if carry_lines and day_start is not None:
            parser.consume_lines(carry_lines)
            parser._carry_over_to(day_start)
            logger.info(
                f"Log stats carry-over applied: {script_name} <- {len(carry_lines)} lines"
            )
        return TodayLogCache(
            day=today,
            path=today_file,
            parser=parser,
            snapshot=self._empty_stats(script_name),
        )

    @staticmethod
    def _split_confirmed_lines(lines: list[str]) -> tuple[list[str], list[str]]:
        if not lines:
            return [], []

        if len(lines) >= 3 and LogStatsParser._is_task_boundary(lines, len(lines) - 3):
            return lines, []

        tail_size = 0
        if _EQ_LINE_RE.match(lines[-1].strip()):
            tail_size = 1
        if (
            len(lines) >= 2
            and _EQ_LINE_RE.match(lines[-2].strip())
            and _TITLE_LINE_RE.match(lines[-1].strip())
        ):
            tail_size = 2

        if tail_size <= 0:
            return lines, []
        return lines[:-tail_size], lines[-tail_size:]

    @staticmethod
    def _empty_stats(script_name: str) -> dict[str, Any]:
        return {
            "script_name": script_name,
            "total_runtime_seconds": 0,
            "total_task_run_count": 0,
            "total_battle_count": 0,
            "tasks": {},
        }

    @staticmethod
    def _compact_json(payload: dict[str, Any]) -> str:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def _encode_sse(self, event: str, payload: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {self._compact_json(payload)}\n\n"


log_stats_service = LogStatsService()
