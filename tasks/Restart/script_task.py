# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time
from datetime import datetime

from module.base.timer import Timer
from module.exception import (
    RequestHumanTakeover,
    TaskEnd,
    GameNotRunningError,
    GameStuckError,
    GameTooManyClickError,
)
from module.logger import logger
from tasks.Component.Login.service import LoginService
from tasks.Restart.server_update import delay_pending_tasks_for_server_update, is_server_update_window
from tasks.base_task import BaseTask

# 桌面客户端「启动+登录」的就地重试轮数：Restart 就是负责启动客户端的任务，
# 起不来必须自己扛住，抛给调度器会形成无限重启循环
DESKTOP_RESTART_ATTEMPTS = 3

# 下一个任务是切号时, 只要游戏起到登录界面就算重启成功, 登录由切号任务自己走
SWITCH_ACCOUNT_TASKS = ('AccountSwitch', 'AssistBattle', 'FindJade')


class ScriptTask(BaseTask):
    def _set_runtime_outcome(self, status: str, wait_until: datetime | None = None) -> None:
        outcome = {
            'task': 'Restart',
            'status': status,
        }
        if wait_until is not None:
            outcome['wait_until'] = wait_until
        self.config.task_runtime_outcome = outcome

    def run(self) -> None:
        """
        主要就是登录的模块
        :return:
        """
        try:
            self.recover_app()
            self.finish_recovery()
        except RequestHumanTakeover:
            if not self.delay_pending_tasks(reason='login failed during Restart recovery'):
                raise
        raise TaskEnd

    def app_stop(self):
        logger.hr('App stop')
        self.device.app_stop()

    def app_start(self):
        logger.hr('App start')
        if self.device.is_desktop:
            self._desktop_start_and_login()
            return
        self.device.app_start()
        self.device.wait_app_start_ready()
        if self._next_task_is_switch_account():
            self._wait_for_login_page()
            return
        LoginService(config=self.config, device=self.device).app_handle_login()

    def _next_task_is_switch_account(self) -> bool:
        """下一个任务是切号时, 登录界面就够了, 不必进庭院。"""
        try:
            pending = self.config.pending_task
        except Exception:
            return False
        # pending_task[0] 是当前正在跑的任务(Restart), 要看它后面的
        for func in pending[1:]:
            if func.command in SWITCH_ACCOUNT_TASKS:
                logger.info('Next task is %s, only login page is required', func.command)
                return True
            break
        return False

    def _wait_for_login_page(self) -> None:
        """等游戏起到登录界面(出现 CADPA 标志)即算重启成功。"""
        from tasks.Component.SwitchAccount.assets import SwitchAccountAssets

        timer = Timer(60).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(SwitchAccountAssets.I_CHECK_LOGIN_FORM):
                logger.info('Login page reached, restart done for switch account task')
                return
            time.sleep(1)
        logger.warning('Login page not reached in 60s, fallback to normal login')
        LoginService(config=self.config, device=self.device).app_handle_login()

    def app_restart(self):
        logger.hr('App restart')
        # 桌面：客户端可能刚被自动启动（停在登录页），先停掉会白关一次再重开
        if self.device.is_desktop:
            self._desktop_start_and_login()
            return
        self.device.app_stop()
        self.app_start()

    def recover_app(self):
        # 桌面没有 adb 生命周期（app_is_alive 走 pidof 必然失败）：按配置决定窗口在时是否强杀重拉
        if self.device.is_desktop:
            if self.config.script.desktop.restart_when_window_exists:
                logger.info('Desktop recovery: force restart then login')
                self._desktop_restart_and_login()
            else:
                logger.info('Desktop recovery: ensure client running then login')
                self._desktop_start_and_login()
            return

        if not self.device.app_is_alive():
            logger.info('Recovery branch: game process not alive and not in foreground -> full restart')
            self.app_restart()
            return

        if self.device.app_is_running():
            logger.info('Recovery branch: game process alive and in foreground -> full restart')
            self.app_restart()
            return

        logger.info('Recovery branch: game process alive but in background -> bring to foreground')
        self.app_start()

    def _desktop_start_and_login(self) -> None:
        """桌面模式：启动客户端并登录，起不来就就地重建，不把异常抛给调度器。

        Restart 就是负责启动客户端的任务：GameNotRunningError / GameStuckError
        抛出去会被 script.py 接住再 task_call('Restart')，形成无限重启循环
        （每轮日志都「正常」，比直接崩更难排查），因此必须在这里就地消化。
        """
        for attempt in range(1, DESKTOP_RESTART_ATTEMPTS + 1):
            try:
                self.device.app_start()
                LoginService(config=self.config, device=self.device).app_handle_login()
                return
            except (GameNotRunningError, GameStuckError, GameTooManyClickError) as e:
                logger.warning(f'桌面客户端启动后仍未就绪（第 {attempt}/{DESKTOP_RESTART_ATTEMPTS} 轮）: {e}')
                # 每轮失败都清掉本轮客户端，否则残留窗口会干扰下一轮的新窗口识别
                logger.info('清理本轮残留客户端')
                if not self.device.desktop_stop_client():
                    # 关不掉就别重建：残留窗口会让下一轮绑错句柄，越试越乱
                    logger.critical('桌面客户端无法关闭，残留进程会干扰重建，请手动结束该进程')
                    raise RequestHumanTakeover
        logger.critical(f'桌面客户端连续 {DESKTOP_RESTART_ATTEMPTS} 轮启动失败，请检查客户端与机器状态')
        raise RequestHumanTakeover

    def _desktop_restart_and_login(self) -> None:
        """桌面模式：既有窗口就强杀重拉（真正的重启），不存在则只确保启动。

        刚拉起的实例（网易 logo 先出、窗口标题后出，ensure_launched 在标题一出现就绑定）
        不该再杀一次，否则会唤起两次客户端 —— 由 desktop_window_is_own_launch 区分。
        """
        if self.device.desktop_window_exists():
            if self.device.desktop_window_is_own_launch():
                logger.info('桌面客户端窗口存在，但这是本轮刚拉起的实例，跳过强制重启')
            else:
                logger.info('桌面客户端窗口存在，执行强制重启')
                if not self.device.desktop_stop_client():
                    logger.error('桌面客户端窗口存在但无法关闭，拒绝重建以免多开')
                    raise RequestHumanTakeover(
                        '桌面客户端窗口存在但无法关闭，请手动结束该进程后重试')
        self._desktop_start_and_login()

    def finish_recovery(self):
        self.set_next_run(task='Restart', success=True, finish=True, server=True)
        if self.config.model.restart.restart_config.enable_daily:
            self.config.task_call('DailyTrifles')
        self._set_runtime_outcome(status='recovered')

    def delay_pending_tasks(self, reason: str) -> bool:
        """
        仅在早间登录失败时，统一延后待执行任务。
        @return:
        """
        if not is_server_update_window():
            return False
        delay_target = delay_pending_tasks_for_server_update(self.config, reason=reason)
        self._set_runtime_outcome(status='server_update_delayed', wait_until=delay_target)
        return True


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    config = Config('oas1')
    device = Device(config)
    task = ScriptTask(config, device)
    task.app_restart()
