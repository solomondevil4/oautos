# This Python file uses the following encoding: utf-8
"""纳物库统计（`log/storage_stats`）的读取服务。

数据由 `tasks/DailyTrifles/script_task.py` 的 `run_storage_stats()` 落盘：

- 新布局：`log/storage_stats/{实例名}/{日期}/{时间戳}.json`（配套同名 `.png`）
- 旧布局：`log/storage_stats/{实例名}/{时间戳}.json`（2026-10-05 之前）

对外：`daily_series` 返回某实例的**全部快照**（同一天可能有多次运行），按时间戳
新到旧；日期取自文件名里的时间戳前缀，所以两种布局都能扫到。若消费方只想看每天
最后一次，自行取每个日期的第一条即可。
"""
from __future__ import annotations

from collections import OrderedDict
import json
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote

from module.server.log_service import LOG_ROOT

STORAGE_STATS_ROOT = (LOG_ROOT / "storage_stats").resolve()
_SERIES_CACHE_MAX_INSTANCES = 64
_SERIES_MEMORY_CACHE: OrderedDict[str, tuple[list[list[Any]], dict[str, Any]]] = OrderedDict()
_SERIES_CACHE_LOCK = threading.RLock()

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STAMP_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})$")
_UNSAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class StorageStatsError(Exception):
    """纳物库统计读取的业务异常。

    Args:
        status_code: 转换成 HTTP 响应时使用的状态码。
        code: 给前端判断错误类型使用的稳定错误码。
        message: 面向调用方的错误说明。
    """

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def safe_path(*parts: str) -> Path:
    """把若干路径片段拼到 STORAGE_STATS_ROOT 下，并校验名称合法且没有越界。

    Args:
        *parts: 相对 STORAGE_STATS_ROOT 的路径片段（如实例名、日期）。

    Returns:
        解析后的绝对路径。

    Raises:
        StorageStatsError: 名称为空/含非法字符，或解析后越出根目录。
    """

    for part in parts:
        if not part or part in (".", "..") or _UNSAFE_NAME_RE.search(part):
            raise StorageStatsError(400, "invalid_name", f"非法名称: {part!r}")
    target = STORAGE_STATS_ROOT.joinpath(*parts).resolve()
    try:
        target.relative_to(STORAGE_STATS_ROOT)
    except ValueError as exc:
        raise StorageStatsError(400, "invalid_path", "路径越界") from exc
    return target


def _check_date(day: str) -> str:
    """校验日期字符串格式。

    Args:
        day: 形如 `2026-10-05` 的日期。

    Returns:
        原样返回的日期字符串。

    Raises:
        StorageStatsError: 格式不是 `YYYY-MM-DD`。
    """

    if not _DATE_RE.match(str(day or "")):
        raise StorageStatsError(400, "invalid_date", "日期格式应为 YYYY-MM-DD")
    return day


def iter_snapshots(instance_dir: Path) -> list[tuple[str, str, Path]]:
    """列出实例目录下的全部快照，按时间戳升序。

    递归扫描是为了同时兼容 `{实例}/{日期}/{时间戳}.json` 与 `{实例}/{时间戳}.json`
    两种布局；日期与排序都取自文件名里的时间戳，文件名不符合约定的 json 直接跳过。

    这里刻意返回**同一天的多次运行**（而不是只留最后一次），因为清理服务需要知道
    哪些快照是不可达的死数据；读取路径请用 `_iter_latest_runs`。

    Args:
        instance_dir: 实例目录。

    Returns:
        `[(日期, 时间戳, json 路径), ...]`，按时间戳升序。
    """

    snapshots: list[tuple[str, str, Path]] = []
    if not instance_dir.is_dir():
        return snapshots
    for path in instance_dir.rglob("*.json"):
        match = _STAMP_RE.match(path.stem)
        if not match:
            continue
        snapshots.append((match.group("date"), path.stem, path))
    snapshots.sort(key=lambda item: item[1])
    return snapshots


def _iter_latest_runs(instance_dir: Path) -> dict[str, tuple[str, Path]]:
    """扫描实例目录，返回 `日期 -> (时间戳, 该日期最后一次的 json 路径)`。

    升序遍历 `iter_snapshots` 后直接覆盖，等价于「取时间戳最大的那次」。
    """

    latest: dict[str, tuple[str, Path]] = {}
    for day, stamp, path in iter_snapshots(instance_dir):
        latest[day] = (stamp, path)
    return latest


def _build_day_record(instance: str, day: str, stamp: str, json_path: Path) -> dict[str, Any]:
    """把一次落盘结果组装成响应用的字典（含截图名与截图 URL）。"""

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StorageStatsError(500, "invalid_data", f"统计文件读取失败: {json_path.name}") from exc

    image = json_path.with_suffix(".png")
    image_name = image.name if image.is_file() else None
    return {
        "instance": instance,
        "date": day,
        "timestamp": stamp,
        "image": image_name,
        "image_url": (
            f"/storage_stats/{quote(instance)}/{day}/image" if image_name else None
        ),
        "data": data,
    }


