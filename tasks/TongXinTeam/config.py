# This Python file uses the following encoding: utf-8
from enum import Enum

from pydantic import BaseModel, Field, field_validator

from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


class MemberNumber(str, Enum):
    ONE = '1名'
    TWO = '2名'


class TongXinTeamConfig(BaseModel):
    # 进入同心队后先一键预存，再开始集结
    enable_yc: bool = Field(title='运行前先一键预存', default=True, description='enable_yc_help')
    # 一键预存点几次（点 1 次存不满，默认 2 次）
    yc_times: int = Field(title='一键预存次数', default=2, ge=1, le=5, description='yc_times_help')
    # 只做预存，不集结不战斗
    only_yc: bool = Field(title='只预存不战斗', default=False, description='only_yc_help')
    # 本次运行最多完成多少轮集结开战
    limit_count: int = Field(title='最多挑战次数', default=30, ge=1, description='limit_count_help')
    # 集结时勾选的离线队友数量，只能是 1 或 2
    member_number: MemberNumber = Field(
        title='集结队友数量', default=MemberNumber.ONE, description='member_number_help'
    )

    @field_validator('member_number', mode='before')
    def convert_old_value(cls, v):
        """兼容旧值与非法值：取数字，2 归二名，其余一律归一名（0 会让集结流程卡死）。"""
        if isinstance(v, MemberNumber):
            return v
        digits = ''.join(ch for ch in str(v) if ch.isdigit())
        return MemberNumber.TWO if digits == '2' else MemberNumber.ONE


class TongXinTeam(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    tx_team_config: TongXinTeamConfig = Field(default_factory=TongXinTeamConfig)
