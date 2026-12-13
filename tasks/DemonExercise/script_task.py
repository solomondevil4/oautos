# This Python file uses the following encoding: utf-8
import time

from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.default_pages import random_click
from tasks.GameUi.game_ui import GameUi
from tasks.DemonExercise.assets import DemonExerciseAssets
from tasks.DemonExercise.config import DemonExercise
import tasks.DemonExercise.page as pages
from tasks.Delegation.assets import DelegationAssets
from tasks.Delegation.script_task import ScriptTask as DelegationScriptTask


class ScriptTask(GeneralBattle, GameUi, SwitchSoul, DemonExerciseAssets):
    """逢魔演武"""

    conf: DemonExercise = None

    # 连续读不到次数 -> 退出；连续点挑战但进度不涨 -> 退出
    ocr_fail_limit = 3
    no_progress_limit = 3

    def run(self):
        self.conf = self.config.demon_exercise
        _config = self.conf.demon_exercise_config

        # 切换御魂仅在需要战斗时执行
        if _config.battle_enable:
            self.switch_soul()

        self.goto_page(pages.page_demon_exercise)

        # 先做委派（开关控制）
        success_delegation = True
        if _config.delegation_enable:
            success_delegation = self.run_delegation()
            # 委派结束后确保回到活动主页面
            self.goto_page(pages.page_demon_exercise)

        # 再做战斗（开关控制）
        success_battle = True
        if _config.battle_enable:
            success_battle = self.run_battle()

        self.goto_page(pages.page_main)
        success = success_battle and success_delegation
        self.set_next_run(task='DemonExercise', success=success, finish=success)
        raise TaskEnd

    def run_battle(self) -> bool:
        """进入演武挑战并循环战斗，次数上限以页面实时识别为准。

        右下角是"剩余可挑战次数/上限"（例如 10/15 表示还能挑战 10 次），
        剩余为 0 即当天打完。

        Returns:
            bool: True 表示次数正常跑完；False 表示识别/挑战异常，按失败间隔重试
        """
        logger.hr('DemonExercise battle', 2)
        battle_count = 0
        ocr_fail_count = 0
        no_progress_count = 0
        last_remain = -1

        while True:
            self.screenshot()

            current_page = self.get_current_page()
            if current_page == pages.page_demon_exercise:
                # 在主页面，点击进入演武挑战
                if self.appear_then_click(self.I_DEX_TO_BATTLE, interval=1.2):
                    logger.info('Enter battle page')
                    continue

            elif current_page == pages.page_demon_exercise_battle:
                # 在挑战页面，读取剩余次数
                remain, used, total = self.O_DEX_REMAIN_COUNT.ocr(self.device.image)
                if total <= 0:
                    ocr_fail_count += 1
                    if ocr_fail_count >= self.ocr_fail_limit:
                        logger.warning('Challenge times unrecognizable, exit')
                        return False
                    time.sleep(0.5)
                    continue
                ocr_fail_count = 0
                logger.info(f'Challenge times remain {remain}/{total}, used {used}')

                # "剩余/上限" 语义：remain 就是还能打的次数
                if remain <= 0:
                    logger.info('No challenge times left, exit')
                    return True

                # 保护：点了挑战但次数没减少
                if last_remain >= 0 and remain >= last_remain:
                    no_progress_count += 1
                    if no_progress_count >= self.no_progress_limit:
                        logger.warning('Battle did not start, exit')
                        return False
                else:
                    no_progress_count = 0
                last_remain = remain

                # 阵容锁定
                self.switch_lock()

                # 点击挑战
                if self.appear_then_click(self.I_DEX_FIRE, interval=1.2):
                    logger.info(f'Battle [{battle_count + 1}]')
                    # 必须等页面从挑战页切走，否则 exit_matcher 立刻命中并静默判负
                    self.run_general_battle(
                        config=self.conf.general_battle_config,
                        exit_matcher=pages.page_demon_exercise_battle,
                    )
                    battle_count += 1
                    self.device.stuck_record_clear()
                    continue

    def run_delegation(self) -> bool:
        """演武委派：处理当前目标委派（领奖/开始），只走一次流程

        进入式神委派界面后，先在列表页领取已完成奖励（复用 Delegation.check_reward），
        再点目标委派进入详情页，根据状态决定开始新委派或结束。
        8小时委派不可能一次完成多个，故只处理当前这一个。

        Returns:
            bool: True 表示正常处理（开始/进行中/领奖均可）；False 表示未进入
        """
        logger.hr('DemonExercise delegation', 2)

        # 1. 从活动页点击进入式神委派
        click_count = 0
        while True:
            self.screenshot()
            if self.appear(DemonExerciseAssets.I_DEX_DELEGATION) or self.appear(
                DelegationAssets.I_REWARDS_MIN
            ):
                logger.info('Entered delegation page')
                break
            if self.appear_then_click(self.I_DEX_TO_DELEGATION, interval=1.2):
                click_count += 1
                if click_count >= 5:
                    logger.warning('Click delegation entry too many times')
                    return False
                continue

        # 2. 领取已完成奖励（直接复用 Delegation 的 check_reward）
        delegation_task = DelegationScriptTask(self.config, self.device)
        delegation_task.check_reward()

        # 3. 检查是否有目标委派
        self.screenshot()
        if not self.appear(DemonExerciseAssets.I_DEX_DELEGATION):
            logger.info('No target delegation')
            return True

        # 4. 点目标委派进入详情页
        self.click(DemonExerciseAssets.I_DEX_DELEGATION)
        logger.info('Click target delegation')

        enter_timer = Timer(5)
        enter_timer.start()
        state = None
        while not enter_timer.reached():
            self.screenshot()
            if self.appear(DelegationAssets.I_D_START):
                state = 'start'
                break
            if self.appear(DelegationAssets.I_D_BACK):
                state = 'in_progress'
                break
            if self.appear_then_click(DelegationAssets.I_D_SKIP, interval=0.8):
                continue
            if self.appear_then_click(DelegationAssets.I_D_CONFIRM, interval=0.8):
                continue
            if not self.appear(DelegationAssets.I_D_START) and not self.appear(
                DelegationAssets.I_D_BACK
            ):
                self.click(random_click(ltrb=(True, False, False, True)), interval=1.2)
                continue

        if state == 'in_progress':
            logger.info('Target delegation in progress')
            self.ui_click_until_disappear(DelegationAssets.I_D_BACK)
            return True

        if state != 'start':
            logger.warning('Unknown delegation state')
            return False

        # 5. 开始新委派
        logger.info('Enter delegation detail')
        select_timer = Timer(5)
        select_timer.start()
        while not select_timer.reached():
            self.screenshot()
            if self.appear(DelegationAssets.I_D_SELECT_3):
                break
            if self.appear_then_click(
                DelegationAssets.I_D_ONE_CLICK_SELECT, interval=1
            ):
                continue

        start_timer = Timer(5)
        start_timer.start()
        while not start_timer.reached():
            self.screenshot()
            if not self.appear(DelegationAssets.I_D_START):
                logger.info('Delegation started')
                return True
            if self.appear_then_click(DelegationAssets.I_D_START, interval=1.8):
                continue

        logger.warning('Delegation start timeout')
        return False

    def switch_lock(self):
        """阵容锁定"""
        if self.conf.general_battle_config.lock_team_enable:
            self.ui_click(self.I_DEX_UNLOCK, self.I_DEX_LOCK)
            return
        self.ui_click(self.I_DEX_LOCK, self.I_DEX_UNLOCK)

    def switch_soul(self):
        """切换御魂"""
        if self.conf.switch_soul_config.enable:
            self.goto_page(pages.page_shikigami_records)
            self.run_switch_soul(self.conf.switch_soul_config.switch_group_team)
        if self.conf.switch_soul_config.enable_switch_by_name:
            self.goto_page(pages.page_shikigami_records)
            self.run_switch_soul_by_name(
                self.conf.switch_soul_config.group_name,
                self.conf.switch_soul_config.team_name,
            )


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()
    t.run()
