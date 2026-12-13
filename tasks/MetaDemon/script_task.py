# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

import random
import re
from datetime import datetime, timedelta
from module.atom.image import RuleImage

from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import (
    BattleAction,
    BattleContext,
    GeneralBattle,
)
from tasks.Component.QuickLoadout.config import (
    QuickLoadoutConfig,
    QuickLoadoutMode,
)
from tasks.Component.QuickLoadout.quick_loadout import QuickLoadout
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.MetaDemon.config import (
    HIGH_STAR_TYPES,
    LOW_STAR_TYPES,
    MetaDemon,
    BossType,
    boss_names_for,
    canonical_boss_name,
    normalize_boss_name,
)
from tasks.MetaDemon.assets import MetaDemonAssets
from tasks.MetaDemon.friend_invite import FriendInviter
from tasks.MetaDemon.ticket_farm import TicketFarmMixin
import tasks.MetaDemon.page as ipages

from module.logger import logger
from module.exception import TaskEnd


class ScriptTask(
    GeneralBattle,
    SwitchSoul,
    GameUi,
    QuickLoadout,
    FriendInviter,
    TicketFarmMixin,
    MetaDemonAssets,
):
    """超鬼王"""

    class State:
        done: bool = False
        synthesis_done: bool = False
        # 上一次已经切到的御魂目标(星级粒度, 一至四星统一为 low_star)
        soul_key: str = ''
        # 上一次已经上阵的阵容标识, 用于避免同一鬼王重复切换
        lineup_key: str = ''
        # 一键配置连续失败次数, 达到上限就收工
        lineup_fail_count: int = 0
        # 邀请连续失败次数, 同一只鬼王反复邀请达到上限就收工
        invite_fail_count: int = 0
        # 仅协战: 点击「已分享」后战斗准备连续失败次数(条目已死/鬼王已过期), 达上限收工
        assist_dead_count: int = 0
        # 召唤偶发失败次数: 弹窗点完却没召出鬼王, 达上限收工
        summon_fail_count: int = 0
        # 当前鬼王已经打过的场数(0=还没有), 用于两波鬼王按波次换预设/强力
        boss_battle_count: int = 0

    # 一键配置连续失败上限, 防止素材/预设异常时空转
    LINEUP_FAIL_LIMIT = 3
    # 同一只鬼王邀请连续失败上限
    INVITE_FAIL_LIMIT = 3
    # 仅协战: 点击「已分享」后准备连续失败上限(标记残留的已死条目)
    ASSIST_DEAD_LIMIT = 3
    # 召唤无进展超时(秒): 超过就当本次召唤失败, 回挑战页重试
    SUMMON_STALL_TIMEOUT = 20.0
    # 召唤失败不退出: 游戏偶发"点上了却没召出来", 只要有券就无限重试
    # (SUMMON_FAIL_LIMIT 已废弃, 保留注释防止误加回来)
    # 同一张召唤券点不开(没票/被挡住)的重试上限, 超过就换下一档星级
    TICKET_SELECT_LIMIT = 3
    # 五六星只标注了卡片右下角的星星图标,「已选中」贴在卡片左上角(卡片左边+9),
