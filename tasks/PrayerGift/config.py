# This Python file uses the following encoding: utf-8
from pydantic import BaseModel, Field

from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


class PrayerGiftConfig(BaseModel):
    """祈愿福礼配置与跨周期状态。"""

    handled_end_date: str = Field(
        title='已处理周期截止日（自动）',
        default='',
        description='prayer_handled_end_date_help',
    )


class PrayerGift(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    prayer_gift_config: PrayerGiftConfig = Field(
        default_factory=PrayerGiftConfig,
        description='prayer_gift_config_help',
    )
