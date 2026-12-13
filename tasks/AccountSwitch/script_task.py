from datetime import datetime, timedelta

from module.exception import TaskEnd
from module.logger import logger
from tasks.Component.SwitchAccount.switch_account import SwitchAccount
from tasks.AccountSwitch.assets import AccountSwitchAssets
from tasks.AccountSwitch.config import AccountSwitch
from tasks.GameUi.game_ui import GameUi


class ScriptTask(GameUi, AccountSwitchAssets):
    conf: AccountSwitch = None

    def run(self):
        self.conf = self.config.account_switch
        cfg = self.conf.account_switch_config
        accounts = [a for a in self.conf.account_list if a.is_valid()]
        if not accounts:
            logger.warning('AccountSwitch: 没有配置有效账号，退出')
            raise TaskEnd('AccountSwitch')

        # 指针不能超出真实可切的账号
        total = min(len(accounts), cfg.switch_account_count)
        # 一圈切完后, 下一轮专门重试本圈失败的账号
        if cfg.round_complete_pending:
            self._run_failed_retry(accounts, total)
            raise TaskEnd('AccountSwitch')

        current_index = self._get_current_index(total)
        target = accounts[current_index]
        logger.hr(
            'AccountSwitch: 切换到 %s-%s（第 %d/%d 个号）'
            % (target.character, target.svr, current_index + 1, total),
            2,
        )

        success = SwitchAccount(self.config, self.device, target).switchAccount()
        next_index = (current_index + 1) % total
        if not success:
            logger.warning(
                'AccountSwitch: 切换到 %s-%s 失败，本轮结束'
                % (target.character, target.svr),
            )
            self._record_failed_account(cfg, current_index)
        # 失败也推进指针, 免得每次都卡在同一个号
        self._set_current_index(next_index)

        if not success:
            self._finish_round(cfg, next_index == 0, total)
            raise TaskEnd('AccountSwitch')

        logger.info('AccountSwitch: %s-%s 登录成功' % (target.character, target.svr))
        if cfg.trigger_all_enabled_tasks:
            self._trigger_all_enabled_tasks()

        # 指针回到 0 = 一圈切完
        self._finish_round(cfg, next_index == 0, total)
        raise TaskEnd('AccountSwitch')

    def _record_failed_account(self, cfg, index: int) -> None:
        """记录本圈切号失败的账号索引, 供圈尾重试。"""
        if index not in cfg.failed_account_indexes:
            cfg.failed_account_indexes = [*cfg.failed_account_indexes, index]
        self.config.save()

    def _finish_round(self, cfg, round_complete: bool, total: int) -> None:
        """收尾排期: 圈尾优先安排失败号重试轮, 其余沿用既有调度行为。"""
        pending = cfg.failed_account_indexes
        if round_complete and pending and cfg.retry_failed_account_enable and total > 1:
            cfg.round_complete_pending = True
            self.config.save()
            retry_at = datetime.now().replace(microsecond=0) + timedelta(seconds=30)
            self.set_next_run(task='AccountSwitch', server=False, target=retry_at)
            logger.info('AccountSwitch: 一圈切完，30 秒后重试 %d 个失败账号' % len(pending))
            return
        # 圈尾之外: 保留失败记录等圈尾统一重试
        if not round_complete and cfg.retry_failed_account_enable and total > 1:
            self.set_next_run(task='AccountSwitch', success=True, finish=True)
            return
        # 圈尾但无需重试 / 关闭重试 / 单账号: 收掉残留状态
        self._clear_round_state(cfg)
        if round_complete and total > 1:
            tomorrow = datetime.now().replace(microsecond=0) + timedelta(days=1)
            self.set_next_run(task='AccountSwitch', server=False, target=tomorrow)
            logger.info('AccountSwitch: 已切完一轮 %d 个号，下次运行 1 天后' % total)
        else:
            self.set_next_run(task='AccountSwitch', success=True, finish=True)

    def _clear_round_state(self, cfg) -> None:
        """清掉本圈失败记录与重试轮标记。"""
        if cfg.round_complete_pending or cfg.failed_account_indexes:
            cfg.round_complete_pending = False
            cfg.failed_account_indexes = []
            self.config.save()

    def _run_failed_retry(self, accounts, total: int) -> None:
        """重试本圈失败的账号; 仍失败则按需推送, 之后收工等 1 天。"""
        cfg = self.conf.account_switch_config
        indexes = list(cfg.failed_account_indexes)
        logger.hr('AccountSwitch: 重试 %d 个切号失败的账号' % len(indexes), 2)
        still_failed = []
        for index in indexes:
            if index < 0 or index >= total or index >= len(accounts):
                continue
            account = accounts[index]
            logger.info(
                'AccountSwitch: 重试 %s-%s' % (account.character, account.svr)
            )
            if not SwitchAccount(self.config, self.device, account).switchAccount():
                still_failed.append(account)
            # 重试轮连续切多号, 触发任务会打在最后一个号上, 故只补切号
        cfg.round_complete_pending = False
        cfg.failed_account_indexes = []
        self.config.save()
        if still_failed:
            logger.warning(
                'AccountSwitch: 重试后仍有 %d 个账号切号失败' % len(still_failed)
            )
            self._push_failed_accounts(still_failed)
        tomorrow = datetime.now().replace(microsecond=0) + timedelta(days=1)
        self.set_next_run(task='AccountSwitch', server=False, target=tomorrow)
        logger.info('AccountSwitch: 重试轮结束，下次运行 1 天后')

    def _push_failed_accounts(self, accounts) -> None:
        """推送最终切号失败的账号信息(带账号邮箱)。"""
        cfg = self.conf.account_switch_config
        if not cfg.switch_fail_push_enable:
            return
        lines = [
            '切号失败（%d个账号，重试后仍失败）：' % len(accounts),
        ]
        for account in accounts:
            lines.append(
                '%s-%s %s'
                % (account.character, account.svr, account.account)
            )
            logger.info(lines[-1])
        self.config.notifier.push(
            title='切号失败',
            content='%s\n%s' % (self.config.config_name, '\n'.join(lines)),
        )

    def _get_current_index(self, count: int) -> int:
        """读取指针, 越界归零"""
        cfg = self.conf.account_switch_config
        index = getattr(cfg, 'current_index', 0)
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = 0
        if index < 0 or index >= count:
            index = 0
        return index

    def _set_current_index(self, index: int) -> None:
        """保存指针"""
        cfg = self.conf.account_switch_config
        cfg.current_index = index
        self.config.save()
        logger.info('AccountSwitch: 指针推进到 %d' % index)

    def _trigger_all_enabled_tasks(self) -> None:
        """把所有已启用任务的运行时间置为现在"""
        now = datetime.now().replace(microsecond=0)
        triggered = []
        for key, value in self.config.model.dict().items():
            if not isinstance(value, dict):
                continue
            scheduler = value.get('scheduler')
            if not scheduler or not scheduler.get('enable'):
                continue
            # 跳过自己和 restart
            if key in ('account_switch', 'restart'):
                continue
            if self.config.model.deep_set(
                self.config.model, keys=f'{key}.scheduler.next_run', value=now
            ):
                triggered.append(key)
        if triggered:
            self.config.save()
            logger.info(
                'AccountSwitch: 已触发 %d 个任务立即执行 -> %s'
                % (len(triggered), ', '.join(triggered)),
            )
        else:
            logger.info('AccountSwitch: 没有其它已启用任务可触发')

    def save_config(self):
        self.config.save()


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas4')
    d = Device(c)
    t = ScriptTask(c, d)
    t.run()
