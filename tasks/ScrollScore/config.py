# This Python file uses the following encoding: utf-8
from pydantic import BaseModel, ConfigDict, Field

from tasks.Component.config_base import ConfigBase, MultiLine, dynamic_hide
from tasks.Component.config_scheduler import Scheduler


class ScrollScoreConfig(ConfigBase):
    """肝帝专属：绘卷分数监控、进度达标推送与全卷满级自动停读配置。"""

    model_config = ConfigDict(extra='allow', validate_assignment=True)

    source_serial: str = Field(
        default='',
        title='来源模拟器地址',
        description='填写要读取的模拟器 ADB 地址（如 127.0.0.1:16544），可跨模拟器查询而不打断主号；'
                    '留空时若未指定来源配置，则默认跟随当前配置的设备（支持 MuMu12 / redroid）。',
    )
    source_config: str = Field(
        default='',
        title='来源配置名（可选）',
        description='来源模拟器地址留空时，可填写另一个 OAS 配置名以复用该配置的设备绑定；'
                    '两者均留空则使用当前配置自己的设备。',
    )
    target_server: str = Field(
        default='',
        title='目标区服（可选）',
        description='填写要监控的区服名称（如「追月逐兔」）或区服 ID（如「10022」）；'
                    '留空时自动匹配来源设备上可用的角色区服。',
    )
    target_character: str = Field(
        default='',
        title='目标角色名（可选）',
        description='同一区/设备上存在多个登录角色时用于精确指定要读取的角色名；'
                    '留空且只有一个匹配角色时自动选用。',
    )
    scroll_1_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷一达标推送百分比（0为不监控）',
        description='卷一进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷一。',
    )
    scroll_2_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷二达标推送百分比（0为不监控）',
        description='卷二进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷二。',
    )
    scroll_3_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷三达标推送百分比（0为不监控）',
        description='卷三进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷三。',
    )
    scroll_4_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷四达标推送百分比（0为不监控）',
        description='卷四进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷四。',
    )
    scroll_5_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷五达标推送百分比（0为不监控）',
        description='卷五进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷五。',
    )
    scroll_6_target: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        title='卷六达标推送百分比（0为不监控）',
        description='卷六进度达到该百分比（%）时推送一次通知，同卷本期达标推送后不再重复提醒；设 0 表示不监控卷六。',
    )
    high_freq_threshold: float = Field(
        default=90.0,
        ge=1.0,
        le=100.0,
        title='高频轮询切换进度（%）',
        description='尚未推送完成的监控卷最高进度低于该值时使用低频间隔（默认 30 分钟）；达到该值后切换为高频间隔（默认 3 分钟）。',
    )
    normal_interval_minutes: int = Field(
        default=30,
        ge=1,
        le=1440,
        title='90%以前读取间隔（分钟）',
        description='在切换到高频轮询前每次自动读取的间隔分钟数，默认 30 分钟，避免频繁请求。',
    )
    high_freq_interval_minutes: int = Field(
        default=3,
        ge=1,
        le=1440,
        title='达到切换进度后间隔（分钟）',
        description='达到高频切换进度（默认 90%）后每次自动读取的间隔分钟数，默认 3 分钟；关注卷全推完后自动恢复低频间隔。',
    )
    stop_when_all_full: bool = Field(
        default=True,
        title='全卷100%后本期停止读取',
        description='当目标区服所有绘卷均达到 100% 时标记本期完成并停止继续查分与读设备，仅轻量校验公开 CDN 期次是否更新，换期后自动恢复。',
    )
    notify_enable: bool = Field(
        default=True,
        title='启用达标推送',
        description='关注卷达到设定百分比时调用 OAS 全局消息推送（邮箱/企微等）发送进度及前20/前100分数线。',
    )
    trigger_configs: str = Field(
        default='',
        title='达标联动配置名（可选）',
        description='scroll_score_trigger_configs_help',
    )
    trigger_sync_scroll_number: bool = Field(
        default=True,
        title='达标后自动切换目标配置的捐献分卷',
        description='scroll_score_trigger_sync_scroll_help',
    )
    trigger_force_preempt: bool = Field(
        default=True,
        title='联动触发时强行挤占当前任务',
        description='scroll_score_trigger_force_preempt_help',
    )
    scroll_score_usage: MultiLine = Field(
        default='',
        title='使用说明（详细教程）',
        description='scroll_score_usage_help',
    )
    notified_state: str = Field(
        default='{}',
        description='脚本维护：本期已推送绘卷记录',
    )
    completed_issue_key: str = Field(
        default='',
        description='脚本维护：本期全卷满100%锁定标记',
    )
    last_result_summary: str = Field(
        default='',
        description='脚本维护：最近一次绘卷查分摘要',
    )
    auth_expired_notified_date: str = Field(
        default='',
        description='脚本维护：授权失效提醒日期',
    )
    hide_fields = dynamic_hide(
        'trigger_sync_scroll_number',
        'notified_state',
        'completed_issue_key',
        'last_result_summary',
        'auth_expired_notified_date',
    )


class ScrollScore(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    scroll_score_config: ScrollScoreConfig = Field(
        default_factory=ScrollScoreConfig,
        description='scroll_score_config_help',
    )
