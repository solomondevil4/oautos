from adbutils import device

from module.config.config import Config
from module.device.device import Device
from tasks.Component.SwitchAccount.assets import SwitchAccountAssets
from tasks.Component.SwitchAccount.exit_game import ExitGame
from tasks.Component.SwitchAccount.login_account import LoginAccount
from tasks.Component.SwitchAccount.switch_account_config import AccountInfo
from tasks.Component.Login.service import LoginService
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_login

from module.logger import logger


class SwitchAccount(LoginAccount, ExitGame, GameUi, SwitchAccountAssets):

    def __init__(self, config: Config, device: Device, to: AccountInfo, frm: AccountInfo = None):
        """

        @param config:
        @type config:
        @param device:
        @type device:
        @param to: 要登录的账号信息
        @type to:
        @param frm: 上一个账号信息 ,避免关键字from
        @type frm:
        """
        super().__init__(config, device)
        self.to_account_info = to
        self.from_account_info = frm

    def switchAccount(self):
        logger.info("start switchAccount %s-%s", self.to_account_info.character, self.to_account_info.svr)
        # 判断所处界面
        curPage = self.get_current_page()

        if curPage != page_login and curPage != page_main:
            self.goto_page(page_main)
            curPage = self.get_current_page()
        if curPage == page_main:
            self.exitGame()

        # 处于登录界面
        if not self.login(self.to_account_info):
            return False
        logger.info("%s login suc", self.to_account_info.character)
        # 处理位于登录界面各种奇葩弹窗
        login_handler = LoginService(config=self.config, device=self.device)
        login_handler.set_specific_usr(self.to_account_info.svr)
        login_handler.app_handle_login()

        return True


def find_end_switch_account(accounts, character: str, svr: str = ''):
    """在账号列表里按「角色名 + 服务器」找完整账号信息，找不到返回 None。

    svr 为空时只比对角色名，命中第一个即返回；填了 svr 就要求两者都相同。
    """
    fuzzy = None
    for account in accounts or []:
        if account.character != character:
            continue
        if not svr:
            if fuzzy is None:
                fuzzy = account
            continue
        if account.svr == svr:
            return account
    if fuzzy is not None:
        logger.info(
            'End switch matched %s by character only (svr not configured)', character
        )
    return fuzzy


def switch_to_end_account(
    config,
    device,
    accounts,
    *,
    enabled: bool,
    character: str,
    svr: str,
    source_name: str,
    skip_if_account=None,
) -> bool:
    """将游戏切回配置中指定的收尾账号，失败只打 warning 不抛异常。"""
    if not enabled:
        return False
    target_char = (character or '').strip()
    target_svr = (svr or '').strip()
    if not target_char:
        logger.warning(
            'End switch is enabled (%s) but end_switch_character is empty, skip switching back',
            source_name,
        )
        return False
    target = find_end_switch_account(accounts, target_char, target_svr)
    if target is None:
        logger.warning(
            'End switch target %s-%s not found in %s account list, stay in current account',
            target_char,
            target_svr or '(any)',
            source_name,
        )
        return False
    if skip_if_account is not None and (
        skip_if_account.character == target.character
        and skip_if_account.svr == target.svr
        and skip_if_account.account == target.account
    ):
        logger.info(
            'Current session is already on end switch target %s-%s, skip redundant relogin',
            target.character,
            target.svr,
        )
        return True
    logger.hr('Switch back to %s-%s' % (target.character, target.svr), 2)
    try:
        # 清理前序流程可能遗留的卡死/多击计数，避免异常收尾切号被旧点击历史误杀
        device.stuck_record_clear()
        device.click_record_clear()
        switched = SwitchAccount(config, device, target).switchAccount()
    except Exception as e:
        logger.warning(
            'End switch back to %s-%s raised %s: %s; stay in current account',
            target.character,
            target.svr,
            type(e).__name__,
            e,
        )
        return False
    if not switched:
        logger.warning(
            'End switch back to %s-%s failed, stay in current account',
            target.character,
            target.svr,
        )
        return False
    logger.info('End switch back to %s-%s success', target.character, target.svr)
    return True


if __name__ == '__main__':
    config = Config('oas1')
    device=Device()
    toAccount=AccountInfo(account="email0@163.com", account_alias="emailO#emailo", apple_or_android=True, character="粘贴", svr="立秋夕烛")
    sa=SwitchAccount(config,device,toAccount)
    sa.switchAccount()
