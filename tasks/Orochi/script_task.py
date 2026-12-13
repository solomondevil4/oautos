# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
from time import sleep
from datetime import time, datetime, timedelta
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig

from tasks.Component.GeneralBattle.general_battle import (
    BattleAction,
    GeneralBattle,
    ExitMatcher,
    BattleContext,
)
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import (
    any_of,
    page_main,
    page_reward,
    page_shikigami_records,
    page_soul_zones,
)
from tasks.Orochi.assets import OrochiAssets
from tasks.Orochi.config import Orochi, UserStatus, Layer, SoulChoiceMode
from tasks.TrueOrochi.assets import TrueOrochiAssets
from module.logger import logger
from module.exception import TaskEnd
from tasks.Orochi.page import page_orochi


class ScriptTask(
    GeneralBattle,
    GeneralInvite,
    GeneralBuff,
    GeneralRoom,
    GameUi,
    SwitchSoul,
    OrochiAssets,
    TrueOrochiAssets,
):

    def _orochi_battle_key(self) -> str:
        return f"orochi_{self.config.orochi.orochi_config.layer}"

    def _register_custom_pages(self) -> None:
        reward_page = self.navigator.resolve_page(page_reward)
        if reward_page is None:
            return
        reward_page.recognizer = any_of(
            self.I_GI_SURE,
            self.I_GREED_GHOST,
            self.I_PET_PRESENT,
            reward_page.recognizer,
        )

    def _exit_matcher(self) -> ExitMatcher | None:
        return any_of(self.I_GI_EMOJI_1, self.I_GI_EMOJI_2, self.I_CHECK_EXPLORATION)

    def _close_orochi_soul_choice_popup(self) -> bool:
        """关闭八岐大蛇战斗结束后偶发出现的御魂自选活动界面。"""
        if not self.appear_then_click(self.I_GB_CLOSE_RED, interval=0.8):
            return False
        logger.info('Close Orochi soul-choice event popup after battle')
        return True

    def _handle_result(
        self, context: BattleContext, config: GeneralBattleConfig
    ) -> BattleAction:
        if self._close_orochi_soul_choice_popup():
            context.reward_no_battle_ts = None
            return BattleAction.CONTINUE
        return super()._handle_result(context, config)

    def _handle_reward(
        self, context: BattleContext, config: GeneralBattleConfig
    ) -> BattleAction:
        if self._close_orochi_soul_choice_popup():
            context.reward_no_battle_ts = None
            return BattleAction.CONTINUE
        # 无论胜利与否, 都会出现是否邀请一次队友, 区别在于, 失败的话不会出现那个勾选默认邀请的框
        if (
            self.config.orochi.orochi_config.user_status == UserStatus.LEADER
            and self.check_and_invite(self.config.orochi.invite_config.default_invite)
        ):
            return BattleAction.CONTINUE
        return super()._handle_reward(context, config)

    def _handle_missing_battle_page(
        self,
        context: BattleContext,
        config: GeneralBattleConfig,
        exit_matcher: ExitMatcher | None,
    ) -> BattleAction:
        # 活动弹窗可能在结算页、奖励页或两者之间直接出现；覆盖页面后
        # 通用识别通常会落入 unknown，因此必须在战后退出判断前关闭。
        if self._close_orochi_soul_choice_popup():
            context.reward_no_battle_ts = None
            return BattleAction.CONTINUE
        return super()._handle_missing_battle_page(
            context,
            config,
            exit_matcher,
        )

    @staticmethod
    def _soul_choice_cycle_and_target(
        mode: SoulChoiceMode,
        now: datetime,
    ) -> tuple[bool, str, int, datetime | None]:
        """计算自选御魂模式当前是否可运行、周期键、目标次数与等待时间。"""
        wd = now.isoweekday()
        if mode == SoulChoiceMode.WEEKEND_120:
            if wd not in (6, 7):
                days_to_sat = (6 - wd) % 7 or 7
                wait_until = datetime.combine(now.date() + timedelta(days=days_to_sat), time(9, 0))
                return False, '', 120, wait_until
            return True, f"weekend120:{now.strftime('%Y-%m-%d')}", 120, None

        if mode == SoulChoiceMode.WEEKLY_50:
            if wd == 3 and now.time() < time(9, 0):
                return False, '', 50, datetime.combine(now.date(), time(9, 0))
            return True, f"weekly50:{now.strftime('%Y-%m-%d')}", 50, None

        return True, '', 0, None

    @staticmethod
    def _read_soul_choice_done(progress: str, cycle_key: str) -> int:
        if not progress or '|' not in progress:
            return 0
        key, count_str = progress.rsplit('|', 1)
        if key != cycle_key:
            return 0
        try:
            return max(0, int(count_str))
        except ValueError:
            return 0

    def _finish_soul_choice_mode(
        self,
        mode: SoulChoiceMode,
        cycle_key: str,
        target_count: int,
        done_count: int,
        success: bool,
    ) -> None:
        """更新自选御魂进度并在达标后自动关闭八岐大蛇任务。"""
        cfg = self.config.orochi
        now = datetime.now()
        if done_count >= target_count:
            run_time = cfg.scheduler.server_update if cfg.scheduler.server_update != time(hour=9) else time(hour=9)
            if mode == SoulChoiceMode.WEEKEND_120 and now.isoweekday() == 6:
                cfg.orochi_config.soul_choice_progress = f'{cycle_key}|{done_count}'
                self.config.save()
                next_sun = datetime.combine(now.date() + timedelta(days=1), run_time)
                logger.info('Weekend 120 soul-choice finished Saturday quota, scheduling Sunday')
                self.set_next_run(task='Orochi', server=False, target=next_sun)
                return

            if mode == SoulChoiceMode.WEEKLY_50 and now.isoweekday() != 2:
                cfg.orochi_config.soul_choice_progress = f'{cycle_key}|{done_count}'
                self.config.save()
                next_day = datetime.combine(now.date() + timedelta(days=1), run_time)
                logger.info(f'Weekly 50 soul-choice finished today quota ({done_count}/50), scheduling tomorrow')
                self.set_next_run(task='Orochi', server=False, target=next_day)
                return

            logger.info(f'Soul-choice mode ({mode.value}) completed ({done_count}/{target_count}), disabling Orochi')
            cfg.orochi_config.soul_choice_progress = ''
            cfg.scheduler.enable = False
            self.config.save()
            self.set_next_run('Orochi', finish=True, success=True)
            return

        cfg.orochi_config.soul_choice_progress = f'{cycle_key}|{done_count}'
        self.config.save()
        if success:
            self.set_next_run('Orochi', finish=True, success=True)
        else:
            self.set_next_run('Orochi', finish=False, success=False)

    def run(self) -> bool:
        config: Orochi = self.config.orochi
        mode = getattr(config.orochi_config, 'soul_choice_mode', SoulChoiceMode.NONE)
        orig_layer = config.orochi_config.layer
        cycle_key = ''
        target_count = 0
        done_before = 0

        if mode != SoulChoiceMode.NONE:
            now = datetime.now()
            can_run, cycle_key, target_count, wait_until = self._soul_choice_cycle_and_target(mode, now)
            if not can_run:
                logger.info(f'Soul-choice mode ({mode.value}) waiting until {wait_until}')
                self.set_next_run(task='Orochi', server=False, target=wait_until)
                raise TaskEnd
            done_before = self._read_soul_choice_done(config.orochi_config.soul_choice_progress, cycle_key)
            remain = max(0, target_count - done_before)
            if remain <= 0:
                self._finish_soul_choice_mode(mode, cycle_key, target_count, done_before, success=True)
                raise TaskEnd
            config.orochi_config.layer = Layer.TWELVE
            limit_count = remain
            logger.info(
                f'Soul-choice mode ({mode.value}) active: layer=神罚, progress={done_before}/{target_count}, remain={remain}'
            )
        else:
            limit_count = config.orochi_config.limit_count

        limit_time = config.orochi_config.limit_time
        self.current_count = 0
        self.limit_count: int = limit_count
        self.limit_time: timedelta = timedelta(
            hours=limit_time.hour, minutes=limit_time.minute, seconds=limit_time.second
        )

        success = True
        try:
            self.switch_orochi_souls()

            if not self.is_in_battle(True):
                self.goto_page(page_main)
                if config.orochi_config.soul_buff_enable:
                    self.open_buff()
                    self.soul(is_open=True)
                    self.close_buff()

            match config.orochi_config.user_status:
                case UserStatus.LEADER:
                    success = self.run_leader()
                case UserStatus.MEMBER:
                    success = self.run_member()
                case UserStatus.ALONE:
                    self.run_alone()
                case UserStatus.WILD:
                    success = self.run_wild()
                case _:
                    logger.error('Unknown user status')

            # 御魂结束后检测是否出现真蛇
            if config.orochi_config.check_true_orochi_enable:
                self.goto_page(page_orochi)
                self.screenshot()
                if self.appear(self.I_FIND_TS):
                    logger.info(
                        'Find true orochi after orochi battle, set TrueOrochi task to run now'
                    )
                    self.set_next_run(
                        task='TrueOrochi',
                        success=False,
                        finish=False,
                        server=False,
                        target=datetime.now(),
                    )
            self.goto_page(page_main)
            # 记得关掉
            if config.orochi_config.soul_buff_enable:
                self.open_buff()
                self.soul(is_open=False)
                self.close_buff()
        finally:
            config.orochi_config.layer = orig_layer

        # 下一次运行时间
        if mode != SoulChoiceMode.NONE:
            done_total = done_before + self.current_count
            self._finish_soul_choice_mode(mode, cycle_key, target_count, done_total, success=bool(success))
        elif success:
            self.set_next_run('Orochi', finish=True, success=True)
        else:
            self.set_next_run('Orochi', finish=False, success=False)

        raise TaskEnd

    def switch_orochi_souls(self):
        # 御魂切换方式一
        if self.config.orochi.switch_soul.enable:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(self.config.orochi.switch_soul.switch_group_team)

        # 御魂切换方式二
        if self.config.orochi.switch_soul.enable_switch_by_name:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(
                self.config.orochi.switch_soul.group_name,
                self.config.orochi.switch_soul.team_name,
            )
        # 根据选层切换御魂
        self.orochi_switch_soul()

    def check_layer(self, layer: str) -> bool:
        """
        检查挑战的层数, 并选中挑战的层
        :return:
        """
        pos = self.list_find(self.L_LAYER_LIST, layer)
        if pos:
            self.device.click(x=pos[0], y=pos[1], control_name=f'LAYER_{layer}')
            return True
        return False

    def run_leader(self):
        logger.info('Start run leader')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        # https://github.com/runhey/OnmyojiAutoScript/issues/592
        self.config.orochi.general_battle_config.lock_team_enable = True
        self.check_lock(
            self.config.orochi.general_battle_config.lock_team_enable,
            self.I_OROCHI_LOCK,
            self.I_OROCHI_UNLOCK,
        )
        # 创建队伍
        logger.info('Create team')
        while 1:
            self.screenshot()
            if self.appear(self.I_CHECK_TEAM):
                break
            if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                continue
        # 创建房间
        self.create_room()
        self.ensure_private()
        self.create_ensure()
        # 邀请队友
        success = True
        is_first = True
        # 这个时候我已经进入房间了哦
        while 1:
            self.screenshot()
            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('Orochi count limit out')
                    break
            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('Orochi time limit out')
                    break
            # 如果没有进入房间那就不需要后面的邀请
            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('Orochi task failed')
                    success = False
                    break
                continue
            # 点击挑战
            if not is_first:
                if self.run_invite(config=self.config.orochi.invite_config):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                    )
                else:
                    # 邀请失败，退出任务
                    logger.warning('Invite failed and exit this orochi task')
                    success = False
                    break
            # 第一次会邀请队友
            if is_first:
                if not self.run_invite(
                    config=self.config.orochi.invite_config, is_first=True
                ):
                    logger.warning('Invite failed and exit this orochi task')
                    success = False
                    break
                else:
                    is_first = False
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                    )

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass
        if not success:
            return False
        return True

    def run_member(self):
        logger.info('Start run member')
        # 进入战斗流程
        self.device.stuck_record_add('BATTLE_STATUS_S')
        while 1:
            self.screenshot()
            # 检查猫咪奖励
            if self.appear_then_click(
                self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1
            ):
                continue
            if self.current_count >= self.limit_count:
                logger.info('Orochi count limit out')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('Orochi time limit out')
                break

            if self.check_then_accept():
                continue

            if self.is_in_room(False):
                self.device.stuck_record_clear()
                if self.wait_battle(
                    wait_time=self.config.orochi.invite_config.wait_time
                ):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                    )
                else:
                    break
            # 队长秒开的时候，检测是否进入到战斗中
            if self.is_in_battle(False):
                self.run_general_battle(
                    config=self.config.orochi.general_battle_config,
                    battle_key=self._orochi_battle_key(),
                )

        while 1:
            # 有一种情况是本来要退出的，但是队长邀请了进入的战斗的加载界面
            if self.appear(self.I_CHECK_MAIN) or self.appear(self.I_CHECK_EXPLORATION):
                break
            # 如果可能在房间就退出
            if self.exit_room():
                pass
            # 如果还在战斗中，就退出战斗
            if self.exit_battle():
                pass

        return True

    def run_alone(self):
        logger.info('Start run alone')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        self.check_lock(
            self.config.orochi.general_battle_config.lock_team_enable,
            self.I_OROCHI_LOCK,
            self.I_OROCHI_UNLOCK,
        )

        def is_in_orochi(screenshot=False) -> bool:
            if screenshot:
                self.screenshot()
            return self.appear(self.I_OROCHI_FIRE)

        while 1:
            self.screenshot()
            # 检查猫咪奖励
            if self.appear_then_click(
                self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1
            ):
                continue
            if not is_in_orochi():
                continue
            if self.current_count >= self.limit_count:
                logger.info('Orochi count limit out')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('Orochi time limit out')
                break
            # 点击挑战
            while True:
                self.screenshot()
                if self.appear_then_click(self.I_OROCHI_FIRE, interval=1):
                    pass
                if not self.appear(self.I_OROCHI_FIRE):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                        exit_matcher=self.I_OROCHI_FIRE,
                    )
                    break

    def run_wild(self):
        logger.info('Start run wild')

        # 已经在战斗中不必初始化，保证已经组队开始战斗的情况下可以自动执行后续任务
        if not self.is_in_battle(True):
            self.goto_page(page_orochi)
            layer = self.config.orochi.orochi_config.layer
            self.check_layer(layer)
            self.check_lock(
                self.config.orochi.general_battle_config.lock_team_enable,
                self.I_OROCHI_LOCK,
                self.I_OROCHI_UNLOCK,
            )
            # 创建队伍
            logger.info('Create team')
            while 1:
                self.screenshot()
                if self.appear(self.I_CHECK_TEAM):
                    break
                if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                    continue
            # 创建房间
            self.create_room()
            self.ensure_public()
            self.create_ensure()

        success = True
        while 1:
            self.screenshot()
            # 无论胜利与否, 都会出现是否邀请一次队友
            # 区别在于，失败的话不会出现那个勾选默认邀请的框
            if self.check_and_invite(self.config.orochi.invite_config.default_invite):
                continue

            # 检查猫咪奖励
            if self.appear_then_click(
                self.I_PET_PRESENT, action=self.C_RANDOM_RIGHT, interval=1
            ):
                continue

            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('Orochi count limit out')
                    break

            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('Orochi time limit out')
                    break

            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('Orochi task failed')
                    success = False
                    break
                continue

            # 点击挑战
            wild_fire = getattr(self, 'I_OROCHI_WILD_FIRE', None)
            if wild_fire is None:
                logger.warning('Missing rule I_OROCHI_WILD_FIRE, abort wild team battle')
                success = False
                break
            logger.info('Wait for starting')
            while 1:
                self.screenshot()
                # 在进入战斗前必然会出现挑战界面，因此点击失败必须重复点击，防止卡在挑战界面，
                # 点击成功后如果网络卡顿，导致没有进入战斗，则无法进入 run_general_battle 流程，
                # 所以如果判断是在战斗中，则执行通用战斗流程
                if not self.is_in_battle(False):
                    if not self.is_in_room() and self.is_room_dead():
                        break
                    if not self.appear_then_click(
                        wild_fire, interval=1, threshold=0.8
                    ):
                        continue

                self.screenshot()
                if not self.appear(wild_fire, threshold=0.8):
                    self.run_general_battle(
                        config=self.config.orochi.general_battle_config,
                        battle_key=self._orochi_battle_key(),
                        exit_matcher=any_of(wild_fire, self.I_CHECK_TEAM),
                    )
                    break

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass

        if not success:
            return False
        return True

    def is_room_dead(self) -> bool:
        # 如果在探索界面或者是出现在组队界面，那就是可能房间死了
        sleep(0.5)
        if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
            sleep(0.5)
            if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
                return True
        return False

    def orochi_switch_soul(self) -> None:
        # 判断是否开启根据选层切换御魂
        orochi_switch_soul = self.config.orochi.switch_soul
        if not orochi_switch_soul.auto_switch_soul:
            return
        group_team: str = ''
        layer = self.config.orochi.orochi_config.layer
        match layer:
            case Layer.TEN:
                group_team = orochi_switch_soul.ten_switch
            case Layer.ELEVEN:
                group_team = orochi_switch_soul.eleven_switch
            case Layer.TWELVE:
                group_team = orochi_switch_soul.twelve_switch
            case Layer.THIRTEEN:
                group_team = orochi_switch_soul.thirteen_switch
        self.goto_page(page_shikigami_records)
        self.run_switch_soul(group_team)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('日常2')
    d = Device(c)
    t = ScriptTask(c, d)

    t._open_invite_panel_if_needed(True)
