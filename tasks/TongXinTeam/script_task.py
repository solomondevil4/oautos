# This Python file uses the following encoding: utf-8
from time import sleep

from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger

from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralRoom.assets import GeneralRoomAssets
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.matcher import any_of
from tasks.GameUi.page import page_team, page_tx_team
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.TongXinTeam.assets import TongXinTeamAssets
from tasks.TongXinTeam.config import MemberNumber, TongXinTeamConfig


class ScriptTask(GameUi, GeneralRoom, GeneralBattle, GeneralInvite, TongXinTeamAssets):

    # 固定玩法参数
    CATEGORY_NAME = '觉醒业火轮'

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def run(self):
        cfg: TongXinTeamConfig = self.config.tong_xin_team.tx_team_config

        # 步骤1-2：庭院 -> 组队 -> 同心队
        if not self.enter_tx_team():
            logger.error('同心队：无法进入同心队界面，任务结束')
            self.exit_task(success=False)

        # 步骤3-6：预存（按配置点满次数；only_yc 时预存完即收工）
        if cfg.enable_yc or cfg.only_yc:
            if not self.prepare_storage(cfg.yc_times):
                logger.warning('同心队：预存没有走完')
        else:
            logger.info('同心队：已关闭一键预存，跳过')

        # 只预存不战斗：预存完直接收工，不集结也不创建队伍
        if cfg.only_yc:
            logger.info('同心队：已开启「只预存不战斗」，结束任务')
            self.exit_task(success=True)

        # 步骤7-12：组一次队，进协战队伍
        if not self.build_room():
            logger.error('同心队：没能创建队伍，任务结束')
            self.exit_task(success=False)

        # 步骤13：反复挑战（战斗配置不再暴露到界面，直接用默认值）
        self.current_count = 0
        while self.current_count < cfg.limit_count:
            if not self.run_one_battle():
                logger.warning('同心队：本轮战斗没有完成，提前结束')
                break
            logger.info(f'同心队：已完成 {self.current_count}/{cfg.limit_count} 次')

        logger.info(f'同心队：本次共完成 {self.current_count} 次')
        self.exit_task(success=self.current_count > 0)

    # ------------------------------------------------------------------
    # 步骤1-2：进入同心队
    # ------------------------------------------------------------------
    def enter_tx_team(self) -> bool:
        logger.info('同心队：庭院 -> 组队 -> 同心队')
        self.goto_page(page_team)
        return bool(self.goto_page(page_tx_team, timeout=25))

    def ensure_tx_team_page(self) -> bool:
        """确保在同心队页：不在就重新走一遍「组队 -> 同心队」。"""
        if self.get_current_page() == page_tx_team:
            return True
        return self.enter_tx_team()

    # ------------------------------------------------------------------
    # 步骤3-6：一键预存
    # ------------------------------------------------------------------
    def prepare_storage(self, times: int = 1) -> bool:
        """步骤3-6：进预存页 -> 反复「一键预存 + 确定」-> 返回同心队页。

        预存一次存不满，次数由配置决定（默认 2 次）。
        """
        times = max(1, times)
        logger.info(f'同心队：进入预存界面，计划预存 {times} 次')
        timer = Timer(15).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_PAGE_YC):
                logger.info('同心队：已进入预存界面')
                break
            if self.appear_then_click(self.I_PAGE_TX_TEAM_GOTO_PAGE_YC, interval=2.0):
                timer.reset()
                continue
            if timer.reached():
                logger.warning('同心队：没能进入预存界面')
                return False

        done = 0
        for i in range(times):
            logger.info(f'同心队：第 {i + 1}/{times} 次「一键预存」')
            if not self.click_once_yc():
                break
            if not self.confirm_yc_dialog():
                break
            done += 1
        if done:
            logger.info(f'同心队：预存 {done}/{times} 次已完成')
        else:
            logger.warning('同心队：一次预存都没做成功')

        # 步骤6：返回
        return self.back_from_yc()

    def click_once_yc(self) -> bool:
        """点一次「一键预存」，等确认弹窗出现。"""
        clicked = 0
        while clicked < 3:
            self.screenshot()
            if self.appear(GlobalGameAssets.I_UI_CONFIRM):
                return True
            if self.appear_then_click(self.I_ONCE_YC, interval=2.0):
                clicked += 1
                sleep(1.2)
                continue
            break
        if not clicked:
            logger.warning('同心队：没有找到「一键预存」按钮')
        return bool(self.appear(GlobalGameAssets.I_UI_CONFIRM))

    def confirm_yc_dialog(self) -> bool:
        logger.info('同心队：点击「确定」')
        clicked = 0
        while clicked < 3:
            self.screenshot()
            if not self.appear(GlobalGameAssets.I_UI_CONFIRM):
                return True
            if self.appear_then_click(GlobalGameAssets.I_UI_CONFIRM, interval=2.0):
                clicked += 1
                sleep(1.2)
                continue
            break
        logger.warning('同心队：预存确认弹窗没有关闭')
        return False

    def back_from_yc(self) -> bool:
        """步骤6：点左上角返回，回到同心队界面。"""
        logger.info('同心队：从预存界面返回')
        clicked = 0
        while clicked < 4:
            self.screenshot()
            if not self.appear(self.I_PAGE_YC):
                return True
            if self.appear_then_click(GlobalGameAssets.I_UI_BACK_YELLOW, interval=2.0):
                clicked += 1
                sleep(1.5)
                continue
            break
        logger.warning('同心队：没能从预存界面返回，尝试重新进同心队')
        return self.enter_tx_team()

    # ------------------------------------------------------------------
    # 步骤7-12：组队进房
    # ------------------------------------------------------------------
    def build_room(self) -> bool:
        if not self.ensure_tx_team_page():
            return False

        # 步骤7：集结 -> 选择集结口号
        if not self.open_slogan():
            return False

        # 步骤8：勾选队友 + 点御魂副本，集结！
        self.select_members()
        if not self.confirm_slogan():
            return False

        # 步骤9-12：副本 -> 选分类 -> 选层数 -> 创建队伍 -> 不公开 + 创建
        return self.enter_dungeon()

    def open_slogan(self) -> bool:
        """步骤7：点右下角「集结」，等「选择集结口号」弹窗。"""
        logger.info('同心队：点击右下角「集结」')
        clicked = 0
        timer = Timer(12).start()
        while clicked < 3:
            self.screenshot()
            if self.appear(self.I_SELECT_JIJIE):
                logger.info('同心队：「选择集结口号」已弹出')
                return True
            if self.appear_then_click(self.I_TX_TEAM_JJ, interval=2.0):
                clicked += 1
                timer.reset()
                continue
            if timer.reached():
                break
        logger.warning('同心队：没有打开「选择集结口号」弹窗')
        return False

    def _member_target(self) -> int:
        """集结队友数：配置保证只可能是 1 或 2（0 会让集结流程卡死，已在配置层归一到 1 名）。"""
        value = self.config.tong_xin_team.tx_team_config.member_number
        return 2 if value == MemberNumber.TWO else 1

    def select_members(self, number: int = None) -> bool:
        """步骤8：把弹窗里勾选的队友数量调整到配置值（最少 1 名）。"""
        if number is None:
            number = self._member_target()
        number = max(1, number)
        self.screenshot()
        checks = self._member_marks(self.I_MEMBER_CHECK)
        logger.info(f'同心队：弹窗内已勾选队友 {len(checks)} 名，需要 {number} 名')

        if len(checks) > number:
            for x, y in reversed(checks[number:]):
                self.device.click(x=x, y=y, control_name='tx_member_del')
            logger.info(f'同心队：已取消多余队友，保留 {number} 名')
            return self._wait_member_count(number)
        if len(checks) < number:
            return self._add_members(number - len(checks), len(checks), number)
        return True

    def _add_members(self, need: int, current: int, target: int) -> bool:
        """补选队友：直接点未勾选标记，每点一次复核数量。

        未勾选标记的数量就是还能加几个的上限，不够就停手，不盲点。
        """
        for _ in range(need):
            self.screenshot()
            marks = self._member_marks(self.I_MEMBER_UNCHECK)
            if not marks:
                logger.warning(
                    f'同心队：可勾选队友只剩 {current} 名，少于需要的 {target} 名'
                )
                return False
            x, y = marks[0]
            self.device.click(x=x, y=y, control_name='tx_member_add')
            if not self._wait_member_count(current + 1):
                logger.warning('同心队：补选队友没生效，按现有数量继续')
                return False
            current += 1
        logger.info(f'同心队：已补选至 {current} 名')
        return current == target

    def _member_marks(self, rule) -> list:
        """勾选标记的中心坐标（按 x 排序，服务端已做 NMS 去重）。"""
        matches = rule.match_all_any(
            self.device.image, frame_id=self.device.image_frame_id
        )
        return sorted((int(x + w / 2), int(y + h / 2)) for _, x, y, w, h in matches)

    def _member_count(self) -> int:
        """当前已勾选的队友数量。"""
        self.screenshot()
        return len(self._member_marks(self.I_MEMBER_CHECK))

    def _wait_member_count(self, expect: int, timeout: float = 3) -> bool:
        """等勾选数量变成期望值（点完要等界面渲染完才能数）。"""
        timer = Timer(timeout).start()
        while not timer.reached():
            if self._member_count() == expect:
                return True
            sleep(0.3)
        return False

    def confirm_slogan(self) -> bool:
        """步骤8：点「御魂副本，集结！」，等弹窗关闭。"""
        logger.info('同心队：点击「御魂副本，集结！」')
        clicked = 0
        while clicked < 3:
            self.screenshot()
            if not self.appear(self.I_SELECT_JIJIE):
                logger.info('同心队：集结口号已发出')
                return True
            if self.appear_then_click(self.I_YUHUN_JIJIE, interval=2.0):
                clicked += 1
                sleep(1.5)
                continue
            break
        logger.warning('同心队：没能点掉「选择集结口号」弹窗')
        return False

    def enter_dungeon(self) -> bool:
        """步骤9-12：副本列表 -> 选分类 -> 选层数 -> 创建队伍（不公开）。"""
        logger.info('同心队：点击右下角「副本」')
        clicked = 0
        while clicked < 3:
            self.screenshot()
            if self.appear(GeneralRoomAssets.I_CREATE_ROOM):
                logger.info('同心队：已进入副本列表')
                break
            self.click(self.C_TX_TEAM_FB, interval=2.0)
            clicked += 1

        if not self.wait_until_appear(GeneralRoomAssets.I_CREATE_ROOM, wait_time=10):
            logger.warning('同心队：没有进入副本列表')
            return False

        # 步骤10-11：点左侧副本分类（会带出难度浮层），再在浮层里选层数
        if not self.select_dungeon_category():
            logger.warning('同心队：难度浮层没有展开，层数沿用当前值')
        elif not self.select_layer():
            logger.warning('同心队：层数没有选中，沿用浮层当前层数')

        # 步骤12：创建队伍 -> 不公开 -> 创建
        if not self.create_room():
            return False
        self.ensure_private(room_mark=self.I_FIRE)
        if not self.create_ensure():
            return False

        # 等进入协战队伍（右下角「挑战」）
        if not self.wait_until_appear(self.I_FIRE, wait_time=25):
            logger.warning('同心队：创建后没有进入协战队伍')
            return False
        logger.info('同心队：已进入协战队伍，组队完成')
        return True

    # ------------------------------------------------------------------
    # 步骤10：副本分类（点一下会带出难度浮层）
    # ------------------------------------------------------------------
    def select_dungeon_category(self, max_attempt: int = 2) -> bool:
        """点左侧副本分类，并确认难度浮层已经展开。

        点已经选中的分类会把浮层收起来，所以点完要看浮层有没有展开，没展开再点一次。
        """
        for attempt in range(max_attempt):
            self.appear_then_click(self.I_DUNGEON_JUE_YE_HUO, interval=2.0)
            if self.wait_until_appear(self.I_LAYER_TOP, wait_time=3):
                logger.info(f'同心队：副本分类「{self.CATEGORY_NAME}」已选中')
                return True
            logger.info('同心队：难度浮层没展开，再点一次副本分类')
        logger.warning(f'同心队：副本分类「{self.CATEGORY_NAME}」没能展开难度浮层')
        return False

    def ensure_layer_flyout(self, timeout: float = 3) -> bool:
        """把难度浮层拖回顶部"""
        self.swipe(self.S_TX_LAYER_DOWN)
        if not self.wait_until_appear(self.I_LAYER_TOP, wait_time=timeout):
            logger.warning('同心队：难度浮层没有展开')
            return False
        # 拖完有惯性，等列表停下才能按行坐标点
        self.wait_until_pos_stable(self.I_LAYER_TOP, timeout=4)
        return True

    # ------------------------------------------------------------------
    # 步骤11：难度层数
    # ------------------------------------------------------------------
    def select_layer(self, max_attempt: int = 2) -> bool:
        """在难度浮层里点中预设层数。"""
        for attempt in range(max_attempt):
            if not self.ensure_layer_flyout():
                return False

            if self.ocr_appear_click(self.O_TX_LAYER, interval=1):
                logger.info(f'同心队：已选择难度「{self.O_TX_LAYER.keyword}」')
                return True
            logger.warning(f'同心队：第 {attempt + 1} 次点「{self.O_TX_LAYER.keyword}」没有认出来')

        return False

    # ------------------------------------------------------------------
    # 步骤13：反复挑战
    # ------------------------------------------------------------------
    def run_one_battle(self) -> bool:
        if not self.ensure_room():
            return False

        clicked = 0
        while clicked < 4:
            self.screenshot()
            if not self.appear(self.I_FIRE, threshold=0.7):
                break
            if self.appear_then_click(self.I_FIRE, interval=2.0, threshold=0.7):
                clicked += 1
                sleep(1.8)
                continue
            break

        self.screenshot()
        if self.appear(self.I_FIRE, threshold=0.7):
            logger.warning('同心队：点了「挑战」但没有进战斗')
            return False

        return self.run_general_battle(
            battle_key='tong_xin_team',
            exit_matcher=self._exit_matcher(),
        )

    def ensure_room(self, timeout: int = 20) -> bool:
        timer = Timer(timeout).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_FIRE, threshold=0.7):
                return True
            if timer.reached():
                logger.warning('同心队：没有回到协战队伍')
                return False
            sleep(1.5)

    def _exit_matcher(self):
        """战斗结束判定：回到「协战队伍」（挑战按钮）或者已经回到庭院。

        同心队打完有时会直接解散回庭院，只认「挑战」会让通用战斗在庭院上
        一直当结算页处理，于是走奖励页的兜底随机点击，点到右侧那列功能按钮。
        """
        return any_of(self.I_FIRE, GameUiAssets.I_CHECK_MAIN)

    def _reward_random_click_ltrb(self) -> tuple[bool, bool, bool, bool]:
        """结算兜底随机点击只允许点左侧空白区域。

        默认还包含右侧，但庭院右侧竖着活动/邮件/花合战/组队/御魂/卷轴
        一整列功能入口，卡顿时点进去就把界面带跑了；底部同理（图鉴~式神录）。
        """
        return (True, False, False, False)

    def exit_task(self, success: bool = True):
        try:
            self.leave_room()
            self.exit_team()
            self.back_to_main()
            # 回庭院后横幅还挂着「同心队集结状态中……」，要点 X 再确定才真正退出
            self.quit_tx_team_state()
        except Exception as exc:
            logger.warning(f'同心队：退出时出错 {exc}')
        self.set_next_run(task='TongXinTeam', success=success, finish=True)
        raise TaskEnd('TongXinTeam')

    def quit_tx_team_state(self, timeout: int = 25) -> bool:
        """庭院顶部横幅点 X → 「是否退出集结？」弹窗点确定。

        横幅不在了就直接返回（说明已经不在集结状态）。
        """
        logger.info('同心队：退出同心队集结状态')
        timer = Timer(timeout).start()
        clicked_x = 0
        while not timer.reached():
            self.screenshot()
            if self.appear(GlobalGameAssets.I_UI_CONFIRM):
                self.appear_then_click(GlobalGameAssets.I_UI_CONFIRM, interval=2.0)
                sleep(1.5)
                continue
            if self.appear(self.I_TX_QUIT_X):
                if clicked_x >= 3:
                    logger.warning('同心队：X 点了 3 次都没弹出确认框')
                    return False
                self.appear_then_click(self.I_TX_QUIT_X, interval=2.0)
                clicked_x += 1
                logger.info('同心队：点横幅上的 X')
                sleep(1.8)
                continue
            if clicked_x:
                logger.info('同心队：已退出同心队集结状态')
            else:
                logger.info('同心队：庭院没有同心队横幅，不需要退出')
            return True
        logger.warning('同心队：退出集结状态超时')
        return False

    def leave_room(self) -> bool:
        """从协战队伍退回同心队列表。"""
        clicked = 0
        while clicked < 6:
            self.screenshot()
            if not self.appear(self.I_FIRE, threshold=0.7):
                return True
            if self.appear_then_click(self.I_GI_SURE, interval=2.0):
                clicked += 1
                sleep(1.5)
                continue
            if self.appear_then_click(self.I_GR_BACK_YELLOW, interval=2.0):
                clicked += 1
                sleep(1.8)
                continue
            break
        return False

    def back_to_main(self) -> bool:
        """一路点左上角返回，能回到庭院最好，回不去也不影响任务收尾。"""
        for _ in range(4):
            self.screenshot()
            if self.appear(GameUiAssets.I_CHECK_MAIN):
                return True
            if self.appear_then_click(self.I_GR_BACK_YELLOW, interval=2.0):
                sleep(1.8)
                continue
            break
        return False


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()
    t.run()
