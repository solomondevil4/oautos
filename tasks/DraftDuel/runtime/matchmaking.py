"""协同对弈：matchmaking。"""

import os
import re
import time
from datetime import datetime
from module.exception import GameNotRunningError
from module.logger import logger
from tasks.DraftDuel.config import DraftMatchMode
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.SwitchAccount.assets import SwitchAccountAssets
from tasks.GameUi.assets import GameUiAssets


class DraftDuelMatchmakingMixin:
    def _save_draft_error_snapshot(self, reason: str, error: Exception | None = None):
        """在匹配异常退出或超时时保存最近截图与简易错误报告，供后续排查。"""
        try:
            save_error = bool(getattr(getattr(getattr(self.config, 'script', None), 'error', None), 'save_error', True))
            if not save_error:
                return
            from module.base.utils import save_image
            from module.handler.sensitive_info import (
                handle_sensitive_image,
                handle_sensitive_logs,
            )
            from module.server.error_report import build_error_report
            from module.server.log_service import build_error_log_dir_name

            os.makedirs('./log/error', exist_ok=True)
            config_name = getattr(self.config, 'config_name', '') or 'DraftDuel'
            folder_name = build_error_log_dir_name(config_name, int(time.time() * 1000))
            folder = f'./log/error/{folder_name}'
            logger.warning(f'Saving error: {folder}')
            os.makedirs(folder, exist_ok=True)

            deque = getattr(self.device, 'screenshot_deque', None)
            screenshots = list(deque) if deque else []
            if not screenshots and getattr(self.device, 'image', None) is not None:
                screenshots = [{'time': datetime.now(), 'image': self.device.image}]

            latest_image = None
            for data in screenshots:
                image_time = datetime.strftime(data['time'], '%Y-%m-%d_%H-%M-%S-%f')
                latest_image = handle_sensitive_image(data['image'])
                save_image(latest_image, f'{folder}/{image_time}.png')

            lines = []
            log_file = getattr(logger, 'log_file', None)
            if log_file and os.path.exists(log_file):
                with open(log_file, 'r', encoding='utf-8') as f:
                    raw_lines = f.readlines()
                start = 0
                for index, line in enumerate(raw_lines):
                    if re.match('^═{15,}$', line.strip(' \r\t\n')):
                        start = index
                lines = handle_sensitive_logs(raw_lines[max(0, start - 2):])

            report = build_error_report(
                config_name=config_name,
                task='DraftDuel',
                error=error or RuntimeError(reason),
                config=self.config,
                image=latest_image,
                log_text=''.join(lines),
            )
            with open(f'{folder}/report.md', 'w', encoding='utf-8') as f:
                f.write(report)
        except Exception as exc:
            logger.warning(f'DraftDuel failed to save error snapshot: {exc}')

    def _is_outside_match_page(self) -> bool:
        """确认是否已退回到町中或庭院，排除对弈页内的误判。"""
        if self.appear(GameUiAssets.I_CHECK_TOWN):
            return True
        if self.appear(GameUiAssets.I_CHECK_MAIN) and not self.appear(GameUiAssets.I_DRAFT_DUEL):
            return True
        return False

    def _abort_if_client_offline(self, login_streak: int, last_app_check: float, now: float) -> tuple[int, float]:
        """检测掉线、进程退出或退回登录页，命中时上报并交由 Restart 处理。"""
        app_lost_login = getattr(self.device, 'app_lost_login', None)
        if callable(app_lost_login) and app_lost_login():
            self._publish_draft_abort('客户端已掉线或返回登录界面')
            self._save_draft_error_snapshot('DraftDuel client dropped back to login popup')
            raise GameNotRunningError('DraftDuel client dropped back to login')

        if self.appear(SwitchAccountAssets.I_CHECK_LOGIN_FORM):
            login_streak += 1
            if login_streak >= 2:
                self._publish_draft_abort('客户端已退回登录界面')
                self._save_draft_error_snapshot('DraftDuel client returned to login page')
                raise GameNotRunningError('DraftDuel client returned to login page')
        else:
            login_streak = 0

        if now - last_app_check >= 5:
            last_app_check = now
            app_is_running = getattr(self.device, 'app_is_running', None)
            if callable(app_is_running) and not app_is_running():
                self._publish_draft_abort('游戏进程已退出')
                self._save_draft_error_snapshot('DraftDuel game process stopped')
                raise GameNotRunningError('DraftDuel game not running')
        return login_streak, last_app_check

    def _match_battle(self) -> bool | str:
        """交换名单后匹配；取消必须确认回到待匹配页面才能重开。"""
        leader = self.config.draft_duel.draft_duel_config.match_mode != DraftMatchMode.MEMBER
        limit = self.config.draft_duel.draft_duel_config.match_wait_seconds
        state = getattr(self, '_draft_match_state', None) or {}
        attempts = state.get('attempts', 0)
        active_wall = state.get('active_wall')
        click_wall = state.get('click_wall')
        current = time.monotonic()
        active_since = current - max(0, time.time() - active_wall) if active_wall is not None else None
        click_started = current - max(0, time.time() - click_wall) if click_wall is not None else None
        cancelling = state.get('cancelling', False)
        last_battle_click = None
        progress_deadline = time.monotonic() + 600
        outside_streak = 0
        login_streak = 0
        last_app_check = current
        while True:
            self._draft_match_state = dict(attempts=attempts, active_wall=active_wall,
                                           click_wall=click_wall, cancelling=cancelling)
            self.device.stuck_record_clear()
            self.screenshot()
            self._save_draft_checkpoint('rank')
            now = time.monotonic()
            if not leader and self.appear(self.I_LEADER_EXIT):
                self._leave_draft_team('队长已离队')
                return False
            if self._dismiss_draft_lobby_overlay() is True:
                outside_streak = login_streak = 0
                time.sleep(0.3)
                continue
            # 大轮结束已退回大厅时本轮队伍作废，交还主流程重新组队邀请。
            self._observe_duel_lobby()
            if self.appear(self.I_WAIT_FIGHT_LOBBY):
                self._draft_match_state = None
                self._save_draft_checkpoint('lobby')
                logger.info('DraftDuel returned to team lobby during matching; resume next big round')
                return 'lobby'
            # 取消返回页时“匹配中”标志可能仍命中，开始按钮优先证明已回到待匹配页。
            cancel_returned = leader and cancelling and self.appear(self.I_LOBBY_BATTLE)
            if cancel_returned:
                cancelling = False
                active_since = active_wall = None
                click_started = click_wall = None
                last_battle_click = None
                progress_deadline = now + 600
                logger.info(f'DraftDuel match cancellation confirmed after attempt {attempts}/3')
            recognized = False
            if self.appear(self.I_EXIT_CANCEL):
                recognized = True
                self.appear_then_click(self.I_EXIT_CANCEL, interval=1)
            elif not cancel_returned and self.appear(self.I_FIGHT_WAIT):
                recognized = True
                self._begin_small_game()
                if active_since is None:
                    active_since = now
                    active_wall = time.time()
                    click_started = None
                    click_wall = None
                    last_battle_click = None
                    if leader:
                        attempts += 1
                        logger.info(f'DraftDuel matching attempt {attempts}/3, timeout={limit}s')
                    progress_deadline = now + limit + 600
                if leader and now - active_since >= limit:
                    cancelling = True
                    self.appear_then_click(self.I_FIGHT_CANCEL_WAIT_LEADER, interval=1)
            elif cancel_returned or self._is_draft_rank_page():
                recognized = True
                self._observe_victory_count()
                require_auto = getattr(self, 'draft_finished_small_games', 0) > 0
                if require_auto:
                    # 每帧重新确认，点击后必须在后续截图看到 auto_right。
                    self._draft_auto_ready_after = (
                        self.draft_finished_small_games if self.appear(self.I_AUTO_RIGHT) else None)
                    if self._draft_auto_ready_after is None:
                        self.appear_then_click(self.I_AUTO_DOWN, interval=1)
                    else:
                        self._release_deployment_templates()
                if not self._sync_draft_state(require_auto=require_auto) or (
                        require_auto and self._draft_auto_ready_after is None):
                    if now >= progress_deadline:
                        logger.warning('DraftDuel waiting for peer roster timed out')
                        self._save_draft_error_snapshot('DraftDuel waiting for peer roster timed out')
                        return False
                    outside_streak = login_streak = 0
                    time.sleep(0.3)
                    continue
                if (not getattr(self, 'draft_planned_lineup', ())
                        and getattr(self, 'draft_small_game', 0) == 0):
                    try:
                        if self._selection_cooperation_enabled():
                            if not self._prepare_captain_lineup():
                                self._log_sync_wait('等待队长下发首次上阵名单')
                                outside_streak = login_streak = 0
                                time.sleep(0.3)
                                continue
                        else:
                            self.draft_planned_lineup = tuple(self._deployment_plan())
                    except ValueError as exc:
                        logger.warning(f'DraftDuel pre-match lineup unavailable: {exc}')
                        self._leave_draft_team('无法规划上阵名单', success=False)
                        return False
                    logger.info(f'DraftDuel pre-match lineup: {self.draft_planned_lineup}')
                    self._save_draft_checkpoint('rank')
                if leader and active_since is None and not cancelling:
                    if attempts >= 3:
                        self._finish_match_timeout()
                    if click_started is None:
                        click_started = now
                        click_wall = time.time()
                    if now - click_started >= 30:
                        logger.warning('DraftDuel battle button retried for 30s without entering matching')
                        self._save_draft_error_snapshot('DraftDuel battle button retried for 30s without entering matching')
                        return False
                    if last_battle_click is None or now - last_battle_click >= 3:
                        self.appear_then_click(self.I_LOBBY_BATTLE, interval=3)
                        last_battle_click = now
            elif self.appear(self.I_POST_DRAFT_FIGHT):
                self._begin_small_game()
                self._draft_matching_bout_active = False
                self._draft_match_state = None
                return True
            elif any(self.appear(rule) for rule in (
                    self._battle_info_rule(),
                    GeneralBattleAssets.I_PREPARE_HIGHLIGHT,
                    GeneralBattleAssets.I_PREPARE_DARK)):
                self._draft_match_state = None
                return True
            if recognized:
                outside_streak = login_streak = 0
            else:
                login_streak, last_app_check = self._abort_if_client_offline(login_streak, last_app_check, now)
                if self._is_outside_match_page():
                    outside_streak += 1
                    if outside_streak >= 3:
                        logger.warning('DraftDuel matching left duel unexpectedly; confirmed town/main page for 3 frames')
                        self._publish_draft_abort('匹配阶段已退回庭院或町中')
                        self._save_draft_error_snapshot('DraftDuel matching left to town or main page')
                        return False
                else:
                    outside_streak = 0
            if click_started is not None and active_since is None and now - click_started >= 30:
                logger.warning('DraftDuel battle button retried for 30s without entering matching')
                self._save_draft_error_snapshot('DraftDuel battle button retried for 30s without entering matching')
                return False
            if now >= progress_deadline:
                logger.warning('DraftDuel matching page made no progress for 600s')
                self._save_draft_error_snapshot('DraftDuel matching page made no progress for 600s')
                return False
            time.sleep(0.3)
