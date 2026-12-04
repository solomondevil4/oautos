# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

import numpy as np
from module.base.timer import Timer
from module.logger import logger

from tasks.GameUi.page import page_main, page_guild, random_click
from tasks.GameUi.game_ui import GameUi
from tasks.Component.Buy.buy import Buy
from tasks.RichMan.mall.navbar import MallNavbar
from tasks.RichMan.mall.special import Special
from tasks.RichMan.config import HonorRoom


class Honor(Special):

    def execute_honor(self, con: HonorRoom = None):
        if not con:
            con = self.config.rich_man.honor_room
        if not con.enable:
            logger.info('Honor is not enable')
            return
        if not self._enter_honor():
            logger.warning('Enter honor mall failed')
            return
        
        # 向下滑找到购买的物品
        mystery_bought, black_bought = False, False
        max_swipes = 5
        swipe_count = 0
        
        while 1:
            self.screenshot()
            if not mystery_bought and con.mystery_amulet and self.appear(self.I_HONOR_BLUE):
                self._honor_mystery_amulet(con.mystery_amulet)
                mystery_bought = True
            if not black_bought and con.black_daruma_scrap and self.appear(self.I_HONOR_BLACK):
                self._honor_black_daruma_scrap(con.black_daruma_scrap)
                black_bought = True

            # 如果所有需要购买的物品都已购买完成
            if (not con.mystery_amulet or mystery_bought) and (not con.black_daruma_scrap or black_bought):
                logger.info('All honor items processed')
                break
            # 如果滑动次数过多，避免无限循环
            if swipe_count >= max_swipes:
                break
            # 如果滑动到底了
            if self.appear(self.I_SP_SWIPE_CHECK):
                break

            # 向下滑动寻找商品
            if self.swipe(self.S_SP_DOWN, interval=2):
                swipe_count += 1
                time.sleep(2)

        if getattr(con, 'season_six_star_soul', False):
            self._execute_honor_season()

    def _in_honor_season(self) -> bool:
        """检查是否已进入斗技→赛年商店（优先左上角独有标志，兼容顶部累计货币图标）。"""
        return bool(self.appear(self.I_HONOR_SEASON_CHECK) or self.appear(self.I_HONOR_SEASON_CUM))

    def _enter_honor_season(self) -> bool:
        """展开斗技后点击赛年子标签，未找到时直接跳过防卡住。"""
        logger.hr('Enter honor season', 3)
        self.screenshot()
        if self._in_honor_season():
            return True
        if not self.appear(self.I_HONOR_SEASON_TAB):
            logger.info('Season honor tab not found, skip')
            return False
        interval_timer = Timer(1.2)
        for _ in range(4):
            self.screenshot()
            if self._in_honor_season():
                logger.info('Entered season honor shop')
                return True
            if not interval_timer.started() or interval_timer.reached():
                if self.appear_then_click(self.I_HONOR_SEASON_TAB, interval=1):
                    interval_timer.reset()
            time.sleep(0.3)
        self.screenshot()
        if self._in_honor_season():
            logger.info('Entered season honor shop')
            return True
        logger.warning('Enter season honor shop failed, skip')
        return False

    def _season_soul_buyable(self) -> bool:
        """命中六星御魂匣子并校验亮度，过滤买完 10 次后变暗售罄的货架图标。"""
        if not self.appear(self.I_HONOR_SEASON_SOUL):
            return False
        x, y, w, h = [int(v) for v in self.I_HONOR_SEASON_SOUL.roi_front]
        patch = self.device.image[y:y + h, x:x + w]
        if patch.size == 0 or float(patch.mean()) < 40.0:
            logger.info('Season six-star soul darkened/sold out, skip')
            return False
        return True

    def _find_honor_season_soul(self, max_swipes: int = 5) -> bool:
        """在赛年商店下滑寻找可购买的六星御魂匣子，滑到底即停。"""
        prev_shelf = None
        for swipe_idx in range(max_swipes + 1):
            self.screenshot()
            if self._season_soul_buyable():
                return True
            shelf = self.device.image[200:580, 150:1050]
            if prev_shelf is not None and shelf.shape == prev_shelf.shape:
                diff = float(np.abs(shelf.astype(np.int16) - prev_shelf.astype(np.int16)).mean())
                if diff < 2.0:
                    logger.info('Season honor shelf reached bottom without buyable six-star soul')
                    return False
            prev_shelf = shelf.copy()
            if swipe_idx < max_swipes and self.swipe(self.S_SP_DOWN, interval=2):
                time.sleep(2)
        logger.info('Season six-star soul not found after max swipes, skip')
        return False

    def _execute_honor_season(self) -> bool:
        """进入赛年商店购买一回六星御魂匣子；无论成功或跳过均安全返回衔接其余商店。"""
        if not self._enter_honor_season():
            return False
        if not self._find_honor_season_soul():
            return False
        return self._honor_season_six_star_soul()

    def _honor_season_six_star_soul(self) -> bool:
        """点开六星御魂匣子购买上限并单次购买，兼容确认弹窗与单/多御魂两类领奖页。"""
        logger.hr('Buy season six star soul', 3)
        # 顶部第 4 格是累计赛年荣誉，第 5 格才是当前可消费赛年荣誉
        if not self.mall_check_money(5, 1000):
            logger.warning('No enough season honor for six-star soul')
            return False
        opened = False
        for _ in range(5):
            self.screenshot()
            if self.appear(self.I_BUY_PLUS):
                opened = True
                break
            self.appear_then_click(self.I_HONOR_SEASON_SOUL, interval=1)
            time.sleep(0.3)
        if not opened:
            logger.warning('Open season six-star soul purchase dialog failed')
            return False

        # 先点击购买上限，再尝试购买（严格只买一回，防止赛年荣誉不够买满时死循环）
        self.appear_then_click(self.I_BUY_PLUS, interval=0.4)
        time.sleep(0.5)
        self.appear_then_click(self.I_BUY_PLUS, interval=0.4)

        wait_timer = Timer(10).start()
        grace_timer = Timer(1.8)
        buy_clicks = 0
        single_success = False
        while not wait_timer.reached():
            self.screenshot()
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                logger.info('Season honor confirm dialog clicked')
                grace_timer.reset()
                continue
            if self.appear(self.I_BUY_SUCCESS):
                single_success = True
                break
            if self.ui_reward_appear_click():
                time.sleep(0.5)
                reward_timer = Timer(8).start()
                while not reward_timer.reached():
                    self.screenshot()
                    if not self.appear(self.I_UI_REWARD, threshold=0.6):
                        break
                    self.ui_reward_appear_click()
                logger.info('Buy season six-star soul reward success (batch)')
                return True
            if self.appear(self.I_BUY_PLUS):
                if buy_clicks >= 2:
                    logger.warning('Season purchase confirm click limit reached')
                    return False
                if self.click(self.C_BUY_MORE, interval=2):
                    buy_clicks += 1
                    grace_timer.reset()
                continue
            if buy_clicks > 0 and grace_timer.reached():
                logger.warning('Season purchase dialog closed without reward')
                return False
            time.sleep(0.2)
        if single_success:
            self.ui_click_until_smt_disappear(random_click(), self.I_BUY_SUCCESS, interval=0.8)
            logger.info('Buy season six-star soul reward success (single)')
            return True
        logger.warning('Season six-star soul purchase timed out')
        return False

    def _honor_mystery_amulet(self, enable: bool=False):
        logger.hr('Buy mystery amulet', 3)
        if not enable:
            logger.info('Buy mystery amulet is disabled')
            return

        # 检查剩余数量
        remain_number = self._special_check_remain(self.I_HONOR_BLUE)
        if not isinstance(remain_number, int):
            logger.warning('Can not get remain number')
            return
        if remain_number == 0:
            logger.warning(f'No blue honor {remain_number}')
            return
        if not self.mall_check_money(4, 1500):
            logger.warning('No enough money')
            return
        self.buy_more(self.I_HONOR_BLUE)

    def _honor_black_daruma_scrap(self, enable: bool=False):
        logger.hr('Buy black daruma scrap', 3)
        if not enable:
            logger.info('Buy black daruma scrap is disabled')
            return

        # 检查剩余数量
        remain_number = self._special_check_remain(self.I_HONOR_BLACK)
        if not isinstance(remain_number, int):
            logger.warning('Can not get remain number')
            return
        if remain_number == 0:
            logger.warning(f'No black daruma scrap {remain_number}')
            return
        if not self.mall_check_money(4, 540):
            logger.warning('No enough money')
            return
        # 使用动态位置点击购买
        self.buy_more(self.I_HONOR_BLACK)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = Honor(c, d)

    t.execute_honor()

