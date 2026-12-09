from datetime import datetime, time, timedelta
from typing import Any, Dict

from pydantic import Field, BaseModel, ConfigDict, model_validator, model_serializer, ValidationError

from tasks.Component.SwitchAccount.switch_account_config import AccountInfo
from tasks.Component.config_base import ConfigBase, DateTime, Time, dynamic_hide
from tasks.Component.config_scheduler import Scheduler
from tasks.WantedQuests.config import CooperationSelectMaskDescription, CooperationSelectMask, CooperationType

# 悬赏封印的游戏刷新点, 与脚本实际运行时刻(run_time_1/2)无关
JADE_REFRESH_HOURS = (5, 18)


class InviteHistoryItem(BaseModel):
    cooperation_type: CooperationType
    time: DateTime


class InviteInfo(BaseModel):
    # 被邀请人员昵称
    name: str = Field(default="", description='name_help')
    default_invite_type: CooperationSelectMaskDescription = Field(default=CooperationSelectMaskDescription.JadeAndFood,
                                                                  description='default_invite_type_help')

    # 协作任务类型   上次邀请时间
    invite_history_1: DateTime = Field(default=DateTime.fromisoformat("2023-01-01 00:00:00"),
                                       description='invite_history_1_help')
    invite_history_2: DateTime = Field(default=DateTime.fromisoformat("2023-01-01 00:00:00"),
                                       description='invite_history_2_help')
    invite_history_4: DateTime = Field(default=DateTime.fromisoformat("2023-01-01 00:00:00"),
                                       description='invite_history_4_help')
    invite_history_8: DateTime = Field(default=DateTime.fromisoformat("2023-01-01 00:00:00"),
                                       description='invite_history_8_help')
    # 现世勾协单独记一份: 游戏里同一个好友每个周期可以各接一次普勾和现勾,
    # 两者都是勾玉奖励(CooperationType.Jade), 共用 invite_history_2 会让第二次被
    # 误判成「刚接过」而跳过, 少发一份额度。
    invite_history_jade_special: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='上次邀请现世勾协的时间（脚本自动维护，请勿手改）',
    )

    def _history_field(self, ctype: CooperationType, present_world: bool = False) -> str:
        """返回该协作类型该读写的「上次邀请时间」字段名

        现世勾协(Jade + 现世标记)走独立字段; 其余一律沿用上游的 invite_history_<类型值>。
        """
        if present_world and ctype & CooperationType.Jade:
            return 'invite_history_jade_special'
        return "invite_history_" + str(ctype)

    def need_invite(self, ctype: CooperationType, present_world: bool = False):
        if not ctype & CooperationSelectMask[self.default_invite_type.value]:
            return False
        last_time = self.__getattribute__(self._history_field(ctype, present_world))

        now = datetime.now()
        if now - last_time > timedelta(hours=13):
            return True
        if (last_time.hour >= 18 or last_time.hour < 5) and (18 > now.hour >= 5):
            return True
        if (5 <= last_time.hour < 18) and now.hour >= 18:
            return True
        return False

    def update_invite_history(self, ctype: CooperationType, name=None, present_world: bool = False):
        if name != self.name:
            return
        self.__setattr__(self._history_field(ctype, present_world), datetime.now())

    def is_valid(self):
        return self.name != "" and self.name is not None


class FindJadeAccountInfo(AccountInfo):
    """寻找勾协的账号: 额外记下本时段的检测结果, 供中断重启后合并推送

    照搬一键协战 AssistBattleAccountInfo 的做法: 每个号查完立刻把状态写回配置文件,
    进程被杀 / 人工接管 / 重启都还在; 下一轮被跳过的号再把状态读回来一起推送。
    """

    # 本时段确认过的勾协状态: none=没查过, 其余为 无勾/普勾/现勾/普勾+现勾
    jade_status: str = Field(default='none', description='脚本自动维护的勾协状态')
    # 本时段的检测时间, 与 WQ 完成用的 last_complete_time 分开记
    jade_complete_time: DateTime = Field(
        default=DateTime.fromisoformat("2023-01-01 00:00:00"),
        description='脚本自动维护的勾协检测时间',
    )
    hide_fields = dynamic_hide('jade_status', 'jade_complete_time')


