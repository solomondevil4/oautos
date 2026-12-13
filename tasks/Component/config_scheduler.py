# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re

from pydantic import Field, field_validator

from tasks.Component.config_base import ConfigBase, TimeDelta, DateTime, Time


def parse_weekly_days(raw: str | list[int] | None) -> list[int]:
    """解析周几调度配置，返回排序去重后的 ISO 星期列表（1=周一 … 7=周日）；空列表表示不限制。"""
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        days = sorted({int(d) for d in raw if 1 <= int(d) <= 7})
        return [] if len(days) == 7 else days
    text = str(raw).strip().lower()
    if not text or text in {'0', 'all', 'daily', '每天'}:
        return []
    tokens = re.findall(r'[1-7]', text)
    days = sorted({int(t) for t in tokens})
    return [] if len(days) == 7 else days


class Scheduler(ConfigBase):
    enable: bool = Field(default=False, description='enable_help')
    next_run: DateTime = Field(default=DateTime.fromisoformat("2023-01-01 00:00:00"), description='next_run_help')
    priority: int = Field(default=5, description='priority_help')

    success_interval: TimeDelta = Field(default=TimeDelta(days=1), description='success_interval_help')
    failure_interval: TimeDelta = Field(default=TimeDelta(days=1), description='failure_interval_help')
    server_update: Time = Field(default=Time(hour=9, minute=0, second=0), description='server_update_help')
    # 第二个每日执行时刻: 与 server_update 组成一天两次(如 5:00/18:00); 09:00=不启用
    server_update_2: Time = Field(default=Time(hour=9, minute=0, second=0), description='server_update_2_help')
    delay_date: int = Field(default=1, description='delay_date_help', ge=1, le=31)
    float_time: Time = Field(default=Time(hour=0, minute=0, second=0), description='float_time_help')
    weekly_days: str = Field(default='', description='weekly_days_help')

    @field_validator('weekly_days', mode='before')
    @classmethod
    def normalize_weekly_days(cls, value) -> str:
        days = parse_weekly_days(value)
        return ','.join(str(d) for d in days)


if __name__ == "__main__":
    dict_s = {
        "enable": False,
        "next_run": "2026-07-19T14:15:37",
        "priority": 5,
        "success_interval": "10 00:00:01",
        "failure_interval": "10 00:00:01",
        "server_update": "09:03:00",
        "float_time": "02:00:05"
    }
    s = Scheduler(**dict_s)
    print(s.model_dump())



