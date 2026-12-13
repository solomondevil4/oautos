# This Python file uses the following encoding: utf-8
from datetime import datetime, time, timedelta
from time import sleep

from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_mall, page_summon
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.PrayerGift.assets import PrayerGiftAssets
from tasks.Restart.assets import RestartAssets
from tasks.ShikigamiAssembly.assets import ShikigamiAssemblyAssets
from tasks.ShikigamiAssembly.script_task import parse_countdown


class ScriptTask(GameUi, PrayerGiftAssets):
    """肝帝专属：按周期在新一期式神活动开始第 3 天自动完成祈愿福礼分享与领奖。"""

    def __init__(self, config, device):
        super().__init__(config, device)
        self.navigator.add_unknown_closer(
            GlobalGameAssets.I_UI_BACK_RED,
            RestartAssets.I_LOGIN_RED_CLOSE,
            GlobalGameAssets.I_UI_BACK_YELLOW,
        )

    def run(self):
        logger.hr('PrayerGift', level=0)
        cfg = self.config.prayer_gift.prayer_gift_config
        now = datetime.now().replace(microsecond=0)

        # 1. 先参考式神集结逻辑读取当前插画屋周期，避免同一周期重复跑
        illus_countdown = self._read_illustration_countdown(now)
        if illus_countdown is not None:
            illus_end_dt = illus_countdown[0]
            if cfg.handled_end_date == illus_end_dt.date().isoformat():
                next_dt = self._calc_next_cycle_third_day(illus_end_dt, now)
                logger.info(f'祈愿福礼：当前周期({cfg.handled_end_date})已处理，排期至下一期第3天 {next_dt}')
                self._return_to_courtyard()
                self.set_next_run(task='PrayerGift', finish=True, success=None, server=False, target=next_dt)
                raise TaskEnd('PrayerGift')

        # 2. 进入召唤 -> 召唤活动首次分享(如有) -> 召唤商店 -> 祈愿福礼
        entered, gift_end_dt = self._enter_prayer_gift()
        if not entered:
            if illus_countdown is not None:
                next_dt = self._calc_next_cycle_third_day(illus_countdown[0], now)
            else:
                next_dt = now + timedelta(hours=6)
            logger.warning(f'祈愿福礼：未进入祈愿福礼页面（当前可能未开期），排期至 {next_dt}')
            self._return_to_courtyard()
            self.set_next_run(task='PrayerGift', finish=True, success=None, server=False, target=next_dt)
            raise TaskEnd('PrayerGift')

        # 3. 领取免费铜铃礼包 + 依次领取第1/2/3天红点，直到4个红点都不存在
        self._claim_all_prayer_gifts()

        # 4. 记录本期截止日，排期到下一期式神活动开始第 3 天
        cycle_end_dt = gift_end_dt or (illus_countdown[0] if illus_countdown is not None else now + timedelta(days=7))
        cfg.handled_end_date = cycle_end_dt.date().isoformat()
        self.config.save()
        next_dt = self._calc_next_cycle_third_day(cycle_end_dt, now)
        logger.info(f'祈愿福礼：本期领奖完成，已记录截止日 {cfg.handled_end_date}，下次排期 {next_dt}')
        self._return_to_courtyard()
        self.set_next_run(task='PrayerGift', finish=True, success=None, server=False, target=next_dt)
        raise TaskEnd('PrayerGift')

    @staticmethod
    def _calc_next_cycle_third_day(end_dt: datetime, now: datetime) -> datetime:
        """新的一期式神活动开始第 3 天（上期结束日 + 3 天 10:00）。"""
        target = datetime.combine(end_dt.date() + timedelta(days=3), time(10, 0))
        if target <= now:
            return now + timedelta(days=3)
        return target

    def _ocr_contains(self, rule_ocr, *keywords: str) -> bool:
        text = str(rule_ocr.ocr(self.device.image, log=False) or '').replace(' ', '')
        if not text:
            return False
        if any(k in text for k in keywords):
            logger.info(f'OCR [{rule_ocr.name}] matched: {text}')
            return True
        return False

    def _read_illustration_countdown(self, now: datetime) -> tuple[datetime, bool, int] | None:
        """庭院 -> 商店 -> 插画屋，读取当前周期下架倒计时。"""
        self.goto_page(page_mall)
        sleep(0.8)

        enter_timer = Timer(15).start()
        while 1:
            self.screenshot()
            if self.appear(ShikigamiAssemblyAssets.I_ILLUSTRATION_TAG):
                break
            if self._ocr_contains(ShikigamiAssemblyAssets.O_ILLUSTRATION_HOUSE, '插画屋', '插画'):
                self.click(ShikigamiAssemblyAssets.O_ILLUSTRATION_HOUSE, interval=2.0)
            if enter_timer.reached():
                logger.warning('祈愿福礼：未能进入插画屋读取周期')
                return None
            sleep(0.4)

        sleep(0.6)
        read_timer = Timer(8).start()
        while 1:
            self.screenshot()
            text = ShikigamiAssemblyAssets.O_ILLUSTRATION_COUNTDOWN.ocr(self.device.image)
            parsed = parse_countdown(text, datetime.now().replace(microsecond=0))
            if parsed is not None:
                logger.info(f'祈愿福礼：读取插画屋倒计时 "{text}" -> {parsed[0]}')
                self._exit_illustration_house()
                return parsed
            if read_timer.reached():
                self._exit_illustration_house()
                return None
            sleep(0.4)

    def _exit_illustration_house(self):
        exit_timer = Timer(8).start()
        while 1:
            self.screenshot()
            if self.appear(GameUiAssets.I_CHECK_MAIN) or self.appear(GameUiAssets.I_CHECK_MALL):
                return
            if self.appear_then_click(ShikigamiAssemblyAssets.I_ILLUSTRATION_BACK, interval=1.5):
                sleep(0.6)
                continue
            if not self.appear(ShikigamiAssemblyAssets.I_ILLUSTRATION_TAG):
                return
            if exit_timer.reached():
                return

    def _handle_pool_selection(self):
        """最高优先级处理进入召唤时可能弹出的“选择卡池”三步弹窗：去选定 -> 确定 -> 确认。"""
        pool_timer = Timer(12).start()
        handled_any = False
        while 1:
            self.screenshot()
            if self._ocr_contains(self.O_POOL_POP_BTN, '去选定'):
                logger.info('祈愿福礼：检测到“去选定”弹窗，优先点击')
                self.click(self.O_POOL_POP_BTN, interval=1.2)
                handled_any = True
                sleep(0.8)
                continue
            if self._ocr_contains(self.O_POOL_POP_BTN, '确认'):
                logger.info('祈愿福礼：检测到“确认”弹窗，优先点击')
                self.click(self.O_POOL_POP_BTN, interval=1.2)
                handled_any = True
                sleep(0.8)
                continue
            if self._ocr_contains(self.O_POOL_TITLE, '选择卡池', '选择') and self._ocr_contains(self.O_POOL_CONFIRM_BTN, '确定'):
                logger.info('祈愿福礼：处于选择卡池界面，点击底部“确定”')
                self.click(self.O_POOL_CONFIRM_BTN, interval=1.2)
                handled_any = True
                sleep(0.8)
                continue
            if not handled_any:
                return
            if self._ocr_contains(self.O_SUMMON_ACTIVITY, '召唤活动') or self.appear(self.I_SUMMON_SHOP):
                logger.info('祈愿福礼：选卡池弹窗已处理完毕')
                return
            if pool_timer.reached():
                logger.warning('祈愿福礼：处理选择卡池超时，继续后续流程')
                return
            sleep(0.4)

    def _enter_prayer_gift(self) -> tuple[bool, datetime | None]:
        """从庭院进入召唤界面，处理首次分享后进入召唤商店 -> 祈愿福礼。"""
        self.goto_page(page_summon)
        sleep(1.0)

        # 最优先处理可能弹出的“选择卡池”三步弹窗
        self._handle_pool_selection()

        self.screenshot()
        if self._ocr_contains(self.O_PRAYER_GIFT_TITLE, '祈愿福礼'):
            return True, self._read_prayer_countdown()

        # 若未在“召唤活动”页，尝试点击普通召唤屋左侧活动标题进入召唤活动页（5秒兜底）
        if not self._ocr_contains(self.O_SUMMON_ACTIVITY, '召唤活动'):
            entry_timer = Timer(5).start()
            while 1:
                self.screenshot()
                if self._ocr_contains(self.O_SUMMON_ACTIVITY, '召唤活动'):
                    break
                if entry_timer.reached():
                    break
                self.click(self.C_SUMMON_ACTIVITY_ENTRY, interval=1.8)
                sleep(0.8)

        # 如果出现“召唤活动”，检查是否需要“首次获得分享”
        if self._ocr_contains(self.O_SUMMON_ACTIVITY, '召唤活动'):
            logger.info('祈愿福礼：检测到召唤活动页，检查首次获得分享')
            if self.appear(self.I_FIRST_SHARE_TAG):
                self._do_first_share()
            # 点左上角黄箭头退回召唤主界面
            self._click_yellow_back()

        # 点击召唤商店直到出现“祈愿福礼”
        shop_timer = Timer(5).start()
        while 1:
            self.screenshot()
            if self._ocr_contains(self.O_PRAYER_GIFT_TITLE, '祈愿福礼'):
                logger.info('祈愿福礼：已进入祈愿福礼页面')
                return True, self._read_prayer_countdown()
            if self.appear_then_click(self.I_SUMMON_SHOP, interval=1.8):
                sleep(0.8)
                continue
            if shop_timer.reached():
                return False, None
            sleep(0.4)

    def _do_first_share(self):
        """首次获得分享 -> 分享 -> 朋友圈 -> 点图1红X直到消失。"""
        logger.info('祈愿福礼：发现“首次获得分享”，开始分享流程')
        share_timer = Timer(12).start()
        while 1:
            self.screenshot()
            if self.appear_then_click(self.I_WECHAT_MOMENTS, interval=1.5):
                sleep(1.2)
                break
            if self.appear_then_click(self.I_SHARE_BTN, interval=1.5):
                sleep(0.8)
                continue
            if share_timer.reached():
                logger.warning('祈愿福礼：未找到分享/朋友圈按钮，跳过分享')
                return
            sleep(0.4)

        # 弹出图1全屏分享海报：点击右上角红X直到消失（回到召唤活动页）
        close_timer = Timer(15).start()
        while 1:
            self.screenshot()
            if self._ocr_contains(self.O_SUMMON_ACTIVITY, '召唤活动'):
                logger.info('祈愿福礼：分享海报红X已关闭，回到召唤活动页')
                return
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_RED, interval=1.2):
                sleep(0.6)
                continue
            if self.appear_then_click(RestartAssets.I_LOGIN_RED_CLOSE, interval=1.2):
                sleep(0.6)
                continue
            self.click(self.C_SHARE_CLOSE_FALLBACK, interval=1.5)
            if close_timer.reached():
                logger.warning('祈愿福礼：关闭分享红X超时')
                return
            sleep(0.5)

    def _click_yellow_back(self):
        back_timer = Timer(8).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_SUMMON_SHOP):
                return
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1.2):
                sleep(0.8)
                continue
            if back_timer.reached():
                return
            sleep(0.4)

    def _read_prayer_countdown(self) -> datetime | None:
        text = self.O_PRAYER_GIFT_COUNTDOWN.ocr(self.device.image)
        parsed = parse_countdown(text, datetime.now().replace(microsecond=0))
        if parsed is not None:
            logger.info(f'祈愿福礼：左侧倒计时 "{text}" -> 预计结束 {parsed[0]}')
            return parsed[0]
        return None

    def _dismiss_reward_popup(self):
        """出现图2（购买成功/获得奖励）就点击旁边安全区域直到回到祈愿福礼页。"""
        pop_timer = Timer(8).start()
        while 1:
            self.screenshot()
            has_popup = (
                self._ocr_contains(self.O_BUY_SUCCESS, '购买成功', '获得奖励')
                or self.appear(GlobalGameAssets.I_UI_REWARD, threshold=0.6)
            )
            if has_popup:
                self.click(self.C_SAFE_SIDE_CLICK, interval=0.8)
                sleep(0.6)
                continue
            if self._ocr_contains(self.O_PRAYER_GIFT_TITLE, '祈愿福礼'):
                return
            if pop_timer.reached():
                return
            self.click(self.C_SAFE_SIDE_CLICK, interval=1.0)
            sleep(0.4)

    def _claim_all_prayer_gifts(self):
        """领下方红点+免费按钮，再依次领上方红点1/2/3，直到4个红点都不存在。"""
        round_timer = Timer(45).start()
        dot_targets = [
            (1, self.I_TOP_DOT_1, self.C_DAY_1),
            (2, self.I_TOP_DOT_2, self.C_DAY_2),
            (3, self.I_TOP_DOT_3, self.C_DAY_3),
        ]
        fail_counts = {1: 0, 2: 0, 3: 0}
        while 1:
            self.screenshot()
            acted = False

            # 1. 下方红点 -> 点免费 -> 关购买成功弹窗
            if self.appear_then_click(self.I_BOTTOM_DOT, interval=1.0):
                logger.info('祈愿福礼：点击下方红点')
                sleep(0.6)
                free_timer = Timer(5).start()
                while not free_timer.reached():
                    self.screenshot()
                    if self.appear_then_click(self.I_FREE_BTN, interval=1.0):
                        logger.info('祈愿福礼：点击免费按钮')
                        sleep(0.8)
                        self._dismiss_reward_popup()
                        break
                    sleep(0.3)
                acted = True
            elif self.appear_then_click(self.I_FREE_BTN, interval=1.0):
                logger.info('祈愿福礼：直接点击免费按钮')
                sleep(0.8)
                self._dismiss_reward_popup()
                acted = True

            # 2. 依次按顺序识别上方红点 1、2、3，命中后点击对应礼物图标正中心
            for idx, dot_asset, click_target in dot_targets:
                if fail_counts[idx] >= 3:
                    continue
                self.screenshot()
                if self.appear(dot_asset):
                    self.click(click_target, interval=1.0)
                    logger.info(f'祈愿福礼：检测到上方红点{idx}，点击第{idx}天图标中心')
                    sleep(0.8)
                    self._dismiss_reward_popup()
                    self.screenshot()
                    if self.appear(dot_asset):
                        fail_counts[idx] += 1
                    else:
                        fail_counts[idx] = 0
                    acted = True

            if not acted:
                # 二次确认4个红点都不存在（或已达单点重试上限）
                sleep(0.5)
                self.screenshot()
                still_has_dot = any([
                    self.appear(self.I_BOTTOM_DOT),
                    self.appear(self.I_TOP_DOT_1) and fail_counts[1] < 3,
                    self.appear(self.I_TOP_DOT_2) and fail_counts[2] < 3,
                    self.appear(self.I_TOP_DOT_3) and fail_counts[3] < 3,
                ])
                if not still_has_dot:
                    logger.info('祈愿福礼：4个红点均已不存在，领取完毕')
                    return

            if round_timer.reached():
                logger.warning('祈愿福礼：领奖循环超时退出')
                return
            sleep(0.4)

    def _return_to_courtyard(self):
        self.goto_page(page_main)