class FindJadeConfig(ConfigBase):
    # GUI / Web 回写的都是字符串，不开赋值校验的话 Time 字段会原样存成 str，
    # 而 Time 的序列化器要求 time 对象（v.strftime），一保存整个配置就崩。
    # 开了之后 pydantic 会用 time_validator 自动把 "05:05:00" 转成 time。
    model_config = ConfigDict(extra='allow', validate_assignment=True)

    # 被邀请人数
    invite_info_count: int = Field(default=1, ge=1, description='invite_info_count_help')
    # 小号数
    sup_account_count: int = Field(default=1, ge=1, description='sup_account_count_help')
    # 每天两个固定运行时刻, 不受调度器 server_update 覆盖
    run_time_1: Time = Field(default=Time(hour=5, minute=5, second=0))
    run_time_2: Time = Field(default=Time(hour=18, minute=5, second=0))
    # 跑完把发现勾协的号推到邮箱
    push_result_enable: bool = Field(default=True)
    # 本时段(5点/18点刷新)已推送过的结果快照, 用来保证「一个时间段算一趟」:
    # 同一时段重启多次, 内容没变就不重发; 查出新勾协才补发一份完整清单。
    jade_push_state: str = Field(default='', description='脚本自动维护的推送快照')
    # ---------- 协作额度: 每类接到 N 个后, 这类就只认不做 ----------
    # 大号能挂的协作有限, 名单里的大号本时段都接过后, 后面的小号再邀请只会白等
    # 「好友不在线」。普勾/现勾/粮协各算各的、互不相占: 某类满了就只停那一类,
    # 其它类照常邀请和打怪。三类都满了才整个跳过协作。
    normal_jade_limit: int = Field(
        default=-1,
        ge=-1,
        title='每种协作接到 N 个后，只认不做',
        description='普勾、现勾、粮协各算各的：某类接满 N 个后，这类就只认不做'
                    '（不邀请、不打怪），不影响其它类。\n'
                    '-1 = 按大号数量自动算（推荐）；0 = 不限；正数 = 自己定。\n'
                    '按游戏 5 点 / 18 点刷新重新算，同一时段重启不会重复计数。',
    )
    # 各类本时段已邀请数 + 所属时段(如 2026-11-12-PM), 跨时段自动归零
    normal_jade_invited: int = Field(default=0, description='脚本维护：普勾计数')
    normal_jade_cycle: str = Field(default='', description='脚本维护：普勾计数时段')
    special_jade_invited: int = Field(default=0, description='脚本维护：现勾计数')
    special_jade_cycle: str = Field(default='', description='脚本维护：现勾计数时段')
    food_invited: int = Field(default=0, description='脚本维护：粮协计数')
    food_cycle: str = Field(default='', description='脚本维护：粮协计数时段')
    end_switch_enable: bool = Field(
        default=False,
        title='结束后切回指定账号',
        description='寻找协作整轮结束或异常退出时，尝试切回下面指定的账号，'
        '确保调度器随后排队的其他任务都在该号上执行。开关关闭时行为与原来一致。',
    )
    end_switch_character: str = Field(
        default='',
        title='收尾切回的角色名',
        description='要切回的角色名，需能在下方账号列表里找到（按「角色名 + 服务器」匹配，'
        '自动复用该条目的邮箱与安卓/苹果信息）。留空则跳过收尾切号并打日志。',
    )
    end_switch_svr: str = Field(
        default='',
        title='收尾切回角色所在服务器',
        description='同名角色出现在多个服务器时用来区分。留空则只按角色名匹配，命中第一个就切。',
    )
    hide_fields = dynamic_hide('jade_push_state',
                               'normal_jade_invited', 'normal_jade_cycle',
                               'special_jade_invited', 'special_jade_cycle',
                               'food_invited', 'food_cycle')


