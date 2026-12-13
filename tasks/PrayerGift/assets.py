from module.atom.click import RuleClick
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr


class PrayerGiftAssets:
    # Click Rule Assets
    # 奖励/购买成功弹窗旁侧安全区域点击
    C_SAFE_SIDE_CLICK = RuleClick(roi_front=(110, 330, 70, 120), roi_back=(110, 330, 70, 120), name="prayer_safe_side_click")
    # 分享全屏海报右上角红X兜底点击区域
    C_SHARE_CLOSE_FALLBACK = RuleClick(roi_front=(1200, 42, 34, 34), roi_back=(1200, 42, 34, 34), name="prayer_share_close_fallback")
    # 第1/2/3天礼物图标正中心点击区域
    C_DAY_1 = RuleClick(roi_front=(328, 526, 28, 28), roi_back=(328, 526, 28, 28), name="prayer_day_1")
    C_DAY_2 = RuleClick(roi_front=(408, 526, 28, 28), roi_back=(408, 526, 28, 28), name="prayer_day_2")
    C_DAY_3 = RuleClick(roi_front=(486, 526, 28, 28), roi_back=(486, 526, 28, 28), name="prayer_day_3")
    # 普通召唤屋进入“召唤活动”页的横幅区域
    C_SUMMON_ACTIVITY_ENTRY = RuleClick(roi_front=(139, 58, 251, 45), roi_back=(139, 58, 251, 45), name="prayer_summon_activity_entry")

    # Image Rule Assets
    # 召唤界面右下角召唤商店入口
    I_SUMMON_SHOP = RuleImage(roi_front=(1214, 628, 44, 41), roi_back=(1208, 622, 56, 53), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_summon_shop.png")
    # 召唤活动页首次获得分享提示
    I_FIRST_SHARE_TAG = RuleImage(roi_front=(1135, 528, 123, 47), roi_back=(1129, 522, 135, 59), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_first_share_tag.png")
    # 召唤活动页右下角分享按钮
    I_SHARE_BTN = RuleImage(roi_front=(1192, 618, 33, 34), roi_back=(1186, 612, 45, 46), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_share_btn.png")
    # 分享底部栏朋友圈图标
    I_WECHAT_MOMENTS = RuleImage(roi_front=(240, 645, 47, 49), roi_back=(234, 639, 59, 61), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_wechat_moments.png")
    # 祈愿福礼下方红点（铜铃礼包）
    I_BOTTOM_DOT = RuleImage(roi_front=(478, 605, 22, 22), roi_back=(472, 599, 34, 34), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_bottom_dot.png")
    # 铜铃礼包免费按钮
    I_FREE_BTN = RuleImage(roi_front=(580, 512, 120, 48), roi_back=(574, 506, 132, 60), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_free_btn.png")
    # 连续登录领取第1天上方红点
    I_TOP_DOT_1 = RuleImage(roi_front=(356, 514, 22, 23), roi_back=(350, 508, 34, 35), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_top_dot1.png")
    # 连续登录领取第2天上方红点
    I_TOP_DOT_2 = RuleImage(roi_front=(436, 515, 20, 18), roi_back=(430, 509, 32, 30), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_top_dot2.png")
    # 连续登录领取第3天上方红点
    I_TOP_DOT_3 = RuleImage(roi_front=(516, 513, 18, 16), roi_back=(510, 507, 30, 28), threshold=0.8, method="Template matching", file="./tasks/PrayerGift/res/res_top_dot3.png")

    # Ocr Rule Assets
    # 召唤界面左上角“召唤活动”标题
    O_SUMMON_ACTIVITY = RuleOcr(roi=(100, 22, 136, 38), area=(100, 22, 136, 38), mode="Single", method="Default", keyword="召唤活动", name="summon_activity")
    # 祈愿福礼页面顶部标题
    O_PRAYER_GIFT_TITLE = RuleOcr(roi=(644, 42, 189, 59), area=(644, 42, 189, 59), mode="Single", method="Default", keyword="祈愿福礼", name="prayer_gift_title")
    # 祈愿福礼左侧栏倒计时（如：7天6小时）
    O_PRAYER_GIFT_COUNTDOWN = RuleOcr(roi=(68, 128, 130, 28), area=(68, 128, 130, 28), mode="Single", method="Default", keyword="", name="prayer_gift_countdown")
    # 购买成功弹窗标题
    O_BUY_SUCCESS = RuleOcr(roi=(500, 210, 280, 70), area=(500, 210, 280, 70), mode="Single", method="Default", keyword="购买成功", name="prayer_buy_success")
    # 选择卡池左上角标题
    O_POOL_TITLE = RuleOcr(roi=(100, 22, 165, 38), area=(100, 22, 165, 38), mode="Single", method="Default", keyword="选择卡池", name="prayer_pool_title")
    # 选择卡池弹窗右侧按钮（图1“去选定” / 图3“确认”）
    O_POOL_POP_BTN = RuleOcr(roi=(660, 395, 165, 70), area=(660, 395, 165, 70), mode="Single", method="Default", keyword="", name="prayer_pool_pop_btn")
    # 选择卡池底部“确定”按钮（图2）
    O_POOL_CONFIRM_BTN = RuleOcr(roi=(550, 580, 180, 70), area=(550, 580, 180, 70), mode="Single", method="Default", keyword="确定", name="prayer_pool_confirm_btn")