def list_instances() -> dict[str, Any]:
    """列出所有实例及其有数据的日期（新到旧）。"""

    if not STORAGE_STATS_ROOT.is_dir():
        return {"instances": []}
    instances = []
    for instance_dir in sorted(STORAGE_STATS_ROOT.iterdir(), key=lambda p: p.name):
        if not instance_dir.is_dir():
            continue
        dates = sorted(_iter_latest_runs(instance_dir), reverse=True)
        instances.append({"name": instance_dir.name, "dates": dates})
    return {"instances": instances}


def _snapshots_signature(snapshots: list[tuple[str, str, Path]]) -> list[list[Any]]:
    """计算实例快照列表的轻量文件签名（相对路径、大小、mtime_ns、是否有截图）。"""

    sig: list[list[Any]] = []
    for _, stamp, path in snapshots:
        try:
            st = path.stat()
            size = int(st.st_size)
            mtime_ns = int(st.st_mtime_ns)
        except OSError:
            size = 0
            mtime_ns = 0
        has_image = path.with_suffix(".png").is_file()
        sig.append([stamp, size, mtime_ns, has_image])
    return sig


def _load_series_cache(instance: str, sig: list[list[Any]]) -> dict[str, Any] | None:
    with _SERIES_CACHE_LOCK:
        mem = _SERIES_MEMORY_CACHE.get(instance)
        if mem is not None and mem[0] == sig:
            _SERIES_MEMORY_CACHE.move_to_end(instance)
            return mem[1]
    return None


def _save_series_cache(instance: str, sig: list[list[Any]], payload: dict[str, Any]) -> None:
    with _SERIES_CACHE_LOCK:
        _SERIES_MEMORY_CACHE[instance] = (sig, payload)
        _SERIES_MEMORY_CACHE.move_to_end(instance)
        while len(_SERIES_MEMORY_CACHE) > _SERIES_CACHE_MAX_INSTANCES:
            _SERIES_MEMORY_CACHE.popitem(last=False)


def warmup_all() -> int:
    """后台预热全部实例的监控快照序列到内存缓存。"""
    if not STORAGE_STATS_ROOT.is_dir():
        return 0
    warmed = 0
    for instance_dir in sorted(STORAGE_STATS_ROOT.iterdir(), key=lambda p: p.name):
        if not instance_dir.is_dir():
            continue
        try:
            daily_series(instance_dir.name)
            warmed += 1
        except Exception:
            continue
    return warmed


def daily_series(instance: str) -> dict[str, Any]:
    """取某实例**全部快照**，按时间戳新到旧返回（命中签名缓存时秒返回）。

    同一天可能有多条（脚本一天内多次运行），每条都带完整时间戳，前端据此在同一天
    内切换。`iter_snapshots` 已按时间戳升序，这里翻转为新到旧。

    Raises:
        StorageStatsError: 实例目录不存在。
    """

    instance_dir = safe_path(instance)
    if not instance_dir.is_dir():
        raise StorageStatsError(404, "instance_not_found", f"实例不存在: {instance}")
    snapshots = iter_snapshots(instance_dir)
    sig = _snapshots_signature(snapshots)
    cached = _load_series_cache(instance, sig)
    if cached is not None:
        return cached
    days = [
        _build_day_record(instance, day, stamp, path)
        for day, stamp, path in snapshots
    ]
    days.reverse()
    payload = {"instance": instance, "days": days}
    _save_series_cache(instance, sig, payload)
    return payload


def daily_latest(instance: str, day: str) -> dict[str, Any]:
    """取某实例某日期最后一次的统计。

    Raises:
        StorageStatsError: 实例目录不存在，或该日期没有数据。
    """

    _check_date(day)
    instance_dir = safe_path(instance)
    if not instance_dir.is_dir():
        raise StorageStatsError(404, "instance_not_found", f"实例不存在: {instance}")
    latest = _iter_latest_runs(instance_dir).get(day)
    if latest is None:
        raise StorageStatsError(404, "not_found", f"没有该日期的数据: {instance}/{day}")
    return _build_day_record(instance, day, latest[0], latest[1])


def latest_image_path(instance: str, day: str) -> Path:
    """取某实例某日期最后一次统计对应的截图路径。

    Raises:
        StorageStatsError: 实例/日期不存在，或截图文件缺失。
    """

    _check_date(day)
    instance_dir = safe_path(instance)
    if not instance_dir.is_dir():
        raise StorageStatsError(404, "instance_not_found", f"实例不存在: {instance}")
    latest = _iter_latest_runs(instance_dir).get(day)
    if latest is None:
        raise StorageStatsError(404, "not_found", f"没有该日期的数据: {instance}/{day}")
    image = latest[1].with_suffix(".png")
    if not image.is_file():
        raise StorageStatsError(404, "image_not_found", f"截图不存在: {image.name}")
    return image