class FindJade(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    find_jade_config: FindJadeConfig = Field(default_factory=FindJadeConfig)
    # 邀请人员信息
    invite_info_list: list[InviteInfo] = None
    # 小号信息
    sup_account_list: list[FindJadeAccountInfo] = None

    # ---------- 普通勾协邀请额度 ----------
    # 时段判定与 script_task 的推送快照共用一套, 只在这里实现一份。

    @staticmethod
    def jade_refresh_point(now: datetime) -> datetime:
        """悬赏封印最近一次刷新时刻(每天 5 点 / 18 点)"""
        points = [datetime.combine(now.date(), time(h, 0)) for h in JADE_REFRESH_HOURS]
        passed = [p for p in points if p <= now]
        if passed:
            return max(passed)
        return datetime.combine(now.date() - timedelta(days=1), time(18, 0))

    @classmethod
    def jade_cycle_key(cls, now: datetime) -> str:
        """一个时间段算一趟: 05:00-18:00 记 AM, 18:00-次日05:00 记 PM"""
        refresh = cls.jade_refresh_point(now)
        return f'{refresh:%Y-%m-%d}-{"AM" if refresh.hour == 5 else "PM"}'

    def normal_jade_limit_effective(self) -> int:
        """实际生效的普勾上限: -1 = 名单里有效的大号数量, 0 = 不限制"""
        conf = self.find_jade_config
        if conf.normal_jade_limit > 0:
            return conf.normal_jade_limit
        if conf.normal_jade_limit == 0:
            return 0
        return len([i for i in (self.invite_info_list or []) if i.is_valid()])

    def normal_jade_remain(self, now: datetime = None) -> int:
        """本时段还能邀请几个普通勾协; -1 = 不限制, 0 = 已达上限"""
        limit = self.normal_jade_limit_effective()
        if limit <= 0:
            return -1
        conf = self.find_jade_config
        if conf.normal_jade_cycle != self.jade_cycle_key(now or datetime.now()):
            # 换时段了, 老计数作废
            return limit
        return max(0, limit - conf.normal_jade_invited)

    def note_normal_jade_invited(self, now: datetime = None) -> int:
        """记一次「普通勾协邀请成功」, 返回记完后的剩余额度(-1 = 不限制)"""
        conf = self.find_jade_config
        now = now or datetime.now()
        cycle = self.jade_cycle_key(now)
        if conf.normal_jade_cycle != cycle:
            conf.normal_jade_cycle = cycle
            conf.normal_jade_invited = 0
        conf.normal_jade_invited += 1
        return self.normal_jade_remain(now)

    def special_jade_limit_effective(self) -> int:
        """现世勾协上限: 恒等于名单里有效的大号数量

        每个大号每个时段能各接 1 个普勾和 1 个现勾, 所以现勾的物理上限就是大号数量。
        normal_jade_limit = 0(不限制)时连额度机制一起关掉, 保持老行为。
        """
        if self.find_jade_config.normal_jade_limit == 0:
            return 0
        return len([i for i in (self.invite_info_list or []) if i.is_valid()])

    def special_jade_remain(self, now: datetime = None) -> int:
        """本时段还能邀请几个现世勾协; -1 = 不限制, 0 = 已达上限"""
        limit = self.special_jade_limit_effective()
        if limit <= 0:
            return -1
        conf = self.find_jade_config
        if conf.special_jade_cycle != self.jade_cycle_key(now or datetime.now()):
            # 换时段了, 老计数作废
            return limit
        return max(0, limit - conf.special_jade_invited)

    def note_special_jade_invited(self, now: datetime = None) -> int:
        """记一次「现世勾协邀请成功」, 返回记完后的剩余额度(-1 = 不限制)"""
        conf = self.find_jade_config
        now = now or datetime.now()
        cycle = self.jade_cycle_key(now)
        if conf.special_jade_cycle != cycle:
            conf.special_jade_cycle = cycle
            conf.special_jade_invited = 0
        conf.special_jade_invited += 1
        return self.special_jade_remain(now)

    def food_limit_effective(self) -> int:
        """粮协上限: 与普勾共用 normal_jade_limit(-1 = 大号数量, 0 = 不限制)"""
        return self.normal_jade_limit_effective()

    def food_remain(self, now: datetime = None) -> int:
        """本时段还能邀请几个粮协; -1 = 不限制, 0 = 已达上限"""
        limit = self.food_limit_effective()
        if limit <= 0:
            return -1
        conf = self.find_jade_config
        if conf.food_cycle != self.jade_cycle_key(now or datetime.now()):
            return limit
        return max(0, limit - conf.food_invited)

    def note_food_invited(self, now: datetime = None) -> int:
        """记一次「粮协邀请成功」, 返回记完后的剩余额度(-1 = 不限制)"""
        conf = self.find_jade_config
        now = now or datetime.now()
        cycle = self.jade_cycle_key(now)
        if conf.food_cycle != cycle:
            conf.food_cycle = cycle
            conf.food_invited = 0
        conf.food_invited += 1
        return self.food_remain(now)

    def get_invite_name(self, ctype: CooperationType, present_world: bool = False):
        for info in self.invite_info_list:
            if info.need_invite(ctype, present_world):
                return info.name
        return ""

    def update_invite_history(self, ctype: CooperationType, name: str, present_world: bool = False):
        # 更新邀请信息
        for info in self.invite_info_list:
            if info.name != name:
                continue
            info.update_invite_history(ctype, name, present_world)

    def update_account_login_history(self, account: AccountInfo):
        accountInfoList = self.sup_account_list
        for info in accountInfoList:
            if info.character != account.character or info.svr != account.svr:
                continue
            info.last_complete_time = datetime.now()
            break

    def get_cooperation_type_mask(self) -> CooperationSelectMaskDescription:
        """
            根据配置中各个邀请人 的邀请类型
            综合得出该值
        """
        result = CooperationSelectMask.NoInvite
        for info in self.invite_info_list:
            result |= CooperationSelectMask[info.default_invite_type]
        name = CooperationSelectMask(result).name
        return CooperationSelectMaskDescription(name)

    @model_validator(mode='before')
    @classmethod
    def validator_all(cls, v: dict) -> Any:
        invite_info_count = v.get('find_jade_config', {}).get('invite_info_count', 1)
        sup_account_count = v.get('find_jade_config', {}).get('sup_account_count', 1)

        def validator_list(list_name, data, item_type=None, list_size=1):
            if list_name not in data:
                data[list_name] = []

            remove_keys = []
            for key, value in data.items():
                if list_name == key or list_name not in key:
                    continue
                try:
                    item = item_type(**value)
                    if item.is_valid():
                        data[list_name].append(item)
                    remove_keys.append(key)
                except ValidationError as e:
                    pass
                except TypeError as e:
                    pass

            for key in remove_keys:
                del data[key]

            if item_type is not None:
                if len(data[list_name]) < list_size:
                    for i in range(list_size - len(data[list_name])):
                        data[list_name].append(item_type())

        validator_list('invite_info_list', v, InviteInfo, invite_info_count)
        validator_list('sup_account_list', v, FindJadeAccountInfo, sup_account_count)

        return v

    @model_serializer()
    def serializer_model(self, info) -> Dict[str, Any]:
        # 必须把 context 转发给子模型, 否则账号/配置上的 dynamic_hide 只对落盘生效、
        # 给 GUI 时隐藏字段会漏出来(一键协战 config.py:248-265 是同一写法)。
        context = info.context if info is not None else None
        data = {}

        def v_dump(v):
            return v.model_dump(context=context) if isinstance(v, BaseModel) else v

        for key, value in self.__dict__.items():
            if isinstance(value, list):
                for index, v in enumerate(value):
                    data[f'{key}_{index + 1}'] = v_dump(v)
            else:
                data[key] = v_dump(value)
        return data
