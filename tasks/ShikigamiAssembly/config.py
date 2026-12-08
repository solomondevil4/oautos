# This Python file uses the following encoding: utf-8
from pydantic import BaseModel, Field

from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


class ShikigamiAssemblyConfig(BaseModel):
    """式神集结配置与跨周期状态。"""

    handled_end_date: str = Field(
        title='已处理周期截止日（自动）',
        default='',
        description='handled_end_date_help',
    )


class ShikigamiAssembly(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    shikigami_assembly_config: ShikigamiAssemblyConfig = Field(
        default_factory=ShikigamiAssemblyConfig,
        description='shikigami_assembly_config_help',
    )
