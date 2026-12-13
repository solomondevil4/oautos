# This Python file uses the following encoding: utf-8
from pydantic import BaseModel, Field
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.SwitchSoul.switch_soul_config import SwitchSoulConfig
from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


class DemonExerciseConfig(BaseModel):
    delegation_enable: bool = Field(default=True, description='是否执行演武委派')
    battle_enable: bool = Field(default=True, description='是否执行演武挑战')


class DemonExercise(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    demon_exercise_config: DemonExerciseConfig = Field(
        default_factory=DemonExerciseConfig
    )
    general_battle_config: GeneralBattleConfig = Field(
        default_factory=GeneralBattleConfig
    )
    switch_soul_config: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)
