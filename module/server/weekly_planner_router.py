"""周常任务排期与每周执行日总览 API。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from module.config.config_menu import ConfigMenu
from module.config.utils import convert_to_underscore
from module.server.i18n import I18n
from module.server.main_manager import mm
from module.server.script_process import ScriptState
from tasks.Component.config_scheduler import parse_weekly_days

weekly_planner_app = APIRouter(prefix='/tool/weekly-planner', tags=['weekly-planner'])


class WeeklyTaskPatch(BaseModel):
    enable: bool | None = None
    weekly_days: str | None = None
    next_run: str | None = None


def _task_extra_label(task_obj: Any) -> str:
    orochi_cfg = getattr(task_obj, 'orochi_config', None)
    if orochi_cfg is not None:
        mode = getattr(getattr(orochi_cfg, 'soul_choice_mode', None), 'value', getattr(orochi_cfg, 'soul_choice_mode', ''))
        if mode and mode != '关闭':
            return str(mode)
    return ''


def _task_schedule_days(scheduler: Any, is_weekly_menu: bool, task_obj: Any = None) -> list[int]:
    """返回任务在周一~周日计数中归属的星期列表。"""
    days = parse_weekly_days(getattr(scheduler, 'weekly_days', ''))
    if days:
        return days
    extra = _task_extra_label(task_obj)
    if extra == '周末120次':
        return [6, 7]
    if extra == '一周50次':
        return [1, 2, 3, 4, 5, 6, 7]
    if is_weekly_menu:
        nr = getattr(scheduler, 'next_run', None)
        if isinstance(nr, datetime):
            return [nr.isoweekday()]
    return []


@weekly_planner_app.get('/api/configs')
async def list_configs():
    """返回所有可选脚本配置名。"""
    return {'configs': mm.all_script_files()}


@weekly_planner_app.get('/api/{script_name}')
async def get_weekly_summary(script_name: str):
    """返回指定配置的周一~周日任务计数与周常/自定义周几任务明细。"""
    if script_name not in mm.all_script_files():
        raise HTTPException(status_code=404, detail=f'Config not found: {script_name}')

    cfg = mm.config_cache(script_name)
    menu = ConfigMenu().menu
    weekly_set = set(menu.get('Weekly Task', []))
    i18n = I18n.load_json_zh_cn()

    # 保持菜单顺序收集所有带 scheduler 的任务
    ordered_tasks: list[tuple[str, str]] = []
    seen: set[str] = set()
    for group_name, task_names in menu.items():
        if group_name in ('Overview', 'TaskList', 'Tools', 'Script'):
            continue
        for tname in task_names:
            if tname not in seen:
                seen.add(tname)
                ordered_tasks.append((tname, group_name))

    counts = {str(d): 0 for d in range(1, 8)}
    enabled_counts = {str(d): 0 for d in range(1, 8)}
    tasks_data: list[dict[str, Any]] = []

    for tname, group_name in ordered_tasks:
        key = convert_to_underscore(tname)
        task_obj = getattr(cfg.model, key, None)
        scheduler = getattr(task_obj, 'scheduler', None)
        if scheduler is None:
            continue

        is_weekly = tname in weekly_set
        raw_days = getattr(scheduler, 'weekly_days', '')
        parsed_days = parse_weekly_days(raw_days)
        assigned_days = _task_schedule_days(scheduler, is_weekly, task_obj=task_obj)
        extra_label = _task_extra_label(task_obj)

        if scheduler.enable:
            for d in assigned_days:
                enabled_counts[str(d)] += 1
        for d in assigned_days:
            counts[str(d)] += 1

        next_run_val = getattr(scheduler, 'next_run', None)
        tasks_data.append({
            'task': tname,
            'title': i18n.get(tname, tname),
            'group': group_name,
            'is_weekly_menu': is_weekly,
            'enable': bool(scheduler.enable),
            'weekly_days': ','.join(str(d) for d in parsed_days),
            'assigned_days': assigned_days,
            'next_run': next_run_val.strftime('%Y-%m-%d %H:%M:%S') if isinstance(next_run_val, datetime) else str(next_run_val or ''),
            'priority': int(getattr(scheduler, 'priority', 5)),
            'extra_label': extra_label,
        })

    return {
        'script_name': script_name,
        'today_weekday': datetime.now().isoweekday(),
        'counts': enabled_counts,
        'all_counts': counts,
        'tasks': tasks_data,
    }


def _is_task_running(script_name: str, task_name: str, cfg: Any) -> bool:
    """判断指定配置中的某任务当前是否正在执行。"""
    proc = mm.script_process.get(script_name)
    if proc is None or proc.state != ScriptState.RUNNING:
        return False
    cfg.reload()
    running = getattr(cfg.model, 'running_task', '') or ''
    return convert_to_underscore(running) == convert_to_underscore(task_name)


@weekly_planner_app.put('/api/{script_name}/{task_name}')
async def update_weekly_task(script_name: str, task_name: str, payload: WeeklyTaskPatch):
    """更新指定任务的启用状态、每周执行日或下次运行时间。"""
    if script_name not in mm.all_script_files():
        raise HTTPException(status_code=404, detail=f'Config not found: {script_name}')

    cfg = mm.config_cache(script_name)
    if payload.enable is not None:
        cfg.model.script_set_arg(task_name, 'scheduler', 'enable', bool(payload.enable))
    if payload.weekly_days is not None:
        normalized = ','.join(str(d) for d in parse_weekly_days(payload.weekly_days))
        cfg.model.script_set_arg(task_name, 'scheduler', 'weekly_days', normalized)
        # 若任务当前未在执行且未显式覆盖 next_run，立即触发一次“立即等待”重算到最近候选日
        if payload.next_run is None and not _is_task_running(script_name, task_name, cfg):
            cfg.task_delay(task=task_name, success=True)
    if payload.next_run is not None:
        if payload.next_run == 'now':
            dt = datetime.now().replace(microsecond=0)
        elif payload.next_run == 'next_week':
            now = datetime.now().replace(microsecond=0)
            days_ahead = 7 - now.weekday()
            dt = datetime.combine(now.date() + timedelta(days=days_ahead), now.time())
        else:
            dt = datetime.strptime(payload.next_run, '%Y-%m-%d %H:%M:%S')
        cfg.model.script_set_arg(task_name, 'scheduler', 'next_run', dt)

    return {'ok': True}
