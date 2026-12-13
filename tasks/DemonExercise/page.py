from tasks.Component.RightActivity.assets import RightActivityAssets
from tasks.GameUi.page import Page, any_of, page_main, page_shikigami_records
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.DemonExercise.assets import DemonExerciseAssets

# 逢魔演武主界面
page_demon_exercise = Page(
    any_of(DemonExerciseAssets.I_DEX_TO_BATTLE, DemonExerciseAssets.I_DEX_TO_DELEGATION)
)
page_demon_exercise.add_enter_failure_hooks(RightActivityAssets.I_TOGGLE_BUTTON)
page_demon_exercise.connect(
    page_main, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_demon_exercise->page_main"
)
page_main.connect(
    page_demon_exercise,
    DemonExerciseAssets.I_MAIN_GOTO_DEMON_EXERCISE,
    key="page_main->page_demon_exercise",
)

# 演武挑战界面
page_demon_exercise_battle = Page(
    any_of(
        DemonExerciseAssets.I_DEX_FIRE,
        DemonExerciseAssets.I_DEX_LOCK,
        DemonExerciseAssets.I_DEX_UNLOCK,
    )
)
page_demon_exercise_battle.connect(
    page_demon_exercise,
    GlobalGameAssets.I_UI_BACK_YELLOW,
    key="page_demon_exercise_battle->page_demon_exercise",
)
page_demon_exercise.connect(
    page_demon_exercise_battle,
    DemonExerciseAssets.I_DEX_TO_BATTLE,
    key="page_demon_exercise->page_demon_exercise_battle",
)
