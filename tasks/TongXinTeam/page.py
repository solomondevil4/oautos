from tasks.GameUi.default_pages import page_tx_team
from tasks.GameUi.page_definition import Page
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.TongXinTeam.assets import TongXinTeamAssets

# 预存页面
page_yc = Page(TongXinTeamAssets.I_PAGE_YC, category="global")
page_yc.connect(
    page_tx_team,
    GlobalGameAssets.I_UI_BACK_YELLOW,
    key="page_yc->page_tx_team",
)
page_tx_team.connect(
    page_yc,
    TongXinTeamAssets.I_PAGE_TX_TEAM_GOTO_PAGE_YC,
    key="page_tx_team->page_yc",
)
