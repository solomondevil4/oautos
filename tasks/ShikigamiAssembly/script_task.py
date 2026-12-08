# This Python file uses the following encoding: utf-8
import re
import unicodedata
from datetime import datetime, time, timedelta
from time import monotonic, sleep

from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger
from tasks.GameUi.action import conditional_action
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_mall, page_summon
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.Restart.assets import RestartAssets
from tasks.ShikigamiAssembly.assets import ShikigamiAssemblyAssets


def parse_countdown(text: str, now: datetime) -> tuple[datetime, bool, int] | None:
    """解析插画屋倒计时文本，返回 (下架时刻, 是否含时/分精度, 剩余整天数)。"""
    normalized = unicodedata.normalize('NFKC', str(text))
    normalized = normalized.replace('小时', '时').replace('分钟', '分').replace(' ', '')
    match = re.search(
        r'(?:(?P<d>\d+)天(?:(?P<h1>\d+)时)?(?:(?P<m1>\d+)分)?'
        r'|(?P<h2>\d+)时(?:(?P<m2>\d+)分)?'
        r'|(?P<m3>\d+)分)',
        normalized,
    )
    if not match:
        return None
    days = int(match.group('d') or 0)
    hours = int(match.group('h1') or match.group('h2') or 0)
    minutes = int(match.group('m1') or match.group('m2') or match.group('m3') or 0)
    has_subday = any(match.group(k) for k in ('h1', 'h2', 'm1', 'm2', 'm3'))
    return now + timedelta(days=days, hours=hours, minutes=minutes), has_subday, days


