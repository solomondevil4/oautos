# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from pydantic import BaseModel, ValidationError, validator, Field
from tasks.Component.config_base import MultiLine

from module.logger import logger


class Error(BaseModel):
    handle_error: bool = Field(default=True,
                               description='handle_error_help')
    error_repeated: bool = Field(default=False,
                               description='是否多次出错关闭模拟器')
    max_restart_count: int = Field(
        default=3,
        description='max_restart_count_help',
        ge=0,
    )
    save_error: bool = Field(default=True,
                             description='')
    screenshot_length: int = Field(
        default=1,
        description='',
        ge=1,
    )
    notify_enable: bool = Field(default=False,
                                description='')
    notify_config: MultiLine = Field(default='provider: null', description='notify_config_help')
    notify_image_enable: bool = Field(default=True,
                                      description='notify_image_enable_help'
                                      )


