from time import sleep

from tasks.Component.SwitchAccount.assets import SwitchAccountAssets
from tasks.base_task import BaseTask
from module.logger import logger


class ExitGame(BaseTask, SwitchAccountAssets):

    def exitGame(self):
        logger.info("start game exit")
        # 打开该页面比较慢 如果interval短 将发生异常；
        # 庭院左侧聊天栏展开时会遮挡左上角头像 C_SA_EG_PROFILE_PHOTO，先识别并收起再点。
        while 1:
            self.screenshot()
            if self.appear(self.I_SA_USER_CENTER_PROFILE):
                break
            if self.appear_then_click(self.I_SA_CHAT_COLLAPSE, interval=1.5):
                sleep(0.6)
                continue
            self.click(self.C_SA_EG_PROFILE_PHOTO, interval=3)
        self.ui_click(self.I_SA_USER_CENTER, self.I_SA_SWITCH_ACCOUNT_BTN, 6)
        self.ui_click_until_disappear(self.I_SA_SWITCH_ACCOUNT_BTN, 3)
