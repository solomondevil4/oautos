from tasks.GameUi.default_pages import page_main
from tasks.GameUi.matcher import any_of
from tasks.GameUi.page_definition import Page
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.AssistBattle.assets import AssistBattleAssets
from tasks.Component.RightActivity.assets import RightActivityAssets

# 签到领式神活动
page_sign_act = Page(AssistBattleAssets.I_CHECK_SIGN_ACT)
page_sign_act.add_enter_failure_hooks(RightActivityAssets.I_TOGGLE_BUTTON)
page_main.connect(
    page_sign_act,
    AssistBattleAssets.I_MAIN_GOTO_SIGN_ACT,
    key='page_main->page_sign_act',
)
page_sign_act.connect(
    page_main,
    GlobalGameAssets.I_UI_BACK_YELLOW,
    key='page_sign_act->page_main',
)