class ScriptTask(GameUi, ShikigamiAssemblyAssets):
    """肝帝专属：根据插画屋倒计时在换期前 1 天自动完成召唤内式神集结挑战。"""

    def __init__(self, config, device):
        super().__init__(config, device)
        self.navigator.add_unknown_closer(
            GlobalGameAssets.I_UI_BACK_RED,
            RestartAssets.I_LOGIN_RED_CLOSE,
            conditional_action(self.I_ILLUSTRATION_TAG, self.I_ILLUSTRATION_BACK),
            GlobalGameAssets.I_UI_BACK_YELLOW,
        )

    def run(self):
        logger.hr('ShikigamiAssembly', level=0)
        cfg = self.config.shikigami_assembly.shikigami_assembly_config
        now = datetime.now().replace(microsecond=0)

        countdown = self._read_illustration_countdown(now)
        if countdown is None:
            logger.warning('式神集结：未读取到插画屋倒计时，6 小时后重试')
            self._return_to_courtyard()
            self.set_next_run(
                task='ShikigamiAssembly',
                finish=True,
                success=None,
                server=False,
                target=now + timedelta(hours=6),
            )
            raise TaskEnd('ShikigamiAssembly')

        end_dt, has_subday, days = countdown
        should_run, target_dt = self._plan_schedule(
            now=now,
            end_dt=end_dt,
            has_subday=has_subday,
            days=days,
            handled_end_date=cfg.handled_end_date,
        )
        if not should_run:
            logger.info(f'式神集结：预计下架 {end_dt}，下次检查/执行排期至 {target_dt}')
            self._return_to_courtyard()
            self.set_next_run(
                task='ShikigamiAssembly',
                finish=True,
                success=None,
                server=False,
                target=target_dt,
            )
            raise TaskEnd('ShikigamiAssembly')

        if self._enter_assembly_from_summon():
            self._run_assembly_battles()

        cfg.handled_end_date = end_dt.date().isoformat()
        self.config.save()
        self._return_to_courtyard()
        self.set_next_run(
            task='ShikigamiAssembly',
            finish=True,
            success=None,
            server=False,
            target=target_dt,
        )
        raise TaskEnd('ShikigamiAssembly')

    @staticmethod
    def _plan_schedule(
        now: datetime,
        end_dt: datetime,
        has_subday: bool,
        days: int,
        handled_end_date: str,
    ) -> tuple[bool, datetime]:
        """计算是否立即执行，以及下一次唤醒时刻。"""
        end_date = end_dt.date()
        pre_day = end_date - timedelta(days=1)
        next_cycle_probe = max(
            end_dt + timedelta(hours=3),
            datetime.combine(end_date, time(10, 0)),
            now + timedelta(hours=4),
        )

        if handled_end_date == end_date.isoformat():
            return False, next_cycle_probe

        if not has_subday and days >= 2 and now.date() < end_date - timedelta(days=2):
            return False, datetime.combine(end_date - timedelta(days=2), time(10, 0))

        if now.date() < pre_day:
            return False, datetime.combine(pre_day, time(10, 0))

        return True, next_cycle_probe

    def _single_ocr_contains(self, rule_ocr, *keywords: str) -> bool:
        """单行 OCR 子串判断，避免精确等于受标点/空格干扰。"""
        text = str(rule_ocr.ocr(self.device.image, log=False) or '').replace(' ', '')
        if not text:
            return False
        if any(k in text for k in keywords):
            logger.info(f'OCR [{rule_ocr.name}] matched: {text}')
            return True
        return False

    def _find_full_ocr_match(self, rule_ocr, keyword: str) -> bool:
        """全区 OCR 仅按整段子串命中，定位并写入 area，不退化为单字匹配。"""
        boxed = rule_ocr.detect_and_ocr(self.device.image, logDisplay=False) or []
        roi_x, roi_y = rule_ocr.roi[0], rule_ocr.roi[1]
        for item in boxed:
            text = str(getattr(item, 'ocr_text', '') or '').replace(' ', '')
            if keyword not in text:
                continue
            box = item.box
            x = int(box[0, 0]) + roi_x
            y = int(box[0, 1]) + roi_y
            w = max(1, int(box[1, 0] - box[0, 0]))
            h = max(1, int(box[2, 1] - box[0, 1]))
            rule_ocr.area = (x, y, w, h)
            logger.info(f'OCR [{rule_ocr.name}] matched "{text}" at {rule_ocr.area}')
            return True
        return False

    def _read_illustration_countdown(self, now: datetime) -> tuple[datetime, bool, int] | None:
        """庭院 -> 商店 -> 插画屋，确认进入后读取倒计时。"""
        self.goto_page(page_mall)
        sleep(0.8)

        enter_timer = Timer(20).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_ILLUSTRATION_TAG):
                break
            if self._single_ocr_contains(self.O_ILLUSTRATION_HOUSE, '插画屋', '插画'):
                self.click(self.O_ILLUSTRATION_HOUSE, interval=2.0)
            if enter_timer.reached():
                logger.warning('式神集结：未进入插画屋')
                return None
            sleep(0.4)

        sleep(0.8)
        read_timer = Timer(10).start()
        while 1:
            self.screenshot()
            text = self.O_ILLUSTRATION_COUNTDOWN.ocr(self.device.image)
            parsed = parse_countdown(text, datetime.now().replace(microsecond=0))
            if parsed is not None:
                logger.info(f'式神集结：读取倒计时 "{text}" -> 预计下架 {parsed[0]}')
                self._exit_illustration_house()
                return parsed
            if read_timer.reached():
                logger.warning('式神集结：插画屋倒计时解析超时')
                self._exit_illustration_house()
                return None
            sleep(0.5)

    def _exit_illustration_house(self):
        """从插画屋点左上角蓝色返回键退回商店或庭院。"""
        exit_timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self.appear(GameUiAssets.I_CHECK_MAIN) or self.appear(GameUiAssets.I_CHECK_MALL):
                return
            if self.appear_then_click(self.I_ILLUSTRATION_BACK, interval=1.5):
                sleep(0.8)
                continue
            if not self.appear(self.I_ILLUSTRATION_TAG):
                return
            if exit_timer.reached():
                return
            sleep(0.4)

    def _enter_assembly_from_summon(self) -> bool:
        """回到庭院进召唤页，检测摆动 2 张蓝票并走完进入引导与“稍后再议”。"""
        self.goto_page(page_main)
        self.goto_page(page_summon)
        sleep(1.2)

        ticket_timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_SUMMON_TWO_TICKETS):
                logger.info('式神集结：召唤界面识别到 2 张蓝票标识')
                break
            if ticket_timer.reached():
                logger.info('式神集结：召唤界面未出现 2 张蓝票标识，跳过本次任务')
                return False
            sleep(0.35)

        daruma_timer = Timer(15).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_BOTTOM_TWO_TICKETS) or self.appear(self.I_BOTTOM_ASSEMBLY_DARUMA):
                break
            if not self.appear(GameUiAssets.I_CHECK_SUMMON) and not self.appear(self.I_ASSEMBLY_DARUMA):
                break
            self.appear_then_click(self.I_ASSEMBLY_DARUMA, interval=1.8)
            if daruma_timer.reached():
                logger.warning('式神集结：点击集结达摩后未能进入集结页面')
                return False
            sleep(0.4)

        sleep(1.5)
        guide_timer = Timer(25).start()
        seen_defer = False
        absent_defer = 0
        guide_clicks = 0
        while 1:
            self.screenshot()
            if self._find_full_ocr_match(self.O_DEFER_LATER, '稍后再议'):
                seen_defer = True
                absent_defer = 0
                self.click(self.O_DEFER_LATER, interval=1.5)
                sleep(0.6)
                continue
            if seen_defer:
                absent_defer += 1
                if absent_defer >= 2:
                    logger.info('式神集结：已点掉“稍后再议”')
                    sleep(1.0)
                    return True
                sleep(0.4)
                continue
            if guide_clicks >= 2 and (
                self.appear(self.I_BOTTOM_TWO_TICKETS) or self.appear(self.I_BOTTOM_ASSEMBLY_DARUMA)
            ):
                sleep(0.8)
                return True
            if self.click(self.C_ASSEMBLY_GUIDE_CLICK, interval=1.8):
                guide_clicks += 1
            if guide_timer.reached():
                logger.warning('式神集结：引导点击后未等来稍后再议或集结按钮')
                return False
            sleep(0.4)

    def _run_assembly_battles(self):
        """只要右下角出现 2 张蓝票就点击集结达摩挑战，直到该标识消失。"""
        for round_idx in range(1, 11):
            check_timer = Timer(6).start()
            has_ticket = False
            while 1:
                self.screenshot()
                if self.appear(self.I_BOTTOM_TWO_TICKETS):
                    has_ticket = True
                    break
                if check_timer.reached():
                    break
                sleep(0.4)

            if not has_ticket:
                logger.info('式神集结：右下角未出现 2 张蓝票标识，结束挑战循环')
                return

            logger.info(f'式神集结：开始第 {round_idx} 轮挑战')
            start_timer = Timer(15).start()
            entered = False
            while 1:
                self.screenshot()
                if not self.appear(self.I_BOTTOM_ASSEMBLY_DARUMA):
                    entered = True
                    break
                self.appear_then_click(self.I_BOTTOM_ASSEMBLY_DARUMA, interval=1.8)
                if start_timer.reached():
                    break
                sleep(0.4)

            if not entered:
                logger.warning(f'式神集结：第 {round_idx} 轮点击右下角集结达摩超时')
                return

            self._wait_single_battle_finish(round_idx)
            self._wait_trial_battle_ready(round_idx)
            sleep(1.0)

    def _wait_trial_battle_ready(self, round_idx: int):
        """点完魂后若停在剧情/过渡页面，持续点击引导区直到出现「试炼战斗」或完成弹窗。"""
        ready_timer = Timer(25).start()
        while 1:
            self.screenshot()
            if self._single_ocr_contains(self.O_TRIAL_BATTLE, '试炼战斗', '试炼'):
                logger.info(f'式神集结：第 {round_idx} 轮后已回到试炼战斗界面')
                return
            if self.appear(GlobalGameAssets.I_UI_BACK_RED) or self.appear(RestartAssets.I_LOGIN_RED_CLOSE):
                logger.info(f'式神集结：第 {round_idx} 轮后检测到红 X 完成弹窗')
                return
            if self._find_full_ocr_match(self.O_DEFER_LATER, '稍后再议'):
                self.click(self.O_DEFER_LATER, interval=1.5)
                sleep(0.5)
                continue
            self.click(self.C_ASSEMBLY_GUIDE_CLICK, interval=1.5)
            if ready_timer.reached():
                logger.warning(f'式神集结：第 {round_idx} 轮后未等来试炼战斗标识')
                return
            sleep(0.4)

    def _wait_single_battle_finish(self, round_idx: int):
        """单轮最长等待 3 分钟，点击任意/屏幕继续/胜利，直到出现并点掉魂图标。"""
        battle_timer = Timer(180).start()
        victory_seen_at = None
        while 1:
            self.device.stuck_record_clear()
            self.screenshot()
            if self.appear(self.I_BATTLE_SOUL_REWARD):
                logger.info(f'式神集结：第 {round_idx} 轮出现魂结算图标，点击收尾')
                self.appear_then_click(self.I_BATTLE_SOUL_REWARD, interval=1.2)
                soul_timer = Timer(8).start()
                while 1:
                    sleep(0.6)
                    self.screenshot()
                    if not self.appear(self.I_BATTLE_SOUL_REWARD):
                        return
                    self.appear_then_click(self.I_BATTLE_SOUL_REWARD, interval=1.2)
                    if soul_timer.reached():
                        return
            if self.appear(self.I_BATTLE_VICTORY):
                victory_seen_at = monotonic()
                self.appear_then_click(self.I_BATTLE_VICTORY, interval=1.2)
            elif self._single_ocr_contains(self.O_CLICK_ANYWHERE_CONTINUE, '任意位置', '点击任意'):
                if victory_seen_at is not None:
                    victory_seen_at = monotonic()
                self.click(self.O_CLICK_ANYWHERE_CONTINUE, interval=1.2)
            elif self._single_ocr_contains(self.O_CLICK_SCREEN_CONTINUE, '屏幕继续', '点击屏幕'):
                if victory_seen_at is not None:
                    victory_seen_at = monotonic()
                self.click(self.O_CLICK_SCREEN_CONTINUE, interval=1.2)
            elif victory_seen_at is not None and monotonic() - victory_seen_at >= 5:
                if self._single_ocr_contains(self.O_TRIAL_BATTLE, '试炼战斗', '试炼'):
                    return
                if self.appear(GlobalGameAssets.I_UI_BACK_RED) or self.appear(RestartAssets.I_LOGIN_RED_CLOSE):
                    return
                self.click(self.C_ASSEMBLY_GUIDE_CLICK, interval=1.5)
            if battle_timer.reached():
                logger.warning(f'式神集结：第 {round_idx} 轮 3 分钟内未等到魂结算，结束本轮')
                return
            sleep(0.4)

    def _return_to_courtyard(self):
        """返回庭院，途经结束弹窗红 X 时优先关闭，并避开退场半透明残影与转场误触。"""
        close_timer = Timer(15).start()
        guide_guard_timer = Timer(2.2).start()
        main_stable = 0
        while 1:
            self.screenshot()
            if self.appear(GameUiAssets.I_CHECK_SUMMON) or self.appear(GameUiAssets.I_CHECK_MALL):
                break
            if self.appear(GameUiAssets.I_CHECK_MAIN):
                main_stable += 1
                if main_stable >= 2:
                    break
                sleep(0.5)
                continue
            main_stable = 0
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_RED, interval=1.2):
                guide_guard_timer.reset()
                sleep(0.8)
                continue
            if self.appear_then_click(RestartAssets.I_LOGIN_RED_CLOSE, interval=1.2):
                guide_guard_timer.reset()
                sleep(0.8)
                continue
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1.5):
                guide_guard_timer.reset()
                sleep(1.2)
                continue
            if guide_guard_timer.reached():
                self.click(self.C_ASSEMBLY_GUIDE_CLICK, interval=2.0)
            if close_timer.reached():
                break
            sleep(0.4)
        self.goto_page(page_main)
