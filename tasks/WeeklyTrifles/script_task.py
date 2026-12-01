# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import os
import re
import time
from time import sleep

import cv2
import numpy as np

from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer

from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import (
    page_main,
    page_mall,
    page_area_boss,
    page_secret_zones,
    page_summon,
    page_guild,
    page_touch_fish,
    random_click,
)
from tasks.WeeklyTrifles.assets import WeeklyTriflesAssets
from tasks.WeeklyTrifles.page import page_shikigami_share


class ScriptTask(GameUi, WeeklyTriflesAssets):

    def run(self):
        con = self.config.weekly_trifles.trifles
        if con.share_collect:
            self._share_collect()
        if con.share_area_boss:
            self._share_area_boss()
        if con.share_secret:
            self._share_secret()
        if con.save_touch_fish:
            self._save_touch_fish()
        if con.fuqi_lucky_bag:
            self._fuqi_lucky_bag()
        if con.broken_amulet:
            self._broken_amulet(con.broken_amulet)

        self.set_next_run(task='WeeklyTrifles', success=True, finish=True)
        raise TaskEnd('WeeklyTrifles')

    def click_share(self, wechat) -> bool:
        """
        点击分享
        :param wechat:
        :return:
        """
        # 点击分享
        # self.ui_click(wechat, self.I_WT_QR_CODE)
        while 1:
            self.screenshot()
            if self.appear(self.I_WT_QR_CODE):
                break
            if self.appear_then_click(wechat, interval=2.5):
                continue
        logger.info('Click share')
        get_timer = Timer(7)
        get_timer.start()
        while 1:
            self.screenshot()
            if self.ui_reward_appear_click():
                logger.info('Get reward')
                return True
            if self.appear_then_click(
                self.I_WT_QR_CODE, self.C_WT_WECHAT, interval=4.8
            ):
                continue
            if get_timer.reached():
                logger.warning('Share timeout. The reward may have been obtained')
                return False

    def _save_touch_fish(self):
        """
        惠比寿的摸鱼行动
        :return:
        """
        logger.hr('Touch fish start')
        self.goto_page(page_guild)
        # 防止入口被折叠
        while 1:
            self.screenshot()
            if self.appear_then_click(self.I_WT_OPEN_FOLD_WINDOW, interval=1):
                continue
            if self.appear(self.I_WT_FOLD_WINDOW, interval=1) and self.appear(
                self.I_GUILD_GOTO_TF, interval=1
            ):
                break
            if not self.appear(self.I_GUILD_GOTO_TF, interval=1):
                self.swipe(self.S_SWIP_FOLD_DOWN, interval=1)
                continue
        # 保存次数，后续做了也会邮件返还福运御守
        self.goto_page(page_touch_fish)
        self.ui_click_until_smt_disappear(
            random_click(ltrb=(True, False, False, False)), self.I_WT_LAST_SAVE
        )
        sleep(0.5)  # 等待动画
        if self.appear(self.I_WT_SAVE_ALL):
            cu_tickts, _, _ = self.O_WT_LUCKY_TICKETS.ocr(self.device.image)
            logger.info(f"当前的福运御守数量：{cu_tickts}")
            cost_tickts = self.O_WT_SAVE_COST.ocr(self.device.image)
            logger.info(f"全部存储需要花费的福运御守数量：{cost_tickts}")
            not_save_flag = True
            get_timer = Timer(7)
            get_timer.start()
            while 1:
                self.screenshot()
                if self.appear_then_click(self.I_WT_HAPPY_GET, interval=1):
                    continue
                if cu_tickts >= cost_tickts and not_save_flag:
                    self.appear_then_click(self.I_WT_SAVE_ALL, interval=1)
                    not_save_flag = False
                    continue
                if self.appear_then_click(self.I_WT_TF_CONFIRM, interval=1):
                    continue
                if self.appear(self.I_WT_TF_SAVE_SUCCESS) and not self.appear(
                    self.I_WT_SAVE_ALL
                ):
                    logger.info('Touch fish save success')
                    break
                if cu_tickts < cost_tickts and not_save_flag:
                    logger.warning('Touch fish tickts not enough, exit!')
                    break
                if get_timer.reached():
                    logger.warning('Touch fish timeout, exit!')
                    break
        logger.hr('Touch fish finished')
        self.goto_page(page_main)

    def _share_collect(self):
        """
        图鉴分享
        :return:
        """
        logger.hr('Share collect')
        self.goto_page(page_shikigami_share)
        # 点击分享
        appeared = self.ui_click_until_appear_or_timeout(
            self.I_WT_COLLECT_WECHAT, self.I_WT_COLLECT_QR_CODE, 1.2, 5
        )
        if not appeared:
            logger.info('Not appear qr code, maybe already shared, skip')
            self.goto_page(page_main)
            return
        logger.info('Click share')
        get_timer = Timer(3)
        get_timer.start()
        while 1:
            self.screenshot()

            if self.ui_reward_appear_click():
                logger.info('Get reward')
                break

            if self.appear_then_click(
                self.I_WT_COLLECT_QR_CODE, self.C_WT_WECHAT, interval=0.8
            ):
                continue
            if get_timer.reached():
                logger.warning('Share timeout. The reward may have been obtained')
                break
        self.goto_page(page_main)

    def _share_area_boss(self):
        """
        地鬼分享
        :return:
        """
        logger.hr('Share area boss')
        self.goto_page(page_area_boss)

        # 一路进去
        obtained = False
        while 1:
            self.screenshot()
            if self.appear(self.I_WT_AB_WECHAT):
                break
            if self.appear(self.I_WT_NO_DAY):
                obtained = True
                break
            if self.click(self.C_WT_AB_CLICK, interval=1):
                continue
            if self.appear_then_click(self.I_WT_DAY_BATTLE, interval=2):
                continue
            if self.appear_then_click(self.I_WT_SHARE_AB, interval=1):
                continue
        # 再次检查一次这周有没有领取
        time.sleep(1)
        self.screenshot()
        if not self.appear(self.I_WT_AB_JADE):
            logger.warning('This week has been obtained')
            obtained = True
        if not obtained:
            # 点击分享
            self.click_share(self.I_WT_AB_WECHAT)
        self.goto_page(page_main)

    def _share_secret(self):
        """
        秘闻分享
        :return:
        """
        logger.hr('Share secret')
        self.goto_page(page_secret_zones)
        # 一路进去
        valid = False
        while 1:
            self.screenshot()
            if self.appear(self.I_WT_SE_WECHAT):
                self.wait_until_stable(self.I_WT_SE_WECHAT, skip_first_screenshot=True)
                break
            if self.appear_then_click(self.I_WT_ENTER_SE, interval=1):
                continue
            if self.appear_then_click(self.I_WT_SE_SHARE, interval=5):
                valid = True
                continue
            if self.appear(self.I_WT_SE_RANK) and (not valid):
                # 如果出现排名但是没有出现分享，那就是还没打，退出
                self.wait_until_stable(self.I_WT_SE_SHARE, skip_first_screenshot=True)
                if self.appear(self.I_WT_SE_SHARE):
                    continue
                logger.warning('This week has not been obtained')
                self.goto_page(page_main)
                return
        logger.info('Enter secret')
        # 判断是否已经领取
        self.screenshot()
        obtained = False
        if not self.appear(self.I_WT_SE_JADE):
            obtained = True
            logger.warning('This week has been obtained')
        # 点击分享
        if not obtained:
            self.click_share(self.I_WT_SE_WECHAT)
        # 返回
        self.goto_page(page_main)

    def _broken_amulet(self, dest_num: int):
        """

        :param dest_num:
        :return:
        """

        def exit_amulet():
            while True:
                self.screenshot()
                if self.appear(self.I_BM_ENTER, interval=0.6):
                    break
                if self.appear_then_click(self.I_BM_CONFIRM, interval=1):
                    continue
                self.click(random_click(ltrb=(False, False, True, False)), interval=1.5)
            logger.info('Exit broken amulet')

        logger.hr('Broken amulet')
        self.goto_page(page_summon)
        self.screenshot()
        real_num = self.O_BA_AMOUNT_1.ocr(self.device.image)
        if real_num <= 0:
            logger.warning('No broken amulet')
            return
        logger.info(f'Broken amulet: {real_num}')
        count = 0
        self.wait_until_appear(self.I_BM_ENTER)
        logger.info('Enter broken amulet')
        while count < dest_num:
            self.screenshot()
            real_num = self.O_BA_AMOUNT_1.ocr(self.device.image)
            if real_num <= 0:
                exit_amulet()
                return
            if self.appear_then_click(
                self.I_BM_ENTER, interval=1
            ) or self.appear_then_click(self.I_BM_AGAIN, interval=1):
                sleep(0.4)  # 等待动画开始
                timeout_timer = Timer(5).start()
                # 随机点击直到再次召唤出现或者超时
                while not timeout_timer.reached():
                    if not self.click(random_click(), interval=0.8):
                        self.device.click_record_clear()
                        continue
                    self.screenshot()
                    if self.appear(self.I_BM_AGAIN, interval=0.8):
                        break
                else:
                    logger.warning(
                        f'Wait for again timeout:Count[{count}], Remain[{real_num}]'
                    )
                    exit_amulet()
                    return
            else:
                # 既没有出现召唤破碎符咒也没有出现再次召唤, 则退出(一般不会出现这种情况, 只是为了异常处理)
                exit_amulet()
                return
            x_10, _, _, _ = self.O_BA_TIMES.ocr(self.device.image, '10次')
            x_50, _, _, _ = self.O_BA_TIMES.ocr(self.device.image, '50次')
            self.I_BMT_CHECK.match(
                self.device.image, frame_id=self.device.image_frame_id
            )
            x_check, y_check, width_check, height_check = self.I_BMT_CHECK.roi_front
            selected_10 = min(abs(x_10 - x_check), abs(x_50 - x_check)) == abs(
                x_10 - x_check
            )
            logger.info(f'Current selected {"10" if selected_10 else "50"} amulet')
            count += 10 if selected_10 else 50
            logger.info(f'Broken amulet:Count[{count}], Remain[{real_num}]')
            # 一次50票不超过限制且当前选择的是10票则切换50票
            if count + 50 < dest_num and selected_10:
                logger.hr('Switch to 50 amulet')
                self.device.click(
                    x=x_50 - width_check // 2,
                    y=y_check + height_check // 2,
                    control_name='Click_50',
                )
                self.device.click_record_clear()
            # 一次50票会超过限制且当前选择的是50票则切换10票
            if count + 50 >= dest_num and not selected_10:
                logger.hr('Switch to 10 amulet')
                self.device.click(
                    x=x_10 - width_check // 2,
                    y=y_check + height_check // 2,
                    control_name='Click_10',
                )
                self.device.click_record_clear()
        # 正常结束且还有票, 则执行一次退出
        exit_amulet()

    # ------------------------------------------------------------------ 福气赏
    # 实测（2026-11-30，16512）：
    #   ① 商店街景上那个写着「福」字、带呼吸光晕的红达摩，点一下直接进福气赏，
    #      没有二次确认。GameUi 的 I_CHECK_MALL 就是它的一小块（实测 0.98），
    #      但这个素材只在街景那一屏命中 —— 进了福气赏/商店子页掉到 0.32，
    #      所以它只能证明「在街景」，判断「到了福气赏」必须用横幅 OCR。
    #   ② 福气赏页右侧竖排两个页签：召唤(1224,192) / 商店(1224.5,291)。
    #   ③ 商店商品每次刷新都会换列（前一天在第 1 列，次日跑到第 2 列），
    #      必须按标题 OCR 定位；标题框中心 → 价格条中心偏移实测稳定在 (17,171)。
    #   ④ 礼券不足时点「召唤十次」会弹购买窗；右侧面板显示「限购10次(10/10)」
    #      就是这周已经买满，此时点购买毫无反应，也不会弹任何提示 ——
    #      只能靠「有没有弹获得奖励」反推成败。
    FQ_DARUMA_KEYWORD = '契约书'  # 「契约书·御行达摩」独有；「御行达摩(碎片)」不含这三个字
    FQ_DARUMA_PRICE = 120  # 标价固定 120，不读价，直接拿余额比
    FQ_TITLE_DX = 17  # 标题框中心 → 价格条中心
    FQ_TITLE_DY = 171

    # 底部 6 档累计奖励：判「哪一档亮着可领」用金色像素计数，不用模板匹配。
    # 亮档的头像外圈是一整圈明亮金色粗圆环，暗档只有一圈灰褐细边。
    # 实测 13 帧（跨 16512 / 16480 / 16416 三台模拟器）：
    #   亮档金色像素 162~177，暗档 2~10，取 60 作阈值，上下都有 2.7 倍以上余量。
    # 为什么不用 png：从亮档圆环切 10×10 弧段做模板，同一档换一帧就从 1.000 掉到 0.719
    # （光晕有呼吸动画，小框容差只有 ±1px），暗档 0.567，余量只剩 0.13 —— 太脆，所以没入库。
    FQ_TIER_XS = (514, 592, 671, 749, 828, 907)  # 6 档头像中心 x（1280×720 实测）
    FQ_TIER_Y0 = 630  # 档位纵向范围（头像 + 圆环）
    FQ_TIER_Y1 = 695
    FQ_TIER_HALF_W = 26  # 每档取样半宽，刚好覆盖一个圆环
    FQ_LIT_GOLD_MIN = 60  # 金色像素下限；亮 162+ / 暗 <=10

    # 开盒结算阶段的处理预算（秒）。实测「获得第 N 款点触效果」全屏页播完要 13~20s，
    # 期间点红叉完全没反应（12-01 02:12 连点 6 次画面逐像素相同），
    # 之后才弹「您已拥有…转换为N个勾玉」。给 40s 留够余量，超时只记日志不抛异常。
    FQ_SETTLE_TIMEOUT = 40

    # 滑动开盒后等「获得奖励」面板的时间（秒）。
    # 这是 12-01 02:11 那轮没推成邮件的直接原因：原来只等 4s，而「获得第 N 款点触效果」
    # 全屏页播完要 13~20s，奖励面板是在它之后才弹的 —— 4s 早已超时，结算循环又按
    # 轮次（6 轮 ×1s ≈ 6s）烧完退出、顺手把推送窗口关了，面板出现时已经没人管它。
    # 12-01 03:53（一键协战 2 号「过苹事宜」）实测点触页播了 27s，25s 卡在边界上：
    # 主等待先超时、由结算循环多点一次红叉才命中，虽然推送没漏，但日志是 WARNING 会误判成失败。
    # 所以提到 32s，让主路径自己覆盖；真超时也不再报警（结算循环还会接着等，见下）。
    # 12-01 04:xx 扫 38 个号再复盘：7 次超时**全是抽到点触效果 / 皮肤 / 染色**，展示页
    # 从滑动后 ~5s 出现、一直挡到 33~35s（抓帧 04:32:16→04:32:47 同一帧红叉 0.965，
    # 04:32:51 才变成奖励面板），所以 32s 就是差那一口气。提到 40s，让这些轮次自己命中，
    # 不再靠结算循环兜底（那会让日志出现「没等到」的假警报，也多吃一层 40s 结算预算）。
    FQ_REWARD_WAIT = 40

    # 等奖励面板期间，按什么节奏去点「挡住面板的全屏展示页」右上角红叉。
    # 12-01 04:xx 扫 38 个号复盘出真正的大头：15 次开盒里有 7 次（47%）主等待白等满 32s，
    # 全是抽到「点触效果 / 皮肤 / 染色」时游戏先播一屏全屏展示页（带使用/分享按钮 +
    # 右上角 X），「获得奖励」结算面板压在它后面 —— 抓帧实测展示页红叉 I_UI_BACK_RED
    # 稳定 0.964~0.966（阈值 0.8），而开盒动画帧只有 0.50~0.52，所以点它不会误伤动画。
    # 点掉后 1.1~1.5s 面板就露出来，结算循环也是这么救回来的（连 3 层展示页要点 3 下）。
    #
    # 为什么要「按间隔重试」而不是「最多点 N 次」：展示页动画播放期间点击是**无效**的
    # （02:12 实测连点 6 次画面逐像素相同），一次性烧完次数就再也点不动了。
    # 为什么要限 5 次：device.click_record 是 maxlen=15 的队列，同一按钮 ≥10 次触发
    # GameTooManyClickError。这里 5 次 + 结算循环接手后再点 1~3 次 = 8 次，留够余量；
    # 间隔 6s 也让这 5 次散在 40s 预算里，不会集中在短时窗口。
    FQ_REWARD_X_GAP = 6
    FQ_REWARD_X_MAX = 5

    # 「干净面板」推送门槛（12-01 用户点名：邮箱图要整齐，只推稳定的 10 格结算面板）。
    # 原来是「标题 0.6 一命中就推那一帧」，推出去可能是：金色云雾扫到一半（入屏动画）、
    # 「风姿度提升」介绍页盖在面板上（十连抽出重复风姿度物品时游戏叠的全屏页，
    # 凌晨 670 张抓帧扫出 10 个号中过）、展示页刚点掉面板还没露全。
    # 现在三条件同时满足才推（见 _fq_push_reward_when_clean）：
    #   标题亮档 0.9 —— roi 口径实测：干净面板 0.976（含云雾帧），被介绍页压着
    #     0.697~0.854；≥0.9 等价于「面板真正露脸」。
    #   等干净预算 15s —— 介绍页抓帧实测最长 ~9s 自己消失（11 帧 / 10 个号），
    #     留 6s 余量；超时按现状推 + warning，宁可图不完美也绝不漏推。
    #   稳定次数 2 —— 帧指纹连续 2 次不变（间隔 ~1.3s）才算动画播完。
    #   催介绍页上限 3 次 —— 赖着不走时点一下面板旁空白（C_UI_REWARD），
    #     介绍页盖着时这一下被介绍页吃掉、不会误关面板。
    FQ_REWARD_CLEAN_TITLE = 0.9
    FQ_REWARD_CLEAN_WAIT = 15
    FQ_REWARD_STABLE_N = 2
    FQ_INTRO_CLICK_MAX = 3

    # 商店街「福」字红达摩入口的识别预算（秒）。
    # 这只达摩在街景上是**浮动**的（上下摆 + 光晕呼吸），模板分数会一阵高一阵低：
    # 12-01 02:50 那轮第 1 轮就没认出来、第 2 轮才点到；03:16 那轮 0.15s 一击命中。
    # 原来写死「3 轮、每轮找不到就 sleep(1)」⇒ 命中窗口落在低分那几帧时，3~6s 就判定
    # 失败结束任务，而它其实必定出现。所以改成时间预算内一直重试：
    #   前 FQ_ENTER_RELAX_AFTER 秒用素材自带阈值（0.8，不误点街景上别的东西），
    #   之后放宽到 FQ_ENTER_RELAX_THR 继续等，总预算 FQ_ENTER_TIMEOUT 秒才真放弃。
    FQ_ENTER_TIMEOUT = 25
    FQ_ENTER_RELAX_AFTER = 10
    FQ_ENTER_RELAX_THR = 0.72

    # 奖励截图暂存目录：进程被杀 / 任务报错中断时图还在盘上，下次跑任务开头补推。
    # 放 log 下（整目录被 gitignore），文件名带 config_name，多实例互不覆盖。
    FQ_PENDING_DIR = 'log/fuqi_pending'
    FQ_PENDING_MAX_AGE = 7 * 86400  # 超过 7 天的暂存图不再补推，避免陈年旧图乱发

    def _fuqi_lucky_bag(self):
        """福气赏：召唤十次 → 领底部累计奖励 → 买契约书·御行达摩 → 回庭院。

        礼券买不到时按约定直接收手回庭院（不再领奖、不再买达摩）。
        """
        logger.hr('Fuqi lucky bag')
        # 邮箱推送窗口，默认关闭。整轮只在「滑动开盒 → 结算弹窗处理完」这一小段打开：
        # 领底部档位、商店买契约书·御行达摩也都会弹「获得奖励」，窗口不关就会把
        # 黑蛋（御行达摩）的结算图推到邮箱。判定在 _fq_push_frame 里。
        self._fq_push_armed = False
        # 上一轮如果是在开盒中途报错 / 进程被杀，奖励图已经暂存在盘上，这里补推。
        # 放在最前面：不管这轮能不能进活动页，欠下的那张图都要先发出去。
        self._fq_push_pending()
        if not self._fq_enter():
            self._fq_exit()
            return
        state = self._fq_check_state()
        if state == 'done':
            self._fq_exit()
            return
        if state == 'summon':
            if not self._fq_summon_ten():
                logger.warning('福气赏：召唤环节没走通，按约定直接回庭院收手')
                self._fq_exit()
                return
        else:
            logger.info('福气赏：本轮已召唤未领奖，跳过召唤直接领奖')
        self._fq_claim_tiers()
        self._fq_buy_daruma()
        self._fq_exit()

    def _fq_enter(self) -> bool:
        """庭院 → 商店街景 → 点红达摩 → 确认「福气赏」横幅出现。

        **认不出达摩不许收手**：入口那只「福」字红达摩在街景上是浮动的（上下摆 + 光晕
        呼吸），模板分数会一阵高一帧低。原来的实现是「3 轮，每轮找不到就 sleep(1)」，
        命中窗口刚好落在低分那几帧时，3~6s 就判定失败、整轮跳过 —— 而它**必定出现**。
        12-01 02:50 那轮就是第 1 轮没认出、第 2 轮才点到；03:16 那轮 0.15s 就命中。
        所以改成时间预算内一直重试（见 FQ_ENTER_TIMEOUT 注释）：前 10s 按 0.8 判，
        之后放宽到 0.72，25s 超时才真放弃，并把「未命中次数 / 已等时长 / 是否已放宽」
        全写进日志，方便回看是「没等到」还是「压根不在商店街」。
        """
        try:
            self.goto_page(page_mall)
        except Exception as e:
            logger.warning(f'福气赏：导航到商店街景失败（{e}），本次跳过')
            return False
        timer = Timer(self.FQ_ENTER_TIMEOUT).start()
        misses = 0  # 连续没认出达摩的次数，点中一次就清零
        relaxed = False
        while not timer.reached():
            if self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
                logger.info(f'福气赏：进入福气赏页面（耗时 {timer.current():.1f}s，'
                            f'未命中达摩 {misses} 次）')
                return True
            if self.ui_reward_appear_click():
                logger.info('福气赏：先点掉街景上的奖励弹窗再继续')
                continue
            threshold = self.FQ_ENTER_RELAX_THR if relaxed else None
            if self.appear_then_click(self.I_CHECK_MALL, interval=1, threshold=threshold):
                logger.info(f'福气赏：点了街景上的红达摩（{timer.current():.1f}s，'
                            f'此前未命中 {misses} 次），等 2 秒加载')
                sleep(2)
                misses = 0
                continue
            misses += 1
            if not relaxed and timer.current() >= self.FQ_ENTER_RELAX_AFTER:
                relaxed = True
                logger.info(f'福气赏：已等 {timer.current():.1f}s 还没认准红达摩，'
                            f'它摆动中 ⇒ 阈值 0.8 放宽到 {self.FQ_ENTER_RELAX_THR} 继续等')
            if misses % 5 == 0:
                logger.info(f'福气赏：第 {misses} 次没认出红达摩'
                            f'（已等 {timer.current():.1f}s / 预算 {self.FQ_ENTER_TIMEOUT}s），继续等')
            sleep(0.5)
        logger.warning(f'福气赏：等满 {self.FQ_ENTER_TIMEOUT}s 仍未进入福气赏页面'
                       f'（未命中达摩 {misses} 次，阈值已放宽={relaxed}），本次跳过')
        return False

    def _fq_check_state(self) -> str:
        """N7：判这一轮福气赏处在哪个阶段，决定要不要召唤。返回 summon / claim / done。

        三种状态（12-01 实拍确认外观，见 captures 底部档位对比）：
          · **已领取**：达摩上斜盖一枚「已领取」金色印章。实测两帧都是 1.000，
            暗环 0.558 / 亮圈 0.466，阈值 0.8 余量 0.44 ⇒ 这轮跑过了，收手。
          · **亮圈**：头像外圈是一整圈明亮金色 ⇒ 已经召唤开盒、还没点领奖，
            直接去领，别再浪费十张券。
          · **其余**（暗环未领取 / 判不准）⇒ 正常走召唤十次。

        ⚠ 绝不能用「有没有亮圈」当「有没有活干」：亮圈只在滑动开盒、点掉获得奖励
        之后才出现（用户 12-01 指出），刚进页面时必然是暗环。拿亮圈当前置门会把
        每一次正常该跑的流程全部拦掉 —— 这就是上一版「6 档全灭就收手」的错。

        ⚠ 福气赏是 **约 28 天一轮的周期活动，不是每周清零**（用户 12-01 纠正）。
        每周只是去检查一次，同一轮里重复进来是很正常的事，所以判「跑过没有」要靠
        档位印章，不能靠次数或券数推算。
        """
        if not self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
            logger.warning('福气赏：判状态之前发现不在福气赏页面，收手')
            return 'done'
        # 上一次可能停在商店页，颜色判据在商店页会误报全部 6 档，先切回召唤页。
        self.screenshot()
        if self.appear(self.I_FQ_COIN):
            logger.info('福气赏：当前停在商店页，先点「召唤」页签切回来')
            self.click(self.C_FQ_SUMMON_TAB)
            sleep(2)
            self.screenshot()
        if self._fq_read_summon_count() is None:
            logger.warning('福气赏：读不到本期召唤次数，不在召唤页，收手')
            return 'done'
        if self.appear(self.I_FQ_TIER_CLAIMED):
            logger.info('福气赏：第 1 档已盖「已领取」印章，这一轮跑过了，收手')
            return 'done'
        lit = self._fq_lit_tiers()
        if lit:
            logger.info(f'福气赏：第 {[n for n, _ in lit]} 档亮着但还没领，跳过召唤直接领奖')
            return 'claim'
        logger.info('福气赏：第 1 档还是未领取状态，开始召唤十次')
        return 'summon'

    def _fq_summon_ten(self) -> bool:
        """召唤十次；券不够时买券，买不到就收手。

        **不预先判断「券够不够十张」，用结果反推**：
        点「召唤十次」→ 横幅消失（进开盒）= 券够了，成功；
                      → 弹出礼券购买窗 = 券不够，拉满买一次，回头再点召唤十次。
        买券后还是弹窗（或点了购买没反应），就说明这一轮凑不出十连，收手。

        这样不必去 OCR 数量框和限购进度 —— 那两个数在余额不够时会退化成游戏下限
        （金币 0 时拉满仍显示 1），算出来的「合计」只是估算，不如让游戏自己回答。

        顺序上「券到手 → 才开盒」是硬保证：券不够时点「召唤十次」游戏**不扣钱也不开盒**，
        只弹购买窗（左「福气赏礼盒」/右「福气赏礼券」），那道点击本质是「叫窗」。

        一个周期（约 28 天，页面顶部写「本期剩余时间」）礼券限购 10 张；本周期买满后
        再点购买只会静默无效（不扣钱、不弹提示）。
        """
        # 券数只写日志、不参与判断：排查时能一眼看出「进页面时手上几张」。
        ticket = self._fq_read_int(self.O_FQ_TICKET)
        if ticket is not None:
            logger.info(f'福气赏：进召唤页时礼券 {ticket} 张（仅记录，判断交给开盒结果）')
        for i in range(1, 4):
            if i > 1:
                # 买券后购买窗可能还盖在页面上，点「召唤」页签把它收掉；本来就在召唤页
                # 时这一下等于空点，无害。
                self.click(self.C_FQ_SUMMON_TAB)
                sleep(1)
            if not self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
                logger.warning('福气赏：当前不在福气赏页面，放弃召唤')
                return False
            self.click(self.C_FQ_SUMMON_TEN)
            logger.info(f'福气赏：第 {i} 轮点了召唤十次，等 2 秒看反应')
            sleep(2)
            if not self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
                logger.info('福气赏：横幅已消失，进入开盒动画')
                sleep(2)
                # 打开推送窗口：只有从这里到结算循环结束之间弹的「获得奖励」才推邮箱，
                # 后面的领档位 / 买达摩都会关掉（否则会推成黑蛋那张结算图）
                self._fq_push_armed = True
                logger.info('福气赏：打开邮箱推送窗口（开盒结算阶段）')
                self.swipe(self.S_FQ_SLIDE_OPEN)
                logger.info('福气赏：已执行滑动开启')
                sleep(2)
                self.screenshot()
                # 命中面板后由 _fq_push_reward_when_clean 接手：等「标题高亮 + 介绍页
                # 消失 + 帧指纹稳定」再推，保证推出去的是干净的 10 格结算面板；
                # 推送失败不影响后续点击，结算循环兜底还会再认一次。
                pushed = self._fq_push_summon_reward()
                sleep(1)
                # N36 + N39：开盒结算会连着弹好几层，层数和顺序都不固定：
                #   获得奖励 → 确定/确认 → 「您已拥有…转换为N个勾玉」的确定 → 右上角红叉
                # 所以不按固定顺序各点一次，改成「看屏点一个」的**时间预算**循环：
                #   · 每轮先 screenshot() 取新帧 —— appear_then_click 自己不截图，不刷新
                #     就会对着同一张旧帧反复判定（12-01 02:12 的 6 次红叉全打在同一帧上）
                #   · 5 个目标轮流试，从上一轮命中的下一个开始；某个点了没效果，
                #     下一轮自然换下一样，不会死磕
                #   · 点完立刻再截一帧比对指纹：画面没变 = 点击被动画吞了。连 2 轮没变
                #     就**停止点击**、只等画面自己走 —— 再点下去会触发
                #     GameTooManyClickError，把整个任务打死（上次 _fq_exit 就是这么失败的）
                #   · 结束条件 = 福气赏横幅回来，预算 FQ_SETTLE_TIMEOUT 秒
                closed_any = False
                order = 0  # 0=获得奖励 1=确定 2=确认 3=已拥有确定 4=红叉
                stuck = 0
                idle = 0
                prev_sig = None
                timer = Timer(self.FQ_SETTLE_TIMEOUT).start()
                while not timer.reached():
                    self.screenshot()
                    sig = self._fq_frame_sig(self.device.image)
                    if sig != prev_sig:
                        stuck = 0  # 画面变了，之前的「点了没反应」作废，可以继续点
                    prev_sig = sig
                    hit = False
                    if stuck < 2:
                        for k in range(5):
                            t = (order + k) % 5
                            if t == 0:
                                # 面板在结算循环里才冒出来：**先等干净稳定再推送、再点掉**。
                                # 循环开头已经 screenshot()，_fq_push_reward_when_clean
                                # 会自己接着截帧等稳定，不需要这里复用同一帧。
                                if not pushed and self.appear(self.I_UI_REWARD, threshold=0.6):
                                    pushed = self._fq_push_reward_when_clean()
                                    ok, name = self.ui_reward_appear_click(screenshot=False), \
                                        '获得奖励'
                                else:
                                    ok, name = self.ui_reward_appear_click(), '获得奖励'
                            elif t == 1:
                                ok, name = self.appear_then_click(self.I_UI_CONFIRM, interval=0.6), '确定'
                            elif t == 2:
                                ok, name = self.appear_then_click(
                                    self.I_UI_CONFIRM_SAMLL, interval=0.6), '确认'
                            elif t == 3:
                                ok, name = self.appear_then_click(self.I_FQ_OWNED_OK, interval=0.6), \
                                    '已拥有-确定'
                            else:
                                ok, name = self.appear_then_click(self.I_UI_BACK_RED, interval=0.6), '红叉'
                            if ok:
                                hit = True
                                order = (t + 1) % 5
                                break
                    if hit:
                        closed_any = True
                        idle = 0
                        logger.info(f'福气赏：点掉「{name}」'
                                    f'（预算 {timer.current():.0f}/{self.FQ_SETTLE_TIMEOUT}s，'
                                    f'连点无反应 {stuck} 次）')
                        sleep(0.8)
                        self.screenshot()
                        if self._fq_frame_sig(self.device.image) == sig:
                            stuck += 1
                            logger.info(f'福气赏：点掉「{name}」后画面没变化'
                                        + ('，停止点击、等画面自己走' if stuck >= 2 else '，等 2 秒再看'))
                            sleep(2)
                        continue
                    # 一个都不认识：可能在全屏展示页动画里，也可能已经结算完了
                    if self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
                        logger.info(f'福气赏：横幅已回来，结算处理结束（{timer.current():.1f}s）')
                        break
                    # 展示页动画期间会连着空转几十轮，日志按 1、5、10… 打，别刷屏
                    idle += 1
                    if idle == 1 or idle % 5 == 0:
                        logger.info(f'福气赏：画面里没有认识的弹窗（第 {idle} 次空转），等 1 秒再看')
                    sleep(1)
                else:
                    logger.warning(f'福气赏：结算处理超过 {self.FQ_SETTLE_TIMEOUT}s 还没等到横幅，'
                                   f'先按已处理往下走')
                if not closed_any:
                    logger.info('福气赏：开盒后没有出现任何结算弹窗')
                # 关掉推送窗口：再往后（领底部档位、商店买契约书·御行达摩）也会弹
                # 「获得奖励」，那些图不许进邮箱。放在等横幅之前，窗口收得越早越安全。
                self._fq_push_armed = False
                logger.info('福气赏：关闭邮箱推送窗口，后续领奖 / 买达摩不再推送')
                if not self._fq_wait_back_to_summon():
                    logger.warning('福气赏：开盒后没等到福气赏横幅回来，后面的领奖和购买可能落空')
                return True
            # 券不够时游戏会弹出自己的购买窗（右面板标题就是「福气赏礼券」）。
            if self._fq_text_present(self.O_FQ_TICKET_PANEL, '福气赏礼券'):
                logger.info('福气赏：弹出礼券购买窗 ⇒ 券不够十连，拉满买券')
                bought, ticket_after = self._fq_buy_ticket()
                if not bought:
                    logger.warning('福气赏：这一单没买成（余额不足或本周期 10 张已买满），'
                                   '券凑不满十连，本节收手回庭院')
                    return False
                if ticket_after is not None and ticket_after < 10:
                    # 买到了但不够十连（本周期限购剩几张就只能买几张）。再点一次「召唤十次」
                    # 只会再弹购买窗、再花一次勾玉，而多买的券这一周期用不掉就作废
                    # ⇒ 直接收手，把这次买到的券留给下次十连。
                    logger.warning(f'福气赏：买完只有 {ticket_after} 张券（十连要 10 张），'
                                   f'不再重复买券，本节收手；这 {ticket_after} 张券留着')
                    return False
                continue
            logger.warning(f'福气赏：第 {i} 轮点召唤十次后画面没变化')
        logger.warning('福气赏：轮次用完都没能召唤成功')
        return False

    def _fq_wait_back_to_summon(self, timeout: int = 8) -> bool:
        """N38：开盒结束后等「福气赏」横幅重新出现，确认已经退出开盒动画。

        注意商店页也有同样的横幅（实测 nav1 那帧），所以这里只用来确认「回到了
        福气赏活动内」，不区分召唤页和商店页 —— 区分交给 _fq_goto_store 的金币标志。
        """
        timer = Timer(timeout).start()
        while not timer.reached():
            if self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
                logger.info(f'福气赏：横幅已回来，用时 {timer.current():.1f}s')
                return True
            sleep(1)
        logger.warning(f'福气赏：等了 {timeout}s 也没等到福气赏横幅')
        return False

    def _fq_pending_jpg(self) -> str:
        """本轮账号的奖励图暂存路径。文件名带 config_name，多实例不会互相覆盖。"""
        name = str(getattr(self.config, 'config_name', 'oas') or 'oas')
        return os.path.join(self.FQ_PENDING_DIR, f'{name}.jpg')

    def _fq_save_pending(self, image) -> bool:
        """把奖励帧先写到盘上，再谈推送。

        顺序是有意的：**落盘在前、推送在后**。推送走 SMTP，慢且可能抛异常；进程被杀 /
        任务报错中断时，只有盘上那份还在，下次跑任务开头能补推（_fq_push_pending）。
        """
        path = self._fq_pending_jpg()
        try:
            img = np.asarray(image)
            if img.ndim != 3 or img.shape[2] < 3:
                logger.warning(f'福气赏：截图通道异常（shape={img.shape}），无法暂存')
                return False
            os.makedirs(self.FQ_PENDING_DIR, exist_ok=True)
            # OAS 内部是 RGB，cv2.imencode 要 BGR，否则存出来红蓝互换
            ok, buf = cv2.imencode('.jpg', cv2.cvtColor(img, cv2.COLOR_RGB2BGR),
                                   [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            if not ok:
                logger.warning('福气赏：奖励截图编码失败，跳过暂存')
                return False
            with open(path, 'wb') as f:
                f.write(buf.tobytes())
            logger.info(f'福气赏：【召唤十次奖励】截图已暂存 {path}（{len(buf.tobytes())} 字节）')
            return True
        except Exception as e:
            logger.warning(f'福气赏：暂存奖励截图失败 {e}')
            return False

    def _fq_clear_pending(self):
        """推送成功后删掉暂存图。删不掉只记日志，不影响流程。"""
        path = self._fq_pending_jpg()
        try:
            if os.path.exists(path):
                os.remove(path)
                logger.info(f'福气赏：已清理暂存图 {path}')
        except Exception as e:
            logger.warning(f'福气赏：清理暂存图失败 {e}')

    def _fq_push_pending(self) -> bool:
        """补推上一轮没推出去的奖励图（任务报错 / 进程被杀留下的）。

        在 _fuqi_lucky_bag 开头调用，所以**不管这轮能不能进活动页都会先发**。
        超过 FQ_PENDING_MAX_AGE 的图直接丢掉并删文件，避免哪天翻出陈年旧图误发。
        """
        path = self._fq_pending_jpg()
        if not os.path.exists(path):
            return False
        try:
            age = time.time() - os.path.getmtime(path)
        except Exception:
            age = 0
        if age > self.FQ_PENDING_MAX_AGE:
            logger.warning(f'福气赏：暂存图已过期（{age / 3600:.1f} 小时 > '
                           f'{self.FQ_PENDING_MAX_AGE / 3600:.0f} 小时），丢弃不补推')
            self._fq_clear_pending()
            return False
        notifier = self.config.notifier  # property 每次 new，只取一次
        if not notifier.enable:
            logger.info(f'福气赏：推送未启用，暂存图保留在 {path}')
            return False
        try:
            with open(path, 'rb') as f:
                data = f.read()
            # 传 bytes 时 push 直接当 JPEG 用，不再走 ndarray 编码
            ok = notifier.push(title='福气赏',
                               content='【召唤十次奖励】补推：上次开盒奖励截图（任务中断时暂存）',
                               image=data)
        except Exception as e:
            logger.warning(f'福气赏：【召唤十次奖励】补推暂存图异常 {e}')
            return False
        if ok:
            logger.info(f'福气赏：【召唤十次奖励】已补推上次暂存的奖励图（存了 {age / 60:.1f} 分钟）')
            self._fq_clear_pending()
            return True
        logger.warning('福气赏：【召唤十次奖励】补推失败，暂存图保留，下次再试')
        return False

    def _fq_push_frame(self) -> bool:
        """把当前帧（= 「获得奖励」面板）推邮箱。返回值 = **是否已捕获**，不是推送是否成功。

        顺序固定为「判门 → 落盘 → 推送」：落盘成功就算捕获（返回 True），推送失败只留
        日志 + 保留暂存图，由下次跑任务补推。这样调用方不会被重试逻辑绕住、也不会刷邮件。

        **必须同时满足两件事才推**：
          ① 在推送窗口内（`_fq_push_armed`）—— 窗口由 `_fq_summon_ten` 在
             「滑动开盒 → 结算弹窗处理完」之间打开，出了这段就关。
             领底部档位、商店买契约书·御行达摩也会弹「获得奖励」，没有这道门
             就会把黑蛋（御行达摩）的结算图推到邮箱。
          ② 当前帧确实有「获得奖励」标题 —— 由调用方先判 I_UI_REWARD，
             这里再兜一次，防止将来有人在别处直接调。
        """
        if not getattr(self, '_fq_push_armed', False):
            logger.warning('福气赏：【召唤十次奖励】不在开盒结算窗口内（已进领奖 / 商店阶段），拒绝推送')
            return False
        if not self.appear(self.I_UI_REWARD, threshold=0.6):
            logger.info('福气赏：【召唤十次奖励】当前帧没有「获得奖励」标题，跳过推送')
            return False
        logger.info('福气赏：【召唤十次奖励】命中「获得奖励」面板，先落盘再推送')
        # 关键：appear_then_click 是「先匹配、后点击」，device.image 还停在点击前那一帧，
        # 所以这里拿到的确实是含标题的面板；但还是先存盘，免得后面哪次改造把顺序弄反。
        self._fq_save_pending(self.device.image)
        notifier = self.config.notifier  # property 每次 new 一个，只取一次
        if not notifier.enable:
            logger.info('福气赏：【召唤十次奖励】推送未启用，截图只留本地暂存')
            return True
        try:
            ok = notifier.push(title='福气赏', content='【召唤十次奖励】',
                               image=self.device.image)
        except Exception as e:
            logger.warning(f'福气赏：【召唤十次奖励】推送失败 {e}，暂存图保留待补推')
            return True
        if not ok:
            logger.warning('福气赏：【召唤十次奖励】推送渠道返回失败，暂存图保留待补推')
            return True
        logger.info('福气赏：【召唤十次奖励】截图已推送到邮箱')
        self._fq_clear_pending()
        return True

    def _fq_push_reward_when_clean(self) -> bool:
        """等「获得奖励」面板干净、动画稳定后再推邮箱（12-01 用户点名要求）。

        原来是「标题 0.6 一命中就推当前帧」，推出去的图可能是：
          a. 金色云雾还在扫（入屏动画没播完）；
          b. 「风姿度提升」介绍页盖在面板上 —— 十连抽出重复风姿度物品时游戏
             叠的全屏页，标题被压暗（roi 口径 0.697~0.854），扇子横幅 0.995~1.000；
          c. 全屏展示页刚被红叉点掉、面板还没露全。
        三条件**同时满足**才推：
          ① 标题高亮：I_UI_REWARD 按 FQ_REWARD_CLEAN_TITLE(0.9) 命中（干净帧 0.976）；
          ② 无介绍页：I_FQ_INTRO 不命中（干净帧 0.310~0.435，命中帧 0.856+，灰区 0 帧）；
          ③ 帧指纹连续 FQ_REWARD_STABLE_N 次不变（复用 _fq_frame_sig，排除云雾扫过）。
        介绍页连续 3 帧不走时点一下面板旁空白（C_UI_REWARD）催它：介绍页盖着时
        这一下被介绍页吃掉、不会误关面板；抓帧实测介绍页 ~9s 内会自己消失。
        预算 FQ_REWARD_CLEAN_WAIT 秒，超时按现状推 + warning —— 宁可图不完美，
        不能漏推。返回值语义同 _fq_push_frame：是否已捕获，不是推送是否成功。
        """
        timer = Timer(self.FQ_REWARD_CLEAN_WAIT).start()
        stable = 0
        prev_sig = None
        rounds = 0
        intro_rounds = 0
        intro_clicks = 0
        while 1:
            rounds += 1
            self.screenshot()
            bright = self.appear(self.I_UI_REWARD, threshold=self.FQ_REWARD_CLEAN_TITLE)
            intro = self.appear(self.I_FQ_INTRO, threshold=0.8)
            sig = self._fq_frame_sig(self.device.image)
            stable = stable + 1 if sig == prev_sig else 0
            prev_sig = sig
            if bright and not intro and stable >= self.FQ_REWARD_STABLE_N:
                logger.info(f'福气赏：【召唤十次奖励】面板干净且稳定（判帧 {rounds} 次、'
                            f'等 {timer.current():.1f}s、稳定 {stable} 次），执行推送')
                return self._fq_push_frame()
            if intro:
                intro_rounds += 1
                if intro_rounds >= 3 and intro_rounds % 2 == 1 \
                        and intro_clicks < self.FQ_INTRO_CLICK_MAX:
                    intro_clicks += 1
                    self.click(self.C_UI_REWARD)
                    logger.info(f'福气赏：【召唤十次奖励】「风姿度提升」介绍页还盖着，'
                                f'点空白催它走（第 {intro_clicks} 次，{timer.current():.1f}s）')
            else:
                intro_rounds = 0
            if timer.reached():
                logger.warning(f'福气赏：【召唤十次奖励】等 {self.FQ_REWARD_CLEAN_WAIT}s '
                               f'面板仍未干净稳定（标题亮={bright}、介绍页在={intro}、'
                               f'连续不变 {stable} 次），按现状推送')
                return self._fq_push_frame()
            sleep(0.8)

    def _fq_push_summon_reward(self, timeout: int = 0) -> bool:
        """滑动开盒后出现的第一张「获得奖励」就推邮箱。默认执行，没有开关。

        只看「获得奖励」标题，不数面板里有几个格子：实测 12-01 那轮开盒弹的是
        「获得第 2 款点触效果」全屏页，根本没有奖励格子面板；而领底部档位的单格奖励
        走 _fq_claim_tiers、不经过这里，所以「谁调用」已经限定了「滑动开盒后第一次」，
        不必靠格数区分是不是结算面板。

        仍然保留标题门 `I_UI_REWARD`（阈值 0.6）：奖励面板实测 0.98~1.00，
        召唤页最高 0.27，两端余量 0.7。

        `timeout` 默认取 FQ_REWARD_WAIT（40s）而不是原来那句写死的 4s —— 点触展示页
        挡在面板前面要 33~35s 才播完，奖励面板在它之后才露头，4s 根本等不到
        （12-01 02:11 漏推的根因）。

        等待期间会主动点掉「挡住面板的全屏展示页」右上角红叉（FQ_REWARD_X_GAP 节奏）：
        展示页动画自己播完才露出面板，不点就只能干等，12-01 04:xx 那轮 15 次开盒里
        有 7 次就是这么白等满 32s、靠结算循环多点一下才救回来的。

        命中后**不再立刻推那一帧**（推出去可能是云雾扫一半 / 「风姿度提升」介绍页
        盖着的暗图，12-01 用户收到过），改走 `_fq_push_reward_when_clean`：
        等标题高亮 + 介绍页消失 + 帧指纹稳定三条件齐了才推，15s 超时按现状推保底。

        计时口径：**从本函数第一帧判定开始算，到命中那一帧为止**，用 timer.current()
        取真实秒数（含 screenshot 的 0.3~2s）。原来那个 `waited += 0.5` 只累加 sleep，
        不含截图耗时，真实等了 2.3s 却打「0.0s」——排查时会骗人。
        """
        timeout = timeout or self.FQ_REWARD_WAIT
        timer = Timer(timeout).start()
        rounds = 0
        x_clicks = 0
        next_x_at = 0.0  # 下一次允许点展示页红叉的时刻（秒）；0 = 立刻可以点
        while 1:
            rounds += 1
            self.screenshot()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                logger.info(f'福气赏：【召唤十次奖励】滑动后 {timer.current():.1f}s 出现奖励面板'
                            f'（判帧 {rounds} 次，点掉展示页 {x_clicks} 次，预算 {timeout}s）；'
                            f'先等它干净稳定再推，见 _fq_push_reward_when_clean')
                break
            # 抽到点触效果 / 皮肤 / 染色时，结算面板被全屏展示页压着，先点掉再看。
            # 不点就只能干等它自己播完 —— 12-01 04:xx 那轮 7/15 次都是这么白等满 32s 的。
            if x_clicks < self.FQ_REWARD_X_MAX and timer.current() >= next_x_at and \
                    self.appear_then_click(self.I_UI_BACK_RED, interval=0.6):
                x_clicks += 1
                next_x_at = timer.current() + self.FQ_REWARD_X_GAP
                logger.info(f'福气赏：【召唤十次奖励】点掉挡住奖励面板的展示页红叉'
                            f'（第 {x_clicks} 次，{timer.current():.1f}s）')
                continue  # 立刻重截一帧判面板，露出来了就当场命中
            if timer.reached():
                # 用 info 不用 warning：这里超时**不代表漏推**，结算循环每轮还会判
                # I_UI_REWARD，真出现了照样落盘 + 推送（12-01 03:54 那轮就是这么救回来的）。
                # 挂 WARNING 会让人误以为失败，去翻一堆其实正常的邮件。
                logger.info(f'福气赏：【召唤十次奖励】{timeout}s 内没等到奖励面板'
                            f'（判帧 {rounds} 次，此前点掉展示页 {x_clicks} 次），'
                            f'交给结算循环继续等（预算 {self.FQ_SETTLE_TIMEOUT}s）')
                return False
            sleep(0.5)
        return self._fq_push_reward_when_clean()

    @staticmethod
    def _fq_frame_sig(image) -> int:
        """给一帧算个便宜的指纹，判断「点了之后画面有没有变」。

        缩到 64×36 再散列：原图 1280×720 有 2.7MB，直接比太贵；缩图后 9KB，
        轻微的抗锯齿/压缩噪声不会被当成「画面变了」。
        """
        if image is None:
            return 0
        small = cv2.resize(image, (64, 36), interpolation=cv2.INTER_AREA)
        return hash(small.tobytes())

    def _fq_buy_ticket(self):
        """购买窗里拉满数量再点购买；弹「获得奖励」就算买到。

        返回 `(是否买到, 买完后的礼券数或 None)`。**买完要回头读一次券数**：
        12-01 04:03（一键协战 8 号「过月易鱼」）实测拉满只买到 8 张（本周期限购
        只剩 8 张），回到上层又点「召唤十次」→ 再弹购买窗 → 再拉满 → 勾玉不足，
        等于白买一次、券一张没用。上层看到「买完仍 <10 张」就直接收手，不再重复买。

        买不到时分两种形态，都要收拾干净再返回：
        - **本周期 10 张已买满**：点击完全静默（不扣钱、不提示），购买窗还留着；
        - **勾玉不够**：会弹「勾玉不足，是否前往购买勾玉？」模态框，它挡住返回箭头，
          导航连点 4 次都退不出去（实测 29.2s 才回庭院）。

        这里不拿数量框算「够不够十连」：余额不够时数量框会退化成游戏下限（金币 0 时
        拉满仍显示 1），算出来的张数只是估算。够不够十连交给上层用「能不能进开盒」回答；
        这里的券数只用来判断「还值不值得再买一次」。
        """
        self.click(self.C_FQ_BUY_MAX)
        logger.info('福气赏：点购买窗的⏫拉满数量')
        sleep(1)
        self.click(self.C_FQ_BUY_CONFIRM)
        logger.info('福气赏：点购买按钮（右面板礼券）')
        sleep(2)
        self.screenshot()
        if self.ui_reward_appear_click():
            logger.info('福气赏：买到礼券了（弹出获得奖励）')
            sleep(1)
            self.screenshot()
            self.ui_reward_appear_click()  # 多页奖励时再点一次
            ticket = self._fq_read_int(self.O_FQ_TICKET)
            if ticket is None:
                logger.info('福气赏：买完读不到礼券数（按未知处理，仍允许再试一次召唤）')
            else:
                logger.info(f'福气赏：买完后礼券 {ticket} 张（十连需要 10 张）')
            return True, ticket
        logger.warning('福气赏：点了购买没弹获得奖励 ⇒ 这次没买到')
        self._fq_dismiss_no_jade()
        return False, None

    def _fq_dismiss_no_jade(self) -> bool:
        """点掉「勾玉不足，是否前往购买勾玉？」提示框的「取消」。

        必须点「取消」：点「确定」会跳去购买勾玉页面，把后面回庭院的导航彻底带偏。
        实测点取消后回庭院从 29.2s 降到 10s 以内。
        """
        if not self._fq_text_present(self.O_FQ_NO_JADE, '勾玉不足'):
            return False
        logger.info('福气赏：「勾玉不足」提示框在，点「取消」关掉（不能点确定，会跳去买勾玉）')
        self.click(self.C_FQ_NO_JADE_CANCEL)
        sleep(1)
        self.screenshot()
        return True

    def _fq_tier_rules(self):
        """6 档的 (需求次数, 点击对象) 列表，顺序与 FQ_TIER_XS 一一对应。"""
        return (
            (10, self.C_FQ_TIER_10),
            (20, self.C_FQ_TIER_20),
            (30, self.C_FQ_TIER_30),
            (40, self.C_FQ_TIER_40),
            (50, self.C_FQ_TIER_50),
            (60, self.C_FQ_TIER_60),
        )

    def _fq_tier_gold_counts(self, img):
        """数 6 档取样框里的金色像素，返回长度 6 的列表（调用方只用第 [0] 位判定）。

        抽出来是为了 `_fq_lit_tiers` 能在同一判定里数两帧（复判中间态），
        两帧必须走**完全一样**的算法，不然阈值就没有比较意义。
        """
        r = img[:, :, 0].astype(int)  # OAS 内部是 RGB，不是 BGR
        g = img[:, :, 1].astype(int)
        b = img[:, :, 2].astype(int)
        gold = (r > 190) & (g > 150) & (b < 110)
        return [int(gold[self.FQ_TIER_Y0:self.FQ_TIER_Y1,
                         cx - self.FQ_TIER_HALF_W:cx + self.FQ_TIER_HALF_W].sum())
                for cx in self.FQ_TIER_XS]

    def _fq_lit_tiers(self):
        """返回 [(需求次数, 点击对象), ...]，**只判第 1 档（10 次）那一个达摩**。

        理由（12-01 用户确认）：本周期礼券限购 10 张 ⇒ 最多召唤 10 次 ⇒ 20/30/40/50/60
        五档不会亮，不需要判。所以判定区域只取第一个达摩那一小块，其余五档的金色计数
        只打进日志——哪天规则变了（比如一次能召唤 20 次），日志里能立刻看出第 2 档也亮了，
        再把这里放开即可。

        判据是颜色不是模板：亮档圆环的金色像素约 162~177，暗档只有 2~10（实测 13 帧 / 3 台机），
        阈值 60 两端余量都 >2.7 倍。比新增 png 可靠得多 —— 同位置模板跨帧会掉到 0.719。

        ⚠ 只能在对福气赏召唤页的截图调用。庭院/街景/商店页/礼券购买窗在这个纵向区间
        也有金色 UI，会误报（实测庭院→[30,60]、购买窗→全部 6 档）。调用方必须先确认页面。

        ⚠ **单帧 ≥60 不等于可领**（12-01 03:2x 补）：刚收掉礼券购买窗、领奖弹窗还没关、
        印章浮现的那一两帧，档位条上会有大片金色装饰扫过，实测同一档读到
        104 / 145 / 156 / 282 / 296；真·可领是 401 / 440，已领取印章是 26。
        「≥60」分不开中间态和可领，会把已领取档误判成可领、点出一串「已领取」提示。
        所以命中后先过两道否决：① 已领取印章模板命中；② 隔 0.8s 复判，两帧都 ≥ 阈值。
        """
        self.screenshot()
        img = np.asarray(self.device.image)
        if img.ndim != 3 or img.shape[2] < 3:
            logger.warning(f'福气赏：截图通道异常（shape={img.shape}），跳过亮档检测')
            return []
        if img.shape[1] != 1280 or img.shape[0] != 720:
            logger.warning(f'福气赏：截图尺寸 {img.shape[1]}x{img.shape[0]} 不是 1280x720，'
                           f'档位坐标不可用，跳过亮档检测')
            return []
        counts = self._fq_tier_gold_counts(img)
        rules = self._fq_tier_rules()
        lit = [rules[0]] if counts[0] >= self.FQ_LIT_GOLD_MIN else []
        if lit:
            # 否决①：印章模板命中 ⇒ 这档已经领过，金色再多也不是「可领」。
            if self.appear(self.I_FQ_TIER_CLAIMED):
                logger.info(f'福气赏：第 1 档金色 {counts[0]} 但盖着「已领取」印章，'
                            f'不作为可领（金色计数被中间态污染）')
                return []
            # 否决②：隔 0.8s 复判。真亮档是稳定高值，中间态会掉下来。
            sleep(0.8)
            self.screenshot()
            img2 = np.asarray(self.device.image)
            if img2.ndim == 3 and img2.shape == img.shape:
                counts2 = self._fq_tier_gold_counts(img2)
                if counts2[0] < self.FQ_LIT_GOLD_MIN:
                    logger.info(f'福气赏：第 1 档首帧金色 {counts[0]} 像可领，0.8s 后掉到 '
                                f'{counts2[0]}（< {self.FQ_LIT_GOLD_MIN}）⇒ 判为动画中间态，不当可领')
                    return []
                counts = counts2
            else:
                logger.info('福气赏：复判帧尺寸不一致，按首帧结果继续')
        logger.info(f'福气赏：档位金色计数 {counts}（阈值 {self.FQ_LIT_GOLD_MIN}），'
                    f'只判第 1 档 ⇒ 可领 {[n for n, _ in lit]}')
        return lit

    def _fq_claim_tiers(self) -> int:
        """只点「圆环亮着」的档位，领完再看一眼有没有新亮的。

        以前是按「本期召唤次数」推算达标档位再逐一点，结果会点一堆已领过的档，
        日志里全是「没有奖励（已领过）」。现在改判亮档，点的每一个都该有反应。
        """
        # 开盒结束后游戏会因为「券 0 张」自动把礼券购买窗弹回来：它压住底部档位条，
        # 而且米黄纸底 + 金色装饰会把亮档判据污染成 6 档全亮（实测购买窗挡着时
        # [104,282,296,156,758,717]，收掉后 [440,9,10,9,10,8]）。点一次「召唤」页签
        # 就能收掉（实测 1.5s 内消失），所以先收窗再判亮档，不要直接跳过领奖。
        if self._fq_text_present(self.O_FQ_TICKET_PANEL, '福气赏礼券'):
            logger.info('福气赏：礼券购买窗挡着档位条，点「召唤」页签收掉再领奖')
            self.click(self.C_FQ_SUMMON_TAB)
            sleep(1.5)
            if self._fq_text_present(self.O_FQ_TICKET_PANEL, '福气赏礼券'):
                logger.warning('福气赏：购买窗收不掉，本轮跳过底部领奖')
                return 0
        # 颜色判据只在召唤页有效：实测庭院/街景/商店页/购买窗在这个区间也有金色 UI，
        # 会分别误报 [30,60] / [20] / 全部 6 档。所以必须先确认「在福气赏召唤页」。
        if not self._fq_text_present(self.O_FQ_TITLE, '福气赏'):
            logger.warning('福气赏：当前不在福气赏页面，跳过底部领奖')
            return 0
        # 商店页也有同样的横幅（实测 nav1 那帧），光靠横幅分不开，再用金币标志排一次。
        self.screenshot()
        if self.appear(self.I_FQ_COIN):
            logger.warning('福气赏：当前在商店页（金币标志命中），跳过底部领奖')
            return 0
        count = self._fq_read_summon_count()
        if count is None:
            logger.warning('福气赏：读不到「本期召唤次数」，说明不在召唤页，跳过底部领奖')
            return 0
        logger.info(f'福气赏：本期召唤次数 {count}（仅作参考，实际以亮档为准）')

        claimed = 0
        handled = set()
        for rnd in range(1, 4):
            lit = [(need, click) for need, click in self._fq_lit_tiers() if need not in handled]
            if not lit:
                if rnd == 1:
                    logger.info('福气赏：没有亮着的档位，无奖可领')
                break
            if rnd > 1:
                logger.info(f'福气赏：第 {rnd} 轮又发现亮档 {[n for n, _ in lit]}')
            for need, click in lit:
                handled.add(need)
                self.click(click)
                sleep(1)
                self.screenshot()
                if self.ui_reward_appear_click():
                    claimed += 1
                    logger.info(f'福气赏：领到 {need} 次档位奖励')
                else:
                    logger.warning(f'福气赏：{need} 次档位亮着却没弹奖励（动画未刷新或刚领过）')
        self.device.click_record_clear()
        logger.info(f'福气赏：共处理 {len(handled)} 个亮档，实领 {claimed} 档')
        return claimed

    def _fq_goto_store(self) -> bool:
        """N43 + N20：最多点 3 次「商店」页签，直到金币标志出现才算到了商店页。

        以前只点一次就闷头读余额、点价格条，页签没切过去的话等于点空。
        """
        for i in range(1, 4):
            self.screenshot()
            if self.appear(self.I_FQ_COIN):
                logger.info(f'福气赏：第 {i} 轮确认已在商店页（金币标志命中）')
                return True
            self.click(self.C_FQ_STORE_TAB)
            logger.info(f'福气赏：第 {i} 轮点了商店页签，等 2 秒')
            sleep(2)
        self.screenshot()
        if self.appear(self.I_FQ_COIN):
            logger.info('福气赏：补最后一轮确认，已在商店页')
            return True
        logger.warning('福气赏：连点 3 次商店页签仍没看到金币标志，放弃购买')
        return False

    def _fq_buy_daruma(self) -> bool:
        """商店页按标题定位契约书·御行达摩，余额 ≥ 120 才买。"""
        if not self._fq_goto_store():
            return False
        money = self._fq_read_money()
        if money is None:
            logger.warning('福气赏：读不到福气赏商店余额（活动专属币），放弃购买')
            return False
        logger.info(f'福气赏：福气赏商店余额 {money}（活动专属币，非庭院金币），'
                    f'契约书·御行达摩标价 {self.FQ_DARUMA_PRICE}')
        if money < self.FQ_DARUMA_PRICE:
            logger.warning(f'福气赏：福气赏商店余额不够（{money} < {self.FQ_DARUMA_PRICE}），'
                           f'不买。这个币只能靠召唤十次开盒攒，庭院金币再多也没用')
            return False
        center = self._fq_find_goods_title(self.FQ_DARUMA_KEYWORD)
        if center is None:
            logger.warning('福气赏：商店里没找到「契约书·御行达摩」标题（可能已售罄）')
            return False
        cx, cy = center
        px, py = int(cx + self.FQ_TITLE_DX), int(cy + self.FQ_TITLE_DY)
        self.device.click(x=px, y=py, control_name='fq_daruma_price')
        logger.info(f'福气赏：点价格条 ({px},{py})，等详情窗')
        sleep(1.5)
        # 黑蛋 check：详情窗标题必须是「契约书·御行达摩」才点购买。
        # 价格条点空 / 点到隔壁商品「名染·拾光永恒」的价格条时，详情窗标题就不是契约书，
        # 这时点「金币购买」会白花金币买错东西。所以先认标题，最多补点一次价格条。
        opened = False
        for i in range(1, 3):
            if self._fq_text_present(self.O_FQ_DETAIL_TITLE, self.FQ_DARUMA_KEYWORD):
                logger.info(f'福气赏：第 {i} 次确认详情窗是「契约书·御行达摩」')
                opened = True
                break
            logger.info(f'福气赏：第 {i} 次没看到黑蛋详情窗，补点一次价格条 ({px},{py})')
            self.device.click(x=px, y=py, control_name='fq_daruma_price')
            sleep(1.5)
        if not opened:
            logger.warning('福气赏：点价格条后没弹出「契约书·御行达摩」详情窗，'
                           '不敢点购买（防止买错商品），本节放弃')
            return False
        self.click(self.C_FQ_DETAIL_BUY)
        logger.info('福气赏：点详情窗的金币购买按钮')
        sleep(2)
        self.screenshot()
        bought = self.ui_reward_appear_click()
        if bought:
            logger.info('福气赏：弹了「获得奖励」，购买成功')
            sleep(1)  # 等面板关掉，顶栏金币重新露出来才能复核
        else:
            logger.warning('福气赏：点了购买但没弹获得奖励（余额被别处花掉或已售罄）')
        # 事后复核：金币必须正好少 120。差别的数说明买成了别的东西，要留证据。
        after = self._fq_read_money()
        if after is None:
            logger.info(f'福气赏：买后读不到金币余额（买前 {money}），跳过金额复核')
            return bought
        spent = money - after
        if spent == self.FQ_DARUMA_PRICE:
            logger.info(f'福气赏：金币 {money} → {after}，正好花掉 {spent}')
            return True
        logger.warning(f'福气赏：金币 {money} → {after}，花掉 {spent} 不是 '
                       f'{self.FQ_DARUMA_PRICE}，请人工核对买了什么')
        return bought

    def _fq_text_present(self, target, keyword: str) -> bool:
        """判断 roi 里有没有出现指定文字。

        不能用 ocr_appear：它在 FULL 模式下只判「有没有读到任何文字」，
        根本不看 keyword —— 街景顶上一行跑马灯就足以让它返回 True（实测确认过），
        那样 _fq_enter 会一进来就误判「已在福气赏」。
        """
        self.screenshot()
        for item in target.detect_and_ocr(self.device.image):
            if keyword in (item.ocr_text or '').replace(' ', ''):
                return True
        return False

    def _fq_ocr_text(self, target) -> str:
        """取 OCR 文本。FULL 模式下 ocr() 返回的是坐标不是文字，必须用 detect_and_ocr。"""
        self.screenshot()
        items = target.detect_and_ocr(self.device.image)
        if not items:
            return ''
        return ''.join(i.ocr_text or '' for i in items).replace(' ', '')

    def _fq_read_money(self):
        """读顶栏金币 —— 这里是**福气赏活动专属币**，不是庭院通用金币。

        图标跟庭院金币一模一样，但余额独立：召唤十次开盒才会得到，庭院那几百万一分都用不上
        （实测同机同分钟：庭院 756 万 / 福气赏商店 0）。带「万/亿」按单位换算；
        读不到返回 None，绝不当 0（否则会误判余额不足）。
        """
        text = self._fq_ocr_text(self.O_FQ_MONEY)
        m = re.search(r'(\d+(?:\.\d+)?)(万|亿)?', text)
        if not m:
            logger.warning(f'福气赏：金币余额没读到数字（原文 {text!r}）')
            return None
        value = float(m.group(1))
        unit = m.group(2)
        if unit == '万':
            value *= 10000
        elif unit == '亿':
            value *= 100000000
        return int(value)

    def _fq_read_summon_count(self):
        text = self._fq_ocr_text(self.O_FQ_SUMMON_COUNT)
        m = re.search(r'(\d+)', text)
        if not m:
            logger.warning(f'福气赏：召唤次数没读到数字（原文 {text!r}）')
            return None
        return int(m.group(1))

    def _fq_read_int(self, target):
        text = self._fq_ocr_text(target)
        m = re.search(r'(\d+)', text)
        return int(m.group(1)) if m else None

    def _fq_find_goods_title(self, keyword: str):
        """在货架区按名字找商品，返回标题框中心（全屏坐标）；找不到返回 None。

        注意：RuleOcr.detect_and_ocr 返回的 box 是**相对 roi** 的，必须把 roi 左上角
        加回去。不加的话「契约书·御行达摩」会算出 (340,49)，价格条直接点到左上角去
        —— 实测踩过一次，看着像模像样但完全指错地方。
        """
        self.screenshot()
        ox, oy = self.O_FQ_GOODS_TITLE.roi[0], self.O_FQ_GOODS_TITLE.roi[1]
        for item in self.O_FQ_GOODS_TITLE.detect_and_ocr(self.device.image):
            text = (item.ocr_text or '').replace(' ', '')
            if keyword not in text or '碎片' in text:
                continue
            pts = np.asarray(item.box, float).reshape(-1, 2)
            cx = ox + (pts[:, 0].min() + pts[:, 0].max()) / 2
            cy = oy + (pts[:, 1].min() + pts[:, 1].max()) / 2
            logger.info(f'福气赏：定位到商品「{text}」标题中心 ({cx:.0f},{cy:.0f})')
            return cx, cy
        return None

    def _fq_exit(self):
        """回庭院。先把可能还开着的遮罩层收干净再导航。

        两种残留都会毁掉导航起点：
        - 「勾玉不足」模态框：挡住返回箭头，点 4 次都退不出去（实测 29.2s）；
        - 购买窗：起点变成「活动总览底图 + 遮罩」，识别成 page_act_list、路线全错。
        实测带上这些残留回庭院 29.2s、连刷 4 条 Transition cannot reach 警告；
        清干净后 10s 内到。
        """
        try:
            self._fq_dismiss_no_jade()
        except Exception as e:
            logger.warning(f'福气赏：清「勾玉不足」提示框失败（{e}），直接继续回庭院')
        try:
            if self._fq_text_present(self.O_FQ_TICKET_PANEL, '福气赏礼券'):
                logger.info('福气赏：回庭院前发现购买窗还开着，点「召唤」页签收起')
                self.click(self.C_FQ_SUMMON_TAB)
                sleep(1)
        except Exception as e:
            logger.warning(f'福气赏：收购买窗失败（{e}），直接继续回庭院')
        try:
            # 商店页 / 商品详情窗残留：买达摩失败、或详情窗没关掉时，起点是带遮罩的
            # 商店页，导航会识别成 page_act_list 走错路。金币标志只在商店页命中
            # （实测商店页 0.972 / 召唤页 0.509 / 庭院 0.453，阈值 0.73），用它判。
            for i in range(1, 3):
                self.screenshot()
                if not self.appear(self.I_FQ_COIN):
                    break
                logger.info(f'福气赏：回庭院前还停在商店页/详情窗（第 {i} 次），点「召唤」页签退出')
                self.click(self.C_FQ_SUMMON_TAB)
                sleep(1.2)
        except Exception as e:
            logger.warning(f'福气赏：退商店页失败（{e}），直接继续回庭院')
        try:
            self.goto_page(page_main)
            logger.info('福气赏：已回到庭院')
        except Exception as e:
            logger.warning(f'福气赏：回庭院失败（{e}），任务照常结束')


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()
    t.run()