# 图标比卡片左边右移约 45px, 判定时用图标位置 ± PAD 回推卡片范围
    TICKET_SELECT_PAD = 55
    # 目标券一直认不出来时, 隔这么久重扫一次现有券(五星六星卡片只差一个勾玉, 容易互相误判)
    TICKET_RESCAN_TIMEOUT = 4.0
    # switch_once 模式下御魂只切一次的哨兵值
    SOUL_KEY_ALL = '__all__'
    # 仅协战模式：轮询界面的间隔（秒）
    ASSIST_POLL_INTERVAL = 5.0

    conf: MetaDemon = None
    cur_boss_type: BossType = None
    boss_name: str = ''
    total_count: int = 0

    def _boss_name_key(self) -> str:
        """把鬼王名归一化成 battle_key / 阵容标识可用的片段。"""
        return normalize_boss_name(self.boss_name) or 'unknown'

    # 鬼王名 -> 星级；召唤券星级和实际鬼王不一致时用名称纠正
    _HIGH_STAR_NAME_TYPES = {
        normalize_boss_name(name): boss_type
        for boss_type in HIGH_STAR_TYPES
        for name in boss_names_for(boss_type)
    }

    @property
    def boss_wave(self) -> int:
        """当前鬼王这次要打第几波(1 起)；同一只鬼王连打两场时第二场是第 2 波。"""
        return min(self.State.boss_battle_count + 1, 2)

    def reset_boss_wave(self) -> None:
        """换了一只新鬼王, 波次重新从 1 开始。"""
        self.State.boss_battle_count = 0

    @property
    def lineup_by_boss_name(self) -> bool:
        """只有启用一键配置时才能按鬼王名细分阵容，切御魂做不到。"""
        return bool(
            self.conf.boss_quick_loadout_config.enable and self._quick_loadout_assets()
        )

    @property
    def current_lineup_key(self) -> str:
        """当前鬼王应使用的阵容标识；粒度必须与实际能区分的粒度一致。"""
        if self.cur_boss_type is None:
            return ''
        preset_key = self.conf.switch_soul.preset_key(self.cur_boss_type)
        if self.cur_boss_type in HIGH_STAR_TYPES and self.lineup_by_boss_name:
            return f'{preset_key}:{self._boss_name_key()}'
        return preset_key

    def _meta_demon_battle_key(self) -> str:
        """返回当前鬼王对应的战斗分组键；五星六星按鬼王名区分以重放切预设。"""

        if self.cur_boss_type is None:
            return "meta_demon_default"
        preset_key = self.conf.switch_soul.preset_key(self.cur_boss_type)
        if self.cur_boss_type in HIGH_STAR_TYPES and self.lineup_by_boss_name:
            return f"meta_demon_{preset_key}_{self._boss_name_key()}"
        return f"meta_demon_{preset_key}"

    def before_run(self):
        self.navigator.add_unknown_closer(self.I_MD_GET_YESTERDAY_REWARD)
        self.conf = self.config.meta_demon
        self.limit_time = self.conf.meta_demon_config.limit_time_v
        self.limit_count = self.conf.meta_demon_config.limit_count
        page_shikigami_records = self.navigator.resolve_page(
            ipages.page_shikigami_records
        )
        page_meta_demon_boss = self.navigator.resolve_page(ipages.page_meta_demon_boss)
        page_main = self.navigator.resolve_page(ipages.page_main)
        if (
            page_shikigami_records is None
            or page_meta_demon_boss is None
            or page_main is None
        ):
            raise RuntimeError("MetaDemon 页面 session 初始化失败")

        page_shikigami_records.connect(
            page_meta_demon_boss,
            self.I_UI_BACK_YELLOW,
            key="page_shikigami_records->page_meta_demon_boss",
        )
        page_meta_demon_boss.connect(
            page_shikigami_records,
            MetaDemonAssets.I_MD_SHIKIGAMI,
            key="page_meta_demon_boss->page_shikigami_records",
        )
        page_main.remove_transition(key="page_main->page_shikigami_records")

    def run(self):
        self.before_run()
        # 波次是 State 上的类属性, 不重置会沿用上一次运行的场数
        self.reset_boss_wave()
        # 门票不足时先刷票（探索/觉醒），刷满再开始正式活动
        if not self.ensure_tickets():
            logger.warning('Ticket farm did not finish, retry in 30min')
            # 刷票未满是可自愈的临时状态（偶发 stuck/领奖超时/体力不足），
            # 不能走 success=False 的 failure_interval(1天)，否则任务消失一整天
            self.set_next_run(
                task='MetaDemon',
                target=datetime.now() + timedelta(minutes=30),
            )
            self.finish_task()
        # 只刷门票模式：刷完就收工，不进活动打鬼王
        if self.conf.meta_demon_ticket_farm.ticket_only:
            if not self.conf.meta_demon_ticket_farm.ticket_farm_enable:
                logger.warning(
                    'ticket_only is on but ticket_farm_enable is off, nothing to farm'
                )
            logger.info('Ticket only mode, stop before MetaDemon')
            self.set_next_run(task='MetaDemon', success=True)
            self.finish_task()
        # 战斗时限只算打鬼王阶段；start_time 从任务实例创建就定死，
        # 不重置的话刷票耗掉的时间会把战斗 45 分钟吃光，打一两场就收工
        self.start_time = datetime.now()
        logger.info(
            f'Battle phase starts, limit_time resets to now '
            f'({self.limit_time.total_seconds() / 60:.0f}min)'
        )
        self.goto_page(ipages.page_meta_demon_boss)
        # 大小号协作：邀请模式(大号拉小号)与协助模式(小号拉大号)互斥，由 mode 决定
        assist_only = self.conf.meta_demon_invite.assist_only
        invite_only = self.conf.meta_demon_invite.invite_only
        invite_sequence = self.conf.meta_demon_invite.stars_v if invite_only else None
        while True:
            self.update_global_state()
            if self.State.done:
                break
            self.screenshot()
            current_page = self.get_current_page()
            match current_page:
                case ipages.page_meta_demon:
                    self.goto_page(ipages.page_meta_demon_boss)
                case ipages.page_meta_demon_boss:
                    if invite_only:
                        # 邀请模式：召唤 → 集结邀请 → 等结算 → 循环，自己不挑战
                        if not self.run_invite_round(invite_sequence):
                            self.State.done = True
                            break
                    elif assist_only:
                        # 仅协战：上一场鬼王没死就继续补刀，不动列表；否则等新的单拉目标
                        if self._assist_continue_same_boss():
                            logger.info(
                                f'Assist boss still alive, continue wave{self.boss_wave}'
                            )
                        else:
                            # 等列表出现单拉目标 -> 点击切到该鬼王 -> 验星级
                            if not self.assist_wait_for_target():
                                self.State.done = True
                                break
                            if not self._assist_boss_acceptable():
                                # 名单外目标不碰；清记录防止等待退场时反复点同一标记误炸 TooManyClick
                                self.device.click_record_remove('MD_MD_ASSIST_ALONE')
                                time.sleep(self.ASSIST_POLL_INTERVAL)
                                continue
                        if self.check_and_prepare_battle():
                            self.start_battle()
                            self.State.assist_dead_count = 0
                        else:
                            # 准备失败多为标记残留的已死条目(好友已打完)，等标记退场再继续
                            self.State.assist_dead_count += 1
                            if self.State.assist_dead_count >= self.ASSIST_DEAD_LIMIT:
                                logger.error(
                                    f'Assist target keeps failing after click '
                                    f'({self.ASSIST_DEAD_LIMIT} times), finish this run'
                                )
                                self.State.done = True
                                break
                            self._assist_wait_marker_gone()
                    elif self.check_and_prepare_battle():
                        self.start_battle()
                case ipages.page_battle:
                    self.battle_wait(self.conf.general_battle.random_click_swipt_enable)
                case ipages.page_reward | ipages.page_battle_result:
                    self.click(ipages.random_click(), interval=0.6)
                case _:
                    time.sleep(random.uniform(0.7, 1.4))
        self.set_next_run(task="MetaDemon", success=True)
        self.finish_task()

    def current_battle_conf(self) -> GeneralBattleConfig:
        """当前鬼王的战斗配置；一键配置启用时关掉战斗内预设，避免互相覆盖。"""
        conf = self.conf.switch_soul.get_general_battle_conf(self.cur_boss_type)
        if self.conf.boss_quick_loadout_config.enable and conf.preset_enable:
            logger.info('Quick loadout enabled, disable battle preset for this battle')
            conf = conf.model_copy(update={'preset_enable': False})
        return conf

    def _handle_reward(
        self, context: BattleContext, config: GeneralBattleConfig
    ) -> BattleAction:
        """奖励页顺手读门票进度；战斗中不走 goto_page，hook 收不到。"""
        # 先让父类点一下奖励页，进度条才会显示出来
        action = super()._handle_reward(context, config)
        # 只有真的读到才标记完成，读不到就留到下一帧重试
        if 'ticket_progress' not in context.call_behavior_state.done:
            if self._capture_ticket_progress(screenshot=True):
                context.call_behavior_state.done.add('ticket_progress')
        return action

    def start_battle(self):
        logger.hr('Click fire, start battle')
        while True:
            self.screenshot()
            if self.is_in_battle(False):
                self.total_count += 1
                logger.info(
                    f'Battle {self.total_count}/{self.limit_count} on '
                    f'{self.cur_boss_type.name.lower() if self.cur_boss_type else "None"}'
                    f' [{self.boss_name or "unknown"}]'
                )
                self.run_general_battle(
                    self.current_battle_conf(),
                    battle_key=self._meta_demon_battle_key(),
                )
                # 打完一场记为这个鬼王的一波; 鬼王没死下次准备就是第二波
                self.State.boss_battle_count += 1
                break
            if self.appear(self.I_MD_DRINK_TEA, interval=1.2):  # 出现喝茶弹窗
                if self.conf.meta_demon_config.auto_tea:
                    self.click(self.I_MD_DRINK_TEA)  # 喝茶
                    continue
                # 不喝茶则结束任务安排下一次运行
                self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
                self.set_next_run(
                    'MetaDemon',
                    target=datetime.now() + self.conf.scheduler.wait_interval,
                )
                self.finish_task()
            if self.appear_then_click(self.I_MD_FIRE, interval=0.8):
                continue
            # 出战后游戏可能弹通用确认框（挡住后续点击），先点掉再继续
            if self.appear(GlobalGameAssets.I_UI_CONFIRM_2, interval=0.8):
                logger.info('Generic confirm popup after fire, click it')
                self.ui_click_until_disappear(
                    GlobalGameAssets.I_UI_CONFIRM_2, interval=0.6
                )
                continue

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        logger.info(
            f"Start battle process on {self.cur_boss_type.name if self.cur_boss_type else 'None'}"
        )
        win = False
        while True:
            self.screenshot()
            if (
                self.appear(self.I_MD_SUMMON_BOSS, interval=0.8)
                or self.appear(self.I_MD_SWITCH_TICKET, interval=0.8)
                or self.appear(self.I_MD_FIRE, interval=0.8)
            ):
                break
            if self.appear(self.I_WIN, interval=0.8):
                win = True
                self.click(ipages.random_click())
                continue
            if self.appear(self.I_FALSE, interval=0.8):
                win = False
                self.click(ipages.random_click())
                continue
            if self.appear(self.I_MD_SETTLING, interval=3.5):
                logger.info('wait result')
                time.sleep(random.uniform(3, 5))
                continue
        total_run_time = datetime.now() - self.start_time
        logger.info(f'battle win: {win}')
        logger.info(f'battle count: {self.total_count}/{self.limit_count}')
        logger.info(
            f'time count: {total_run_time.total_seconds():.1f}s/{self.limit_time.total_seconds()}s'
        )
        return win

    def update_global_state(self):
        if (
            datetime.now() - self.start_time >= self.limit_time
            or self.total_count >= self.limit_count
        ):
            self.State.done = True

    # ---------------------------------------------------------------- 邀请好友模式

    def run_invite_round(self, sequence: list[BossType]) -> bool:
        """一轮邀请：召唤 → 集结邀请指定好友 → 等结算；返回 False 收工。"""
        # 召唤目标星级（六星优先）：鬼王已在界面上则跳过召唤直接邀请
        if not self.appear(self.I_MD_FIRE):
            # 鬼王不在界面 = 上轮已打完，邀请失败计数作废
            self.State.invite_fail_count = 0
            if not self.check_and_switch_ticket(sequence=sequence):
                return False
        self.update_boss_name()
        if not self.invite_friend():
            self.State.invite_fail_count += 1
            if self.State.invite_fail_count >= self.INVITE_FAIL_LIMIT:
                logger.error('Invite keeps failing, stop this run')
                self.State.done = True
                return False
            logger.warning(
                f'Invite failed, skip this boss and continue '
                f'({self.State.invite_fail_count}/{self.INVITE_FAIL_LIMIT})'
            )
            self.reset_boss_wave()
            # 关掉弹窗回鬼王界面，重新召唤下一只
            self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
            return True
        if not self.wait_friend_finish():
            return False
        logger.info('Invite round done, continue summon next')
        self.reset_boss_wave()
        return True

    # ---------------------------------------------------------------- 仅协战模式

    def _assist_click_target(self) -> bool:
        """点击「已分享」标记所在条目，切换到对应鬼王。"""
        if self.appear_then_click(self.I_MD_ASSIST_ALONE, interval=1.0):
            logger.info('Click shared boss entry, switch to it')
            return True
        return False

    def _assist_wait_marker_gone(self, timeout: float = 30.0):
        """好友打完后「已分享」标记会残留，等它退场避免立刻重点同一条目。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.device.stuck_record_clear()
            self.screenshot()
            if not self.appear(self.I_MD_ASSIST_ALONE):
                return
            time.sleep(self.ASSIST_POLL_INTERVAL)

    def assist_wait_for_target(self) -> bool:
        """仅协战模式：鬼王列表等单拉目标，扫到「已分享」就点击切过去；超时收工。"""
        minutes = self.conf.meta_demon_invite.assist_wait_minutes
        deadline = datetime.now() + timedelta(minutes=minutes)
        logger.hr(f'Assist only: wait for shared boss (up to {minutes}min)', 2)
        while datetime.now() < deadline:
            if self.State.done:
                return False
            # 长等待不点击, stuck 看门狗 60 帧无操作就抛 GameStuckError, 必须定期清记录
            self.device.stuck_record_clear()
            self.screenshot()
            if self._assist_click_target():
                return True
            remain = (deadline - datetime.now()).total_seconds()
            logger.info(f'No assist target yet, {remain:.0f}s left')
            time.sleep(self.ASSIST_POLL_INTERVAL)
        logger.warning('No assist target within wait time, finish this run')
        return False

    def _assist_continue_same_boss(self) -> bool:
        """协战：上一场打完鬼王还在(挑战按钮可见)就继续补刀，不重选目标。

        死掉的鬼王会连挑战按钮一起消失，所以「按钮还在」就是同一只的第二波；
        靠它判定，连续两只同名鬼王也不会互相串波次。
        """
        if self.State.boss_battle_count <= 0:
            return False
        for _ in range(3):
            if self.appear(self.I_MD_FIRE):
                return True
            time.sleep(0.3)
        return False

    def _assist_boss_acceptable(self) -> bool:
        """协战目标只打五六星名单里的鬼王，星级靠名字精确匹配推断。"""
        # 走到这里说明是重新选的目标(上一只已经打完/没有选中鬼王), 波次从 1 开始
        self.reset_boss_wave()
        # 清掉上一个协战目标残留的星级, 避免五星名被子串匹配进六星名单
        self.cur_boss_type = None
        self.update_boss_name()
        if self.cur_boss_type is not None and self.cur_boss_type in HIGH_STAR_TYPES:
            return True
        # 协战目标不是自己召唤的，没有门票星级，只能在五六星名单里找名字
        if not self.boss_name:
            logger.warning('Assist target boss name unknown, skip')
            return False
        for boss_type in HIGH_STAR_TYPES:
            # 精确匹配，不做包含推断，避免五星名字被子串带进六星名单
            if self.boss_name in boss_names_for(boss_type):
                self.cur_boss_type = boss_type
                logger.info(f'Assist boss "{self.boss_name}" -> {boss_type.name}')
                return True
        logger.info(f'Assist boss "{self.boss_name}" not in five/six star lists, skip')
        return False

    def check_and_prepare_battle(self) -> bool:
        """战斗前准备；返回 True 可以开打。"""
        logger.hr('battle prepare', 2)
        assist_only = self.conf.meta_demon_invite.assist_only
        if not assist_only:
            # 正常模式才检查疲劳/合成/召唤；仅协战打的不是自己的鬼王
            if not self.check_fatigue():
                return False
            self.synthesis_boss_ticket()
            if not self.check_and_switch_ticket():
                return False
        # 门票切换完成后才知道当前鬼王星级, 此时再读取鬼王名并上阵对应阵容
        self.update_boss_name()
        if not self.check_and_switch_powerful():
            return False
        return self.check_and_switch_lineup()

    def synthesis_boss_ticket(self):
        """合成鬼王"""
        if self.State.synthesis_done:
            return
        logger.hr('synthesis boss ticket')
        self.State.synthesis_done = True
        try:
            synthesis_list = self.conf.meta_demon_config.synthesis_list_v
        except ValueError as exc:
            # 配置写错(如填 8)时只停下任务, 别把异常抛到运行时崩掉整条脚本
            logger.error(f'鬼王合成配置有误: {exc}')
            self.State.done = True
            return
        if not synthesis_list:
            return
        type_ticket_dict: dict[BossType, tuple[RuleImage, int]] = {
            BossType.ONE_STAR: (self.I_MD_SYNTHESIS_ONE_STAR, 3),
            BossType.TWO_STARS: (self.I_MD_SYNTHESIS_TWO_STAR, 3),
            BossType.THREE_STARS: (self.I_MD_SYNTHESIS_THREE_STAR, 3),
            BossType.FOUR_STARS: (self.I_MD_SYNTHESIS_FOUR_STAR, 3),
            BossType.FIVE_STARS: (self.I_MD_SYNTHESIS_FIVE_STAR, 2),
        }
        self.ui_click(self.I_MD_SYNTHESIS, self.I_MD_START_SYNTHESIS, interval=0.6)
        for boss_type in synthesis_list:
            self.do_synthesis(
                type_ticket_dict[boss_type][0], type_ticket_dict[boss_type][1]
            )
        self.ui_click(
            self.I_MD_CLOSE_POPUP, self.I_MD_SHIKIGAMI, interval=0.6
        )  # 关闭弹窗退回到鬼王界面

    def do_synthesis(self, target_boss_ticket: RuleImage, need_ticket: int):
        """合成指定级别的鬼王，need_ticket 为所需门票数。"""
        if not self.appear(target_boss_ticket):
            logger.info(f'{target_boss_ticket} not recognized, skip synthesis')
            return
        click_cnt, max_cnt = 0, random.randint(2, 3)
        while True:
            self.screenshot()
            if click_cnt >= max_cnt:  # 兜底,多次点击开始合成都没有出现获得奖励则退出
                break
            if self.appear(
                self.I_MD_SYNTHESIS_NEED_MONEY, interval=0.8
            ):  # 出现花钱购买合成券
                self.ui_click(
                    self.I_MD_CLOSE_POPUP, self.I_MD_START_SYNTHESIS, interval=0.6
                )  # 关闭购买弹窗
                break
            if self.appear(self.I_UI_REWARD, interval=0.8):  # 出现获得奖励说明合成成功
                self.click(ipages.random_click(), interval=0.6)
                click_cnt = 0  # 清空点击标志
                continue
            if self.appear(self.I_MD_SYNTHESIS_EMPTY, interval=0.8):  # 有空位
                empty_list = self.I_MD_SYNTHESIS_EMPTY.match_all(
                    self.device.image, frame_id=self.device.image_frame_id
                )
                if (
                    len(empty_list) < need_ticket
                ):  # 空位数量小于需要的门票数量->门票不够则退出
                    logger.info(
                        f'{target_boss_ticket} ticket not enough, skip synthesis'
                    )
                    break
            if self.appear_then_click(
                target_boss_ticket, interval=2
            ):  # 点击对应级别鬼王门票
                if self.appear_then_click(
                    self.I_MD_START_SYNTHESIS, interval=2.5
                ):  # 点击开始合成
                    click_cnt += 1
                continue
        logger.info(f'{target_boss_ticket} synthesis done')

    def check_fatigue(self):
        logger.hr('Check fatigue')
        current, remain, total = self.O_MD_FATIGUE.ocr(self.device.image)
        # 不喝茶且当前疲劳度已满
        if not self.conf.meta_demon_config.auto_tea and (current > total or remain < 0):
            self.set_next_run(
                'MetaDemon', target=datetime.now() + self.conf.scheduler.wait_interval
            )
            self.finish_task()
        return True

    def _ticket_selected(self, ticket_rule_image) -> bool:
        """「已选中」标签是否落在该召唤券的卡片上。

        一二星标注的是整张卡片; 五六星只截了卡片右下角的星星图标,
        图标在卡片右半、比卡片左边右移约 45px,「已选中」则贴在卡片左上角,
        所以用图标位置 ± PAD 回推整张卡片, 再用标签的**中心**判断归属:
        标签素材宽度改大后左边界会跑到卡片外面, 用中心才稳定。
        """
        x, _, w, _ = ticket_rule_image.roi_front
        if w < 40:
            left, right = x - self.TICKET_SELECT_PAD, x + self.TICKET_SELECT_PAD
        else:
            left, right = x, x + w
        selected_x, selected_y = self.I_MD_CHECK_SELECTED.coord()
        selected_w = self.I_MD_CHECK_SELECTED.roi_front[2]
        # 标签素材加宽后左边界会跑到卡片外面, 用标签中心判归属才稳
        probe_x = selected_x + selected_w / 2
        hit = left <= probe_x <= right
        logger.info(
            f'Check selected: marker=({selected_x},{selected_y},{selected_w}) '
            f'probe={probe_x:.0f} ticket x={x} w={w} -> range [{left},{right}] hit={hit}'
        )
        return hit

    @staticmethod
    def _pick_ticket_owners(
        best: dict[BossType, tuple[float, int, int]]
    ) -> list[BossType]:
        """同一位置被多档星级命中时, 只保留分数最高的那一档。"""
        owners = []
        for boss_type, (score, x, y) in best.items():
            stolen = any(
                other != boss_type
                and abs(other_x - x) <= 12
                and abs(other_y - y) <= 12
                and other_score > score
                for other, (other_score, other_x, other_y) in best.items()
            )
            if not stolen:
                owners.append(boss_type)
        return owners

    def _available_ticket_types(
        self, type_ticket_dict: dict[BossType, RuleImage]
    ) -> list[BossType]:
        """当前弹窗里真实存在的召唤券星级。

        五星六星的券只有星星数量不同, 截整张卡时 5 星模板对 6 星卡也能拿到 0.9+,
        所以按「命中位置 + 分数」判归属: 同一位置的几张券里只算分数最高的那一档,
        低分只是"长得像"的模板直接丢掉, 免得去点错误的卡片。
        """
        best: dict[BossType, tuple[float, int, int]] = {}
        for boss_type, rule in type_ticket_dict.items():
            matches = rule.match_all_any(self.device.image)
            if not matches:
                continue
            score, x, y, _, _ = max(matches, key=lambda item: item[0])
            best[boss_type] = (score, x, y)
        return self._pick_ticket_owners(best)

    def _switch_summon_target(
        self, boss_type: BossType, type_ticket_dict: dict[BossType, RuleImage]
    ) -> RuleImage:
        """换一档星级去召唤; 返回对应的门票规则。"""
        self.cur_boss_type = boss_type
        self.boss_name = ''
        self.State.lineup_key = ''
        self.current_count = 0
        self.reset_boss_wave()
        logger.info(f'Summon {boss_type.name.lower()} boss')
        return type_ticket_dict[boss_type]

    def _wait_boss_deployed(self, wait_time: float = 12.0) -> bool:
        """点完 GET_BOSS 后等鬼王真正部署(FIRE 出现)。

        游戏切页有延迟, 若 4 秒后 FIRE 还没出现但券也扫不到, 属正常过渡,
        不能按"券消失"处理。超时返回 False, 交给外层 stall 逻辑兜底。
        """
        deadline = time.time() + wait_time
        while time.time() < deadline:
            self.screenshot()
            if self.appear(self.I_MD_FIRE, interval=0.8):
                logger.info('Boss deployed after summon')
                return True
            if self.appear(self.I_MD_SETTLING, interval=2.0):
                logger.info('Boss settling right after summon, wait result page')
                time.sleep(2)
                continue
            time.sleep(0.3)
        logger.warning(f'Boss not deployed within {wait_time:.0f}s after summon')
        return False

    def check_and_switch_ticket(self, sequence: list[BossType] | None = None):
        """切换鬼王门票并更新当前鬼王级别；sequence 为空时用配置的攻击顺序。"""
        logger.hr('Summon boss')
        # 打开切换门票弹窗
        while True:
            self.screenshot()
            if self.appear(self.I_MD_FIRE, interval=1.2):  # 可以直接挑战鬼王则退出
                # 上一轮已经召唤好鬼王时走这里，星级还没确定，补一次识别
                if self.cur_boss_type is None:
                    self._detect_deployed_boss_type()
                return True
            # 鬼王被打死时会先出结算界面, 这时候没有挑战按钮, 不能当成"没有鬼王"去召唤
            if self.appear(self.I_MD_SETTLING, interval=2.0):
                logger.info('Boss settling, wait for the result page')
                time.sleep(2)
                continue
            if self.appear(self.I_MD_GET_BOSS, interval=0.6):  # 打开弹窗了
                break
            if self.appear(self.I_MD_TICKET_EMPTY, interval=0.6):  # 任何门票都没有了
                self.State.done = True
                logger.info('Not have any boss ticket, exit')
                return False
            if self.appear_then_click(self.I_MD_SWITCH_TICKET, interval=0.6):
                continue
        type_ticket_dict: dict[BossType, RuleImage] = {
            BossType.ONE_STAR: self.I_MD_ONE_STAR,
            BossType.TWO_STARS: self.I_MD_TWO_STARS,
            BossType.THREE_STARS: self.I_MD_THREE_STARS,
            BossType.FOUR_STARS: self.I_MD_FOUR_STARS,
            BossType.FIVE_STARS: self.I_MD_FIVE_STARS,
            BossType.SIX_STARS: self.I_MD_SIX_STARS,
        }
        # 获取所有存在的鬼王门票(按位置+分数去重, 避免 5/6 星互相误判)
        can_fire_list = self._available_ticket_types(type_ticket_dict)
        if len(can_fire_list) <= 0:
            # 弹窗刚打开时列表可能还在加载, 立即扫一遍扫不到不代表没票:
            # 等一秒再确认一次, 仍然为空才算真的没票
            time.sleep(1.0)
            self.screenshot()
            can_fire_list = self._available_ticket_types(type_ticket_dict)
            if len(can_fire_list) <= 0:
                self.State.done = True
                logger.info('No remain boss ticket, exit')
                self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
                return False
            logger.info('Tickets appeared after reload, continue')
        # 根据存在的鬼王门票和召唤优先级过滤出需要召唤的鬼王门票
        if sequence:
            need_fire_list = [
                boss_type for boss_type in sequence if boss_type in can_fire_list
            ]
        else:
            need_fire_list = [
                boss_type
                for boss_type in self.conf.meta_demon_config.fire_sequence_v
                if boss_type in can_fire_list
            ]
        if len(need_fire_list) <= 0:
            # 有票但不在攻击顺序里: 记下顺序和实际票面, 方便排查是配置还是识别问题
            logger.warning(
                f'Tickets present {sorted(t.value for t in can_fire_list)} but '
                f'fire_sequence wants {sorted(t.value for t in self.conf.meta_demon_config.fire_sequence_v)}'
            )
            self.State.done = True
            logger.info('There is no boss that needs to be attacked, exit')
            self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
            return False
        # 鬼王级别变了: 阵容标识作废, 等确认新鬼王后重新上阵
        if self.cur_boss_type is None or self.cur_boss_type != need_fire_list[0]:
            self.State.lineup_key = ''
            self.current_count = 0
        # 即将召唤的是一只新鬼王, 波次从 1 重新开始
        self.reset_boss_wave()
        self.cur_boss_type = need_fire_list[0]  # 更新当前鬼王级别
        self.boss_name = ''  # 鬼王级别变了, 旧的鬼王名作废, 等召唤后再识别
        target_ticket_rule_image = type_ticket_dict[self.cur_boss_type]
        selected = False
        select_attempts = 0
        logger.info(f'Summon {self.cur_boss_type.name.lower()} boss')
        # 游戏偶发点了召唤却没召出鬼王: 挑战/选中/门票都不在, 循环空转只截图
        # 会被 stuck 看门狗 60 帧杀掉, 所以无进展超时就关弹窗返回 False 重试
        last_progress = time.time()
        last_rescan = time.time()
        while True:
            self.screenshot()
            if self.appear(self.I_MD_FIRE):  # 可以挑战鬼王则退出
                self.State.summon_fail_count = 0
                return True
            if selected and self.appear(self.I_MD_CHECK_SELECTED, interval=0.6):
                if self._ticket_selected(target_ticket_rule_image):  # 确定选中目标鬼王门票
                    self.ui_click_until_disappear(self.I_MD_GET_BOSS, interval=0.6)
                    selected = False
                    select_attempts = 0
                    last_progress = time.time()
                    # GET_BOSS 点击后弹窗关闭, FIRE 可能要几秒才渲染;
                    # 给一个明确的等待窗口, 期间不做重扫, 免得误判"券消失"
                    last_rescan = time.time()
                    self._wait_boss_deployed()
                    continue
            if self.appear_then_click(
                target_ticket_rule_image, interval=0.6
            ):  # 选择对应鬼王门票
                selected = True
                select_attempts += 1
                last_progress = time.time()
                if select_attempts > self.TICKET_SELECT_LIMIT:
                    # 券明明在却一直判不中选中态(游戏偶发点不上):
                    # 不退出去关弹窗, 按无进展超时走统一的重开弹窗重试
                    logger.warning(
                        f'{self.cur_boss_type.name} ticket not confirmed after '
                        f'{select_attempts} clicks, treat as summon stall'
                    )
                    self.State.summon_fail_count += 1
                    # last_progress 保持原值, 让下面的 stall 分支立即接管:
                    # 关弹窗 -> 重开弹窗 -> 重新选券
                    selected = False
                    select_attempts = 0
                continue
            if time.time() - last_rescan > self.TICKET_RESCAN_TIMEOUT:
                # 目标券一直认不出来: 重扫一遍真正存在的券, 换到那一档再点
                last_rescan = time.time()
                if time.time() - last_progress < self.TICKET_RESCAN_TIMEOUT:
                    # 刚点过券/GET_BOSS, 弹窗可能正在关闭、FIRE 还没出来:
                    # 这时扫不到券是正常过渡, 别当成"券消失"把召唤掐死
                    continue
                if self.appear(self.I_MD_FIRE, interval=1.2):
                    continue  # 已经召出鬼王, 等下一轮循环走 FIRE 分支
                available = self._available_ticket_types(type_ticket_dict)
                if not available:
                    logger.warning('Boss tickets vanished, reopen the summon dialog')
                    self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
                    return False
                remaining = [
                    boss_type
                    for boss_type in need_fire_list
                    if boss_type in available
                ]
                if remaining and self.cur_boss_type not in remaining:
                    logger.warning(
                        f'{self.cur_boss_type.name} ticket not found, '
                        f'switch to {remaining[0].name}'
                    )
                    need_fire_list = remaining
                    target_ticket_rule_image = self._switch_summon_target(
                        remaining[0], type_ticket_dict
                    )
                    selected = False
                    select_attempts = 0
                    last_progress = time.time()
                    continue
            if time.time() - last_progress > self.SUMMON_STALL_TIMEOUT:
                # 召唤失败: 弹窗已关且鬼王没出来, 从挑战页面重新走一遍。
                # 游戏偶发"点上了却没召出来", 只要有券就不退出, 无限重试
                self.State.summon_fail_count += 1
                logger.warning(
                    f'Summon stalled for {self.SUMMON_STALL_TIMEOUT:.0f}s, retry '
                    f'(attempt {self.State.summon_fail_count})'
                )
                self.ui_click_until_disappear(self.I_MD_CLOSE_POPUP, interval=0.6)
                return self.check_and_switch_ticket(sequence=sequence)

    def _powerful_wanted(self) -> bool:
        """当前鬼王/波次是否要开强力追击。

        判定顺序: 黑名单(!名字) > 鬼王名 > 星级; 星级同样看波次(6#1 只第一波)。
        """
        meta_conf = self.conf.meta_demon_config
        name = normalize_boss_name(self.boss_name)
        if name and self.boss_wave in meta_conf.powerful_excluded_v.get(name, set()):
            return False
        names, star_waves = meta_conf.powerful_entries_v
        if self.cur_boss_type is not None:
            if self.boss_wave in star_waves.get(self.cur_boss_type, set()):
                return True
        if not name:
            return False
        return self.boss_wave in names.get(name, set())

    def check_and_switch_powerful(self) -> bool:
        """检查并切换是否开启强力追击"""
        logger.hr('process power fire')
        if not self.appear(self.I_MD_FIRE):
            self.goto_page(ipages.page_meta_demon_boss)
            self.screenshot()
            if not self.appear(self.I_MD_FIRE):  # 处于boss界面但是没有挑战按钮
                return False
        if self._powerful_wanted():
            logger.info(
                f'Enable powerful fire on "{self.boss_name or "unknown"}" '
                f'wave{self.boss_wave}'
            )
            self.ui_click(
                self.I_MD_DISABLE_POWERFUL_FIRE,
                self.I_MD_ENABLE_POWERFUL_FIRE,
                interval=0.6,
            )
            return True
        logger.info(
            f'Normal fire on "{self.boss_name or "unknown"}" wave{self.boss_wave}'
        )
        self.ui_click(
            self.I_MD_ENABLE_POWERFUL_FIRE,
            self.I_MD_DISABLE_POWERFUL_FIRE,
            interval=0.6,
        )
        return True

    def _detect_deployed_boss_type(self) -> None:
        """已召唤好的鬼王补星级：按名单判五六星，名单外一律低星。"""
        self.cur_boss_type = BossType.ONE_STAR
        self.boss_name = ''
        # 界面上现成的鬼王是本次挑战的第一波
        self.reset_boss_wave()
        name_ocr = getattr(self, 'O_MD_BOSS_NAME', None)
        if name_ocr is None:
            logger.info('Deployed boss treated as low star, no name ocr rule')
            return
        for _ in range(3):
            self.screenshot()
            value = canonical_boss_name(
                str(name_ocr.ocr(self.device.image) or '').strip()
            )
            for boss_type in HIGH_STAR_TYPES:
                if value in boss_names_for(boss_type):
                    self.cur_boss_type = boss_type
                    self.boss_name = value
                    logger.info(f'Deployed boss "{value}" -> {boss_type.name}')
                    return
            if value:
                # 读到了但不在名单，先记下名字，星级按低星处理
                self.boss_name = value
            time.sleep(0.3)
        logger.info(
            f'Deployed boss "{self.boss_name or "unknown"}" not in lists, treat as low star'
        )

    def _boss_type_of_name(self, name: str):
        """鬼王名属于哪一档星级；名单外返回 None。"""
        return self._HIGH_STAR_NAME_TYPES.get(normalize_boss_name(name))

    def update_boss_name(self) -> str:
        """识别挑战浮窗上的鬼王名，并按当前星级对齐到标准写法。

        名称能反推出星级时以名称为准：召唤券星级和实际鬼王不一致（六星被当成五星）
        时在这里纠正，免得用错阵容和预设。
        """
        if self.cur_boss_type is not None and self.cur_boss_type not in HIGH_STAR_TYPES:
            self.boss_name = ''
            return ''
        name_ocr = getattr(self, 'O_MD_BOSS_NAME', None)
        if name_ocr is None:
            self.boss_name = ''
            return ''
        names = boss_names_for(self.cur_boss_type)
        best = ''
        best_hit = False
        for attempt in range(1, 4):
            self.screenshot()
            raw = str(name_ocr.ocr(self.device.image) or '').strip()
            value = canonical_boss_name(raw, self.cur_boss_type)
            # 名称其实是另一档星级的鬼王 -> 以名称为准, 纠正星级
            corrected = self._boss_type_of_name(value)
            if corrected is not None and corrected != self.cur_boss_type:
                logger.warning(
                    f'Boss name "{value}" is {corrected.name}, '
                    f'replace {self.cur_boss_type.name if self.cur_boss_type else "None"}'
                    f' from ticket'
                )
                self.cur_boss_type = corrected
                names = boss_names_for(corrected)
            logger.info(f'MetaDemon boss name OCR {attempt}/3: {raw} -> {value}')
            # 命中名单优先，其次取更长的结果
            hit = value in names
            if hit and not best_hit:
                best, best_hit = value, True
            elif not best_hit and len(value) > len(best):
                best = value
            if best_hit:
                break
            time.sleep(0.3)
        self.boss_name = best
        if not best:
            logger.warning(
                'MetaDemon boss name OCR is empty, fallback to star-only lineup'
            )
        elif not best_hit:
            logger.warning(f'Boss name "{best}" not in known list, use it as is')
        return best

    def _quick_loadout_assets(self) -> tuple:
        """返回鬼王战一键配置所需的素材, 任一缺失则返回空元组。"""
        entry = getattr(self, 'I_MD_GOTO_QUICK_LOADOUT', None)
        fight_anchor = getattr(self, 'I_MD_QUICK_LOADOUT_FIGHT', None)
        dismiss = getattr(self, 'C_MD_QUICK_LOADOUT_CLOSE', None)
        if entry is None or fight_anchor is None or dismiss is None:
            return ()
        return entry, fight_anchor, dismiss

    def run_boss_quick_loadout(
        self, quick_conf, entry, fight_anchor, dismiss, wave: int | None = None
    ) -> bool:
        """上阵鬼王阵容；官方协战组（第 1 组）没有御魂可装配，只上阵。"""
        # 先按鬼王名/星级/波次定好预设，避免组件用 OCR 原文做包含匹配误配
        quick_conf = self._resolve_boss_preset(quick_conf, wave)
        official = self._is_official_group(quick_conf)
        if official:
            # 官方组点"装备御魂"会被切进队伍详情页，面板随即消失，必须跳过这一步
            logger.info('Official group, skip equip souls')
        # 预设已按规范化名确定，关掉按关卡名二次解析，避免组件再读一次原始 OCR
        if getattr(quick_conf, 'custom_preset_enable', False):
            quick_conf = quick_conf.model_copy(update={'custom_preset_enable': False})
        return self.run_quick_loadout(
            quick_conf,
            entry=entry,
            fight_anchor=fight_anchor,
            dismiss=dismiss,
            name_ocr=None,
            equip_souls=not official,
        )

    @staticmethod
    def _is_official_group(quick_conf) -> bool:
        """第 1 组是官方协战阵容，只按编号模式判定。"""
        return (
            getattr(quick_conf, 'mode', None) == QuickLoadoutMode.NUMBER
            and getattr(quick_conf, 'group_number', None) == 1
        )

    # 星级通配键 -> 该键覆盖的星级集合（低星:(2,1) 之类）
    _STAR_STAGE_KEYS: dict[str, tuple[BossType, ...]] = {
        '低星': LOW_STAR_TYPES,
        '5星': (BossType.FIVE_STARS,),
        '6星': (BossType.SIX_STARS,),
        '高星': HIGH_STAR_TYPES,
    }

    def _star_preset_target(self, presets: dict) -> tuple | None:
        """按星级通配键（低星/5星/6星/高星）取预设；命中返回 (group, preset)。

        一至四星没有鬼王名单，星级必须直接取 cur_boss_type，不能靠名字反查。
        """
        boss_type = self.cur_boss_type
        if boss_type is None:
            return None
        for key, types in self._STAR_STAGE_KEYS.items():
            if boss_type not in types:
                continue
            target = presets.get(key)
            if target is not None:
                return target
        return None

    def _parse_wave_presets(self, value: str) -> dict[str, tuple[tuple, ...]]:
        """解析自定义预设: 鬼王名:目标1[>目标2]; 每个目标是 (组,预设)。

        用 > 分隔同一只鬼王的第一波和第二波；不写第二波就两波共用。
        """
        presets: dict[str, tuple[tuple, ...]] = {}
        for raw_item in re.split(r'[;；]+', value or ''):
            item = raw_item.strip()
            if not item:
                continue
            parts = re.split(r'[:：]', item, maxsplit=1)
            if len(parts) != 2 or not parts[0].strip():
                raise ValueError(f'Invalid custom quick loadout item: {item}')
            stage, target_text = parts[0].strip(), parts[1].strip()
            waves = []
            for chunk in re.split(r'[>＞]+', target_text):
                chunk = chunk.strip()
                if not chunk:
                    raise ValueError(f'Invalid custom quick loadout target: {item}')
                # 借用组件的目标校验(整数对/字符串对、正数、非空)
                target = self._parse_custom_presets(f'wave:{chunk}')['wave']
                self._check_target_range(target, item)
                waves.append(target)
            presets[stage] = tuple(waves)
        return presets

    @staticmethod
    def _check_target_range(target: tuple, item: str) -> None:
        """编号模式只接受 组 1-7 / 预设 1-4；越界直接报错，不静默退回默认预设。"""
        group, preset = target
        if not isinstance(group, int) or not isinstance(preset, int):
            return
        if not 1 <= group <= 7:
            raise ValueError(f'一键配置组编号只支持 1-7：{item}')
        if not 1 <= preset <= 4:
            raise ValueError(f'一键配置预设编号只支持 1-4：{item}')

    @staticmethod
    def _wave_target(targets: tuple[tuple, ...], wave: int) -> tuple:
        """取指定波次的目标；没配后续波次就沿用最后一个。"""
        index = min(max(wave, 1), len(targets)) - 1
        return targets[index]

    def _match_presets(self, presets: dict, stage: str):
        """按优先级取目标: 鬼王名 > 星级通配 > ALL。

        只做精确/规范化名比对，不做相似度：否则五星「鬼童丸」会命中六星
        「修罗鬼童丸」的设置，而两者是不同鬼王。
        """
        if stage:
            target = presets.get(stage)
            if target is not None and self._preset_key_allowed(stage):
                return target, 'name'
            for name, value in presets.items():
                if name.upper() == 'ALL' or not self._preset_key_allowed(name):
                    continue
                if normalize_boss_name(name) == stage:
                    return value, 'name'
        target = self._star_preset_target(presets)
        if target is not None:
            return target, 'star'
        for name, value in presets.items():
            if name.upper() == 'ALL':
                return value, 'ALL'
        return None, ''

    @staticmethod
    def _known_name_tiers(name: str) -> set[BossType]:
        """这个名字属于哪些星级的鬼王名单（只有五/六星有名单）。"""
        return {
            boss_type
            for boss_type in HIGH_STAR_TYPES
            if name in boss_names_for(boss_type)
        }

    def _preset_key_allowed(self, key: str) -> bool:
        """按星级隔离鬼王名：五星「鬼童丸」不能用六星「修罗鬼童丸」的设置。"""
        if self.cur_boss_type is None:
            return True
        tiers = self._known_name_tiers(normalize_boss_name(key))
        return not tiers or self.cur_boss_type in tiers

    def _wave_preset_text(self) -> str:
        """当前波次预设的可比较文本；未启用自定义预设或解析失败时为空。"""
        quick_conf = self.conf.boss_quick_loadout_config
        if not getattr(quick_conf, 'custom_preset_enable', False):
            return ''
        try:
            presets = self._parse_wave_presets(quick_conf.custom_preset)
        except ValueError:
            return ''
        targets, _ = self._match_presets(presets, normalize_boss_name(self.boss_name))
        if targets is None:
            return ''
        group, preset = self._wave_target(targets, self.boss_wave)
        return f'{group}-{preset}'

    def _resolve_boss_preset(
        self, quick_conf, wave: int | None = None
    ) -> QuickLoadoutConfig:
        """用规范化鬼王名/星级通配/ALL 选预设，再按波次取第一套或第二套。"""
        if not getattr(quick_conf, 'custom_preset_enable', False):
            return quick_conf
        wave = self.boss_wave if wave is None else wave
        stage = normalize_boss_name(self.boss_name)
        if not stage:
            # 鬼王名读空时仍可按星级通配选预设，比直接用默认更准
            logger.warning('Boss name empty, try star wildcard preset')
        try:
            presets = self._parse_wave_presets(quick_conf.custom_preset)
        except ValueError as exc:
            # 配置写错(编号越界/格式不对)不能静默用默认预设, 直接让上层报错收工
            logger.error(str(exc))
            raise
        targets, source = self._match_presets(presets, stage)
        if targets is None:
            logger.info(f'No preset for boss {stage}, keep default preset')
            return quick_conf
        group, preset = self._wave_target(targets, wave)
        logger.info(
            f'Boss {stage or "(empty)"} wave{wave} via {source} -> ({group}, {preset})'
        )
        if isinstance(group, int) and isinstance(preset, int):
            return quick_conf.model_copy(
                update={
                    'mode': QuickLoadoutMode.NUMBER,
                    'group_number': group,
                    'preset_number': preset,
                }
            )
        return quick_conf.model_copy(
            update={
                'mode': QuickLoadoutMode.OCR,
                'group_name': group,
                'preset_name': preset,
            }
        )

    def check_and_switch_lineup(self) -> bool:
        """按当前鬼王上阵阵容；同一套阵容只上阵一次，换鬼王才重上。"""
        if self.cur_boss_type is None:
            logger.error('cur_boss_type is None, cannot decide lineup')
            return False
        lineup_key = self.current_lineup_key
        quick_conf = self.conf.boss_quick_loadout_config
        quick_assets = self._quick_loadout_assets() if quick_conf.enable else ()
        # 一次性切换模式下, 首次进入就把所有星级御魂切好, 之后不再重复上阵
        if self.conf.switch_soul.switch_once and not quick_assets:
            return self.check_and_switch_soul()
        # 波次并进标识: 两波用同一套预设时第二波不重复上阵, 换预设才重上
        deploy_key = f'{lineup_key}@{self._wave_preset_text()}'
        if deploy_key and deploy_key == self.State.lineup_key:
            logger.info(f'Lineup already deployed: {deploy_key}')
            return True

        if quick_assets:
            entry, fight_anchor, dismiss = quick_assets
            if not self.appear(self.I_MD_FIRE):
                self.goto_page(ipages.page_meta_demon_boss)
                self.screenshot()
            logger.hr(f'Deploy lineup by quick loadout ({deploy_key})', 2)
            try:
                ok = self.run_boss_quick_loadout(
                    quick_conf, entry, fight_anchor, dismiss, wave=self.boss_wave
                )
            except ValueError as exc:
                # 预设编号/格式写错: 重试没意义, 直接收工并把原因打到日志
                logger.error(f'Quick loadout config error on {deploy_key}: {exc}')
                logger.error('Fix boss_quick_loadout_config, stop this run')
                self.State.done = True
                return False
            except Exception as exc:
                # 面板布局由"出战"锚点推导, 超鬼王若与武道大会布局不同会在这里抛错
                logger.warning(
                    f'Quick loadout raised on {deploy_key}: {type(exc).__name__}: {exc}'
                )
                ok = False
            if not ok:
                self.State.lineup_fail_count += 1
                logger.warning(
                    f'Quick loadout failed on {deploy_key} '
                    f'({self.State.lineup_fail_count}/{self.LINEUP_FAIL_LIMIT})'
                )
                if self.State.lineup_fail_count >= self.LINEUP_FAIL_LIMIT:
                    # 连续失败说明素材或预设有问题, 收工交给调度器重试, 避免空转
                    logger.error('Quick loadout keeps failing, stop this run')
                    self.State.done = True
                return False
            self.State.lineup_fail_count = 0
            self.State.lineup_key = deploy_key
            return True

        if not self.check_and_switch_soul():
            return False
        self.State.lineup_key = deploy_key
        return True

    def check_and_switch_soul(self) -> bool:
        """切换御魂；一至四星共用一套，按御魂目标去重避免重复切换。"""
        if self.cur_boss_type is None:
            logger.error('cur_boss_type is None, cannot switch soul')
            return False
        preset_key = self.conf.switch_soul.preset_key(self.cur_boss_type)
        # switch_once 已把所有御魂切完, 任何星级都直接复用
        if self.State.soul_key in (preset_key, self.SOUL_KEY_ALL):
            return True
        logger.hr(f'Switch soul ({preset_key})')
        self.goto_page(ipages.page_shikigami_records)
        if self.conf.switch_soul.switch_once:  # 只切换一次则将配置的鬼王御魂全部切换
            done: set[str] = set()
            for boss_type in self.conf.meta_demon_config.fire_sequence_v:
                # 一至四星共用一套御魂, 去重避免同一目标重复切换
                target_key = self.conf.switch_soul.preset_key(boss_type)
                if target_key in done:
                    continue
                switch_type, (group, team) = self.conf.switch_soul.get_switch_by_enum(
                    boss_type
                )
                if switch_type is None:
                    continue
                done.add(target_key)
                if switch_type == 'int':
                    self.run_switch_soul((group, team))
                if switch_type == 'str':
                    self.run_switch_soul_by_name(group, team)
            # 一次性模式已把所有御魂切好, 之后任何星级都不再进式神录
            self.State.soul_key = self.SOUL_KEY_ALL
            self.goto_page(ipages.page_meta_demon_boss)
            return True
        switch_type, (group, team) = self.conf.switch_soul.get_switch_by_enum(
            self.cur_boss_type
        )
        if switch_type is None:
            # 该星级没配置御魂, 不算失败, 直接沿用当前阵容
            logger.info(f'No switch soul config on {preset_key}')
            self.goto_page(ipages.page_meta_demon_boss)
            return True
        if switch_type == 'int':
            self.run_switch_soul((group, team))
        if switch_type == 'str':
            self.run_switch_soul_by_name(group, team)
        self.State.soul_key = preset_key
        self.goto_page(ipages.page_meta_demon_boss)
        return True

    def finish_task(self):
        self.goto_page(ipages.page_main)
        raise TaskEnd


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)

    t.run()
