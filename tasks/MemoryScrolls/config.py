# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from enum import Enum

from pydantic import ConfigDict, Field

from tasks.Component.config_base import ConfigBase, Time, dynamic_hide
from tasks.Component.config_scheduler import Scheduler


class DoubleScrolls(str, Enum):
    ONE = '默认绘卷一'
    TWO = '双绘卷之二'


class ScrollNumber(str, Enum):
    ONE = '卷一'
    TWO = '卷二'
    THREE = '卷三'
    FOUR = '卷四'
    FIVE = '卷五'
    SIX = '卷六'


class ScrollNotifyMode(str, Enum):
    SCROLL_SCORE = 'ScrollScore精确查分通知'
    PAGE_95 = '页面95%进度通知'


class ScrollSelfScoreMode(str, Enum):
    OCR = 'OCR识图读取'
    MEMORY = '本机内存快速读取'


class MemoryScrollsConfig(ConfigBase):
    model_config = ConfigDict(extra='allow', validate_assignment=True)

    auto_contribute_memoryscrolls: bool = Field(
        default=True,
        title='自动贡献绘卷碎片',
        description='自动把对应分卷的小/中/大绘卷碎片拉满并捐献',
    )
    double_scrolls: DoubleScrolls = Field(
        default=DoubleScrolls.ONE,
        title='双绘卷选择',
        description='double_scrolls_help',
    )
    scroll_1_enable: bool = Field(
        default=True,
        title='参与卷一',
        description='scroll_1_enable_help',
    )
    scroll_2_enable: bool = Field(
        default=True,
        title='参与卷二',
        description='scroll_2_enable_help',
    )
    scroll_3_enable: bool = Field(
        default=True,
        title='参与卷三',
        description='scroll_3_enable_help',
    )
    scroll_4_enable: bool = Field(
        default=True,
        title='参与卷四',
        description='scroll_4_enable_help',
    )
    scroll_5_enable: bool = Field(
        default=True,
        title='参与卷五',
        description='scroll_5_enable_help',
    )
    scroll_6_enable: bool = Field(
        default=True,
        title='参与卷六',
        description='scroll_6_enable_help',
    )
    scroll_order: str = Field(
        default='162534',
        title='分卷检测顺序',
        description='scroll_order_help',
    )
    scroll_number: ScrollNumber = Field(
        default=ScrollNumber.ONE,
        title='主选捐献分卷',
        description='scroll_number_help',
    )
    backup_scrolls: str = Field(
        default='',
        title='顺位备选分卷（可选）',
        description='backup_scrolls_help',
    )
    auto_close_exploration: bool = Field(
        default=False,
        title='目标分卷满100%后关闭探索',
        description='指定绘卷结束后，自动关闭探索任务，避免长时间无意义执行',
    )
    notification_95: bool = Field(
        default=False,
        title='到达95%进度时发送通知',
        description='notification_95_help',
    )
    notify_mode: ScrollNotifyMode = Field(
        default=ScrollNotifyMode.SCROLL_SCORE,
        title='绘卷进度通知方式',
        description='scroll_notify_mode_help',
    )
    rank_gate_enable: bool = Field(
        default=False,
        title='启用总分超过第m名n分门槛',
        description='rank_gate_enable_help',
    )
    self_score_mode: ScrollSelfScoreMode = Field(
        default=ScrollSelfScoreMode.OCR,
        title='自身积分与碎片读取方式',
        description='self_score_mode_help',
    )
    rank_gate_rank: int = Field(
        default=20,
        ge=1,
        le=100,
        title='目标名次 m（1~100）',
        description='rank_gate_rank_help',
    )
    rank_gate_min_score: int = Field(
        default=0,
        ge=0,
        title='需超出第m名的积分差 n',
        description='rank_gate_min_score_help',
    )
    rank_gate_source_config: str = Field(
        default='',
        title='查分来源配置名（可选）',
        description='rank_gate_source_config_help',
    )
    auto_close_on_gate_fail: bool = Field(
        default=True,
        title='未达门槛自动关闭绘卷并恢复原任务',
        description='auto_close_on_gate_fail_help',
    )
    force_preempt_enable: bool = Field(
        default=True,
        title='允许强行挤占其他进行中任务',
        description='force_preempt_enable_help',
    )
    triggered_source_config: str = Field(
        default='',
        description='脚本维护：联动触发本次绘卷任务的来源配置名',
    )
    resume_exploration_once: bool = Field(
        default=False,
        description='脚本维护：探索让路插队后自动恢复标记',
    )
    preempt_pending: bool = Field(
        default=False,
        description='脚本维护：等待抢占执行中的绘卷插队标记',
    )
    preempted_task: str = Field(
        default='',
        description='脚本维护：被绘卷抢占中断的任务名',
    )
    hide_fields = dynamic_hide(
        'scroll_number',
        'backup_scrolls',
        'notification_95',
        'notify_mode',
        'triggered_source_config',
        'resume_exploration_once',
        'preempt_pending',
        'preempted_task',
    )


class MemoryScrollsFinish(ConfigBase):
    auto_finish_exploration: bool = Field(
        default=False,
        title='小绘卷满50后结束当日探索',
        description='小绘卷满50后自动结束当日探索任务',
    )
    # 当日小绘卷满50后指定下次运行时间
    next_exploration_time: Time = Field(
        default=Time(hour=7, minute=0, second=0),
        title='次日恢复探索时间',
        description='当日小绘卷满50后指定次日探索任务的恢复运行时间',
    )


class MemoryScrolls(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    memory_scrolls_config: MemoryScrollsConfig = Field(default_factory=MemoryScrollsConfig)
    memory_scrolls_finish: MemoryScrollsFinish = Field(default_factory=MemoryScrollsFinish)
