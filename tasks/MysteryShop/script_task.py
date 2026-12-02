# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
from time import sleep
from datetime import timedelta, datetime, time
from cached_property import cached_property

import numpy as np
import cv2

from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer
from module.atom.click import RuleClick

from tasks.GameUi.page import page_main, page_mall
from tasks.GameUi.game_ui import GameUi
from tasks.RichMan.mall.friendship_points import FriendshipPoints
from tasks.MysteryShop.config import MysteryShop, ShopConfig
from tasks.MysteryShop.assets import MysteryShopAssets
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralInvite.config_invite import InviteConfig

class ScriptTask(FriendshipPoints, MysteryShopAssets, GeneralInvite):

    # 神秘商店只在周三(2)、周六(5)开放，游戏机制如此，任务也只在这两天跑。
    OPEN_WEEKDAYS = (2, 5)
    # 判断「滑到底了」的画面平均像素差阈值。
    # 实测（16416）：有效滑动 21.6，到底后再滑 0.3~0.6，差 40 倍，5.0 两边都安全。
    SCROLL_MIN_DIFF = 5.0

    # 判断「商品列表是否已经在最顶部」的采样带：标题栏正下方 y=54~80 这一窄条。
    # 标题栏是固定遮罩，商品一旦滚动，每格卡片上方的「剩余购买次数」标签就会被它
    # 裁掉上半截，只剩一点笔画露在这条窄带里。
    # 实测 9 张截图（16416 自己商店、16512 自己商店、好友商店、刷新前后）：
    #   已在顶部：亮像素占比 0.24%（约 54 个像素，纯噪声）
    #   滚动过  ：亮像素占比 5.07% ~ 5.36%（1134 ~ 1190 个像素）
    # 差 22 倍；且这条窄带只受「是否滚动」影响，与商品内容、谁分享的商店都无关
    # （两个账号的顶部读数完全相同），取 2% 两边余量都足够。
    TOP_PROBE_BOX = (140, 54, 860, 26)
    TOP_PROBE_LEVEL = 80
    TOP_PROBE_MAX = 0.02
    # 回顶部最多上滑几次（有界）。实测一次上滑就够（整屏位移约 253 像素）。
    SCROLL_TOP_MAX = 2
    # 往下最多滑几次（有界）。整店最多 3 行 11 件，第一屏已显示 2 行，
    # 而 ms_scroll_down 的 y 轴跨度是 390~470 像素（约 2 行，且小于一屏可视高度 604，
    # 滑动前后窗口必有重叠、不会漏行），所以再滑 2 次一定到底。
    SCROLL_DOWN_MAX = 2

    # ---------- 「剩余购买次数」标签行 ----------
    # 商品一滚动，格子坐标就整体位移（顶部两行 y=79/340，滚一次 -27，滚到底 -212），
    # 所以 8 个固定 OCR 区域不可用，改成用 ms_leftcount 模板全屏定位这行字。
    # 跨 11 张截图实测最低分 0.924，阈值 0.8 留足余量；售罄格文字变暗到约 40%
    # 亮度仍能匹配到 0.994（归一化相关不敏感于整体明暗）。
    LEFTCOUNT_MIN_SCORE = 0.8
    # 标签行与商品的横向关联容差：列宽 225，取半列宽略大一点，
    # 让 117 宽的蓝票模板和 40 宽的黑碎模板都能稳定归到正确的那一列。
    LEFTCOUNT_COL_TOL = 115

    # ---------- 「整格变暗」= 这件道具你买不了 ----------
    # 和「剩余购买次数」是两套正交信号：买不了的格子照样写着「剩余购买次数：2」，
    # OCR 读得出来、读得还对，只有亮度变了。所以售罄判据管不了它，得单独判亮度。
    # 亮度基准取底部固定栏「本日购买次数 : N」那行白字 —— 不受滚动、商品状态、
    # 店铺归属影响，两张不同商店的截图实测都是 204.0 / 204.3。
    BRIGHT_REF_ROI = (120, 625, 280, 40)
    # 相对亮度阈值。跨 27 张商店截图实测是干净的双峰分布：可买 0.97~1.01，
    # 买不了 0.35~0.36，中间一个过渡值都没有，取 0.6 两边各留 0.25 余量。
    CELL_DIM_RATIO = 0.6
    # 基准本身太暗（黑屏、截图失败）时比值不可信，保守放行，宁可多试一次也别漏买。
    BRIGHT_REF_MIN = 60.0

    # ---------- 价格牌上的货币：勾玉 vs 魂玉 ----------
    # 神秘商店里带「特惠」角标的货是**魂玉**标价（紫），红勾玉买不到它。
    # 价格牌左边那个小货币图标只有 24×36，而读价 ROI 从图标右缘之后才开始
    # （PRICE_DX=56），OCR 只认数字 —— 7 魂玉和 7 勾玉读出来都是 7，
    # 不判颜色就会当成「7 勾玉」写进比价池，回程真会去点它。
    # 取景框按「价格数字框左上角」定位：实测图标中心恒在 (px-16, py+8)，
    # 四列实测 239/464/689/914 × 271/531，与推算逐格吻合。
    CURRENCY_DX, CURRENCY_DY = -31, -13
    CURRENCY_W, CURRENCY_H = 30, 42
    # 魂玉判定：紫色像素数下限 + 相对红色像素的倍数。
    # 实测两种图标各约 530 个高饱和像素，红勾玉格紫色近 0、魂玉格红色近 0，
    # 两条同时成立才算魂玉；看不清（墨色淡、截图糊）一律按勾玉放行。
    SOUL_MIN_PIXELS = 60
    SOUL_OVER_JADE = 1.3

    # ---------- 「同种商品只买一次」 ----------
    # 历史展示名 -> 比价池里的种类名。buy_daruma_screen 现在直接传全名
    # （御行达摩碎片/御行达摩），这张表留着兜住旧入口（_buy_heisui_at 的默认参数、
    # 外部直接调 _mark_bought），免得两种写法在比价池里被当成两个不同的种类。
    KIND_ALIAS = {'黑碎': '御行达摩碎片', '黑蛋': '御行达摩'}
    # 本趟运行里已经买走的商品，(种类, 片数)。
    # 刷新前那趟是当场买的，买走一件之后全店（含刷新后、所有好友店）的同款都会变黑，
    # 所以刷新前买过的东西不再进比价池 —— 否则回程会对着一格卖空的货反复点。
    # 1 片 / 2 片 / 3 片是三个独立格子、各有各的库存，所以键里必须带片数。
    # 这里先给个类级默认值：万一某个入口没走 run()，读它也不会 AttributeError。
    bought_kinds = frozenset()

    # 本趟运行是否已经撞到「勾玉不足」。一旦弹出过那个弹窗就置位，之后不再买任何
    # 勾玉道具（神秘咒符 / 御行达摩碎片 / 御行达摩 / 太鼓），金币道具不受影响。
    # 类级默认值同样是给「没走 run() 的入口」兜底，读它不会 AttributeError。
    jade_short = False

    # ---------- 「剩余购买次数」的跨屏记忆 ----------
    # 商品列表下滑之后，画面最顶那一行的「剩余购买次数」会被标题栏遮住上半截
    # （标签本来在 y=79，滑到底后落到 y≈52），只剩半截笔画 —— 实测完整模板的
    # 匹配分数从 0.99 掉到 0.5 以下，既定位不到也读不出数字。
    # 但**滑动只是视图位移，库存数字不会变**：那一行在顶部那一屏一定被完整读过。
    # 所以把每一格读到的次数按 (列, 种类) 记住，滑下去之后遇到「读不到标签」的格子
    # 就去查这张表，把上一屏的同格读数拿来用。
    #
    # 表的寿命是**一家店**：换店（含 5 勾玉刷新）时清空（_reset_times_memo）。
    # 值 None 表示「这一格这一屏买过，现在还剩几次不知道了」—— 点过「最大」按钮
    # 可能一次买光也可能没买光，所以保守按不可买处理，等下一屏标签露出来再读真值。
    times_memo = None
    # 「剩余购买次数」标签的左边界四档，标签宽 140 => 四列中心线 x = 235/460/686/911，
    # 间隔 225。用它把商品命中框归入某一列，好和下方的次数标签对上。
    LEFTCOUNT_COL_X0, LEFTCOUNT_COL_STEP = 235, 225

    # ---------- 一天两趟的分工 ----------
    # 配置里有两个时刻（time_of_mystery / time_of_mystery_2），两趟干的活完全不同：
    #   PASS_SINGLE  只配了一趟（第二次留 00:00:00）：自己的店刷新前后都买、都分享，
    #                不逛好友店 —— 没有第二趟来接刷新后那批货，只能当场消化。
    #   PASS_FIRST   两趟里的第一趟：买「刷新前」那批（刷新后它就永久消失），
    #                刷新后那批只识别 + 分享、不买，留给第二趟比价挑便宜的；
    #                全程不点右箭头（好友店留给第二趟统一比价）。
    #   PASS_SECOND  第二趟：不分享，把每家店都只记录一遍，挑出最便宜的那家回程买。
    #
    # 「本趟是第几趟」由配置里记下的状态决定（shop_config.first_pass_date == 今天
    # 就是第二趟），**不再按钟点猜**：第一趟被拖后时，按「离 first / second 哪个近」
    # 会把它误判成第二趟，那一天就不刷新也不分享了。详见 _which_pass。
    PASS_SINGLE, PASS_FIRST, PASS_SECOND = 0, 1, 2

    # 第一趟结束时**已经过了**第二次运行时刻，就改成「现在再等这么多分钟」补跑第二趟。
    # 为什么需要：老逻辑只有「还没到点」才排第二趟，第一趟一超时（进店读等级 + 买刷新前
    # 那批 + 两次分享 + 花 5 勾玉刷新，实测经常比两次时刻之间那点间隔还长），就会直接排到
    # 下一个开放日 —— 当天第二趟永远不跑。第一趟被拖到下午/半夜才跑时同样如此。
    # 5 分钟只是给「退出商店 -> 回庭院 -> 重新进店」留缓冲：第二趟不依赖商店刷新，
    # 刷新是第一趟当场用 5 勾玉做完的，不需要等太久。
    SECOND_PASS_CATCHUP_MINUTES = 5

    # 分享次数上限：一天最多两次（刷新前一次、刷新后一次），每次对应一个店面。
    # 刷新前后在游戏里是两个独立商店，好友点开看到的是各自那批货，所以各分享一次。
    SHARE_MAX = 2
    # 本趟已经分享了几次、当前这个店面有没有「价格达标」的勾玉道具。
    # share_worthy 里放种类名，只影响「要不要分享」，与买不买无关 ——
    # 用户要求即使没勾选购买，只要价格低于配置上限也要分享给好友。
    share_done = 0
    share_worthy = frozenset()

    # 点刷新后等确认框的时间。实测确认框 0.5~1 秒就出来；等不到就说明本日已刷新过。
    REFRESH_CONFIRM_TIMEOUT = 5

    # ---------- 黑碎（御行达摩碎片）比价 ----------
    # 【锚点约定】所有商品素材统一以「模板命中框的左下角」为原点：
    #     ax, ay = match[1], match[2] + match[4]      # 左上角 + 模板高度
    # 不再是左上角。换成左下角是为了让黑碎(40×40)和太鼓(79×50)这类高矮不一的模板
    # 共用同一套写法 —— 原点统一在「卡片图标底边」，价格牌就在它正下方，
    # 偏移是正的、直观；用左上角时每个模板都要先记住自己多高才能推价格位置。
    #
    # 价格 / 数量 ROI 相对这个左下角原点的偏移。尺寸直接用资产里的
    # O_MS_PRICE(44×30) / O_MS_QTY(36×34)，这里只写偏移，改尺寸不用动两处。
    # 默认锚点 (200,478) 时：价格 256,523；数量 268,446。
    # 与旧左上角基准的换算（模板高 40）：价格 85 = 40+45；数量 8 = 40-32。
    #
    # 偏移是实测标定的，别凭截图目测改：价格牌左侧勾玉图标的右边缘在锚点 +51 附近，
    # 牌尾花纹在 +117 起，ROI 只要压到任一边，OCR 就会多读出一位数字
    # （实测 54 → 154、96 → 16、96 → 963）。当前 +56 起、宽 44 刚好卡在空白里，
    # 锚点在 ±2 像素内漂移实测 77/77 读数不变。
    PRICE_DX, PRICE_DY = 56, 45
    QTY_DX, QTY_DY = 68, -32
    # 模板高度：match 元组里本来就带着（第 5 项），这里留常量是为了不依赖画面内容
    # 也能把左下角换算回左上角（点图标要用左上角那套坐标）。
    HEISUI_H = 40
    # 点开这一格时点的框，相对模板左上角的偏移与尺寸
    HEISUI_CLICK = (8, 8, 24, 24)
    # 同一片黑碎会被 match_all 返回好几个高度重叠的命中，两命中相距小于该值视为同一片。
    HEISUI_MERGE_DIST = 25
    # 读数置信度下限，价格和数量共用。
    # 实测 7 个样本：无角标时达摩脸被读成 "3"，分数 0.127 / 0.250 / 0.311；
    # 真角标（含整体压暗到最大通道值仅 101 的那张）读 "2"，分数 0.980~0.989。
    # 中间是空的，0.6 两边都安全。价格 0.86~0.99，同样够用。
    OCR_MIN_SCORE = 0.6
    # 片数角标专用阈值，比价格严得多。
    # 11-21 实机事故：1 片卡（本来没有角标）在滚动到贴顶栏那一帧，锚点上偏约 10px，
    # 片数 ROI 切进达摩脸的白色图案，读成 "3"、分数 0.663~0.681 —— 刚过 0.6，
    # 于是 48 勾玉被算成 3 片、单价 16，差点当便宜货买下去。
    # 实测分布（1 片卡 420+ 点网格扫描 + 46 张历史截图）：
    #   真角标 0.947~0.983（含整格压暗、售罄变暗）；真 3 片 0.972。
    #   1 片无角标：正常 0.157，ROI 抖 ±6px 最高 0.479，向上偏时最高 0.752。
    # 0.85 距两侧各约 0.10 间隙，两边都不挨着。
    # 价格读取不跟着抬（干扰源不同，抬了会把正常价签读崩），仍用 OCR_MIN_SCORE。
    # 失败方向也安全：真角标掉到 0.85 以下只会计成 1 片 → 单价偏高 → 不买，不多花勾玉。
    QTY_MIN_SCORE = 0.85
    # 片数 >1 时换一帧复核的间隔（秒）。实测滑动刚结束那一帧会尖峰，第二帧就回落，
    # 0.15s 足够让残影消失，又不至于拖慢买货流程（只有 2/3 片卡才会走这一步）。
    QTY_CONFIRM_DELAY = 0.15
    # 单片数量上限，超过说明读错了，一律按 1 片算
    QTY_MAX = 9
    # 价格上限，超过说明读到的是金币标价（五位数），按读不到处理
    PRICE_MAX = 999
    # 整只御行达摩的价格牌是四位数，O_MS_PRICE 的 44 宽装不下（见 _daruma_full_price）
    PRICE_WIDE_DX = 44
    PRICE_WIDE_W = 64
    # 整只御行达摩的**读取**上限，和配置里的购买上限是两件事：
    # 实测标价 1920，而 GUI 默认上限是 1600。如果拿购买上限当读取上限，1920 会被
    # _price_in_box 判成「读不到或超上限」而直接跳过 —— 日志里看不到这只整只，
    # 用户会以为识别漏了，比价池里也没有它。所以读取放到 3000（远高于任何真实标价，
    # 又能挡住五位数的金币标价），买不买仍由各自的 cap 判定。
    DARUMA_PRICE_READ_MAX = 3000
    # 同一片黑碎最多连买几次（受「剩余购买次数」限制，买不动时第 1 次就会失败退出）
    HEISUI_BUY_MAX = 3
    # 点完图标等购买弹窗、点完购买等获得奖励、等奖励动画结束，三段各自的时间上限（秒）
    HEISUI_POPUP_TIMEOUT = 10
    HEISUI_BUY_TIMEOUT = 12
    HEISUI_REWARD_TIMEOUT = 8
    # 「购买」是固定坐标盲点（C_BUY_ONE，弹窗里不做模板匹配），所以光靠 Timer 不够：
    # 这里再给一个总次数上限，两条线取先到的那条。上限值不是随便定的 ——
    # module/device/device.py:265 规定同一按钮 10 次、或两个按钮各 6 次就连记录一起抛
    # GameTooManyClickError，把整条任务炸掉。累计 6 次（购买 + 确认框合计）在两条规则下
    # 都留足余量。
    HEISUI_BUY_TRIES = 6
    # 出奖励之后最多再补点几次。出奖励那一下（第二段的 ui_reward_appear_click）已经点过了，
    # 正常情况下面板自己就散了，这里留 2 次兜底；点满就只等不点。
    # 不给更多是因为 C_UI_REWARD 也是固定坐标，每 0.4 秒一记连点 8 秒 = 20 记，
    # 同样会撞 device.py:265 的 10 次红线（上游 task/Component/Buy/buy.py:69-76 就无限点）。
    HEISUI_REWARD_CLICKS = 2

    # ---------- 购买弹窗的两道闸门（10-31 / 11-04 两次真机事故） ----------
    # 事故经过：点了一格**已售罄**的达摩碎片（剩余购买次数 0），游戏毫无反应；脚本没等
    # 「画面真的变了」就往下走，在**货架**上把「金色价格牌 + 勾玉 + 数字」当成了弹窗里的
    # 勾玉确认键，点下去正好压在旁边三星太阴符咒的价格牌上 —— 于是弹开的是**太阴 45 勾玉**
    # 的购买框，下一轮勾玉键在真弹窗里稳稳命中，45 勾玉当场成交（录屏 + 日志双重确认）。
    #
    # 闸门①「点完画面必须真的变」：货架静止时前后两帧平均差 0.1~0.4，弹窗出现是 30~45，
    # 差 40 倍以上，比任何模板分数都稳（同一帧上 check_black 在货架只有 0.03，却仍在
    # 别的环节放行了）。连续 POPUP_STILL_LIMIT 次（≈1.2 秒）都没变就判「点空了」，
    # 立刻收手 —— 之后绝不再点任何坐标，避免把旁边的东西点开。
    POPUP_MIN_DIFF = 5.0
    POPUP_STILL_LIMIT = 3
    # 闸门②「弹窗里的钱必须等于货架上那一格」：弹开别的商品时，购买框长得一模一样，
    # 唯一还能区分的就是价格（达摩碎片 40 / 三星太阴 45）。单价对不上就取消。
    # 容差 0.5 是因为 OCR 只出整数；读不到总价（<=0）时按原行为放行，不额外拦，
    # 免得 OCR 偶发失败把正常购买漏掉。
    DLG_PRICE_TOLERANCE = 0.5

    # 「已达上限」弹窗的判据关键字。必须四个字连续出现才算 —— 原因见 _limit_warn_appear：
    # OCR 自带的 filter() 会退化成逐字匹配，光靠它会把货架上的「御行达摩」判成这个弹窗。
    LIMIT_WARN_KEYWORD = '已达上限'

    # ---------- 达摩推送 ----------
    # 整只：一周未必刷出一次，用户要第一时间知道（好决定要不要手动上线临时抢，或者调上限）。
    # 碎片：几乎每店都有，所以不推「有就推」，只按片数拆成 2 片 / 3 片两项开关
    #       （配置里在「整只推送」上面，用户 11-12 明确要两个独立可选项）。
    # **推送时机（11-14 用户改）**：不再「发现一件发一封」，一律攒到跑完再发一封。
    #   - 被一键协战调用：写进调用方的收集器，并进那一封「多号任务完成」；
    #   - 单独运行本任务：攒在本趟的 _local_findings 里，run() 收尾发这一封。
    # 推送走全局推送通道（self.config.notifier，和一键协战 / 报错推送同一套），
    # 所以「设置 - 推送」没配好时 push() 自己返回 False，这里只记一行日志。
    PUSH_TITLE = '神秘商店：达摩发现'
    # 去重键 = (种类, 账号标签, 店面, 列号, 价格[, 片数])。滚动前后两屏有重叠，同一格会被
    # _scan_screen 识别两次；列号不随滚动变（四列中心线固定），价格又能把同列的两只分开。
    # 账号与店面都要带：一键协战调用时账号标签是恒定不变的角色名，只有店面能区分 5 家店，
    # 少了它会把不同店的同列同价货当成重复（11-14 修）。
    # 整只、碎片、刷新后刷出的神秘咒符共用这个集合，所以键必须带种类前缀，
    # 否则同列同价的整只和碎片会互相顶掉。
    # 类级默认值给「没走 run() 的入口」兜底，读它不会 AttributeError。
    daruma_push_seen = frozenset()
    # 推送正文开头的「这是哪个号」。神秘商店任务自己不知道当前账号（它是被一键协战
    # 临时创建出来跑的），由 AssistBattle.run_mystery_shop 在创建后注入；
    # 单独运行本任务时为空串，正文退回店面标签（自己的店 / 好友店）。
    account_label = ''
    # 当前扫的是哪一批货 / 哪一家店，只用于推送正文和去重。
    shop_tag = '自己的店'
    # 「把发现交给调用方汇总」的出口，默认 None = 本任务自己攒、跑完发一封。
    # 一键协战调用 run_shop_body 前会把它设成一个 list，本任务改成往 list 里塞记录，
    # 由调用方在整轮跑完后用一封「多号任务完成」发出去 —— 用户 11-14 要求：
    # 2/3 片黑碎和整只达摩不要再「发现一次就发一封邮件」，20 个号一轮几十封受不了。
    # 刷新后刷出的神秘咒符（amulet_push_after_refresh）走同一个出口。
    # 只影响推送时机，识别、去重、买不买的判断一律不变。
    push_sink = None
    # 单独运行时本趟自己攒的发现，run_shop_body 每趟清空、run() 收尾统一发一封。
    # 类级默认 None 兜底：_notify_* 理论上只在 run_shop_body 之后被调用，这里防一手。
    _local_findings = None

    # 神秘商人等级上限。不再做成 GUI 配置项：这一项的唯一目的就是把商人顶到 5 级
    # （5 级才刷得出高价值道具），用户要求固定 5，省掉一行输入框。
    COIN_MAX_LEVEL = 5

    # ---------- 太鼓（结界卡）比价 ----------
    # 2026-10-31 换素材：原来用整卡（三星 140×104 / 四星 90×88），卡片边框和「特惠」角标
    # 会随格子变，同一件道具换了格子就对不上。改成只截 66×57 的**图标本体**，
    # 和蓝票（I_MS_BLUE_ICON 62×59）同一个思路。
    #
    # 价格 ROI 相对「图标命中框左下角」的偏移。为什么是左下角：图标在不同格子里
    # y 能差 27px（实测三星出现在 395 / 422 两处），卡片高度也不恒定，只有
    # 「图标底边 → 下面那条价格牌」这段距离是稳定的，和蓝票 / 黑碎同一套锚法。
    #
    # 标定方法：以底边为原点扫 dx 38~74 / dy 24~54（步长 2），统计哪些偏移能把
    # 价格读对。三星 3 个不同 y、3 张图都读对的是 dx 38~62 / dy 26~52（147 个偏移点），
    # 四星读对的是 dx 38~64 / dy 30~52（119 个）。取两者交集的中间值 (52,40)：
    #   三星 0.998~0.999、四星 0.957 —— 不是最优单点，但四周各留 10px 余量。
    # 尺寸沿用 O_MS_PRICE 的 44×30。太鼓是单价商品，没有数量调节，只读价格。
    TAIKO_3_PRICE_DX, TAIKO_3_PRICE_DY = 52, 40
    TAIKO_4_PRICE_DX, TAIKO_4_PRICE_DY = 52, 40
    # 点开这一格的框，相对模板左上角。66×57 图标居中取一块 40×40，
    # 中心落在 (33,28)，即图标正中；避开右下角的 999 角标。
    TAIKO_3_CLICK = (13, 8, 40, 40)
    TAIKO_4_CLICK = (13, 8, 40, 40)
    # 两个模板外观很接近（都是叠起来的饼状物，只有底色/光效不同），必须用比
    # 资产阈值更严的门槛，否则四星会被当三星买。实测（显式传 threshold 时稳定）：
    #   三星：5 张正样本 0.9805~0.9830 / 四星格 0.7294 以下 → 0.90（余量 0.08 / 0.17）
    #   四星：正样本 0.9782 / 三星格误命中 0.7294~0.7309 → 0.85（余量 0.13 / 0.12）
    TAIKO_3_MIN_SCORE = 0.90
    TAIKO_4_MIN_SCORE = 0.85
    # ---------- 神秘咒符（蓝票）----------
    # 用 I_MS_BLUE_ICON（62×59，只截商品格里的图标本体）定位货架，不再用 ms_blue 那张
    # 117×98 的整卡：整卡带紫边框和「特惠」角标，没特惠的蓝票卡对不上，而且满屏假命中
    # （18 张截图 match_all 一次出 11~16 个 ≥0.7 的点）。换图标后有蓝票的 19 张最低
    # 0.8506（被「勾玉不足」弹窗遮住半张）、没蓝票的 50 张最高 0.5590，0.8 两头都够。
    BLUE_MIN_SCORE = 0.8
    # 蓝票卡面价格的读法：**以图标命中框的左下角为原点**（不是左上角），
    # 价格 = 原点 + (52,44)，尺寸沿用 O_MS_PRICE 的 44×30。
    # 为什么必须用左下角：蓝票图标在不同格子里 y 能差 260px（实测 155 ~ 418），
    # 卡片高度又随布局变，钉死绝对坐标或按顶部算都会跟着漂；底边是图标和价格牌
    # 之间唯一稳定的锚。
    # 为什么是 (52,44) 而不是之前的 (56,42)：以底边为原点扫了 dx 44~72 / dy 28~60
    # （步长 4），5 个未被遮挡的真机蓝票格（x=425/650/875，三种格子）全部读到「80」
    # 的只有中间那一带 —— dx 44~60、dy 32~56；(56,42) 只有 4 档 dy 能过，dx 再往右
    # 到 64 就一个都读不到（框右边缘切到数字）。取 52,44 后左右各留 8px、上下各留 8px。
    BLUE_PRICE_DX, BLUE_PRICE_DY = 52, 44
    # 点开这一格点哪：62×59 图标的正中一块
    BLUE_CLICK = (14, 14, 34, 31)

    # ---------- 购买确认框里的「数量 / 总价」 ----------
    # 位置都是相对**勾玉确认键命中框左上角**的偏移，因为确认框有两套布局
    # （带「- 1 +」数量调节 / 不带），勾玉键上下差 44 像素，只有相对它才不跑偏。
    #   总价：+46,+8（70×34）—— 两套布局实测都准：「35」0.9990、「80」0.9990、
    #         「90」0.9950、「160」0.9980、「450」0.9990。
    #         宽度从 50 加宽到 70 是给「点最大」留的：一次买 N 份时总价是 N 倍，
    #         三位变四位（比如三星太鼓 450 × 3 = 1350），50 宽会把首位切掉、
    #         读成 350，单价就被算便宜了。
    #   数量：−10,−82（36×34）—— 2026-10-31 用真机重新标定：旧值 (−11,−92) 在
    #         「数量 2」上读到的是空白（分数 0.534），会退回默认值 1，导致把
    #         160 算成单价 160；新偏移 5 张图全对（数量 1 / 2 都是 0.990~0.995），
    #         不带调节器的确认框这块是说明文字，分数只有 0.19 < OCR_MIN_SCORE，按 1 算。
    DLG_PRICE_DX, DLG_PRICE_DY = 46, 8
    DLG_PRICE_W = 70
    DLG_QTY_DX, DLG_QTY_DY = -10, -82
    # 总价数字的**左边界自己去画面里找**，不硬吃 DLG_PRICE_DX。
    # 原因：勾玉图标右边缘在 jx+36、数字左边界在 jx+52，固定偏移 +46 两边都只剩
    # 10 像素余量。2026-11-04 实测把左边界从 +46 挪到 +28（只差 12 像素），
    # 「80」立刻被读成「980」——框到勾玉图标，红色螺旋被当成「9」，而且置信度
    # 0.685 仍高于 OCR_MIN_SCORE=0.6，光靠分数拦不住。同理挪到 +34 就是临界点。
    # 所以改成先找数字的深色笔画再框它：间距怎么变都不会框到图标。
    #   深色判据：数字是深棕（三通道最大值 < 110），横幅底是浅橙。
    #     实测深色像素占比 数字笔画列 10~33%、勾玉图标 0.3%、横幅空白 0%，
    #     差两个数量级，DARK_COL_MIN=8 能把图标整块滤掉（图标每列不到 1 个）。
    #   DLG_PRICE_LEFT_MIN/MAX：定位结果必须落在这个区间（相对勾玉键）才认，
    #     否则说明找到的是别的东西（比如深色底 UI），退回固定偏移。
    DLG_DARK_LEVEL = 110
    DLG_DARK_COL_MIN = 8
    DLG_PRICE_LEFT_MIN, DLG_PRICE_LEFT_MAX = 30, 80
    # 点过「最大」之后，确认框里的总价是「N 份的钱」。如果读出来的单价
    # 低于货架单价的这个倍数，只可能是位数被价格框截断了（截断只会让数字变小），
    # 宁可这一格不买，也不能按读错的钱扣勾玉。
    DLG_UNIT_MIN_RATIO = 0.8
    # ---------- 御行达摩碎片 / 整只（黑蛋）的身份判定 ----------
    # 两者的达摩脸是同一张画，I_MS_HEISUI 那块 40×40 对整只也命中 0.87，
    # 光看脸分不开身份。真正的区别在商品卡边框形状：
    #   碎片卡 = 六边形，左下角和右上角各斜切一刀；
    #   整只卡 = 完整正方形，四个角都是直角。
    # 缺角本来就在 I_MS_HEISUI 那块 40×40 里，但 40×40 约 5/6 是共用的达摩脸，
    # 斜切只占一小块、被摊薄，碎片 0.99 对整只 0.87 只差 0.12 —— 阈值夹在中间太险。
    # 所以运行时从 I_MS_HEISUI 里再切一块 30×30 的左下角（不单独存图，见
    # _corner_template），拿锚点（命中框左下角）推出卡片左下角做二次判定：
    # 命中 = 碎片，不命中 = 整只。
    #
    # 实测（9 张实机截图、13 个达摩格、两家店）：
    #   严格对齐 碎片 0.9986~1.0000、整只 0.5866~0.5911
    #   带 ±2 像素搜索窗口 碎片 ≥0.9975、整只 ≤0.8229
    # 阈值 0.9 两头余量约 0.09 / 0.08，比整块 40×40 的 0.06 宽一倍多。
    # 售罄变暗不影响：已售罄的碎片格实测仍 1.0000（归一化相关对整体明暗不敏感）。
    CORNER_DX, CORNER_DY = 5, -30   # corner 左上角 = 锚点(命中框左下角) + (5, -30)
    CORNER_PAD = 2                  # 锚点 ±2 像素的漂移容差
    CORNER_SIZE = 30
    CORNER_MIN_SCORE = 0.90
    # 角块模板缓存（_corner_template 首次调用时从 I_MS_HEISUI 切出来填充）
    _corner_tmpl = None

    # 黑蛋（整只御行达摩）单价下限。身份现在由 CORNER 角判定，这里只当**兜底**：
    # 判成整只却读到低于 500 的单价，说明角判定八成看错了（碎片单价实测 48~72、
    # 整只 1600~1920，中间空了很大一段），此时按碎片处理 —— 宁可少买一只整只，
    # 也不把碎片当整只多花勾玉。
    BLACK_DARUMA_MIN_PRICE = 500

    # ---------- 跨店比价 ----------
    # 最多记录多少家店。好友商店一屏一家、切一次 3~5 秒，30 家已经远超实际数量，
    # 纯粹是防「next_one 一直返回 True」的死循环。
    COMPARE_MAX_SHOPS = 30
    # 切店成功的判据：**点击前后整图的平均像素差** —— 不再看 OCR 好友名。
    # 11-14 用户指出：一个好友可以分享 2 次，同一个名字下面是两家不同的店，
    # 「名字不变」不能证明没切；反过来名字变了也不能证明只切了一家。
    # 11-14 21:21~21:33 在 16416 真机实测 9 次切店，把阈值标定下来了：
    #   真切店（判成功）：3.6 / 3.7 / 3.8 / 7.5 / 10.1 / 10.2 / 10.4 / 11.1 / 11.2
    #                     / 11.4 / 16.1 / 16.2 / 18.5 / 19.6，静止差一律 0.1~0.3；
    #   最小 3.6 的那两次正是「同一好友分享两次、货完全一样」的相邻两店。
    #   噪声（点了没动 / 已经到底 / 已到顶）：0.1 ~ 0.8。
    # 所以空档是 0.8 ~ 3.6，取 **1.5**：比噪声上界高一倍，离真切店最小值还有 2.4 倍余量。
    # 旧值 10.0 太钝 —— 下限 3.6 的两次、7.5 那次都会被判「没切」，于是空等 20 秒、
    # 重试再点一次、多退一家（11-14 20:25 回程买不到 64 就是这条链）。
    # 万一还有比 3.6 更相似的一对店被判成「点击被吞」，代价是多点一次箭头 ——
    # 那种索引错位现在由 _goto_shop 的顶屏指纹自愈兜住，不会像以前一样一歪到底。
    MIN_SWITCH_DIFF = 1.5
    # 静止判据：相邻两次采样的整图平均差 < 这个值 = 这一下画面不动了。
    # 为什么不直接比点击前后的差：切店动画的中间帧也能冲到 7.9 以上（11-04 假成功），
    # 所以必须「先等静止，再比总变化」。
    SHOP_SETTLE_DIFF = 3.0
    # 连续几次采样判定静止才认（0.5s × 3 ≈ 1.5s）。留这段窗口是为了避开
    # 「点击生效但动画延迟 1 秒才开始」被误判成「没切」而重复点击。
    SHOP_SETTLE_TRIES = 3
    # 采样间隔（秒）
    SHOP_SWITCH_INTERVAL = 0.5
    SHOP_SWITCH_TRIES = 3
    SHOP_SWITCH_TIMEOUT = 20
    # 切店失败后「指纹重定位」的上限与判据（11-14 加，解决索引错位不能自愈）。
    # 索引（cur_idx）是「我退了几家」的记账，和「我现在在哪家」是两件事：只要误判一次
    # （箭头被吞 / 超时 / 多退一家），记账就永远歪，而左箭头只能往回退、退过头再也回不去。
    # 补救办法是用内容反查：每家店记录时都留下了「(种类, 片数, 单价) 集合」当指纹，
    # 重定位时扫一眼顶屏，看识别到的每件货分别属于哪家店的记录，就能认出真实位置。
    # **只在正常路径失败时调用**，正常回程一次都不扫屏，不增加耗时。
    SHOP_RESYNC_MAX = 3
    # 顶屏指纹与某家店第 1 屏指纹的 Jaccard 相似度下限，达到才认作那家店。
    # 完全相同 = 1.0；少/多一件时 2 件店 0.50、3 件店 0.67，所以取 0.6 只要「几乎一致」。
    # 认不出就放弃（保守失败），绝不猜——猜错的代价是在错的店里找货、白跑一趟。
    SHOP_MATCH_RATE = 0.6
    # 走一家店的过程中「索引被纠正」最多允许几次。指纹判错时靠它止损，
    # 实测两家店货完全相同时会来回打转，见 _goto_shop 里的 fixes。
    SHOP_RESYNC_GIVEUP = 3

    def run(self):
        try:
            done = self.run_shop_body()
        finally:
            # 跑成没跑成都要发：这一趟扫到的货，下一趟就没了（用户 11-14：整趟汇总一封）。
            # 被一键协战调用时 push_sink 非 None，发现已在调用方手里，这里什么都不做。
            self.push_findings_summary()
        if not done:
            self.next_time(False)
        self.next_time(True)

    def run_shop_body(self) -> bool:
        """
        任务本体：导航进商城 -> 逛店 -> 领店铺奖励 -> 回商城页。

        **不碰调度**：不 set_next_run、不 reload 配置、不 raise TaskEnd，
        只返回跑没跑。给别的任务（一键协战的「启用神秘商店」）直接调用。

        这样分工才干净：
          本任务管「今天该不该跑、什么时候跑」——OPEN_WEEKDAYS + next_time；
          调用方只管「我现在想跑一趟」，不用跟着本任务内部改动一起改。
        调用方拿到 False 就什么都不用做（不是开放日），拿到 True 表示已经跑完一趟。

        :return: True = 今天确实是开放日、本趟已跑完；False = 今天不是开放日，什么都没做
        """
        if self.start_time.weekday() not in self.OPEN_WEEKDAYS:
            logger.warning('Today is not MysteryShop day')
            return False
        self.goto_page(page_mall)
        self.ui_click(self.I_ME_ENTER, self.I_MS_SHARE)
        logger.info('Enter MysteryShop')
        con = self.config.mystery_shop
        # 神秘商人等级只在这里读一次。此刻站在自己的商店页（上面等的是 I_MS_SHARE），
        # 显示的才是自己的真实等级；好友页显示的是分享者的等级，一律不读也不用。
        # 这个值当整趟任务的开关：到上限就全程不买金币道具，否则全程照买。
        self.coin_level = self._shop_level() if con.shop_config.buy_coin_item else 0
        # 本趟任务是否已经尝试过刷新商店（每天只能花 5 勾玉刷 1 次，绝不重试）
        self.refresh_done = False
        # 本趟买了哪些种类（种类, 片数）：刷新前买过的，后面全店不再比价也不再买。
        # 每趟从干净集合开始，不跨运行残留。
        self.bought_kinds = set()
        # 本趟每次切店判定的 (结论, 标签, 画面变化, 静止差)，任务末尾汇总成一行标定日志。
        # 每趟清空：上一趟的分布不能拿来定这一趟的阈值。
        self._switch_stats = []
        # 勾玉不足标记也每趟重置：上一趟撞到过，不代表这一趟钱不够。
        self.jade_short = False
        # 分享计数与「本店面有没有达标道具」也每趟重置。share_worthy 不是每趟一个，
        # 是每**个店面**一个：进新店面 / 刷新后都要清空，否则刷新前那批货会把
        # 刷新后那家店的分享判据带过去，变成「没货也分享」。
        self.share_done = 0
        self.share_worthy = set()
        # 弹窗卡死标记。run_shop 里靠它判断「这一屏还能不能继续点」，每趟必须清，
        # 否则上一趟卡过一次会让这一趟整趟不买金币道具。
        self.popup_stuck = False
        # 金币道具的两条日志各只报一次（每屏都会调 buy_coin_items，不掐就会刷屏），
        # 每趟重置：上一趟满级 / 没勾选，不代表这一趟也一样。
        self._coin_full_logged = False
        self._coin_off_logged = False
        # 整只御行达摩推送的去重集合与店面标签也每趟重置：跨趟残留会让下一趟
        # 把「上趟已经推过的那只」当成重复，直接不推。
        self.daruma_push_seen = set()
        # 本趟自己攒的达摩发现（单独运行时用）：每趟清空，run() 收尾合并发一封。
        self._local_findings = []
        self.shop_tag = '自己的店'
        if con.shop_config.buy_coin_item:
            if self.coin_level > 0:
                logger.info(f'MysteryShop: 神秘商人 Lv{self.coin_level}（目标 {self.COIN_MAX_LEVEL} 级）')
            else:
                logger.warning('MysteryShop: 进店读不到神秘商人等级，本任务不买金币道具')
        else:
            # 开关没勾：全程一件金币道具都不买（11-18 用户要求）。
            # 这条日志在这里打，是因为这种情况下 buy_coin_items 根本不会被调用。
            self._coin_off_logged = True
            logger.info('MysteryShop: 未勾选「购买金币道具」，本趟全程不买金币道具')

        # 判本次是第几趟。靠配置里记下的「第一趟完成日期」，不看钟点 —— 原因见 _which_pass。
        self.pass_index = self._which_pass()
        if self.pass_index == self.PASS_SECOND:
            logger.info('MysteryShop: 本趟是今天第二趟 —— 只比价不分享')
            self._run_pass2(con)
        else:
            if self.pass_index == self.PASS_FIRST:
                logger.info('MysteryShop: 本趟是今天第一趟 —— 买刷新前那批；'
                            '刷新后只识别+分享；不逛好友店')
            else:
                logger.info('MysteryShop: 只配了一趟 —— 刷新前后都买；不逛好友店')
            self._run_pass1(con, buy_after_refresh=self.pass_index == self.PASS_SINGLE)
            # 第一趟干完立刻记状态：下次进来据此判成第二趟。只配一趟时不用记（没有第二趟）。
            if self.pass_index == self.PASS_FIRST:
                self._mark_first_pass_done()

        self.shop_reward()
        logger.info('Exit MysteryShop')
        self.back_mall()
        return True

    def _which_pass(self) -> int:
        """
        本次是当天第几趟：PASS_SINGLE / PASS_FIRST / PASS_SECOND。

        只看**记下来的状态**，不看钟点：
        ① 没配第二次时刻（00:00:00）=> 只有一趟，直接 PASS_SINGLE；
        ② 配置里记着「本开放日第一趟已跑」的日期 == 今天 => PASS_SECOND；
        ③ 其余情况一律 PASS_FIRST。

        为什么不用时间猜（老实现）：原先按「当前时刻 / 计划时刻离 first 还是离 second
        近」判。第一趟只要被拖后 —— 前面任务排队、卡顿重启、手动点「运行」—— 判据就会
        把它算成第二趟，于是那一趟不刷新、不分享；而第二趟只比价，等于这天白白丢掉
        5 勾玉刷新机会和两次分享。日期标记跟钟点无关，拖到多晚都不会判错。

        标记由 _mark_first_pass_done() 在第一趟真正干完之后写入，
        所以「跑到一半崩了 → 重启」仍然算第一趟（会重跑一遍，不会跳成第二趟）。
        """
        con = self.config.mystery_shop
        if con.shop_config.time_of_mystery_2 == time(hour=0, minute=0, second=0):
            return self.PASS_SINGLE

        today = datetime.now().strftime('%Y-%m-%d')
        marked = (con.shop_config.first_pass_date or '').strip()
        if marked == today:
            logger.info(f'MysteryShop: 记录显示今天（{today}）第一趟已跑完，本次按第二趟处理')
            return self.PASS_SECOND
        logger.info(f'MysteryShop: 记录显示今天（{today}）第一趟还没跑（记录值「{marked or "空"}」），'
                    f'本次按第一趟处理')
        return self.PASS_FIRST

    def _mark_first_pass_done(self) -> None:
        """
        把「本开放日第一趟已跑完」写进配置，供下一次运行判成第二趟。

        必须 `reload()` 再写：`set_next_run()` -> `Config.task_delay()` 内部会
        `self.config.reload()` 把 model 换成磁盘上的新对象，内存里刚写的日期会被丢掉，
        随后那次 save 落盘的就是没有标记的旧值。所以顺序是
        「reload 取磁盘最新 -> 写日期 -> save 落盘」，之后 next_time() 里的 reload
        才能把这个日期读回来。（AssistBattle 的 mark_account_done 也是同一套路。）

        写失败不影响本趟：只是下次会被判成第一趟（第一趟的老化风险是重跑，不是丢活）。
        """
        today = datetime.now().strftime('%Y-%m-%d')
        try:
            self.config.reload()
            self.config.mystery_shop.shop_config.first_pass_date = today
            self.config.save()
        except Exception as e:
            logger.warning(f'MysteryShop: 记录第一趟完成日期失败，下次仍会按第一趟处理：{e!r}')
            return
        logger.info(f'MysteryShop: 已记录 {today} 第一趟跑完，下一次运行按第二趟处理')

    def _run_pass1(self, con, buy_after_refresh: bool) -> None:
        """
        第一趟（或只配一趟时的唯一一趟）：只处理自己的店，**全程不点右箭头**。

        顺序固定为「先买刷新前那批 -> 分享 -> 刷新 -> 处理刷新后那批 -> 再分享」：
        - 刷新前那批必须先买：花 5 勾玉刷新后它就永久消失，等不到比价结果；
        - 两趟运行时刷新后那批的**勾玉道具**只识别不买（buy_after_refresh=False），
          留给第二趟逐店比价；**金币道具照买不误**（11-18 用户要求：看到能买就买，
          金币道具本来就不参与比价，等第二趟没有意义）—— 但前提是勾了
          「购买金币道具」，不勾就全程一件不买；
        - 只配一趟时没有第二趟来接，所以刷新后那批当场全买（buy_after_refresh=True）；
        - 两次分享各自对应一个店面，合起来正好 SHARE_MAX=2 次。

        好友店一次都不逛 —— 用户要求第一趟只碰自己的店（不点右侧黄箭头）。
        好友店的货统一由第二趟的比价来处理。
        """
        cfg = con.shop_config

        # ① 刷新前：按勾选买一遍。run_shop 内部会先打一条识别日志，顺便把
        #    「价格达标的勾玉道具」记进 share_worthy。
        self.share_worthy = set()
        self.shop_tag = '刷新前'
        self.run_shop(cfg)

        # ② 分享第 1 次（刷新前的店面）
        self._share_if_worthy(con, '刷新前')

        # ③ 花 5 勾玉刷新。回不到顶部 / 没刷新选项 / 勾玉不足时 refresh_shop 自己会放弃。
        if not (self.shop_ok and self.refresh_shop(cfg)):
            logger.info('MysteryShop: 本趟没有刷新成功，到此结束（不逛好友店）')
            return

        # ④ 刷新后：两趟运行时勾玉道具只识别（留给第二趟比价），金币道具当场买掉
        #    （是否真买由「购买金币道具」开关决定）；只配一趟时走 run_shop，勾玉和金币都买。
        self.share_worthy = set()
        self.shop_tag = '刷新后'
        if buy_after_refresh:
            self.run_shop(cfg)
        else:
            self._scan_shop(cfg, buy_coin=True)

        # ⑤ 分享第 2 次（刷新后的店面）
        self._share_if_worthy(con, '刷新后')

    def _share_if_worthy(self, con, where: str = '本店') -> bool:
        """
        满足条件才分享：本店面**识别到价格达标**的勾玉道具，且今天分享次数还没用完。

        和「买不买」解耦：用户要求即使没勾选购买，只要价格低于配置里那行上限，
        也要分享给好友（好友能买走）。所以判据用的是各 *_max_price，
        不看 mystery_amulet / black_daruma_scrap 这些购买开关。

        上限设 0 表示「连分享也不要」，与「不买」同义。
        """
        if self.share_done >= self.SHARE_MAX:
            logger.info(f'MysteryShop: 本趟已分享 {self.share_done} 次（上限 {self.SHARE_MAX}），不再分享')
            return False
        if not con.invite_config.friend_list_v:
            logger.info('MysteryShop: 没有配置分享好友，跳过分享')
            return False
        if not self.share_worthy:
            logger.info(f'MysteryShop: {where}的店面没有价格达标的勾玉道具，不分享')
            return False
        logger.info(f'MysteryShop: {where}的店面有价格达标的勾玉道具（'
                    f'{"、".join(sorted(self.share_worthy))}），分享给好友')
        self.share(con.invite_config)
        self.share_done += 1
        return True

    def next_one(self):
        """
        切换下一个好友的商店
        :return:
        """
        self.screenshot()
        if not self.appear(self.I_MS_NEXT):
            # 0.5 秒复判是原有的（切店动画、箭头淡入都要时间）。再加一手关弹窗：
            # 商品详情 / 礼包 / 数量选择弹窗会把右箭头整个盖住 —— 那是「看不见」，
            # 不是「没有下一家」。11-04 douji1 就因此把 6 家店逛成 4 家。
            # 判据用「三条全不见」：只剩左箭头说明这是最后一家，真的没有下一家，
            # 别在这儿白白连点 3 次空白、多等 3 秒。
            sleep(0.5)
            self.screenshot()
            if not self.appear(self.I_MS_NEXT) and not self._in_shop():
                if self.close_popup():
                    sleep(0.3)
                    self.screenshot()
            if not self.appear(self.I_MS_NEXT):
                logger.info('No next friend')
                return False

        own_page = self.appear(self.I_MS_SHARE)
        if own_page:
            timer = Timer(30).start()
            while 1:
                self.screenshot()
                if not self.appear(self.I_MS_SHARE):
                    break
                if timer.reached():
                    logger.warning('Next button is gone, stop switching friend')
                    return False
                if self.appear_then_click(self.I_MS_NEXT, interval=1):
                    timer.reset()
                    continue
            logger.info('Switch to next friend')
            return True

        # 好友的店：用「画面变化」判是否真的切走，**不再比对 O_MS_FRIEND 好友名**。
        # 旧判据是名字变了才算切成功，可一个好友能分享 2 次 —— 同一名字下是两家店，
        # 名字没变就被判成「还没切」，于是又点一次右箭头，**把中间那家整个跳过去了**
        # （11-14 20:24:53~56 从「过山」连点 2 次到「安山」，中间一家没记录）。
        return self._switch_by_image(self.I_MS_NEXT, '下一家')



    def run_shop(self, shop_config: ShopConfig = None):
        """
        购买当前商店：**先滑到顶部买一遍，再一路滑到底买一遍**（每进一个新页面都这么干）。

        实测（16416，Lv4，商店数量 6/6）整店有 11 个商品，一屏只显示 8 格：
        第一屏 樱饼/破碎的符咒/花笺/八岐大蛇鳞片/二星神乐铃/大蛇的逆鳞/吉运达摩/插画券，
        下滑后才露出第 3 行（六星式神转换符/被遗忘的绘本/御行达摩碎片）。
        所以一屏不够，必须往下扫；滑动幅度见 SCROLL_DOWN_MAX 的注释（y 轴大跨步，两次到底）。

        **进店必须先回顶**：滚动位置会被沿用下来 —— 花 5 勾玉刷新后位置不变（仍在
        第二屏），切到下一个好友的商店也是照着上一家店的位置显示（实测 23:5x 的好友页
        截图里第一行卡片被裁掉、标签只剩半截）。不从顶部开始就会漏掉第一行商品。
        回顶本身有风险（在顶部继续下拉 = 下拉关闭），所以由 _scroll_to_top() 先用
        图像判据确认「真的滚过」才滑。

        副作用：正常扫到底后把 self.shop_ok 置 True，run() 用它决定能不能去刷新。
        回顶失败 / 弹窗卡死 / 下滑后离店这三种情况保持 False —— 画面已不可信，
        此时不能点刷新按钮，否则 5 勾玉会花在错页面上。
        返回整店买到的总件数，只用于日志；**买 0 件不影响刷新**。
        """
        self.shop_ok = False
        # 每进一家店清空「剩余次数」记忆表：上一家店的库存次数不能套到这一家。
        self._reset_times_memo()
        if not self._scroll_to_top():
            logger.error('MysteryShop: 回不到商品顶部，本商店放弃')
            return 0
        bought = self._buy_screen(shop_config)              # 顶部这一屏
        # 一次下滑 = 一大步（见 ms_scroll_down 的 y 轴跨度），最多滑 SCROLL_DOWN_MAX 次。
        # 整店最多 3 行（11 件），第一屏已含 2 行，再滑 2 次必到底；
        # 画面不再变化（diff < SCROLL_MIN_DIFF）就说明到底了，提前收手，不做无用的空滑。
        for i in range(self.SCROLL_DOWN_MAX):
            if getattr(self, 'popup_stuck', False):
                # 弹窗盖在商品上时滑动与点击坐标全不可信，剩下的屏直接放弃
                logger.error('MysteryShop: 弹窗关不掉，本商店放弃（不再往下扫）')
                return bought
            if not self._scroll_down_one_page():
                break
            if not self._in_shop():
                # 滑动前还在这页，滑完不在了 => 下拉关闭之类的异常，绝不能在错页面上点道具
                logger.error('MysteryShop: 下滑后离开了商店页，本商店放弃')
                return bought
            bought += self._buy_screen(shop_config)
        self.shop_ok = True
        if bought:
            logger.info(f'MysteryShop: 本商店共买到 {bought} 件')
        else:
            logger.info('MysteryShop: 本商店没有买到配置里的道具')
        return bought

    def _can_buy_something(self, shop_config: ShopConfig) -> bool:
        """配置里是否勾了任何一项。一项都没勾时买不到东西，但**不代表不用刷新** ——
        见 refresh_shop：只要配了分享好友，刷新后那批货还能分享出去。"""
        return any((shop_config.mystery_amulet, shop_config.black_daruma_scrap,
                    shop_config.black_daruma,
                    shop_config.shop_kaiko_3, shop_config.shop_kaiko_4,
                    shop_config.buy_coin_item))

    def _worth_refresh(self, shop_config: ShopConfig) -> bool:
        """
        花这 5 勾玉值不值：要么有东西可买，要么有好友可分享。

        用户要求「两种道具都没勾选时也要处理刷新后的页面」—— 那边的「处理」就是
        识别 + 分享，所以只要好友列表非空，刷新就有意义（好友能来买刷新后的货）。
        两样都没有时刷新纯属浪费，跳过。
        """
        if self._can_buy_something(shop_config):
            return True
        try:
            return bool(self.config.mystery_shop.invite_config.friend_list_v)
        except Exception:
            return False

    def refresh_shop(self, shop_config: ShopConfig) -> bool:
        """
        自己商店按设置扫完之后，**无条件**花 5 勾玉刷新一次（买没买到都一样）。
        返回 True 表示确实刷新了。

        只在这几种情况下不刷：
        - 本趟已经刷过一次（每天只允许刷 1 次）；
        - 配置里一项道具都没勾（刷了也没有能买的东西）；
        - 回不到商品顶部（新商品看不见，5 勾玉白花）；
        - 画面上的「5(仅1次)」刷新选项不存在（当日已刷 / 该店不可刷）。

        **刷新选项只在自己商店的第一屏**：下滑后的第二屏没有，好友页从来没有
        （用户 10-29 实测）。调用时人正站在第二屏（run_shop 刚扫到底），所以
        点刷新之前必须先用 _scroll_to_top() 回到第一屏；回不去就放弃刷新 ——
        刷新后位置不变，回不了顶新商品也看不见。

        判据全部来自真机实测（16512，23:52）：
        - 还能刷新时，点右下角刷新按钮会弹出带「确定」的确认框 —— 就是全局的
          I_UI_CONFIRM（roi 666,406,175,64），点它才真的刷新（扣 5 勾玉，商品全换）；
        - 本日已经刷新过时，点刷新按钮**完全没反应**，而「5(仅1次)」这个标签仍然挂着，
          所以标签不能当判据；「有没有弹确认框」才是唯一可靠信号。
        因此：没等到确认框 => 已刷新过 => 本趟任务不再尝试（每天只允许刷 1 次）。
        """
        if getattr(self, 'refresh_done', False):
            return False
        if self.jade_short:
            logger.info('MysteryShop: 勾玉不足，刷新要 5 勾玉，不刷新商店')
            return False
        if not self._worth_refresh(shop_config):
            logger.info('MysteryShop: 既没有勾选要买的道具、也没有配分享好友，不刷新商店')
            return False
        # 刷新按钮只在第一屏，先回顶再去找它；已在顶部则一次都不滑
        if not self._scroll_to_top():
            logger.warning('MysteryShop: 回不到商品顶部，跳过刷新')
            return False

        self.screenshot()
        if not self.appear(self.I_MS_REFRESH_5):
            logger.info('MysteryShop: 没有「5(仅1次)」刷新选项，不刷新商店')
            return False

        # 到这里才真正「尝试」过，一次任务最多试一次
        self.refresh_done = True
        logger.hr('Refresh shop', 3)
        self.click(self.C_MS_REFRESH)

        timer = Timer(self.REFRESH_CONFIRM_TIMEOUT).start()
        while 1:
            self.screenshot()
            # 必须先判「勾玉不足」再判 I_UI_CONFIRM：勾玉不足弹窗的确定/确认按钮
            # 和刷新确认框的确定是**同一套模板**，顺序反了就会把「勾玉不足」当刷新
            # 确认点下去，直接跳去商城。文字判据能分开，按钮不能。
            if self._jade_short_cancel():
                logger.warning('MysteryShop: 刷新也要 5 勾玉，勾玉不足，放弃刷新')
                return False
            if self.appear(self.I_UI_CONFIRM):
                break
            if timer.reached():
                logger.info('MysteryShop: 点刷新没弹确认框，说明本日已经刷新过，之后不再尝试')
                return False
            sleep(0.3)

        logger.info('MysteryShop: 花 5 勾玉刷新商店')
        self.click(self.I_UI_CONFIRM)

        # 等确认框消失（点确定后立刻关），再给商品重新加载留点时间
        timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self._jade_short_cancel():
                logger.warning('MysteryShop: 刷新时勾玉不足，放弃刷新后的商店')
                return False
            if not self.appear(self.I_UI_CONFIRM) and not self.appear(self.I_UI_CANCEL):
                break
            if timer.reached():
                logger.warning('MysteryShop: 刷新确认框没关掉，放弃刷新后的商店')
                return False
            sleep(0.3)
        sleep(1.5)

        self.screenshot()
        if not self._in_shop():
            logger.error('MysteryShop: 刷新后不在商店页，放弃刷新后的商店')
            return False
        logger.info('MysteryShop: 商店已刷新')
        return True

    def _in_shop(self) -> bool:
        """
        当前是否还在神秘商店页。三条素材任一命中即算在店内：

          I_MS_NEXT   —— 切下一个好友（右箭头），除**最后一家**外都有；
          I_MS_SHARE  —— 分享按钮，只有**自己的店**有；
          I_MS_BEFORE —— 切上一个好友（左箭头），除自己的店外都有。

        **必须把左箭头一起算上**：以前只查前两条，于是只要右箭头那一刻不在画面上
        （最后一家店、被弹窗或商品压住、切店动画还没结束）就判成「已离开商店」——
        而最后一家店本来就没有右箭头，这个判断对它是恒错的。
        11-04 douji1 就栽在这里：下滑后 `_in_shop()` 为 False，本店记录当场中断，
        同一瞬间 `next_one()` 也报「No next friend」，整趟只逛到第 4 家。
        三个箭头/按钮各自缺失的场合不同，取并集才能覆盖全部店面。
        """
        self.screenshot()
        return (self.appear(self.I_MS_NEXT) or self.appear(self.I_MS_SHARE)
                or self.appear(self.I_MS_BEFORE))

    def _recover_shop(self) -> bool:
        """
        滑动之后发现不在商店页时，先抢救一次再放弃。

        两种**假**「离开商店」都能救回来：
          ① 滑动起点落在商品格上，被游戏当成点击，弹出了商品详情/礼包弹窗 ——
             弹窗把两侧箭头一起盖住，`_in_shop()` 自然为 False，关掉弹窗就回来了；
          ② 页面切换/滑动动画还没结束 —— 等 0.8 秒再看。

        真退出了商店（滑动手势被当成「关闭」手势）就救不回来，返回 False 交给调用方中断。

        **不要无脑调 close_popup()**：它在没弹窗时会连点 3 次空白、每次 sleep 1 秒，
        白等 3 秒还可能点到货架上的商品。所以先判有没有弹窗再关。
        """
        if self._in_shop():
            return True
        self.screenshot()
        if self.appear(self.I_MS_COIN_BUY) or self.appear(self.I_UI_CONFIRM_SAMLL):
            if self.close_popup() and self._in_shop():
                logger.info('MysteryShop: 关掉弹窗后仍在商店页，继续')
                return True
        sleep(0.8)
        if self._in_shop():
            logger.info('MysteryShop: 等一拍后仍在商店页，继续')
            return True
        return False

    def _buy_screen(self, shop_config: ShopConfig) -> int:
        """把当前这一屏能买的都买一遍，返回买到的件数。"""
        bought = 0
        # 买之前先把这一屏识别到的道具和价格打出来 —— 用户要能在日志里直接看到
        # 「当前刷出了什么、多少钱」，而不是只看到买/不买的零散分支日志。
        # _scan_screen 只读不点（截图 + 模板 + OCR），多跑一次的代价可以接受。
        self._log_found(self._scan_screen(shop_config), '本屏')
        if self.jade_short:
            logger.info('MysteryShop: 勾玉不足中，本屏不再买勾玉道具')
        if shop_config.mystery_amulet and not self.jade_short:
            bought += self.buy_amulet_screen(shop_config)
        if (shop_config.black_daruma_scrap or shop_config.black_daruma) and not self.jade_short:
            bought += self.buy_daruma_screen(shop_config)
        if shop_config.shop_kaiko_3 and not self.jade_short:
            # 三星太鼓几乎总带数量调节（剩余 2~3 次），也就是说几乎只会以新式布局出现，
            # 老模板在新式弹窗里只有 0.23~0.41，所以同样要新旧两份（详见 _buy_at）。
            bought += self._price_capped_buy(
                self.I_MS_TAIKO_3,
                (self.I_MS_CHECK_TAIKO_3, self.I_MS_CHECK_TAIKO_3_NEW),
                shop_config.kaiko_3_max_price,
                self.TAIKO_3_PRICE_DX, self.TAIKO_3_PRICE_DY,
                self.TAIKO_3_MIN_SCORE, self.TAIKO_3_CLICK, '三星太鼓')
        # 四星太鼓的 check 给两份：老式确认框大图 66×73@y277、新式顶边 y234 且少了下方装饰，
        # 同一件道具两套布局，单张只能认其中一种（详见 _buy_at 的说明）。
        if shop_config.shop_kaiko_4 and not self.jade_short:
            bought += self._price_capped_buy(self.I_MS_TAIKO_4,
                                             (self.I_MS_CHECK_TAIKO_4, self.I_MS_CHECK_TAIKO_4_NEW),
                                             shop_config.kaiko_4_max_price,
                                             self.TAIKO_4_PRICE_DX, self.TAIKO_4_PRICE_DY,
                                             self.TAIKO_4_MIN_SCORE, self.TAIKO_4_CLICK, '四星太鼓')
        # 金币道具（提升神秘商人等级），放在勾玉道具之后，避免挤占上面几项的点击次数
        if shop_config.buy_coin_item:
            bought += self.buy_coin_items(shop_config)
        return bought

    def _price_capped_buy(self, rule, check, cap: int, price_dx: int, price_dy: int,
                          min_score: float, click_box: tuple, label: str,
                          read_dialog: bool = False) -> int:
        """
        通用「按标价买」：在这一屏找出所有 label，读价格，不高于 cap 才买。

        为什么不沿用 buy_mall_one：那条路是「模板命中就买」，完全不看价格，
        上限只能靠代码里写死的 buy_money 当「余额够不够」，起不到比价作用。

        min_score 比资产阈值更严，是因为三星/四星两个模板会互相误命中
        （见 TAIKO_3_MIN_SCORE 的注释），用资产阈值会把四星当三星买。

        买之前先查「剩余购买次数」（_cell_buyable），0 或读不到就跳过这一格：
        售罄的格子点开也不会弹确认框，只会白等一次 10 秒超时。

        read_dialog 透传给 _buy_at：勾了就是「点开确认框后再按数量/总价复核一次」，
        给有「- 1 +」数量调节的商品（神秘咒符）用。

        check 透传给 _buy_at，可以传单个规则或一组规则：同一件道具在「老式/新式」
        两套确认框里的道具图尺寸位置不同，需要各存一份模板时传 tuple。
        """
        self.popup_stuck = False
        if self.jade_short:
            # 勾玉不足已经置位：连扫都不用扫，直接跳过整类道具
            logger.info(f'MysteryShop: 勾玉不足中，跳过{label}')
            return 0
        self.screenshot()
        image = self.device.image
        # 这一屏的「剩余购买次数」标签行，用来剔掉已售罄的格子。
        # 没有这一步的后果（10-31 真机复现）：售罄的蓝票照样被点开，弹不出确认框，
        # 一直空等到 HEISUI_POPUP_TIMEOUT（10 秒）才跳过 —— 不会买错（不花钱），
        # 但每格白等 10 秒，日志还会先报一句「90 勾玉」让人以为能买。
        lines = self._count_lines(image)
        hits = []
        # threshold 必须显式传：实测不传（走规则自带的 0.8）时同一张图连跑两次，
        # 返回的分数会变（0.9235 / 0.8976），坐标也会差 1 像素；显式传之后
        # 连跑 5 次结果完全一致。比价不能建立在不稳定的分数上。
        # 先按分数降序再去重：match_all 的返回顺序里低分命中可能排在前面，
        # 直接取第一个会把 0.92 当成这一格的最好成绩（实际是 0.99）。
        raw = sorted(rule.match_all(image, threshold=min_score), key=lambda t: -float(t[0]))
        for m in raw:
            x, y, w, h = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            if all(abs(x - px) > 25 or abs(y - py) > 25 for px, py, _, _ in hits):
                hits.append((x, y, w, h))
        if not hits:
            logger.info(f'MysteryShop: 当前这一屏没有{label}')
            return 0
        hits.sort(key=lambda t: (t[1] // 100, t[0]))
        # 先把售罄的格子剔掉再报数，日志里「有 N 个」才是真能买的个数。
        # 顺手给每一格算记忆键 =(列, 种类)：只有这一屏里该键**唯一**才启用记忆，
        # 否则同一列上下两格同种道具会互相套用对方的剩余次数。
        keys = [(self._col_key(x + w / 2.0), label) for x, y, w, h in hits]
        usable = [k for k in keys if keys.count(k) == 1]
        hits = [(hit, keys[i] if keys[i] in usable else None)
                for i, hit in enumerate(hits)]
        hits = [(hit, key) for hit, key in hits
                if self._cell_buyable(image, lines, *hit, key=key,
                                      price_dxdy=(price_dx, price_dy))]
        if not hits:
            logger.info(f'MysteryShop: 当前这一屏没有可买的{label}')
            return 0
        logger.info(f'MysteryShop: 当前这一屏有 {len(hits)} 个可买的{label}')

        bought = 0
        for (x, y, w, h), key in hits:
            ay = y + h
            for _ in range(self.HEISUI_BUY_MAX):
                roi = [x + price_dx, ay + price_dy] + list(self.O_MS_PRICE.roi[2:])
                price = self._price_in_box(image, roi)
                if price <= 0:
                    logger.warning(f'MysteryShop: {label}底边({x},{ay}) 价格读不到，跳过')
                    break
                if price > cap:
                    logger.info(f'MysteryShop: {label}底边({x},{ay}) 价格 {price} 高于上限 {cap}，不买')
                    break
                logger.info(f'MysteryShop: {label}底边({x},{ay}) 价格 {price} 不高于上限 {cap}，买')
                if not self._buy_at(x, ay, h, click_box, check, label, 1, price, float(price),
                                    read_dialog=read_dialog, cap=cap):
                    break
                bought += 1
                # 买到之后这一格还剩几次就不知道了（有「最大」按钮时可能一次买光），
                # 记忆值作废：下一屏如果它的标签又被顶栏遮住，宁可跳过也不猜，
                # 免得对着一格已经卖空的货再点一次、白等 10 秒。
                if key is not None and isinstance(self.times_memo, dict):
                    self.times_memo[key] = None
                # 同一格连买时点击名相同，不清记录会撞 GameTooManyClickError（≥10 次）
                self.device.click_record_clear()
                if self.popup_stuck:
                    logger.warning(f'MysteryShop: 弹窗关不掉，本商店剩下的{label}不再买')
                    return bought
                # 买过之后画面会变（售罄遮罩 / 奖励残留），重新取一帧再读下一个
                self.screenshot()
                image = self.device.image
                # 买走一件后这一格（或整排）的「剩余购买次数」会变，标签行也重新定位，
                # 否则下一个格子会套用买之前的那份剩余次数。
                lines = self._count_lines(image)
        if bought:
            logger.info(f'MysteryShop: 本屏{label}购买 {bought} 次')
        return bought

    def buy_amulet_screen(self, shop_config: ShopConfig) -> int:
        """
        按标价买「神秘咒符」（蓝票），返回买到的张数。

        为什么不沿用上游 buy_mall_one：那条路是「模板一命中就买」，完全不看标价 ——
        GUI 里那个「数值小于等于 85」根本没生效（代码里写死的 85 只是「勾玉余额够不够」），
        点开确认框后又是点固定坐标 C_BUY_ONE，连勾玉不足都不认。换成和太鼓同一条
        按价买的通道之后，上限才真的起作用。

        蓝票一次可以买多张（剩余购买次数 2~3），所以同一格允许连买 HEISUI_BUY_MAX 次；
        买完格子变黑、价格读不到，循环自然退出。

        read_dialog=True：蓝票的确认框带「- 1 +」数量调节器，价格显示的是这一单的
        总价，必须按 单价 = 总价 / 数量 复核（见 _dialog_qty_price）。

        **判据是「确认框里那张蓝票大图」**：I_MS_CHECK_BLUE（老式）+ I_MS_CHECK_BLUE_NEW
        （新式）任一命中。以前这里传的是 I_MS_JADE_BUY（勾玉确认键），因为老模板
        I_MS_CHECK_BLUE 标定在 y241、搜索区盖不到新式布局 y233 那行，实测只有 0.13~0.15。
        但「勾玉键在」只能证明开了个花勾玉的框，证明不了框里是哪件道具 —— 用户 11-04
        要求判据就得是「确认框认识这件道具」。新式模板实测正样本 0.988~1.000、
        负样本 ≤0.427，比勾玉键更贴合本意；勾玉键仍然留着，但只用在两处后续校验
        （闸门②读单价、点购买键），不再当身份判据。
        """
        return self._price_capped_buy(
            self.I_MS_BLUE_ICON,
            (self.I_MS_CHECK_BLUE, self.I_MS_CHECK_BLUE_NEW),
            shop_config.mystery_amulet_max_price,
            self.BLUE_PRICE_DX, self.BLUE_PRICE_DY,
            self.BLUE_MIN_SCORE, self.BLUE_CLICK, '神秘咒符', read_dialog=True)

    def buy_daruma_screen(self, shop_config: ShopConfig) -> int:
        """
        在当前这一屏上按价格买「达摩」类道具（黑碎 + 黑蛋），返回买到的次数。

        为什么不用 buy_mall_one：那条路是「模板命中就买」，命中位置由 appear() 自己
        回写，屏幕上同时有两片黑碎时永远只会盯着第一片，而且完全不看价格。
        这里先用 match_all 拿到每一格的坐标，再逐格读价格和数量。

        **碎片和整只靠卡片左下角分身份**（见 _cell_is_scrap）：40×40 的达摩脸对整只
        「契约书·御行达摩」同样命中 0.87，看脸分不开；但碎片卡左下角是斜切的、
        整只卡四角是直角，实测碎片 ≥0.9975 对整只 ≤0.8229（带 ±2 像素搜索窗口），
        阈值 0.9 两边都有余量。
          - 命中角块 → 御行达摩碎片，按单片价比 scrap_cap
          - 没命中   → 整只，按整只价对 daruma_cap
          - 判成整只但单价低于 BLACK_DARUMA_MIN_PRICE → 角判定八成错了，按碎片处理

        价格读不到就跳过（绝不把「读不到」当成 0 勾玉去买）；数量读不到按 1 片算。
        """
        self.popup_stuck = False
        if self.jade_short:
            logger.info('MysteryShop: 勾玉不足中，跳过达摩')
            return 0
        self.screenshot()
        image = self.device.image
        positions = self._heisui_positions(image)
        if not positions:
            logger.info('MysteryShop: 当前这一屏没有达摩')
            return 0
        logger.info(f'MysteryShop: 当前这一屏有 {len(positions)} 个达摩格')

        do_scrap = shop_config.black_daruma_scrap
        do_daruma = shop_config.black_daruma
        scrap_cap = shop_config.black_daruma_scrap_max_price
        daruma_cap = shop_config.black_daruma_max_price
        price_max = max(scrap_cap, daruma_cap, self.DARUMA_PRICE_READ_MAX)

        bought = 0
        for ax, ay in positions:
            for _ in range(self.HEISUI_BUY_MAX):
                qty = self._heisui_qty(image, ax, ay)
                # 片数 >1 时换一帧复核（见 _heisui_qty_confirm 的说明）。
                # 这里拿到的是新截图，价格/身份仍用本轮的 image，画面静止时两者一致。
                if qty > 1:
                    qty = self._heisui_qty_confirm(ax, ay, qty)
                price = self._price_in_box(
                    image, [ax + self.PRICE_DX, ay + self.PRICE_DY] + list(self.O_MS_PRICE.roi[2:]),
                    max_price=price_max)
                if price <= 0:
                    logger.warning(f'MysteryShop: 达摩({ax},{ay}) 价格读不到或超出上限，跳过')
                    break
                unit = price / qty

                # 身份以卡片左下角为准，价格只判上限（见 _cell_is_scrap 的说明）
                is_scrap = self._cell_is_scrap(image, ax, ay)

                if not is_scrap and unit < self.BLACK_DARUMA_MIN_PRICE:
                    logger.warning(f'MysteryShop: 达摩({ax},{ay}) 角判定为整只，但单价 {unit:.0f} '
                                   f'低于整只下限 {self.BLACK_DARUMA_MIN_PRICE}，按碎片处理')
                    is_scrap = True

                if is_scrap:
                    # 碎片：按单片价比上限。1/2/3 片是三个独立格子，各自比各自买。
                    if not do_scrap:
                        logger.info(f'MysteryShop: 达摩({ax},{ay}) {price} 勾玉 / {qty} 片 ≈ '
                                    f'单价 {unit:.0f}，是碎片但没勾选，跳过')
                        break
                    if unit > scrap_cap:
                        logger.info(f'MysteryShop: 御行达摩碎片({ax},{ay}) {price} 勾玉 / {qty} 片 = '
                                    f'单价 {unit:.1f}，高于上限 {scrap_cap}，不买')
                        break
                    logger.info(f'MysteryShop: 御行达摩碎片({ax},{ay}) {price} 勾玉 / {qty} 片 = '
                                f'单价 {unit:.1f}，不高于上限 {scrap_cap}，买')
                    label = '御行达摩碎片'
                else:
                    if not do_daruma:
                        logger.info(f'MysteryShop: 达摩({ax},{ay}) {price} 勾玉，是整只御行达摩但没勾选，跳过')
                        break
                    # 整只是四位数，44 宽的价格框会切掉首位（1920 读成 920），必须复核
                    full = self._daruma_full_price(image, ax, ay, price_max)
                    if full <= 0:
                        logger.warning(f'MysteryShop: 御行达摩({ax},{ay}) 窄窗口读到 {price}，'
                                       f'四位价格复核失败，当读不准跳过')
                        break
                    if full != price:
                        logger.info(f'MysteryShop: 御行达摩({ax},{ay}) 窄窗口 {price} -> 四位复核 {full}')
                    unit = float(full)
                    if unit > daruma_cap:
                        logger.info(f'MysteryShop: 御行达摩({ax},{ay}) 价格 {unit:.0f} 高于上限 '
                                    f'{daruma_cap}，不买')
                        break
                    logger.info(f'MysteryShop: 御行达摩({ax},{ay}) 价格 {unit:.0f} 不高于上限 '
                                f'{daruma_cap}，买')
                    label = '御行达摩'

                if not self._buy_heisui_at(ax, ay, qty, label, price, unit):
                    break
                bought += 1
                # 同一片连买时点击名相同，不清记录会撞 GameTooManyClickError（≥10 次）
                self.device.click_record_clear()
                if self.popup_stuck:
                    logger.warning('MysteryShop: 弹窗关不掉，本商店剩下的达摩不再买')
                    return bought
                # 买过之后画面会变（售罄遮罩 / 奖励残留），重新取一帧再读下一个
                self.screenshot()
                image = self.device.image
        if bought:
            logger.info(f'MysteryShop: 本屏达摩购买 {bought} 次')
        return bought

    def _heisui_positions(self, image) -> list:
        """
        在这一帧里找出所有黑碎，返回 [(ax, ay)]，即模板命中框的**左下角**绝对坐标。

        不用 match()：它只把一处的坐标回写进 roi_front，屏幕上第二片就丢了。
        match_all 会为同一片返回多个高度重叠的命中（相邻像素都过阈值），按 25 像素去重。
        match 元组是 (score, x, y, w, h)，左下角 = (x, y + h)。
        """
        positions = []
        for match in self.I_MS_HEISUI.match_all(image):
            x, y = int(match[1]), int(match[2])
            ax, ay = x, y + int(match[4])          # 第 5 项 = 模板高度
            if all(abs(ax - px) > self.HEISUI_MERGE_DIST
                   or abs(ay - py) > self.HEISUI_MERGE_DIST for px, py in positions):
                positions.append((ax, ay))
        # 从上到下、从左到右，买的时候顺序稳定，日志也好对
        positions.sort(key=lambda p: (p[1] // 100, p[0]))
        return positions

    def _corner_template(self):
        """
        从 I_MS_HEISUI 里切出卡片左下角 30×30，当身份判定的模板。

        不单独存一份 png：缺角本来就长在这块 40×40 里，再存一张只是同一块区域
        的第二份副本，改素材时容易忘了同步。锚点是命中框左下角，所以角块在模板
        内的坐标 = (CORNER_DX, 模板高 + CORNER_DY) = (5, 10)，切到底边为止。

        切一次缓存住：_cell_is_scrap 一屏要调好几次，没必要反复切。
        切不出来（素材被换小了）就返回 None，调用方按「判不了」处理。
        """
        if self._corner_tmpl is not None:
            return self._corner_tmpl
        rule = getattr(self, 'I_MS_HEISUI', None)
        base = None if rule is None else rule.image
        if base is None:
            logger.error('MysteryShop: 读不到 I_MS_HEISUI，无法判定达摩身份')
            return None
        size = self.CORNER_SIZE
        dx = self.CORNER_DX
        dy = base.shape[0] + self.CORNER_DY
        if dx < 0 or dy < 0 or base.shape[0] < dy + size or base.shape[1] < dx + size:
            logger.error(f'MysteryShop: I_MS_HEISUI 尺寸 {base.shape} 切不出 '
                         f'{size}×{size} 角块（dx={dx}, dy={dy}），无法判定达摩身份')
            return None
        self._corner_tmpl = np.ascontiguousarray(base[dy:dy + size, dx:dx + size])
        return self._corner_tmpl

    def _cell_is_scrap(self, image, ax: int, ay: int) -> bool:
        """
        锚点 (ax, ay) 这一格是「御行达摩碎片」还是整只「契约书·御行达摩」。

        为什么不再靠价格分（10-31 之前的做法）：价格区间只是当下的经验，出个打折
        整只或高价碎片就错了；而卡片边框形状是身份本身 —— 碎片卡左下角缺一块，
        整只卡四角齐全，跟价格、跟行情都无关。

        为什么不用整块 I_MS_HEISUI 判：缺角的斜切**本来就在它里面**（左下角那一刀，
        只是碎片的边框是亮橙色、整只是暗红直角），但 40×40 里约 5/6 面积是碎片和
        整只共用的那张达摩脸，斜切只占一小块，归一化相关被摊薄 —— 实测碎片 0.99、
        整只仍有 0.87，只差 0.12，阈值夹中间没余量。所以只取它左下角那块 30×30。

        搜索窗口给 ±CORNER_PAD：锚点实测在同格内稳定到 ±1 像素，但窗口放宽会让
        整只的直角也跟着蹭分（碎片仍 ≥0.9975、整只升到 ≤0.8229），所以 PAD 不能
        再加。阈值 0.90 两边各留约 0.09 / 0.08。
        """
        tmpl = self._corner_template()
        if tmpl is None:
            return False
        pad, size = self.CORNER_PAD, self.CORNER_SIZE
        x = ax + self.CORNER_DX - pad
        y = ay + self.CORNER_DY - pad
        win = size + pad * 2
        roi = image[max(y, 0):y + win, max(x, 0):x + win]
        if roi.shape[0] < size or roi.shape[1] < size:
            logger.warning(f'MysteryShop: 达摩({ax},{ay}) 角判定窗口越界，本格跳过')
            return False
        roi = np.ascontiguousarray(roi)
        score = float(cv2.matchTemplate(roi, tmpl, cv2.TM_CCOEFF_NORMED).max())
        return score >= self.CORNER_MIN_SCORE

    @staticmethod
    def _brief(kind: str, qty: int, price=None, unit=None) -> str:
        """
        日志里的一行道具描述：种类(片数) 价格 勾玉（单价 x）。

        碎片必须带片数和单价：1/2/3 片是三个独立格子、各自有独立上限，只写
        「御行达摩碎片 180」看不出买的是哪一种，也看不出到底贵不贵。
        整只和太鼓没有片数概念，价格就是单价，不重复写。

        一次买多件时（神秘咒符的确认框可以选数量）要写成「×3 共 270（单价 90.0）」：
        只写 270 会让人以为单价 270，只写 90 又对不上实际扣的钱。
        """
        name = f'{kind}({qty}片)' if kind == '御行达摩碎片' else kind
        if price is None:
            return name
        if unit is not None and qty and qty > 1:
            return f'{name} ×{qty} 共 {price} 勾玉（单价 {unit:.1f}）'
        if kind == '御行达摩碎片' and unit is not None:
            return f'{name} {price} 勾玉（单价 {unit:.1f}）'
        return f'{name} {price} 勾玉'

    def _log_found(self, items: list, where: str = '本屏') -> None:
        """
        把这一屏识别到的道具和价格打进日志。

        用户要能一眼看到「现在刷出了什么、多少钱」，不用去翻每一格的分支日志
        （那些日志只在决定买/不买时才出现，售罄和不勾选的格子根本不打印）。
        一件一行而不是挤成一行：日志窗口宽度有限，挤一行会被自动折行，
        价格和「单价」被拆到两行反而更难读。
        """
        if not items:
            logger.info(f'MysteryShop: [识别] {where}没有勾选的道具')
            return
        logger.info(f'MysteryShop: [识别] {where}共 {len(items)} 件：')
        for it in items:
            logger.info(f'MysteryShop: [识别]   · '
                        f'{self._brief(it["kind"], it["qty"], it["price"], it["unit"])}')

    def _heisui_unit_price(self, image, ax: int, ay: int, max_price: int = None) -> tuple:
        """
        算左下角锚点 (ax,ay) 这一片的单价，返回 (是否读成功, 价格, 片数, 单价)。

        价格读不到返回 False —— 由调用方跳过，绝不能拿 0 去比价、更不能拿 0 去平摊。
        max_price 要传 DARUMA_PRICE_READ_MAX 级别（而不是 PRICE_MAX=999）：整只御行达摩
        实测标价 1920，用 999 会被当成读不到，整只就永远进不了比价池、也不出现在日志里。
        """
        qty = self._heisui_qty(image, ax, ay)
        price = self._heisui_price(image, ax, ay, max_price)
        if price <= 0:
            return False, price, qty, 0.0
        return True, price, qty, price / qty

    def _heisui_qty(self, image, ax: int, ay: int) -> int:
        """
        读数量角标。只有 1 片时游戏根本不显示角标，所以「读不到」在这里就等于「1 片」。

        这里不用 ocr()：Digit 模式在 0.3~0.6 之间有一条「结果里含数字就放行」的挽救分支
        （module/ocr/base_ocr.py:201），无角标时达摩脸会被读成 "3" 放进来，直接
        54/3=18 当成便宜货买下去。改成自己取原始分数，低于 QTY_MIN_SCORE 一律当没有角标。
        """
        roi = [ax + self.QTY_DX, ay + self.QTY_DY] + list(self.O_MS_QTY.roi[2:])
        self.O_MS_QTY.roi = roi
        text, score = self.O_MS_QTY.model.ocr_single_line(self.O_MS_QTY.crop(image, roi))
        if score < self.QTY_MIN_SCORE:
            # 0.6~0.85 这段是「像数字但不够确信」，实际来源基本都是锚点被顶栏遮挡、
            # ROI 切进达摩脸白图案（11-21 那次 0.68 的 "3"）。留一行日志便于回查。
            if score >= self.OCR_MIN_SCORE:
                logger.info(f'MysteryShop: 片数读数 {text!r} 置信度 {score:.3f} < {self.QTY_MIN_SCORE}, '
                            f'按 1 片处理 (格子 ax={ax}, ay={ay})')
            return 1
        qty = self.O_MS_QTY.after_process(text)
        if not isinstance(qty, int) or qty < 1 or qty > self.QTY_MAX:
            return 1
        return qty

    def _heisui_qty_confirm(self, ax: int, ay: int, first: int) -> int:
        """
        片数 >1 时换一帧复核：两次读数一致才采信，否则按 1 片。

        为什么需要（11-21 在 16480 真机实测）：1 片卡在**滑动刚结束那一帧**，片数 ROI
        里的像素还是残影/动画状态，OCR 分数会从平常的 0.15~0.27 尖峰到 0.69~0.70，
        旧 0.6 阈值直接判 3 片（事故现场 0.681，就是这一帧）。同一格在 61 帧里只有
        滑动后第一帧会尖峰，第二帧立刻回落，所以「换一帧再读」是最直接的判据。
        模板匹配分数挡不住这条路（误判帧 0.9857，正常帧 0.9784~0.9932，分不开）。

        QTY_MIN_SCORE=0.85 是第一道防线，这里是第二道：尖峰上限无法靠采样穷举。
        失败方向安全 —— 一致才采信，不一致一律按 1 片（单价偏高 → 不买）。
        """
        self.device.sleep(self.QTY_CONFIRM_DELAY)
        self.screenshot()
        second = self._heisui_qty(self.device.image, ax, ay)
        if second == first:
            return first
        logger.warning(f'MysteryShop: 达摩({ax},{ay}) 片数两次读数不一致 '
                       f'({first} 片 / {second} 片)，按 1 片处理')
        return 1

    def _price_in_box(self, image, roi, max_price: int = None, rule=None) -> int:
        """
        在给定 ROI 里读价格数字，读不到 / 置信度不够 / 超出合理范围都返回 0。

        不用 ocr()：Digit 模式在 0.3~0.6 有一条「含数字就放行」的挽救分支
        （module/ocr/base_ocr.py:201），价格牌边上的装饰很容易被读成数字放进来。
        这里自己取原始分数，低于 0.6 一律当读不到。

        max_price 默认 PRICE_MAX：超上限的读数基本就是金币标价（五位数），
        必须放弃，否则 180000 金币会被当成 180 勾玉，单价直接变地板价。
        黑蛋整只标价 1920 超过 PRICE_MAX，调用时要把 max_price 放宽。

        rule 默认 O_MS_PRICE（货架价签 44×30）。购买确认框里的总价宽一号、
        而且不能借用 O_MS_PRICE —— 它的 roi 会被这里原地改写，尺寸一旦变宽，
        后面 _heisui_price 按 .roi[2:] 取尺寸的地方就跟着错位了。
        """
        if max_price is None:
            max_price = self.PRICE_MAX
        if rule is None:
            rule = self.O_MS_PRICE
        rule.roi = list(roi)
        text, score = rule.model.ocr_single_line(rule.crop(image, roi))
        if score < self.OCR_MIN_SCORE:
            return 0
        price = rule.after_process(text)
        if not isinstance(price, int) or price <= 0 or price > max_price:
            return 0
        return price

    def _heisui_price(self, image, ax: int, ay: int, max_price: int = None) -> int:
        """
        读黑碎的价格数字，读不到或明显不合理返回 0，由调用方跳过这一片。

        黑碎在神秘商店里恒为勾玉标价，而价格牌左侧的勾玉图标在 ROI 左边之外
        （见 PRICE_DX 的注释），所以 ROI 里只剩数字。
        """
        roi = [ax + self.PRICE_DX, ay + self.PRICE_DY] + list(self.O_MS_PRICE.roi[2:])
        return self._price_in_box(image, roi, max_price)

    def _daruma_full_price(self, image, ax: int, ay: int, max_price: int) -> int:
        """
        整只御行达摩的价格复核，读不准返回 0（调用方据此跳过）。

        为什么不能直接用 44 宽的那次读数：整只标价是四位数（实测「契约书·御行达摩
        1920」），牌子上这串数字横向约 59 像素，塞不进 44 宽的 O_MS_PRICE。实测按
        +56 去读，左边那个「1」被切掉，读出来是 **920** —— 按 920 跟上限比，一台
        1920 的整只就被当成 920 买下来了，而且 920 还落在「像黑蛋」的区间里，
        分流也拦不住。改成 64 宽的窗口：左边界 44 仍然躲开价格牌左侧的勾玉图标
        （实测图标右缘在 +39），40 位以上的四位价放得下；读不到就说明这串数字超出
        了能可靠识别的宽度，宁可跳过也不拿一个残缺价格去比价。
        """
        roi = [ax + self.PRICE_WIDE_DX, ay + self.PRICE_DY, self.PRICE_WIDE_W, 30]
        return self._price_in_box(image, roi, max_price)

    def _dialog_qty_price(self, image, jx: int, jy: int, max_price: int = None):
        """
        购买确认框里的「数量」和「总价」，读不到就返回 (1, 0)。

        为什么必须读数量：确认框底部那个价格是**这一单的总价**，不是单价。数量 1 时
        两者相同；一旦游戏把数量记成 2、3（右边还有「最大」箭头），总价就是单价的整数倍
        —— 直接拿总价去比「数值小于等于 85」，3 张 90 的符咒会被读成 270 判成超上限不买，
        或者反过来把便宜的漏掉。所以统一按 单价 = 总价 / 数量 来判。

        数量读不到就当 1：不带「- 1 +」数量调节的确认框（四星奉为达摩那种）里，
        这个位置是道具说明文字，OCR 分数只有 0.19，低于 OCR_MIN_SCORE，自然落到 1。

        但反过来，**带调节器的确认框里数量必须读准**：2026-10-31 真机上点了「最大」
        之后数量是 2、总价 160，旧偏移读到的是空白（0.534）→ 退回 1 → 单价被算成 160。
        所以偏移按「数量 1 与数量 2 都要读对」重新标定过（见 DLG_QTY_DX/DY 的注释）。

        (jx, jy) 是勾玉确认键命中框的左上角：确认框有两套布局，勾玉键上下差 44 像素，
        只有相对它取偏移才不跑偏（两套布局实测总价都读得准）。
        """
        if max_price is None:
            max_price = self.DARUMA_PRICE_READ_MAX
        qty_roi = [jx + self.DLG_QTY_DX, jy + self.DLG_QTY_DY, 36, 34]
        self.O_MS_DLG_QTY.roi = qty_roi
        text, score = self.O_MS_DLG_QTY.model.ocr_single_line(
            self.O_MS_DLG_QTY.crop(image, qty_roi))
        qty = 1
        if score >= self.OCR_MIN_SCORE:
            value = self.O_MS_DLG_QTY.after_process(text)
            if isinstance(value, int) and 1 <= value <= self.QTY_MAX:
                qty = value
        price = self._price_in_box(
            image, [self._dlg_price_left(image, jx, jy), jy + self.DLG_PRICE_DY,
                    self.DLG_PRICE_W, 34],
            max_price, rule=self.O_MS_DLG_PRICE)
        return qty, price

    def _dlg_price_left(self, image, jx: int, jy: int) -> int:
        """
        购买确认框里「总价」数字的 ROI 左边界（绝对 x），找不到就退回固定偏移。

        做法：在勾玉图标那一带横扫，逐列数深色像素，第一个够多的列就是数字的起笔。
        数字是深棕（三通道最大值 < DLG_DARK_LEVEL），勾玉图标是红色，横幅底是浅橙，
        所以深色判据天然只认数字。实测（三张真机弹窗截图）：
            横幅空白列 0%、勾玉图标列 0.3%、数字笔画列 10~33%
        DLG_DARK_COL_MIN=8 卡在中间，图标整块被滤掉。

        为什么要自动化而不是吃固定 DLG_PRICE_DX：见那个常量上面的注释 ——
        固定偏移只留 10 像素余量，一旦框进勾玉图标，「80」会被读成「980」。

        定位成功后返回「左边界 −2」留一点白边；这是实测读数最好的位置
        （三张图分数 0.997/0.992/0.992）。定位结果超出合理区间（找到的是别的
        深色物件）或根本找不到，返回固定偏移，行为与以前完全一致。
        """
        h, w = image.shape[:2]
        x0, x1 = max(0, jx - 10), min(w, jx + 140)
        y0, y1 = max(0, jy + 4), min(h, jy + 44)
        if x1 - x0 < 40 or y1 - y0 < 10:
            return jx + self.DLG_PRICE_DX

        win = image[y0:y1, x0:x1]
        dark = win.max(axis=2) < self.DLG_DARK_LEVEL if win.ndim == 3 \
            else win < self.DLG_DARK_LEVEL
        for offset, count in enumerate(dark.sum(axis=0)):
            if count < self.DLG_DARK_COL_MIN:
                continue
            left = x0 + offset
            if self.DLG_PRICE_LEFT_MIN <= left - jx <= self.DLG_PRICE_LEFT_MAX:
                return left - 2
            break
        return jx + self.DLG_PRICE_DX

    def _close_purchase_dialog(self, retry: int = 3) -> bool:
        """
        点左侧空白关掉购买确认框，并确认它真的关了。

        判据用勾玉确认键：它只在确认框里出现，货架上是没有的。不确认的话，下一格的
        模板匹配会跑在确认框画面上，点位全错。
        """
        for i in range(retry):
            self.click(self.C_MS_BLANK)
            sleep(0.6)
            self.screenshot()
            if not self.appear(self.I_MS_JADE_BUY):
                return True
            logger.warning(f'MysteryShop: 购买确认框还在，再点一次空白（第 {i + 1} 次）')
        return False

    def _buy_heisui_at(self, ax: int, ay: int, qty: int = 1, label: str = '御行达摩碎片',
                       price: int = None, unit: float = None) -> bool:
        """
        达摩格的薄包装：40×40 模板高、点图标框、I_MS_CHECK_BLACK 判据。

        label 只用于记账和日志。整只御行达摩和碎片是同一张达摩脸、同一个判据，
        但记账时必须分开：整只的 qty 恒为 1，要是也记成「黑碎 1 片」，
        后面就会把好友店真正的 1 片装碎片当成「已经买过」而跳过。
        price / unit 只用于日志（「买了什么、多少钱」），不参与点击。

        **check 给两份**（用户 11-04 要求）：碎片确认框右下角带「这一单几片」的角标，
        数字随片数变（1/2/3…），老模板 ms_check_black 的 86 宽恰好把 2 片时的角标框进去了
        —— 实测 2 片弹窗只有 0.911，片数再多还会继续掉。ms_check_black_new 专门把角标
        整块裁掉（70 宽），对任何片数都一样：实测 1 片 0.991、2 片 1.000，命中位置都在
        (595,258)，一份通吃。

        **整只御行达摩传 None（不做身份校验）**：用户 11-04 明确说「整颗目前没找到 check
        素材」。整只和碎片图标本体确实是同一张达摩脸（货架截图比对过），但确认框的外框
        形状不同（碎片六边形斜角、整只方形直角），拿碎片模板硬套能不能过完全没法实测。
        与其赌一个没标定过的模板、认不出就白丢一只整只，不如退到闸门①：只按「画面大改」
        判弹窗（见 _buy_at）。整只的漏买代价远大于误买的代价 —— 点的是货架识别出来的精确
        格子，弹窗里本来就该是它。
        """
        if label == '御行达摩':
            check = None
        else:
            check = (self.I_MS_CHECK_BLACK, self.I_MS_CHECK_BLACK_NEW)
        return self._buy_at(ax, ay, self.HEISUI_H, self.HEISUI_CLICK,
                            check, label, qty, price, unit)

    def _jade_short_cancel(self) -> bool:
        """
        屏幕上是「勾玉不足」弹窗吗？是就点取消、置位 jade_short、返回 True。

        **靠文字判、不靠按钮判**：这个弹窗的取消按钮（I_UI_CANCEL 438,405,177,62 /
        I_UI_CANCEL_SAMLL 472,389,128,62）和普通确认框（刷新商店那个）位置尺寸完全
        一样，只看按钮分不开 —— 一误判就会把正常的刷新确认框给点掉。所以先匹配
        弹窗里那句『勾玉不足』的文字，确认是它之后再点取消。

        两种弹窗是两个不同控件，字宽 24px vs 28px（差 1.17 倍），一份模板对另一份
        只有 0.36，所以 ms_jade_short / ms_jade_short_samll 两份都要测（阈值 0.8）：
          「勾玉不足，是否前往购买勾玉？」
          「勾玉不足，是否前往商城？」
        33 张正常商店截图 / 其它弹窗对两份模板最高 0.2393 / 0.2494，不会误报。

        roiBack 给的是 140,150,1000,420，覆盖整块弹窗区、不紧贴文字：两版面板本身的
        位置就差 30px 左右（实测外接框 403~872 对 433~846），而『勾玉不足』这四个字
        恰好两版都在 (457, 297) 附近。真按文字紧贴着裁窗口，纵向只剩 12px 余量，
        弹窗一浮动就漏；放大到整块后负样本最高只从 0.2343 涨到 0.2494，阈值 0.8
        仍有 0.55 余量。文字位置稳定、窗口放宽，等于把「弹窗挪了位置」这个变量消掉。

        只点取消：确定/确认会跳到商城或勾玉购买页，直接把任务带离神秘商店。
        appear 自带同一帧的结果缓存，多次调用不会重复截图、重复匹配。
        """
        if self.jade_short:
            return True
        text = None
        for rule in (self.I_MS_JADE_SHORT, self.I_MS_JADE_SHORT_SAMLL):
            if self.appear(rule):
                text = rule
                break
        if text is None:
            return False

        logger.warning(f'MysteryShop: 勾玉不足（匹配到 {text.name}），点取消')
        clicked = False
        for rule in (self.I_UI_CANCEL, self.I_UI_CANCEL_SAMLL):
            if self.appear(rule):
                self.click(rule)
                clicked = True
                break
        if not clicked:
            # 文字认出来了但取消按钮没匹配上：两版取消按钮的重叠区是 x472-600、y405-451，
            # 点重叠区中心兜底，绝不点右边那个确定。
            logger.warning('MysteryShop: 勾玉不足的取消按钮没匹配上，按重叠区兜底点击')
            self.click(RuleClick(roi_front=(516, 416, 40, 24),
                                 roi_back=(516, 416, 40, 24), name='ms_jade_cancel'))
        sleep(0.5)
        self.jade_short = True
        logger.warning('MysteryShop: 勾玉不足，本次运行跳过所有勾玉道具'
                       '（神秘咒符 / 御行达摩碎片 / 御行达摩 / 三星太鼓 / 四星太鼓）')
        return True

    def _buy_at(self, ax: int, ay: int, tmpl_h: int, click_box: tuple,
                check, label: str, qty: int = 1, price: int = None,
                unit: float = None, read_dialog: bool = False,
                cap: int = 0) -> bool:
        """
        点开左下角锚点 (ax,ay) 这一格并买 1 次，返回是否真的买到了。

        qty 只用于记账（_mark_bought），不参与点击：买到的商品属于「哪一片数」，
        后面全店比价时要靠它判断「这种早就买过了，不用再找」。

        **购买确认框**：点商品图标后先弹确认框，上半是道具大图、下半是勾玉确认键
        （591,498,49,45）。第一段等 check（道具大图）证明「框真开了、也没点错格子」，
        第二段优先点勾玉确认键 I_MS_JADE_BUY —— 认出来就只点它，绝不同时盲点
        C_BUY_ONE（两者位置重叠，会买两次）；认不出来才退回盲点。点完才出
        「获得奖励」或「勾玉不足」。

        **勾玉不足**：点开商品后要么出「获得奖励」（买到），要么弹「勾玉不足」。
        后者的确定/确认按钮和普通确认框是同一套模板，只能靠『勾玉不足』这几个字
        认（详见 _jade_short_cancel）。认出来就点取消、置位 jade_short 并返回 False，
        之后本趟任务不再买任何勾玉道具。

        锚点是左下角，点图标要换算回左上角：top = ay - tmpl_h。

        三段全部自带 Timer，任何一段超时都点空白关弹窗返回 False —— 这里绝不能
        照抄 Buy.buy_one 的 while 1，那个循环在弹窗不出现时会一直点固定坐标，
        最后撞 GameTooManyClickError 把整条任务炸掉。

        判据 check 是购买弹窗里那块道具大图（黑碎 I_MS_CHECK_BLACK、三星太鼓
        I_MS_CHECK_TAIKO_3 …），它出现才说明点的是这个道具、弹窗真的开了
        （也是唯一能确认「没点错格子」的信号）。**只有它，没有兜底**。

        **唯一的例外是 check=None**：目前只有整只御行达摩走这条路（用户 11-04 说
        「整颗没找到 check 素材」）。这时闸门②整个跳过，只留闸门①的画面大改 ——
        等于承认「无法验明框里是什么」。只有在该道具**漏买代价 > 误买代价**、而且
        点击坐标本身就来自货架识别（不是盲点）时才允许这么用。别拿它当省事捷径。

        **check 可以传多个（tuple / list），任一份命中即算**。同一件道具在
        「老式」和「新式」两套确认框里，道具大图的位置和下方装饰都不同
        （四星太鼓实测：老式顶边 y277、新式顶边 y234，老模板对新的全图最高只有 0.166），
        一张模板认不了两种布局。现在的分工：
          神秘咒符  I_MS_CHECK_BLUE            + I_MS_CHECK_BLUE_NEW
          御行达摩碎片  I_MS_CHECK_BLACK       + I_MS_CHECK_BLACK_NEW（角标免疫，见下）
          御行达摩整只  None                   （暂无确认框素材，只判画面大改）
          三星太鼓  I_MS_CHECK_TAIKO_3         + I_MS_CHECK_TAIKO_3_NEW
          四星太鼓  I_MS_CHECK_TAIKO_4         + I_MS_CHECK_TAIKO_4_NEW
        传单个规则也照旧可用（只有一份模板的道具就这么传）。若某件道具将来出现了
        第三种布局，症状是「弹窗开着却报购买弹窗没出现」—— 按新布局再补一张模板即可，
        别改回去用按钮当判据。

        **达摩这组是另一种情况，不是两套布局**：碎片确认框右下角会写「这一单几片」，
        数字随片数变（1/2/3…）。老模板 86 宽恰好把 2 片时的角标框了进去，实测掉到
        0.911；ms_check_black_new 把角标整块裁掉（70 宽、竖向取满），对任何片数都不敏感。
        两份都留着是因为老模板已在 1 片场景实买验证过，新的只管加保险、不回退老的。

        read_dialog=True 时，在点勾玉确认键之前先读确认框里的「数量」和「总价」，
        按 单价 = 总价 / 数量 复核一遍（见 _dialog_qty_price）。传了 cap 且复核出的
        单价超上限，就点空白关掉确认框、不买 —— 货架上的价签可能读错，确认框里这行
        是即将真扣的那笔钱，以它为准。默认 False，达摩 / 太鼓那些没有数量调节器的
        商品不用多这一步。

        **「最大」按钮**：确认框的数量行最右侧有时会多一个双上箭头圆按钮（I_MS_MAX_BUY），
        点它数量直接跳到这次能买的上限。出现就点、没出现就按数量 1 点勾玉。点了之后
        总价变成 N 份的钱，所以即使 read_dialog=False 也会强制读一次数量/总价复核单价。

        **两道闸门**（没做到就会花错钱，见 POPUP_MIN_DIFF 上面的事故记录）：
        ① 点完画面必须真的变，否则判点空立刻收手，绝不再点任何坐标；
        ② 确认框里的单价必须等于货架上那一格，不符就取消 —— 弹开别的商品时，
        购买框、勾玉确认键全都一模一样，只有价格能把它认出来。
        """
        cx, cy, cw, ch = click_box
        top = ay - tmpl_h
        # check 允许传单个规则或一组规则（两套确认框布局各一份模板，见 docstring）；
        # 传 None = 这件道具还没有确认框大图素材，只按「画面大改」判弹窗（见下面的闸门说明）
        if check is None:
            checks = ()
        elif isinstance(check, (tuple, list)):
            checks = tuple(check)
        else:
            checks = (check,)
        if self.jade_short:
            # 本趟已经确认勾玉不够，别再点 —— 点了也只会弹一次「勾玉不足」白等一圈
            logger.info(f'MysteryShop: 勾玉不足中，跳过 {label}({ax},{ay})')
            return False
        icon = RuleClick(roi_front=(ax + cx, top + cy, cw, ch),
                         roi_back=(ax + cx, top + cy, cw, ch),
                         name=f'ms_buy_{ax}_{ay}')
        # 闸门①：点下去之前先留一帧底片。售罄的格子点了游戏毫无反应，画面几乎不动；
        # 弹窗真开出来，画面会大改（量化数据见 POPUP_MIN_DIFF 的注释）。
        # 只靠下面那句 appear(check) 挡不住 —— 11-04 那次就是它在货架上成立、直接放行。
        self.screenshot()
        popup_before = self.device.image.copy()
        self.click(icon)
        sleep(1)

        timer = Timer(self.HEISUI_POPUP_TIMEOUT).start()
        still = 0               # 连续「画面没变」的次数，连续 3 次（约 1.2 秒）就判点空了
        while 1:
            self.screenshot()
            diff = float(cv2.absdiff(popup_before, self.device.image).mean())
            if self._jade_short_cancel():
                return False
            # 弹窗判定 = 模板命中 **且** 画面真的变了。两个条件缺一不可：模板会误命中，
            # 画面动也可能只是别处的动画；同时成立才说明「这一格弹出了购买框」。
            #
            # 确认框有**两套布局**，道具大图的位置和下方装饰都不一样：
            #   老式（达摩碎片那种，剩余次数恒为 1、没有数量调节）：大图顶边 y277。
            #   新式（带「- 1 +」数量调节）：大图顶边 y234，比老式高 40 多像素。
            #   11-04 17:54 四星太鼓实测：老模板对新式全图最高只有 0.166，于是弹窗明明
            #   已开、这里一直不成立，白等 8 秒后报「购买弹窗没出现，多半已售罄」，那格就没买。
            # 所以每件道具都给两份模板（ms_check_* 老式 + ms_check_*_new 新式），checks
            # 里任一命中都算。**只标定了其中一种布局的道具，碰到另一种布局就认不出** ——
            # 这时宁可这一格不买，也绝不拿别的信号凑合，理由见下面两条。
            #
            # 不用 I_MS_MAX_BUY（「最大」双箭头按钮）兜底：它只能证明「弹出来一个带数量
            # 调节的框」，证明不了框里是哪件道具。11-04 那次 45 勾玉买错三星太阴，
            # 就是先点空一格、又在货架上误命中，一路放行到底的。
            # 不用 I_MS_JADE_BUY 兜底：售罄格弹出的**道具说明面板**上也印着勾玉价格图标
            # （货架实测 0.677），拿它判会把说明面板当成购买框，接着去点最大/勾玉键。
            if diff >= self.POPUP_MIN_DIFF and (not checks or any(self.appear(c) for c in checks)):
                break
            if diff < self.POPUP_MIN_DIFF:
                still += 1
                if still >= self.POPUP_STILL_LIMIT:
                    logger.warning(f'MysteryShop: {label}({ax},{ay}) 点了之后画面连续 {still} 次'
                                   f'没变化（差 {diff:.1f} < {self.POPUP_MIN_DIFF}），判为点空'
                                   f'（多半已售罄），跳过这一格')
                    if not self.close_popup():
                        self.popup_stuck = True
                    return False
            else:
                still = 0
            if self.appear(self.I_BUY_RMB):
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 弹出人民币购买，取消')
                self.click(self.C_BUY_CANCEL)
                sleep(0.5)
                return False
            if timer.reached():
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 购买弹窗没出现（多半已售罄），跳过')
                if not self.close_popup():
                    self.popup_stuck = True
                return False
            sleep(0.3)

        # 闸门②：确认框里的钱必须等于货架上读到的那一格。
        # 闸门① 只保证「有东西弹出来了」，保证不了「弹的是我点的那一件」—— 弹错商品时，
        # 所有购买框下半截的勾玉确认键长得一模一样，唯一还能区分的就是价格：
        # 达摩碎片 40、三星太阴 45，这一单差的就是这 5 勾玉。
        # 必须在点「最大」之前读：点了最大总价变成 N 份的钱，就没法跟货架单价比了。
        # 坐标一定在 appear 之后取 —— appear 命中会把 roi_front 原地改写成命中框的
        # 绝对坐标（module/atom/image.py:175 _update_roi_front），而确认框有两套布局，
        # 勾玉键上下差 44 像素，只有用命中位置算偏移才不会读到空白。
        # 期望价用 unit（复核后的单价）而不是 price：整只御行达摩是四位数，货架上那个
        # 44 宽的窄窗口会把首位切掉（1920 读成 920），拿它去比会误拦。
        expect = unit if unit else price
        if expect and self.appear(self.I_MS_JADE_BUY):
            jx, jy = self.I_MS_JADE_BUY.roi_front[0], self.I_MS_JADE_BUY.roi_front[1]
            dqty, dprice = self._dialog_qty_price(self.device.image, jx, jy)
            if dprice > 0:
                dunit = dprice / dqty
                if abs(dunit - expect) > self.DLG_PRICE_TOLERANCE:
                    # OCR 抖一次就取消太亏，隔 0.3 秒重取一帧复核第二遍，两遍都不符才拦
                    sleep(0.3)
                    self.screenshot()
                    if self.appear(self.I_MS_JADE_BUY):
                        jx, jy = self.I_MS_JADE_BUY.roi_front[0], self.I_MS_JADE_BUY.roi_front[1]
                    dqty, dprice = self._dialog_qty_price(self.device.image, jx, jy)
                    if dprice > 0 and abs(dprice / dqty - expect) > self.DLG_PRICE_TOLERANCE:
                        logger.warning(f'MysteryShop: {label}({ax},{ay}) 确认框单价 '
                                       f'{dprice / dqty:.0f} 与货架价 {expect} 不符'
                                       f'（多半点开了别的商品），取消不买')
                        if not self._close_purchase_dialog():
                            self.popup_stuck = True
                        return False
                    logger.info(f'MysteryShop: {label}({ax},{ay}) 单价复核第二遍为 '
                                f'{dprice / dqty:.0f}，与货架价一致，继续')

        # 有些道具的确认框，数量行最右侧还多一个「最大」圆按钮（两个向上箭头）：
        # 点它会把数量直接拉到这次能买的上限（剩 3 次就一次买 3 份）。
        # 用户 10-31 定死：**出现就点它，没出现就按数量 1 直接点勾玉**。
        # 只有带「- 1 +」数量调节的确认框才渲染这个按钮（不带调节的确认框里
        # 那块位置是道具说明文字，模板最高只有 0.73，阈值 0.85 认不出来，自然跳过）。
        #
        # 点完之后底部总价变成 N 份的钱，所以下面**必须重读一次数量/总价**，
        # 仍按 单价 = 总价 / 数量 比上限 —— 拿 3 倍的总价去跟单份上限比，
        # 会把本来就便宜的货误判成超限。
        max_clicked = False
        order_qty = 1           # 这一单实际买几份：只有点过「最大」才会 > 1
        if self.appear(self.I_MS_MAX_BUY):
            if self.click(self.I_MS_MAX_BUY, interval=1):
                max_clicked = True
                # 数量和总价的数字是一格一格跳上去的，等它停稳再读，否则会读到中间值
                sleep(0.5)
                self.screenshot()
                logger.info(f'MysteryShop: {label}({ax},{ay}) 确认框有「最大」按钮，已点成一次买满')
            else:
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 认出「最大」按钮但没点下去，按数量 1 买')

        # 确认框已经开了，先读「数量」和「总价」，按单价复核一遍再决定点不点 ——
        # 点下去就是真花钱，所以校验必须放在点击之前。读不到总价就沿用货架上读到的那份。
        # 点了「最大」之后一定要读：价格已经不是货架上那个单份价了。
        dialog_ok = (read_dialog or max_clicked) and self.appear(self.I_MS_JADE_BUY)
        if max_clicked and not dialog_ok:
            # 点过「最大」之后连勾玉键都认不出来，画面已经不可信：这时点下去
            # 可能是「以 N 份的钱」结账，而我们对这个 N 一无所知。
            logger.warning(f'MysteryShop: {label}({ax},{ay}) 点「最大」之后确认框认不出来了，放弃这一格')
            if not self.close_popup():
                self.popup_stuck = True
            return False
        if dialog_ok:
            jx, jy = self.I_MS_JADE_BUY.roi_front[0], self.I_MS_JADE_BUY.roi_front[1]
            dqty, dprice = self._dialog_qty_price(self.device.image, jx, jy)
            if dprice > 0:
                dunit = dprice / dqty
                logger.info(f'MysteryShop: {label}({ax},{ay}) 确认框读到 数量 {dqty} / 总价 '
                            f'{dprice} 勾玉（单价 {dunit:.1f}）')
                if cap and dunit > cap:
                    logger.info(f'MysteryShop: {label}({ax},{ay}) 确认框单价 {dunit:.1f} 高于上限 '
                                f'{cap}，取消不买')
                    if not self._close_purchase_dialog():
                        self.popup_stuck = True
                    return False
                # 点过「最大」之后总价是 N 份的钱，位数可能超出价格框被切掉首位，
                # 而截断只会让数字变小 —— 算出的单价明显低于货架单价就说明读的是
                # 残数。这时候宁可这一格不买，也不能按读错的钱扣勾玉。
                if max_clicked and unit and dunit < unit * self.DLG_UNIT_MIN_RATIO:
                    logger.warning(f'MysteryShop: {label}({ax},{ay}) 确认框总价 {dprice} 算出的单价 '
                                   f'{dunit:.1f} 明显低于货架单价 {unit:.1f}，多半是总价被截断，取消不买')
                    if not self._close_purchase_dialog():
                        self.popup_stuck = True
                    return False
                # price / unit 一律存**单份**：qty 是货架规格（碎片是 1/2/3 片那种），
                # 绝不能拿它装「这一单买几份」—— 1 片 × 3 份会被 _mark_bought 记成
                # 「3 片买过了」，真正的 3 片那格反而漏买。份数单独用 order_qty 记。
                order_qty = dqty
                price, unit = int(round(dunit)), dunit
            elif max_clicked:
                # 点了「最大」却读不到总价：这一单要花多少勾玉完全不知道，不能盲点。
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 点了「最大」但读不到总价，'
                               f'不知道这一单花多少，取消不买')
                if not self._close_purchase_dialog():
                    self.popup_stuck = True
                return False

        timer = Timer(self.HEISUI_BUY_TIMEOUT).start()
        tries = 0
        while 1:
            self.screenshot()
            if self._jade_short_cancel():
                return False
            # 「已达上限」：点勾玉键之后，游戏对**持有量到顶**的道具会再拦一道
            # 「当前持有的XX数量已达上限，是否继续？」，必须点确定才真的成交。
            # 用户 11-04 定死：只要买道具时出现这个框就点确定，不许空等。
            # 必须排在 I_MS_JADE_BUY 前面 —— 那个框盖在确认框上时勾玉键仍可能露出来，
            # 先判勾玉键就会一轮轮点它（点了没反应），白耗到 12 秒超时后判「没买到」，
            # 用户看到的就是「弹了上限框、脚本没点、道具没买到」。
            if self._limit_warn_appear():
                if self._limit_continue():
                    tries += 1
                    timer.reset()
                    continue
            if self.ui_reward_appear_click():
                break
            if tries >= self.HEISUI_BUY_TRIES:
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 点了 {tries} 次购买都没出获得奖励，'
                               f'关弹窗放弃')
                if not self.close_popup():
                    self.popup_stuck = True
                return False
            if self.appear(self.I_BUY_RMB):
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 弹出人民币购买，取消')
                self.click(self.C_BUY_CANCEL)
                sleep(0.5)
                return False
            if self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1):
                # 确认框弹出来是真状态变化，给它重置计时；同时占用一次尝试名额
                tries += 1
                timer.reset()
                continue
            if self.appear(self.I_MS_JADE_BUY):
                # 购买确认框下半那个勾玉图标（591,498,49,45）= 「花勾玉买」的确认键，
                # 点它才会出「获得奖励」或「勾玉不足」。认出来就只点它然后 continue，
                # **绝不落到下面盲点 C_BUY_ONE** —— 两者位置高度重叠（C_BUY_ONE 是
                # 551,506,174,36），同一次判断里连点两下就是买两次，白花勾玉。
                # 这里不 reset timer：道理和盲点一样，稳住 12 秒超时别被自己续命。
                if self.click(self.I_MS_JADE_BUY, interval=1):
                    tries += 1
                continue
            if self.click(self.C_BUY_ONE, interval=1):
                # 这里绝不能 timer.reset()：click() 的返回值是「interval 到了且真的点下去了」
                # （tasks/base_task.py:566），不是「点到了有效东西」。固定坐标盲点必然返回 True，
                # 一 reset 这个 12 秒超时就永远走不到，弹窗卡住时会每秒盲点到
                # GameTooManyClickError。所以盲点只计数、不重置。
                tries += 1
                continue
            if timer.reached():
                logger.warning(f'MysteryShop: {label}({ax},{ay}) 没买到（没出现获得奖励）')
                if not self.close_popup():
                    self.popup_stuck = True
                return False
            sleep(0.3)

        # 奖励动画没散就去找下一片，模板匹配会跑在动画上，坐标全错
        # 注意：出奖励那一下已经在上面点过一记了（ui_reward_appear_click 自带 interval=0.4），
        # 这里只在面板迟迟不散时补点，且总补点次数封顶 —— 不再像上游那样「一直点击」。
        timer = Timer(self.HEISUI_REWARD_TIMEOUT).start()
        clicks = 0
        while 1:
            self.screenshot()
            if not self.appear(self.I_UI_REWARD, threshold=0.6):
                break
            if timer.reached():
                logger.warning('MysteryShop: 获得奖励动画没散，继续往下走')
                break
            if clicks >= self.HEISUI_REWARD_CLICKS:
                sleep(0.2)          # 补点名额用完，只等不点
                continue
            if self.ui_reward_appear_click():
                clicks += 1
            sleep(0.2)
        if order_qty > 1:
            logger.info(f'MysteryShop: [买到] {self._brief(label, qty, price, unit)} '
                        f'×{order_qty} 份 共 {order_qty * price} 勾玉 格子 ({ax},{ay})')
        else:
            logger.info(f'MysteryShop: [买到] {self._brief(label, qty, price, unit)} 格子 ({ax},{ay})')
        self._mark_bought(label, qty)
        return True

    def _mark_bought(self, label: str, qty: int = 1):
        """
        记下「这种商品已经买走一件了」，后面全店不再比价。

        种类名统一成比价池的写法（黑碎 -> 御行达摩碎片），键是 (种类, 片数)。
        为什么带片数：1 片 / 2 片 / 3 片在商店里是三个独立格子、各有各的剩余次数，
        买走 1 片的那格不会让 2 片、3 片变黑，所以它们还得继续比价。
        """
        kind = self.KIND_ALIAS.get(label, label)
        self.bought_kinds = self.bought_kinds | {(kind, qty)}
        name = f'{kind} {qty} 片' if kind == '御行达摩碎片' else kind
        logger.info(f'MysteryShop: 已记下「{name}」买过，后续全店不再比价这一种')

    # ==================== 第二趟：跨店比价 ====================
    def _run_pass2(self, con):
        """
        第二趟：把每家店都只「记录」一遍，挑出每件道具最便宜的那家，再倒着走回去买。

        和第一趟的分工：
        - 第一趟买的是**刷新前**那批（刷新后永久消失，等不到比价），并把刷新后那批
          分享出去但**不买**；第一趟一个好友店都不逛。
        - 第二趟因此拿到的是一整片没被动过的货架：自己的店（第一趟刷出来那批）
          + 每个好友的店，全都还在，可以放心比价。

        为什么不边逛边买：同样的黑碎 A 店 48、B 店 60，边逛边买会先把 60 的买掉。
        所以先只记录、后回头买：

        ① 自己的店只记录（第一趟没买刷新后那批）；
        ② 逐个好友店只记录、不买；
        ③ 挑出每件道具最便宜的那一家，用左箭头**倒着走回去**买。

        「倒着走」是因为 next_one() 只能往前，而记录时已经走到最后一家；
        I_MS_BEFORE（左侧白色左箭头）可以直接退，不必从自己的店重切一遍。
        自己的店没有这个左箭头 —— 这既是「第一家」的判据，也是回程的终点标志。

        **全程不分享**（用户要求）。第二趟也不刷新：每天的 5 勾玉刷新是第一趟的事，
        这里要的是「直接比较每个商店的价格」，多刷一次只会把已经记过的价格作废。

        **金币道具在记录阶段就地买掉**（`_scan_shop(buy_coin=True)`，**每一屏**都买，
        开关「购买金币道具」没勾时一件都不买）：
        它不参与比价，价格固定，早买晚买一样；拖到回程会漏掉「没进 plan 的店」。
        自己店的金币格第一趟 ④ 就已经买过了（11-18 起），这里再扫一遍只会有
        「已售罄，跳过」，没有副作用；好友店的金币格是这一趟才第一次碰到。

        **神秘咒符（蓝票）11-18 起也进比价池**（用户要求第二趟比价、回程买）：
        它和达摩 / 太鼓一样按单价（蓝票就是标价）挑最便宜那家，回程走到那家买。
        但它**不进指纹**（见 _signature），所以对切店自愈的重定位没有任何影响；
        回程下单时按 read_dialog 复核「总价 ÷ 数量」，点过「最大」也再核一次上限。

        **蓝票全局只买一件，不是图省事，是游戏机制决定的**（11-18 用户确认）：
        一家店的蓝票最多 3 张，下单时点「最大」就一次买完这家的量；而买完之后
        别的店的蓝票也就买不了了 —— 等于一天只能在「买哪一家」里挑一个，压根没有
        「每家都买」这个选项。所以 _pick_cheapest 按 (种类, 片数) 全局只留最便宜的
        那一条，正好是唯一可行且最优的做法，不要改成「逐家买光」。
        """
        cfg = con.shop_config
        catalogs = []

        # ① 自己的店（第一趟刷新出来的那批，第一趟只识别没买）
        self.shop_tag = '自己的店'
        items = self._scan_shop(cfg, buy_coin=True)
        catalogs.append((0, items))
        logger.info(f'MysteryShop: [比价] 自己的店记录 {len(items)} 件')

        # ② 好友店逐个只记录（金币道具顺路买掉，它不参与比价）
        idx = 1
        while idx <= self.COMPARE_MAX_SHOPS:
            if not self.next_one():
                break
            self.shop_tag = f'第 {idx} 家好友店'
            items = self._scan_shop(cfg, buy_coin=True)
            catalogs.append((idx, items))
            logger.info(f'MysteryShop: [比价] 第 {idx} 家记录 {len(items)} 件')
            idx += 1

        if not catalogs:
            logger.warning('MysteryShop: [比价] 一家店都没记录到，直接收奖励')
            self._log_switch_stats()
            return

        plan = self._pick_cheapest(catalogs, cfg)
        if not plan:
            logger.info('MysteryShop: [比价] 没有符合价格上限的道具，不回程购买')
            self._log_switch_stats()
            return
        for shop_idx in sorted(plan.keys(), reverse=True):
            for it in plan[shop_idx]:
                logger.info(f'MysteryShop: [比价] {self._item_label(it)} 最低 {it["unit"]:.0f} '
                            f'在第 {shop_idx} 家，回程买')
        # 当前位置必须是**记过的那家店的序号**，不能拿 catalogs 的个数当序号：
        # 自己店没记录时 catalogs 从 1 开始，个数和序号差 1。
        # catalogs 一并传进去：回程自愈（_goto_shop）要用每家店的指纹反查真实位置。
        bought = self._buy_plan(plan, catalogs[-1][0], catalogs, cfg)
        logger.info(f'MysteryShop: [比价] 回程共买到 {bought} 件')
        self._log_switch_stats()

    def _scan_shop(self, cfg, buy_coin: bool = False) -> list:
        """
        把当前这家店从顶部扫到底，识别整店的道具清单。

        buy_coin=True 时，**每一屏都先买一遍金币道具**，再记录这一屏的勾玉道具
        （11-18 起从「只在顶部买一次」改成每屏都买：金币格可能在第二、三屏，
        只买顶部一屏会漏）。**但实际买不买还看「购买金币道具」这个勾选** ——
        调用方给的 buy_coin 只是「这条路允许买」，开关没勾时 buy_coin_items
        自己会直接返回 0（11-18 用户要求：不勾就全程一件不买）。
        金币道具为什么在这条路上买：
          - 它不参与跨店比价（价格是固定档，越比越亏时间），`_scan_screen` 也不会把它
            放进 items，买它不会污染 catalogs；
          - 它按屏幕 8 个固定格位识别（I_MS_COIN_1..8 / C_MS_ITEM_1..8），
            跟商品内容无关，所以每一屏都能判；
          - `run_shop._buy_screen` 本来就是每屏买，这里是给「只识别不买」的路径
            （两趟·第一趟刷新后 / 第二趟扫店）补上金币这一项。
        11-04 的回归就是这里漏了：拆两趟时旧代码「好友店走 run_shop」被换成
        _scan_shop，金币道具整条路断掉，好友店摆着金币道具也不买（douji1 实测）。
        """
        # 每进一家店清空「剩余次数」记忆表：上一家店的库存次数不能套到这一家。
        self._reset_times_memo()
        if not self._scroll_to_top():
            logger.error('MysteryShop: [比价] 回不到顶部，本店记录为空')
            return []
        # 开关没勾时直接跳过，连截图判格都不做（buy_coin_items 里还有一道同样的判定）
        coin_on = bool(buy_coin) and bool(getattr(cfg, 'buy_coin_item', False))
        if coin_on:
            self.buy_coin_items(cfg)
        page = self._scan_screen(cfg)
        for it in page:
            it['page'] = 1
        self._log_found(page, '第 1 屏')
        items = page
        for i in range(self.SCROLL_DOWN_MAX):
            if not self._scroll_down_one_page():
                break
            if not self._recover_shop():
                logger.error('MysteryShop: [比价] 下滑后离开商店页，本店记录中断')
                break
            if coin_on:
                # 下滑后的屏同样可能摆着金币道具（11-18）
                self.buy_coin_items(cfg)
            page = self._scan_screen(cfg)
            for it in page:
                it['page'] = i + 2
            self._log_found(page, f'第 {i + 2} 屏')
            items += page
        merged = self._merge_items(items)
        self._log_found(merged, '本店合计')
        return merged

    def _merge_items(self, items: list) -> list:
        """
        把同一格在多个屏里的重复识别合并成一条。

        **不能只按「坐标相距 25 像素内」判重**（旧实现，实测完全失效）：
        商品列表一次上滑是整屏位移 100~250 像素，同一格在两屏的坐标差远大于 25，
        所以从来没合上过。11-14 20:25 第 4 家店实摆 2 格（三星太鼓 50 / 四星太鼓 80），
        日志却记成 4 件 —— 两屏各记了一遍，「本店合计」整整虚高一倍。

        现在每条记录带屏号 page（由 _scan_shop 标注），按两种情况判重：
          - **同屏**：仍用坐标近邻（同一格被重复识别，正常不会发生，纯保险）；
          - **跨屏**：同「种类 + 片数」即同一格 —— 分组键和 _pick_cheapest 完全一致，
            比价本来就按 (种类, 片数) 只选一件，跨屏再记一遍只会污染日志和比价池。
        同款同片数在**同一屏**出现两格时不会被合掉（坐标不同），这是有意的：
        那种情况两格都在本屏可见，各有独立剩余次数。
        跨屏命中且价格不同时保留**单价更低**的那条（比价只认便宜的），
        坐标与屏号沿用第一条，避免合并后屏号跳动影响后续判重。
        """
        merged = []
        for it in items:
            hit = None
            for idx, old in enumerate(merged):
                if old['kind'] != it['kind'] or old['qty'] != it['qty']:
                    continue
                if old.get('page', 1) == it.get('page', 1):
                    if (abs(old['ax'] - it['ax']) <= 25
                            and abs(old['ay'] - it['ay']) <= 25):
                        hit = idx
                        break
                else:
                    hit = idx
                    break
            if hit is None:
                merged.append(it)
            elif it['unit'] < merged[hit]['unit']:
                keep = merged[hit]
                keep['price'] = it['price']
                keep['unit'] = it['unit']
        return merged

    def _count_lines(self, image) -> list:
        """
        全屏找出所有「剩余购买次数」标签行，返回 [(x, y, w, h)]，不保证有序。

        **为什么不用 O_MS_LEFT_1..8 那 8 个固定 ROI**：商品列表一滚动，整排格子就整体
        位移（实测顶部两行在 y=79/340，滚一次变 y=313，也就是 -27；换一家店滚到底能到
        -212），固定的 OCR 区域会读到别的格子甚至一片空白。这行字是固定 UI 的一部分，
        文字内容恒定不变，把它做成模板 match_all 就能定位到任意滚动位置，与位移量无关。

        跨 11 张不同店铺/不同滚动位置的截图实测：命中 11/11，分数 0.924~1.000。
        **售罄格的这行字会整体变暗到约 40% 亮度，但 TM_CCOEFF_NORMED 是归一化相关，
        对整体明暗不敏感，实测仍能匹配到 0.994** —— 这正是不用像素亮度判售罄的原因。

        空位（那一格没有商品）根本没有这行字，自然不会命中，正好用来排除空位。
        """
        raw = self.I_MS_LEFTCOUNT.match_all(image, threshold=self.LEFTCOUNT_MIN_SCORE)
        lines = []
        for m in sorted(raw, key=lambda t: -float(t[0])):
            x, y, w, h = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            # 同一个位置会返回一堆高度重叠的框，按「x 差 30 内且 y 差 12 内」并成一个
            if any(abs(x - lx) <= 30 and abs(y - ly) <= 12 for lx, ly, _, _ in lines):
                continue
            lines.append((x, y, w, h))
        return lines

    def _line_times(self, image, line) -> int:
        """
        读一条标签行上的购买次数。读不到返回 -1，与「读到 0（售罄）」区分开。

        用 Single 模式读整行再抓数字，和原来 32 格全对的路子一致；不用 Digit 模式，
        因为它在 0.3~0.6 有「含数字就放行」的挽救分支（module/ocr/base_ocr.py:201），
        容易把标签旁的装饰吃成数字。价格读数用 Digit 是另一回事，那边有 max_price 兜底。
        """
        x, y, w, h = line
        roi = [x - 2, y - 4, w + 40, h + 8]
        ruler = self.O_MS_LEFT_1
        text, score = ruler.model.ocr_single_line(ruler.crop(image, roi))
        if score < self.OCR_MIN_SCORE or not isinstance(text, str):
            return -1
        match = re.search(r'(\d+)', text)
        return int(match.group(1)) if match else -1

    def _col_key(self, cx: float) -> int:
        """商品命中框中心 x 落在哪一列（0~3），四列中心线 235/460/686/911。"""
        return round((cx - self.LEFTCOUNT_COL_X0) / self.LEFTCOUNT_COL_STEP)

    def _reset_times_memo(self) -> None:
        """
        换一家店（含 5 勾玉刷新）就把「剩余次数」记忆表清空。

        必须清：不同店的货品完全不同，跨店复用会把上一家店的库存次数套到这一家的
        格子上，直接把「售罄」判成「还有货」。
        """
        self.times_memo = {}

    def _memo_times(self, key):
        """查记忆：(列, 种类) -> 次数 / None(买过，未知) / 键不存在时返回 'miss' 标记。"""
        if not isinstance(self.times_memo, dict) or key not in self.times_memo:
            return None, False
        return self.times_memo[key], True

    def _cell_buyable(self, image, lines, x: int, y: int, w: int, h: int,
                      key=None, dim_check: bool = False,
                      price_dxdy=None) -> bool:
        """
        给定一件商品的命中框，判断它所在那一格还能不能买。

        判据是格子上方那行「剩余购买次数：N」，不是像素亮度（实测同一件黑碎，
        售罄和可买两张截图逐像素平均差只有 2.1，肉眼都看不出，达摩脸本来就暗）。

        **比价扫描和真正下单（_price_capped_buy）都走这里**：售罄的格子点开也
        不会弹确认框，只会白等一次 HEISUI_POPUP_TIMEOUT（10 秒）。

        关联方式：**按列 + 垂直距离最近**。标签行的左边界固定在 165/390/616/841 四档，
        商品的 x 中心落到哪一列就归哪一列；再在这一列里取「位于商品上方且最近」的
        那一条标签行。实测标签行底边到商品图标顶边的距离恒为 75 像素左右，
        相邻行间距 261，所以「最近」不会串到隔壁行去。

        key=(列, 种类) 时启用**跨屏记忆**（见 times_memo 的注释）：找上方标签行失败
        ——通常是这一行被下滑到标题栏底下、标签只剩半截——就查这张表，把这家店上一屏
        读到的同格次数拿来用。没有记录时仍按「空位」跳过，不做猜测。

        dim_check=True 时再叠一道**亮度闸门**（只给扫描传，下单路径不传）：
        整格变暗到约 35% 表示「这件你买不了」，此时剩余次数照样写着 1/2，
        光看 OCR 只会把买不了的货记进比价池、回程白跑一趟。见 _cell_dimmed。

        price_dxdy=(dx, dy) 时再叠一道**货币闸门**：魂玉标价的格（带「特惠」角标，
        多为碎片/达摩）直接跳过，见 _cell_currency。dx/dy 是该种类价格数字框
        相对 (x, y+h) 的偏移，各道具不同（黑碎 56/45、蓝票 52/44、太鼓 52/40），
        所以由调用方传，不在这里猜。
        """
        cx = x + w / 2.0
        best, best_d = None, None
        for line in lines:
            lx, ly, lw, lh = line
            if abs(lx + lw / 2.0 - cx) > self.LEFTCOUNT_COL_TOL:
                continue                      # 不在同一列
            gap = y - (ly + lh)               # 标签行底边 -> 商品顶边
            if gap < 0 or gap > 200:
                continue                      # 不在商品上方，或离得太远（跨行）
            if best_d is None or gap < best_d:
                best, best_d = line, gap
        if best is None:
            # 上方没有标签行：要么是空位（没商品），要么是这一行滑到了标题栏底下、
            # 标签只露出半截导致模板匹配不上（完整行 0.99，半截 <0.5）。
            # 后者才有救 —— 用这家店上一屏记住的次数。
            times, known = self._memo_times(key)
            if not known:
                return False                  # 空位
            if times is None:
                logger.info(f'MysteryShop: 格子({x},{y}) 标签被顶栏遮住，这一格本店买过，'
                            f'剩余次数未知，跳过（等标签露出来再读真值）')
                return False
            logger.info(f'MysteryShop: 格子({x},{y}) 标签被顶栏遮住，用本店上一屏记住的'
                        f'剩余次数 {times}')
            return times > 0
        times = self._line_times(image, best)
        if times >= 0 and key is not None and isinstance(self.times_memo, dict):
            # 读到真值就刷新记忆。存 -1（读不到）没意义，下一屏再遇到还是查不出，
            # 所以只读到数字时覆盖。
            self.times_memo[key] = times
        if times <= 0:
            # 购买路径（_price_capped_buy）也会调这里，所以文案不带「比价」前缀
            logger.info(f'MysteryShop: 格子({x},{y}) 剩余购买次数 {times} '
                        f'{"(读不到，按售罄)" if times < 0 else "(已售罄)"}，跳过这一格')
            return False
        if dim_check and self._cell_dimmed(image, best):
            # 只有扫描会走到这里。购买路径不传 dim_check：能不能买最终让弹窗说话，
            # 别让一道亮度判据挡住一笔本来能成的交易。
            logger.info(f'MysteryShop: 格子({x},{y}) 整格变暗，这件你买不了'
                        f'（「剩余购买次数 {times}」是商店库存，不是你的次数），跳过这一格')
            return False
        if price_dxdy is not None:
            px, py = x + price_dxdy[0], y + h + price_dxdy[1]
            if self._cell_currency(image, (px, py)) == 'soul':
                logger.info(f'MysteryShop: 格子({x},{y}) 标价是魂玉不是勾玉'
                            f'（读价只认数字，7 魂玉和 7 勾玉都是 7），跳过这一格')
                return False
        return True

    @staticmethod
    def _bright(image, roi) -> float:
        """
        取 ROI 里最亮 3% 像素的均值，代表「白字/金边有多亮」。

        不用区域均值：格子背景（暗色货架）占掉绝大多数像素，会把差异稀释干净 ——
        整格变暗时文字亮度从 202 掉到 72，区域均值却只差 2.1。旧版正是拿这个
        「平均差 2.1」的结论否掉了亮度判据（见 _count_lines 的注释），其实测错了对象：
        变暗体现在**文字和价格牌**上，不在黑达摩图标上。
        """
        x, y, w, h = roi
        patch = image[y:y + h, x:x + w]
        if patch.size == 0:
            return 0.0
        values = patch.reshape(-1, patch.shape[-1]).mean(axis=1)
        k = max(1, int(len(values) * 3 / 100))
        return float(np.sort(values)[-k:].mean())

    def _bright_ref(self, image) -> float:
        """整屏亮度基准：底部「本日购买次数 : N」那行固定白字。"""
        return self._bright(image, self.BRIGHT_REF_ROI)

    def _cell_dimmed(self, image, line) -> bool:
        """
        这一格是不是「整格变暗」——游戏用这个表示这件道具你买不了。

        判据是**相对**亮度：标签行亮度 ÷ 底部基准亮度 < CELL_DIM_RATIO。
        用比值而不是绝对亮度，是为了扛住两种情况：
          ① 模态弹窗把整屏压暗（实测出现过 ref=52 的截图）——分子分母一起掉，
             比值不变（仍 0.97），不会把能买的判成不能买；
          ② 不同模拟器/截图的整体曝光差异。
        基准太暗（< BRIGHT_REF_MIN，通常是截图失败或黑屏）时返回 False，保守放行。
        """
        ref = self._bright_ref(image)
        if ref < self.BRIGHT_REF_MIN:
            return False
        return self._bright(image, (line[0], line[1], line[2], line[3])) \
            < ref * self.CELL_DIM_RATIO

    def _cell_currency(self, image, price_roi) -> str:
        """
        价格牌左边那个货币图标是勾玉还是魂玉。返回 'jade' / 'soul'。

        为什么必须判：神秘商店里带「特惠」角标的货是魂玉标价，红勾玉买不了它。
        而读价只 OCR 数字（PRICE_DX 把图标排除在 ROI 之外），7 魂玉读出来就是 7，
        照样能过「≤ 上限」那道闸门，于是被当勾玉货写进比价池 —— 回程会真去点它。
        实机截图实测：那格「御行达摩(碎片) 7」是紫色魂玉，比上限 48 低了 41，
        整轮被当成最便宜的黑碎。

        判据用颜色不用模板：图标只有 24×36，且 I_MS_JADE_BUY 是确认框里 49×45
        的大图标，尺寸对不上（货架全图实测最高只有 0.587，阈值 0.85），
        它判的是「确认框开没开」，判不了货币种类。
        实测两种图标各约 530 个高饱和像素，红勾玉紫近 0、魂玉红近 0，分得很开。

        取景框越界或看不清时返回 'jade'（放行）：宁可多试一次，也不因判据失手漏买。
        """
        if image is None or getattr(image, 'size', 0) == 0:
            return 'jade'
        px, py = int(price_roi[0]), int(price_roi[1])
        x, y = px + self.CURRENCY_DX, py + self.CURRENCY_DY
        w, h = self.CURRENCY_W, self.CURRENCY_H
        if x < 0 or y < 0 or x + w > image.shape[1] or y + h > image.shape[0]:
            return 'jade'
        # OAS 内部图像是 RGB（device.image），不是 OpenCV 的 BGR —— 转错通道
        # 红色和紫色会互换，正好把魂玉判成勾玉、勾玉判成魂玉。
        hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_RGB2HSV)
        hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        purple_mask = (hue >= 125) & (hue <= 160) & (sat > 110) & (val > 90)
        red_mask = ((hue <= 10) | (hue >= 170)) & (sat > 140) & (val > 120)
        purple, red = int(purple_mask.sum()), int(red_mask.sum())
        if purple >= self.SOUL_MIN_PIXELS and purple > red * self.SOUL_OVER_JADE:
            return 'soul'
        return 'jade'

    def _push_tag(self) -> str:
        """
        推送正文开头的「这是哪个号」。

        一键协战跑商店时由调用方注入 account_label（角色名 + 账号前 4 位），用户要的就是
        「这条消息是哪个小号发出来的」；单独运行本任务时注入不了，退回店面标签。
        """
        return self.account_label or self.shop_tag

    def _notify_daruma_found(self, ax: int, price: int, cfg) -> None:
        """
        识别到整只御行达摩就记一笔，**不在发现时发邮件**。

        只在 _scan_screen 里、整只的四位价格复核成功之后调用 —— 碎片不会走到这里，
        价格读不准（复核失败）的也不会，避免记一条「1920 其实是 920」的假信息。

        **与买不买完全解耦**：没勾选御行达摩、或者价格高于上限不买，同样要记 ——
        用户要的是「店里刷出整只了」这个情报，好自己决定要不要手动上线抢。

        去重：同一次运行里 (种类, 账号, 店面, 列号, 价格) 相同只记一次。扫描是逐屏做的，
        滚动前后两屏有重叠，同一格必然被识别两次；换店 / 刷新后店面变了，
        所以同一只在新的一批货里再出现，仍然照记。

        推送时机（11-14 用户要求，见类里「达摩推送」注释）：
          ① 一键协战调用（push_sink 非 None）→ 塞进调用方的收集器，并进「多号任务完成」；
          ② 单独运行 → 塞进本趟的 _local_findings，run() 收尾统一发一封。
        两种走向都不在发现的那一刻发消息，所以这里再没有「推送失败」分支。

        截图不再随推送发出：合并后一封邮件只能内嵌一张图，逐条带图做不到。
        """
        if not cfg.black_daruma_push_enable:
            return
        tag = self._push_tag()
        # 键里必须带店面（shop_tag）：一键协战调用时 tag 恒为该号的角色名，同一号逛的
        # 5 家店共用一个 tag，光靠 (列, 价格) 会把「第 1 家和第 3 家都有第 2 列 120 勾玉 2 片」
        # 当成同一件漏掉。加店面后同店滚动两屏仍能正常去重。
        key = ('整只', tag, self.shop_tag, self._col_key(ax + 20), int(price))
        if key in self.daruma_push_seen:
            logger.info(f'MysteryShop: 整只御行达摩（{tag} {price} 勾玉）这一趟已经推送过，跳过')
            return
        self.daruma_push_seen = set(self.daruma_push_seen) | {key}

        cap = cfg.black_daruma_max_price
        if not cfg.black_daruma:
            note = '未勾选购买'
        elif 0 < price <= cap:
            note = '会自动买'
        else:
            note = f'超上限{cap}'
        # 只收集、不即时发：一键协战优先，否则攒在本趟等 run() 收尾统一发一封。
        # note 是短标记，越短越省合并邮件的字数（渠道单条约 4KB）。
        self._collect_finding({
            'kind': '整只',
            'tag': tag,
            'price': int(price),
            'qty': 1,
            'unit': None,
            'note': note,
            'time': datetime.now(),
        })
        logger.info(f'MysteryShop: 整只御行达摩（{tag} {price} 勾玉，{note}）已记入本趟汇总')

    def _notify_scrap_found(self, ax: int, price: int, qty: int, unit: float, cfg) -> None:
        """
        识别到 2 片 / 3 片御行达摩碎片时记一笔，**不在发现时发邮件**（见类里「达摩推送」）。

        **与买不买完全解耦**：没勾「御行达摩碎片」购买、单价高于上限、勾玉不够，
        只要识别到就记 —— 用户要的是「这个号店里有几片黑碎」这个情报，
        好决定要不要上线去用（他的场景是拿小号分享，不指望脚本自动买）。

        只记 2 片 / 3 片：1 片几乎每店都有，记下来是噪声，配置里也不给这个选项。

        去重：同一次运行里 (种类, 账号, 店面, 列号, 价格, 片数) 相同只记一次。扫描是逐屏做的，
        滚动前后两屏有重叠，同一格必然被识别两次；带片数是因为同一列可能同时有 2 片和
        3 片两个格子，不能只看价格。

        推送时机同一键协战 / 单独运行两条路，都不在发现那一刻发，见 _notify_daruma_found。
        """
        if qty == 2:
            if not cfg.black_daruma_scrap_push_2:
                return
        elif qty == 3:
            if not cfg.black_daruma_scrap_push_3:
                return
        else:
            return
        tag = self._push_tag()
        # 同整只：带店面，防止同号不同店的同列同价同片数互相顶掉
        key = ('碎片', tag, self.shop_tag, self._col_key(ax + 20), int(price), int(qty))
        if key in self.daruma_push_seen:
            logger.info(f'MysteryShop: {qty} 片黑碎（{tag} {price} 勾玉）这一趟已经记过，跳过')
            return
        self.daruma_push_seen = set(self.daruma_push_seen) | {key}

        self._collect_finding({
            'kind': '碎片',
            'tag': tag,
            'price': int(price),
            'qty': int(qty),
            'unit': float(unit),
            'note': '',
            'time': datetime.now(),
        })
        logger.info(f'MysteryShop: {qty} 片黑碎（{tag} {price} 勾玉，单价 {unit:.1f}）已记入本趟汇总')

    def _notify_amulet_found(self, ax: int, price: int, cfg) -> None:
        """
        刷新自己的商店后刷出神秘咒符（蓝票）时记一笔，**不在发现时发邮件**。

        只记「刷新后」那一批：花 5 勾玉刷出来的新货才是用户要抢的情报
        （刷新前那批当场就买 / 就分享了；第二趟逛的是好友店，不是自己的刷新）。
        判据用 self.shop_tag —— _run_pass1 在刷新前后分别置成「刷新前」「刷新后」，
        第二趟的店面标签是「第 N 家好友店」，天然不命中。

        **与买不买完全解耦**：没勾「神秘咒符」购买、标价高于上限、勾玉不够，
        识别到就记 —— 用户要的是「刷新后刷出蓝票了、标价多少」这个情报。

        正文只写单价（货架标价本身就是单价，不是「总数 × N」的合计），
        **不写数量、也不写会不会自动买**：蓝票一次最多买 3 张，数量对判断没价值。

        去重与达摩共用 daruma_push_seen：同一次运行里
        (种类, 账号, 店面, 列号, 单价) 相同只记一次 —— 滚动前后两屏有重叠，
        同一格必然被识别两次；换店 / 刷新后店面变了，新一批货照记。
        """
        if not cfg.amulet_push_after_refresh:
            return
        if self.shop_tag != '刷新后':
            return
        tag = self._push_tag()
        key = ('咒符', tag, self.shop_tag, self._col_key(ax + 20), int(price))
        if key in self.daruma_push_seen:
            logger.info(f'MysteryShop: 刷新后神秘咒符（{tag} {price} 勾玉）这一趟已经记过，跳过')
            return
        self.daruma_push_seen = set(self.daruma_push_seen) | {key}
        self._collect_finding({
            'kind': '咒符',
            'tag': tag,
            'price': int(price),
            'qty': 1,
            'unit': float(price),
            'note': '',
            'time': datetime.now(),
        })
        logger.info(f'MysteryShop: 刷新后神秘咒符（{tag} {price} 勾玉）已记入本趟汇总')

    def _collect_finding(self, record: dict) -> None:
        """把一条达摩发现交给「汇总出口」，发现本身不触发任何推送。

        两条路：一键协战注入的 push_sink 优先（最终并进「多号任务完成」那一封），
        否则攒进本趟的 _local_findings，由 run() 收尾发一封。
        """
        if self.push_sink is not None:
            self.push_sink.append(record)
            return
        # 单独运行：本趟攒着。类属性默认 None，理论上 run_shop_body 已置空列表，这里防一手。
        if self._local_findings is None:
            self._local_findings = []
            logger.warning('MysteryShop: 本趟汇总列表没初始化，现场补一个')
        self._local_findings.append(record)

    @staticmethod
    def format_findings(findings) -> list:
        """按账号把商店发现聚合成若干行，单独运行和一键协战共用这一份格式。

        为什么按账号聚合而不是一件一行：一轮 20 个号 × 5 家店，2/3 片黑碎很容易刷出
        几十件，一件一行会把账号名重复几十遍，渠道单条上限（约 4KB）撑爆后只能改发文件。
        聚合后一个号一行、同号多件用「、」连着，信息量不减。

        三类条目，格式各不相同：
          - 整只御行达摩：`整只1920勾玉(会自动买)`，带一行短标记说明买不买；
          - 御行达摩碎片：`3片240勾玉(80.0/片)`，必须带片数和单价，否则看不出贵不贵；
          - 刷新后刷出的神秘咒符：`刷新后神秘咒符90勾玉`，**只写单价、只出一个数** ——
            用户明确要求不写数量（蓝票一次最多买 3 张，数量没意义）、
            也不写「会自动买 / 未勾选购买」。
            实测 81 次识别每屏都只有 1 个咒符格（标价档 50/60/70/80/90），
            所以正文永远只有一个价格；万一哪次同批刷出两格不同价，取**最低**那个
            （用户关心的就是能不能买到便宜的，每一格的原始标价仍然逐条打在日志里）。

        只出文本、不带截图：合并后一封邮件只能内嵌一张图，逐条带图做不到。
        """
        grouped = {}
        for item in findings or []:
            tag = item.get('tag') or '未知账号'
            grouped.setdefault(tag, []).append(item)
        lines = []
        for tag, items in grouped.items():
            parts = []
            amulet_price = 0
            for item in items:
                kind = item.get('kind')
                if kind == '咒符':
                    price = int(item['price'])
                    amulet_price = price if amulet_price <= 0 else min(amulet_price, price)
                    continue
                if kind == '整只':
                    note = item.get('note') or ''
                    parts.append(
                        f"整只{item['price']}勾玉" + (f'({note})' if note else '')
                    )
                else:
                    parts.append(
                        f"{item['qty']}片{item['price']}勾玉({item['unit']:.1f}/片)"
                    )
            if amulet_price > 0:
                # 放最前面：用户开这个开关就是为了第一时间看到刷新后的蓝票。
                # 单独运行本任务时没有账号标签（_push_tag 退回 shop_tag），tag 本身就是
                # 「刷新后」，条目里不再重复一遍 —— 否则会写成「刷新后：刷新后神秘咒符」。
                head = '' if tag == '刷新后' else '刷新后'
                parts.insert(0, f'{head}神秘咒符{amulet_price}勾玉')
            lines.append(f'{tag}：' + '、'.join(parts))
        return lines

    def push_findings_summary(self) -> None:
        """单独运行本任务时，把这一趟扫到的发现（达摩 / 刷新后咒符）合并成一封发出。

        **一次商店只发一封**（用户 11-14 要求），不再发现一件发一封。
        被一键协战调用时不走这里：push_sink 非 None，发现已交给调用方，
        由它并进「多号任务完成」那一封。

        推送失败只记日志，绝不影响任务收尾（和原来的即时推送同一个原则）。
        """
        if self.push_sink is not None:
            return
        findings = list(self._local_findings or [])
        if not findings:
            logger.info('MysteryShop: 本趟没有达摩 / 咒符发现，不发汇总推送')
            return
        lines = self.format_findings(findings)
        content = f'{datetime.now():%m-%d %H:%M}\n' + '\n'.join(lines)
        logger.info(f'MysteryShop: 本趟 {len(findings)} 件商店发现汇总成一封推送')
        try:
            if not self.config.notifier.push(title=self.PUSH_TITLE, content=content):
                logger.warning('MysteryShop: 达摩汇总推送失败，'
                               '检查「设置 - 推送」是否已启用并配好渠道')
        except Exception as e:
            logger.warning(f'MysteryShop: 达摩汇总推送异常，忽略：{e!r}')
        # 发完就清空：run() 出错重入或手动再调一次时不会把同一批发现重复发一遍
        self._local_findings = []

    def _scan_screen(self, cfg, notify: bool = True) -> list:
        """
        识别当前这一屏的勾玉道具，一个都不点。

        **扫描不再看购买开关**：用户要求「哪怕不勾选买这个，只要价格低于配置里的上限，
        也要分享给好友」。分享判据和购买判据分开之后，识别必须始终覆盖全部五种道具，
        否则没勾选的那种连价格都读不到，就无从判断该不该分享。
        买不买、进不进比价池仍由各自开关控制（见 _buy_screen / _pick_cheapest）。

        售罄判断对**任意滚动位置**都有效：_count_lines 用模板定位「剩余购买次数」标签行，
        位置跟着画面走，不依赖 8 格固定坐标（早期版本只在顶部那一屏能判，因为用的是
        写死的 O_MS_LEFT_1..8；那 8 个区域在滚动后就对不上了）。

        notify=False 表示「只识别、不推送」：第二趟回程购买会用 _scan_screen 重扫
        已经记录过的那家店，那里的整只御行达摩在记录阶段就推过一遍了，
        再推就是重复消息（见 _notify_daruma_found 的去重键）。
        """
        self.screenshot()
        image = self.device.image
        lines = self._count_lines(image)
        items = []
        # 整只御行达摩实测标价 1920，超过碎片读取上限 PRICE_MAX(999)。
        # 这里统一用 DARUMA_PRICE_READ_MAX 当读取上限，和 buy_daruma_screen
        # 是同一套算法；买不买仍分别由碎片/整只自己的上限决定。
        price_max = max(cfg.black_daruma_scrap_max_price,
                        cfg.black_daruma_max_price, self.DARUMA_PRICE_READ_MAX)
        positions = self._heisui_positions(image)
        # 记忆键只能笼统按「达摩」算（碎片还是整只要读完价才知道）。
        # 同一列出现两格达摩时这个键就不唯一了，谁都不许用记忆，避免套错次数。
        daruma_cols = [self._col_key(ax) for ax, _ in positions]
        daruma_key_ok = len(daruma_cols) == len(set(daruma_cols))
        for ax, ay in positions:
            box_h = self.HEISUI_H
            key = ('达摩', self._col_key(ax)) if daruma_key_ok else None
            if not self._cell_buyable(image, lines, ax, ay - box_h, box_h, box_h,
                                      key=key, dim_check=True,
                                      price_dxdy=(self.PRICE_DX, self.PRICE_DY)):
                continue
            ok, price, qty, unit = self._heisui_unit_price(image, ax, ay, price_max)
            if not ok:
                continue
            # 和 buy_daruma_screen 同一套分流：卡片左下角缺角 -> 碎片
            is_scrap = self._cell_is_scrap(image, ax, ay)
            if not is_scrap and unit < self.BLACK_DARUMA_MIN_PRICE:
                logger.warning(f'MysteryShop: [比价] 达摩({ax},{ay}) 角判定为整只，但单价 '
                               f'{unit:.0f} 低于整只下限，按碎片处理')
                is_scrap = True
            kind = '御行达摩碎片' if is_scrap else '御行达摩'
            if kind == '御行达摩':
                # 整只是四位数，44 宽的价格框会切掉首位（1920 读成 920），必须复核
                full = self._daruma_full_price(image, ax, ay, price_max)
                if full <= 0:
                    logger.warning(f'MysteryShop: [比价] 整只达摩({ax},{ay}) 窄窗口读到 '
                                   f'{price}，四位价格复核失败，当读不准跳过')
                    continue
                price = full
                unit = float(full)
                # 推送只认「复核成功」的整只：读不准的价格推出去只会误导用户，
                # 宁可少推一次也不推错。碎片在上面就被分走了，不会走到这里。
                if notify:
                    self._notify_daruma_found(ax, price, cfg)
            elif notify:
                # 碎片只推 2 片 / 3 片，片数与开关都在 _notify_scrap_found 里判。
                # 放在这里（不是 items 循环之后）是为了拿到本格的 qty 和单价。
                self._notify_scrap_found(ax, price, qty, unit, cfg)
            items.append({'kind': kind, 'price': price, 'qty': qty, 'unit': unit,
                          'ax': ax, 'ay': ay, 'tmpl_h': self.HEISUI_H,
                          'click': self.HEISUI_CLICK,
                          # 整只没有确认框大图素材，传 None 让 _buy_at 退到「画面大改」判弹窗；
                          # 碎片两份模板都给全（少一份就会「弹窗开着却报没弹」，比价白跑一趟）
                          'check': None if kind == '御行达摩'
                                   else (self.I_MS_CHECK_BLACK, self.I_MS_CHECK_BLACK_NEW)})
            self._mark_worthy(kind, price, unit, cfg)
        # check 也要在这里给全：_buy_recorded 在好友店下单时直接把 check 转给 _buy_at，
        # 少一份模板就会「弹窗开着却报没弹」，比价白跑一趟。
        for rule, dx, dy, score, click, check, label in (
            (self.I_MS_TAIKO_3, self.TAIKO_3_PRICE_DX, self.TAIKO_3_PRICE_DY,
             self.TAIKO_3_MIN_SCORE, self.TAIKO_3_CLICK,
             (self.I_MS_CHECK_TAIKO_3, self.I_MS_CHECK_TAIKO_3_NEW), '三星太鼓'),
            (self.I_MS_TAIKO_4, self.TAIKO_4_PRICE_DX, self.TAIKO_4_PRICE_DY,
             self.TAIKO_4_MIN_SCORE, self.TAIKO_4_CLICK,
             (self.I_MS_CHECK_TAIKO_4, self.I_MS_CHECK_TAIKO_4_NEW), '四星太鼓'),
        ):
            got = self._scan_image_items(image, lines, rule, dx, dy, score, click, check, label)
            items += got
            for it in got:
                self._mark_worthy(it['kind'], it['price'], it['unit'], cfg)
        # 神秘咒符（蓝票）从 11-18 起**也进 items**：第二趟要参与跨店比价、回程到
        # 最便宜那家买（用户 11-18 要求）。以前它只打一条识别日志，理由「每店同价、
        # 没必要绕路」—— 现在用户宁可绕路也要拿到便宜那张。
        # lines 复用上面那份，售罄的蓝票格在这里被剔掉：既不进比价池，也不进分享判据。
        items += self._scan_amulet(image, lines, cfg, notify)
        return items

    def _mark_worthy(self, kind: str, price: int, unit: float, cfg) -> None:
        """
        记下「这个店面有价格达标的勾玉道具」，供 _share_if_worthy 判断要不要分享。

        与购买开关**无关**：用户要求即使没勾选购买，只要价格不高于配置里那行上限，
        也要分享给好友。上限设 0 当「这项我不要」处理，连分享也跳过。

        碎片按**单价**比（勾玉 ÷ 片数），和真正下单时的判据一致；
        其它种类按标价比。
        """
        caps = {
            '御行达摩碎片': cfg.black_daruma_scrap_max_price,
            '御行达摩': cfg.black_daruma_max_price,
            '三星太鼓': cfg.kaiko_3_max_price,
            '四星太鼓': cfg.kaiko_4_max_price,
            '神秘咒符': cfg.mystery_amulet_max_price,
        }
        cap = caps.get(kind, 0)
        if cap <= 0:
            return
        value = unit if kind == '御行达摩碎片' else float(price)
        if 0 < value <= cap:
            self.share_worthy = set(self.share_worthy) | {kind}

    def _scan_amulet(self, image, lines=None, cfg=None, notify: bool = True) -> list:
        """
        识别这一屏的「神秘咒符」（蓝票）：打一条识别日志、记进分享判据，
        **并返回比价用的条目**（11-18 起参与第二趟跨店比价）。

        notify=True 时顺带把「刷新后刷出的咒符」记进推送汇总（开关与时机都在
        _notify_amulet_found 里判，与买不买无关）。第二趟回程重扫同一家店时调用方
        会传 notify=False，避免同一条重复记两遍。

        返回结构与 _scan_image_items 完全一致，另加 'read_dialog': True ——
        蓝票确认框带「- 1 +」数量调节，价格显示的是这一单的总价，
        _buy_at 必须按 单价 = 总价 / 数量 复核，否则点了「最大」之后会拿
        3 倍总价去跟单份上限比，把便宜货误判成超限。

        为什么指纹里要剔掉它（见 _signature）：蓝票**价格确实不固定**（实测 70 / 80 / 90
        三档），但它在指纹里不稳定 —— 有的店根本没刷出蓝票、售罄格会被 _cell_buyable
        剔掉、回程买走之后这格也会消失，同一家店在不同时刻的指纹因此对不上；
        而价格只有三个档位，撞价概率高、区分力弱。把一个「时有时无又弱区分」的元素
        放进指纹，只会把各家店的 Jaccard 相似度一起抬高、把本来能分清的店推成并列，
        重定位就会认错店。所以：**能比价、不参与定位**。

        **售罄格要剔掉**：蓝票格「剩余购买次数」可以是 0，那时价格牌还在、模板照样
        命中，报一句「90 勾玉」会让人以为能买（10-31 真机就是这个现象）。
        已售罄的既不进比价池，也不进 share_worthy —— 分享出去好友也买不了。

        lines 由调用方（_scan_screen）传进来复用，省一次全屏模板匹配；单独调用时
        会自动算。
        """
        if cfg is None:
            cfg = self.config.mystery_shop.shop_config
        if lines is None:
            lines = self._count_lines(image)
        # 先去重、再判售罄：match_all 在临界分附近会在同一格出 ±1px 的多个点
        # （售罄格变暗后分数更接近阈值，这种情况更明显）。若把售罄判断写进去重条件里，
        # 被 skip 的点不进列表、下一轮又会当成新格子，同一格会刷出 4 行日志。
        cells = []
        for m in sorted(self.I_MS_BLUE_ICON.match_all(image, threshold=self.BLUE_MIN_SCORE),
                        key=lambda t: -float(t[0])):
            x, y, w, h = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            if all(abs(x - px) > 25 or abs(y - py) > 25 for px, py, _, _ in cells):
                cells.append((x, y, w, h))
        hits, sold_out = [], 0
        # 同一列出现两个蓝票格时，记不住谁的数是谁的，索性都不用记忆
        blue_cols = [self._col_key(x + w / 2.0) for x, y, w, h in cells]
        blue_key_ok = len(blue_cols) == len(set(blue_cols))
        for i, (x, y, w, h) in enumerate(cells):
            key = ('神秘咒符', blue_cols[i]) if blue_key_ok else None
            if not self._cell_buyable(image, lines, x, y, w, h, key=key, dim_check=True,
                                      price_dxdy=(self.BLUE_PRICE_DX, self.BLUE_PRICE_DY)):
                sold_out += 1
                continue
            ax, ay = x, y + h
            price = self._price_in_box(
                image, [ax + self.BLUE_PRICE_DX, ay + self.BLUE_PRICE_DY, 44, 30])
            hits.append((ax, ay, price, h))
        tail = f'（另有 {sold_out} 个已售罄，跳过）' if sold_out else ''
        if not hits:
            logger.info('MysteryShop: [识别] 本屏没有可买的神秘咒符' + tail)
            return []
        parts = [f'{p} 勾玉' if p > 0 else '标价未读到' for _, _, p, _ in hits]
        logger.info(f'MysteryShop: [识别] 本屏神秘咒符 {len(hits)} 个：' + '、'.join(parts) + tail)
        items = []
        for ax, ay, price, h in hits:
            if price <= 0:
                # 读不到标价就**不进比价池**：按 0 勾玉买是不可能的，宁可漏这一格，
                # 也不让它以「最便宜」的身份赢下比价、回程却下不了单。
                logger.info(f'MysteryShop: [识别] 神秘咒符({ax},{ay}) 标价读不到，不进比价池')
                continue
            self._mark_worthy('神秘咒符', price, float(price), cfg)
            if notify:
                # 价格读得到才记：读不到标价的格子本来也买不了，推出去只是噪声。
                self._notify_amulet_found(ax, price, cfg)
            items.append({'kind': '神秘咒符', 'price': price, 'qty': 1, 'unit': float(price),
                          'ax': ax, 'ay': ay, 'tmpl_h': h, 'click': self.BLUE_CLICK,
                          # 两份确认框模板都给全（老式 / 新式），少一份就会「弹窗开着却报
                          # 没弹」，回程白跑一趟 —— 与达摩碎片、太鼓同一个道理。
                          'check': (self.I_MS_CHECK_BLUE, self.I_MS_CHECK_BLUE_NEW),
                          'read_dialog': True})
        return items

    def _scan_image_items(self, image, lines, rule, price_dx: int, price_dy: int, min_score: float,
                          click, check, label: str) -> list:
        """
        在整屏里找出所有 label（三星/四星太鼓），逐格读价，只保留读得到价的。

        match_all 必须显式传 threshold，否则同一张图两次跑的分数会变
        （见 _price_capped_buy 里的实测），比价不能建立在不稳定的分数上。
        """
        raw = sorted(rule.match_all(image, threshold=min_score), key=lambda t: -float(t[0]))
        hits = []
        for m in raw:
            x, y, w, h = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            if all(abs(x - px) > 25 or abs(y - py) > 25 for px, py, _, _ in hits):
                hits.append((x, y, w, h))
        # 同一列出现两格同 label 时记忆键不唯一，两边都不用记忆
        cols = [self._col_key(x + w / 2.0) for x, y, w, h in hits]
        key_ok = len(cols) == len(set(cols))
        items = []
        for i, (x, y, w, h) in enumerate(hits):
            key = (label, cols[i]) if key_ok else None
            if not self._cell_buyable(image, lines, x, y, w, h, key=key, dim_check=True,
                                      price_dxdy=(price_dx, price_dy)):
                continue
            ay = y + h
            price = self._price_in_box(
                image, [x + price_dx, ay + price_dy] + list(self.O_MS_PRICE.roi[2:]))
            if price <= 0:
                continue
            items.append({'kind': label, 'price': price, 'qty': 1, 'unit': float(price),
                          'ax': x, 'ay': ay, 'tmpl_h': h, 'click': click, 'check': check})
        return items

    @staticmethod
    def _item_label(it: dict) -> str:
        """
        日志里的道具名。碎片要带片数 —— 1 片 / 2 片 / 3 片是三个独立格子，
        只写「御行达摩碎片」时日志里三行一模一样，看不出到底买了哪一种。
        其它种类（整只达摩、三星/四星太鼓）没有片数概念，原样返回。
        """
        if it['kind'] == '御行达摩碎片':
            return f'御行达摩碎片({it["qty"]}片)'
        return it['kind']

    def _pick_cheapest(self, catalogs: list, cfg) -> dict:
        """
        每件道具挑一家最便宜的，返回 {店序号: [条目]}。

        **分组键是 (种类, 片数)，不是种类**：御行达摩碎片在商店里可以同时挂
        1 片装、2 片装、3 片装三个格子，每格有独立的剩余购买次数，各能买一次。
        只按种类分组的话这三个格子只会有一个进比价结果，另两个永远买不到。

        刷新前已经买走的 (种类, 片数) 直接跳过：第一趟是当场买的，买走之后全店
        同款都会变黑，再比价只会选出几格卖空的货来回点。
        （第二趟的 bought_kinds 是空的 —— 第一趟买过什么这一趟读不到；那种格子
        在扫店时已经被 _cell_buyable 按「剩余购买次数 0」剔掉了。）

        同价时取序号**大**的那家，也就是离回程起点**最近**的那家：
        回程从最后记录的那家店往回走（见 _buy_plan），序号大的先遇到。
        用户要求同价选最近的 —— 因为买走一件后其余店的同款会立刻变黑，
        多走几家纯属白跑。
        """
        caps = {
            '御行达摩碎片': cfg.black_daruma_scrap_max_price if cfg.black_daruma_scrap else -1,
            '御行达摩': cfg.black_daruma_max_price if cfg.black_daruma else -1,
            '三星太鼓': cfg.kaiko_3_max_price if cfg.shop_kaiko_3 else -1,
            '四星太鼓': cfg.kaiko_4_max_price if cfg.shop_kaiko_4 else -1,
            # 神秘咒符（蓝票）11-18 起也进比价池：用户要求第二趟比价、回程到最便宜那家买。
            # 开关沿用「勾上神秘咒符才买」，上限也沿用同一个数值，与第一趟 buy_amulet_screen
            # 的判据完全一致 —— 没勾的话这里给 -1，蓝票就跟没进池一样。
            # 它**天然只会出一条**，和 (种类, 片数) 的全局去重正好对上：一家店的蓝票
            # 最多 3 张、点「最大」一次买完，买完之后别的店也买不了了（11-18 用户确认），
            # 所以「每家都买」在游戏里不存在，只挑最便宜那一家就是最优解。
            '神秘咒符': cfg.mystery_amulet_max_price if cfg.mystery_amulet else -1,
        }
        best = {}
        # 用 getattr 兜底：这里只做「读」，万一实例没经过 run()（比如被当成工具类直接调用），
        # 不能因为少一个属性就整条比价炸掉。空集合的含义就是「还没有买过任何东西」。
        bought = getattr(self, 'bought_kinds', ())
        for shop_idx, items in catalogs:
            for it in items:
                cap = caps.get(it['kind'], -1)
                if cap < 0 or it['unit'] > cap:
                    continue
                key = (it['kind'], it['qty'])
                if key in bought:
                    continue
                cur = best.get(key)
                if cur is None or it['unit'] < cur['unit'] or (
                        it['unit'] == cur['unit'] and shop_idx > cur['shop']):
                    best[key] = dict(it, shop=shop_idx)
        plan = {}
        for it in best.values():
            plan.setdefault(it['shop'], []).append(it)
        return plan

    def _buy_plan(self, plan: dict, cur_idx: int, catalogs: list, cfg) -> int:
        """
        从当前位置往回走，走到哪家买哪家。

        **某家到不了不再整体放弃**（旧实现是 `return bought`）：退不到第 3 家，
        不代表第 1 家也退不到（同一方向继续退往往还能走），而旧写法一放弃，
        后面算好的 plan 全部作废、一件都不买。现在改成跳过这家、继续试下一家，
        最后汇总哪几家没去成。
        """
        bought = 0
        failed = []
        for target in sorted(plan.keys(), reverse=True):
            start_idx = cur_idx
            ok, cur_idx = self._goto_shop(target, cur_idx, catalogs, cfg)
            if not ok:
                failed.append(target)
                logger.error(f'MysteryShop: [比价] 到不了第 {target} 家，'
                             f'跳过这 {len(plan[target])} 件，继续试下一家')
                continue
            if cur_idx != start_idx:
                logger.info(f'MysteryShop: [比价] 已到第 {cur_idx} 家'
                            f'（从第 {start_idx} 家移动 {abs(start_idx - cur_idx)} 次），'
                            f'开始买计划 {len(plan[target])} 件')
            for it in plan[target]:
                bought += self._buy_recorded(it, cfg)
        if failed:
            logger.warning(f'MysteryShop: [比价] 有 {len(failed)} 家没去成：'
                           f'第 {sorted(failed)} 家，其余照买')
        return bought

    @staticmethod
    def _signature(items: list, page: int = None) -> set:
        """
        一家店的指纹：{(种类, 片数, 单价)}；page 给定时只取该屏的（顶屏 = page 1）。

        单价必须进来，否则「两家店都卖四星太鼓」就分不开；片数必须进来，
        否则 1 片装和 2 片装的黑碎会被当成同一件。单价取整是为了扛 OCR 抖动。

        **定位必须用顶屏指纹，不能用整店**（11-14 真机踩到）：整店指纹下，
        「顶屏 1 件」对「整店 2 件」的包含关系也被算成完全命中——实测第 5 家
        （三星50+四星80）把第 1、2 家（只有四星80）的顶屏全认成了自己，
        三家并列 1.0，定位直接失效。顶屏对顶屏才是同一视口的同一批格子。
        """
        out = set()
        for it in items:
            # **蓝票不进指纹**（11-18 加）：它现在参与比价、会出现在 items 里，但它在
            # 指纹里**不稳定** —— 有的店没刷出蓝票、售罄格被 _cell_buyable 剔掉、
            # 回程买走后这格也消失，同一家店在不同时刻的指纹就对不上；价格又只有
            # 70/80/90 三档（实测），撞价概率高、区分力弱。这种「时有时无又弱区分」
            # 的元素留在指纹里，只会把各家店的 Jaccard 相似度一起抬高、把本来一眼
            # 能分开的两家店推成并列，重定位时就可能认错店（代价是在错的店里找货、
            # 白跑一趟）。指纹只认稳定又能区分店面的道具：达摩碎片 / 整只 / 两张太鼓。
            if it['kind'] == '神秘咒符':
                continue
            if page is not None and it.get('page', 1) != page:
                continue
            out.add((it['kind'], it['qty'], int(round(it['unit']))))
        return out

    def _match_shop(self, catalogs: list, cfg, prefer: int = None, aim: int = None):
        """
        扫一眼当前店的顶屏，反查它到底是第几家。认不出返回 None。

        判据是「当前顶屏的指纹」与「每家店第 1 屏的指纹」的 **Jaccard 相似度**
        （交集 / 并集），取最高者，低于 SHOP_MATCH_RATE 就放弃（宁可不认，也不猜错）。

        **必须顶屏对顶屏、且用 Jaccard**（11-14 真机两条实测教训）：
        ① 拿顶屏去比「整店记录」时，包含关系会被算成满分 —— 第 5 家（三星50+四星80）
           把只摆四星80 的第 1、2 家顶屏全认成自己，三家并列，定位失效；
        ② 只算「交集 / 顶屏件数」时，整店多大都不吃亏，同样会偏袒东西多的店。
        Jaccard 两边都罚：顶屏多一件、少一件都掉分，正好对上「同一视口同一批格子」。

        **并列时必须给偏好，不能取第一个**（11-14 真机测出来的坑）：
        同一个好友可以分享两次，两家店的货完全可能一模一样（16416 实测第 1、2 家都是
        「过山·四星太鼓 80」），指纹逐字相同。这时若返回第一个，就成了「永远认成第 1 家」，
        于是「以为第 2 家 → 纠正成第 1 家 → 走回来又判成第 1 家」来回打转，
        最多白点 60 次箭头才放弃（实测漂到隔壁空店还报成功）。
        并列时的处理顺序：
          ① prefer（当前判断）在并列里 → 保留它，**无法证伪时不动比乱动强**；
          ② 否则有 aim（要去的目标）→ 取并列里离目标最近的那个，少走冤枉路；
          ③ 都没有 → 认不出，返回 None 交给调用方保守处理。
        """
        got = self._signature(self._scan_screen(cfg, notify=False))
        if not got:
            return None
        scores = []
        for idx, items in catalogs:
            sig = self._signature(items, page=1)
            if not sig:
                continue
            union = len(got | sig)
            scores.append((len(got & sig) / union if union else 0.0, idx))
        if not scores:
            logger.warning(f'MysteryShop: [定位] 顶屏 {len(got)} 件，但所有店的记录都是空的，无法比对')
            return None
        best_rate = max(s for s, _ in scores)
        if best_rate < self.SHOP_MATCH_RATE:
            logger.warning(f'MysteryShop: [定位] 顶屏 {len(got)} 件认不出是哪家店'
                           f'（最高匹配率 {best_rate:.2f} < {self.SHOP_MATCH_RATE}）')
            return None
        cands = sorted(idx for s, idx in scores if abs(s - best_rate) < 1e-9)
        if len(cands) == 1:
            return cands[0]
        if prefer is not None and prefer in cands:
            logger.info(f'MysteryShop: [定位] 第 {cands} 家指纹完全相同、无法区分，'
                        f'保持当前判断第 {prefer} 家')
            return prefer
        if aim is not None:
            pick = min(cands, key=lambda c: (abs(c - aim), c))
            logger.warning(f'MysteryShop: [定位] 第 {cands} 家指纹完全相同、无法区分，'
                           f'按最接近目标第 {aim} 家取第 {pick} 家')
            return pick
        logger.warning(f'MysteryShop: [定位] 第 {cands} 家指纹完全相同且都不等于'
                       f'当前判断第 {prefer} 家，无法定位')
        return None

    def _locate_shop(self, catalogs: list, cfg, cur_idx: int):
        """
        索引错位后重新认出「现在站在第几家」。**只在切店失败这条异常路径上调用。**

        先认当前这家；认不出就往回（上一家方向）探，最多 SHOP_RESYNC_MAX 家。
        左箭头消失 = 回到自己的店（第 0 家，没有左箭头就是它的固有标志）。
        返回真实序号；认不出返回 None，调用方保持原索引并放弃那一家 —— 绝不猜。
        """
        real = self._match_shop(catalogs, cfg)
        if real is not None:
            return real
        for step in range(1, self.SHOP_RESYNC_MAX + 1):
            self.screenshot()
            if not self.appear(self.I_MS_BEFORE):
                logger.info(f'MysteryShop: [定位] 左箭头已消失（自己的店），'
                            f'判定第 0 家（从以为的第 {cur_idx} 家退回 {step - 1} 次后）')
                return 0
            if not self._switch_by_image(self.I_MS_BEFORE, '上一家'):
                logger.warning('MysteryShop: [定位] 往回探时切店也失败，放弃定位')
                return None
            real = self._match_shop(catalogs, cfg)
            if real is not None:
                logger.warning(f'MysteryShop: [定位] 往回探 {step} 家后认出是第 {real} 家')
                return real
        return None

    def _goto_shop(self, target: int, cur_idx: int, catalogs: list, cfg):
        """
        走到第 target 家店，返回 (是否到位, 当前序号)。

        正常路径纯按索引走、一步屏都不扫（和旧实现一样快）。两处用到指纹：
        ① 切店失败（箭头不见 / 画面一直在动超时）→ 索引已不可信，重定位后纠正；
        ② 刚走完还没买时核对一次（只有一次扫屏）—— 「以为到了」和「真的到了」不是
           一回事，前面某次「判成功」如果是多点/漏点造成的误判，这里能抓出来。
        有了 ② 才谈得上自愈：索引歪了会被改回真实位置，而不是一路歪到底。
        """
        guard = 0
        limit = self.COMPARE_MAX_SHOPS * 2
        # 纠正次数上限：指纹判错时不该无限来回走。实测两家店货完全相同时，
        # 「以为第 2 → 认成第 1 → 走回来又认成第 1」会一直打转，60 步（约 3 分钟）
        # 白点箭头，最后还能漂到隔壁店报成功。超过 3 次就认栽放弃这一家。
        fixes = 0
        moved = 0
        while 1:
            guard += 1
            if guard > limit:
                logger.error(f'MysteryShop: [比价] 在 {cur_idx} 与第 {target} 家之间'
                             f'来回 {guard} 次仍未到位，放弃')
                return False, cur_idx
            if fixes > self.SHOP_RESYNC_GIVEUP:
                logger.error(f'MysteryShop: [比价] 到第 {target} 家的过程中索引被纠正'
                             f'{fixes} 次仍对不上，放弃这一家')
                return False, cur_idx
            if cur_idx == target:
                if not moved:
                    return True, cur_idx
                # 刚走到，核对一次（此刻刚切完店，画面在顶部，扫顶屏有效）
                # prefer=当前判断、aim=目标：并列（两家店货完全一样）时优先不动，
                # 其次取离目标最近的，见 _match_shop
                real = self._match_shop(catalogs, cfg, prefer=cur_idx, aim=target)
                if real is None or real == cur_idx:
                    return True, cur_idx
                logger.warning(f'MysteryShop: [比价] 到达后核对不符：以为第 {cur_idx} 家，'
                               f'实际第 {real} 家，按实际位置继续')
                cur_idx = real
                moved = 0
                fixes += 1
                continue
            backward = cur_idx > target
            rule = self.I_MS_BEFORE if backward else self.I_MS_NEXT
            label = '上一家' if backward else '下一家'
            if self._switch_by_image(rule, label):
                cur_idx += -1 if backward else 1
                moved += 1
                continue
            # 切不动了：先靠指纹重定位（索引已经不可信），再继续走
            real = self._locate_shop(catalogs, cfg, cur_idx)
            if real is None:
                logger.error(f'MysteryShop: [比价] 从第 {cur_idx} 家切不动、'
                             f'指纹也认不出是哪家，到不了第 {target} 家')
                return False, cur_idx
            if real == cur_idx:
                logger.error(f'MysteryShop: [比价] 第 {cur_idx} 家就是当前位置、'
                             f'箭头又切不动（可能已到头），到不了第 {target} 家')
                return False, cur_idx
            logger.warning(f'MysteryShop: [比价] 索引纠正：以为在第 {cur_idx} 家，'
                           f'实际是第 {real} 家')
            cur_idx = real
            moved = 0
            fixes += 1

    def _buy_recorded(self, it: dict, cfg) -> int:
        """
        在目标店里重新找到这一格再买。

        为什么不直接用在别家店记下的坐标：每家店的滚动位置和商品排布都不同，
        A 店第 3 格的坐标拿到 B 店就是另一件商品。所以按「同类 + 同片数 + 单价相同」
        重新匹配 —— 片数必须一起比：1 片装和 2 片装常常同单价（48 与 96），
        只比单价会把 2 片装的格子当成 1 片装买走，另一种片数就漏了。

        **神秘咒符（蓝票）走同一条通道**（11-18 加）：它的确认框带「- 1 +」数量调节，
        所以按条目自带的 read_dialog 走「总价 ÷ 数量 复核单价」，并把配置上限当 cap
        传进去 —— 点了「最大」一次买满之后，也要再核一次单份价有没有超上限。

        蓝票的「最大」= 把这家店剩余的张数（最多 3 张）一次买完，买完之后别的店也
        买不了了（见 _run_pass2）。所以这条通道只会为蓝票跑 **一次**，不存在「逐家买」。
        """
        label = it['kind']
        # 蓝票是唯一需要「确认框里复算单价」的比价道具：其它四种都没有数量调节器。
        # cap 只在 read_dialog / 点过「最大」之后生效，非蓝票传 0 = 不做这道复核。
        cap = cfg.mystery_amulet_max_price if label == '神秘咒符' else 0
        if not self._scroll_to_top():
            logger.warning(f'MysteryShop: [比价] {label} 回不到顶部，放弃购买')
            return 0
        for page in range(self.SCROLL_DOWN_MAX + 1):
            # 回程重扫这家店只是为了找那一格下单，整只早在记录阶段推过了，
            # 这里再推一遍就是纯重复（去重键里的店面标签也换不回来）。
            for cand in self._scan_screen(cfg, notify=False):
                if cand['kind'] != label or cand['qty'] != it['qty']:
                    continue
                if abs(cand['unit'] - it['unit']) > 0.5:
                    continue
                if self._buy_at(cand['ax'], cand['ay'], cand['tmpl_h'],
                                cand['click'], cand['check'], label, cand['qty'],
                                cand['price'], cand['unit'],
                                read_dialog=bool(cand.get('read_dialog')), cap=cap):
                    self.device.click_record_clear()
                    return 1
            if page >= self.SCROLL_DOWN_MAX:
                break
            if not self._scroll_down_one_page():
                break
            if not self._recover_shop():
                break
        logger.warning(f'MysteryShop: [比价] 目标店里没再找到 {label} 单价 {it["unit"]:.0f}')
        return 0

    def _wait_switch_settled(self, before):
        """
        点击切店箭头后，等画面静止下来。

        判法：每 SHOP_SWITCH_INTERVAL 秒采一帧，相邻两帧差 < SHOP_SETTLE_DIFF 且
        连续 SHOP_SETTLE_TRIES 次成立，才认为画面停住了（避开动画中间帧、
        也避开「点击生效但动画晚开始」被误判成没切）。

        :param before: 点击前的截图（np.ndarray）
        :return: (diff 点击前后总变化, settle 静止时相邻帧差, elapsed 耗时秒, settled 是否等到静止)
        """
        t0 = datetime.now()
        timer = Timer(self.SHOP_SWITCH_TIMEOUT).start()
        prev = None
        diff = settle = 0.0
        still_times = 0
        while 1:
            sleep(self.SHOP_SWITCH_INTERVAL)
            self.screenshot()
            current = self.device.image
            diff = float(np.abs(before.astype(np.int16) - current.astype(np.int16)).mean())
            if prev is not None:
                settle = float(np.abs(prev.astype(np.int16) - current.astype(np.int16)).mean())
                if settle < self.SHOP_SETTLE_DIFF:
                    still_times += 1
                    if still_times >= self.SHOP_SETTLE_TRIES:
                        return diff, settle, (datetime.now() - t0).total_seconds(), True
                else:
                    still_times = 0
            prev = current.copy()
            if timer.reached():
                return diff, settle, (datetime.now() - t0).total_seconds(), False

    def _switch_by_image(self, rule, label: str) -> bool:
        """
        点一次切店箭头，用「画面变化」判断这一下是否真的切走了。

        每次点击都走完整一轮「点一次 -> 等静止 -> 比总变化」，**一轮没判定清楚绝不补点**：

        - 静止后 diff >= MIN_SWITCH_DIFF  -> 切成功
        - 静止后 diff <  MIN_SWITCH_DIFF  -> 点击被吞，允许重试（下一轮重新截图再点）
        - 到 SHOP_SWITCH_TIMEOUT 画面还在动 -> **不重试**，直接失败

        最后一条是 11-14 事故的止血点：那次第一次点击其实已经切走了，但旧判据
        （整图差 ≥10）没认出来，空等 20 秒超时后又点一次，于是多退一家，
        在错误的店里找 64 的四星太鼓买不到。所以超时时宁可放弃也不补点。

        :param rule: 箭头素材（I_MS_BEFORE 上一家 / I_MS_NEXT 下一家）
        :param label: 日志里的名字，如「上一家」
        :return: 是否确认切换成功
        """
        for attempt in range(self.SHOP_SWITCH_TRIES):
            self.screenshot()
            if not self.appear(rule):
                logger.warning(f'MysteryShop: [切店] 没找到{label}箭头（已在第一家？）')
                return False
            before = self.device.image.copy()
            if not self.appear_then_click(rule, interval=1.0):
                logger.info(f'MysteryShop: [切店] {label}箭头点击未生效（第 {attempt + 1} 次）')
                sleep(0.5)
                continue
            diff, settle, elapsed, settled = self._wait_switch_settled(before)
            if not settled:
                self._note_switch(label, 'timeout', diff, settle)
                logger.warning(f'MysteryShop: [切店] {label}后 {elapsed:.1f}s 画面一直在动'
                               f'（累计变化 {diff:.1f}），不重试以免多点一次退过头一家')
                return False
            if diff >= self.MIN_SWITCH_DIFF:
                self._note_switch(label, 'ok', diff, settle)
                logger.info(f'MysteryShop: [切店] {label}切换成功（第 {attempt + 1} 次点击，'
                            f'画面变化 {diff:.1f}，静止差 {settle:.1f}，耗时 {elapsed:.1f}s）')
                return True
            self._note_switch(label, 'stale', diff, settle)
            logger.warning(f'MysteryShop: [切店] {label}后画面静止但几乎没变'
                           f'（画面变化 {diff:.1f} < {self.MIN_SWITCH_DIFF}，静止差 {settle:.1f}，'
                           f'耗时 {elapsed:.1f}s），判定点击被吞，第 {attempt + 1} 次重试')
        logger.warning(f'MysteryShop: [切店] {label}重试 {self.SHOP_SWITCH_TRIES} 次仍未切走，放弃')
        return False

    def _note_switch(self, label: str, verdict: str, diff: float, settle: float) -> None:
        """
        记一次切店判定，供本趟结束时汇总标定 MIN_SWITCH_DIFF（11-14 新增）。

        为什么要汇总：`MIN_SWITCH_DIFF=1.0` 是按日志分布推的、**不是实机标定的值**。
        「点击被吞」和「真切店」各自的 diff 分布，只有跑一趟真实数据才看得清；
        一条条翻日志容易被「等满 20 秒」那些行淹掉，所以任务末尾打一行 min/max。
        """
        stats = getattr(self, '_switch_stats', None)
        if stats is None:
            stats = self._switch_stats = []
        stats.append((verdict, label, float(diff), float(settle)))

    def _log_switch_stats(self) -> None:
        """把本趟所有切店判定的分布打一行，用来定 MIN_SWITCH_DIFF 的真实取值。"""
        stats = getattr(self, '_switch_stats', [])
        if not stats:
            return

        def rng(verdict: str):
            vals = [d for v, _, d, _ in stats if v == verdict]
            return (min(vals), max(vals), len(vals)) if vals else (0.0, 0.0, 0)

        ok_min, ok_max, ok_n = rng('ok')
        st_min, st_max, st_n = rng('stale')
        to_min, to_max, to_n = rng('timeout')
        logger.info(f'MysteryShop: [标定] 本趟切店 {len(stats)} 次判定：'
                    f'成功 {ok_n} 次（画面变化 {ok_min:.1f}~{ok_max:.1f}）、'
                    f'判被吞 {st_n} 次（{st_min:.1f}~{st_max:.1f}）、'
                    f'超时 {to_n} 次（{to_min:.1f}~{to_max:.1f}）；'
                    f'当前 MIN_SWITCH_DIFF={self.MIN_SWITCH_DIFF}')
        # 被吞的上界一旦接近阈值，说明阈值定高了：真切店可能被判成被吞 → 多点一次。
        if st_n and st_max > self.MIN_SWITCH_DIFF * 0.5:
            logger.warning(f'MysteryShop: [标定] 判被吞的最大变化 {st_max:.1f} 已超过阈值的 '
                           f'{self.MIN_SWITCH_DIFF * 0.5:.1f} 倍，建议上调 MIN_SWITCH_DIFF')
        if to_n and ok_min and to_min > ok_min:
            logger.warning(f'MysteryShop: [标定] 超时那几次的变化 {to_min:.1f} 已不低于'
                           f'成功的最小值 {ok_min:.1f}，说明超时不全是动画未停')

    def _at_top(self) -> bool:
        """
        商品列表是否已经在最顶部（一次都没往下滚过）。

        判据见 TOP_PROBE_BOX 的注释：看标题栏正下方那条窄带里有没有被裁切的
        「剩余购买次数」标签笔画。这个方法只是「读」，不做任何点击或滑动。
        """
        self.screenshot()
        image = self.device.image
        gray = image[:, :, 0] * 0.299 + image[:, :, 1] * 0.587 + image[:, :, 2] * 0.114
        x, y, w, h = self.TOP_PROBE_BOX
        ratio = float((gray[y:y + h, x:x + w] > self.TOP_PROBE_LEVEL).mean())
        at_top = ratio < self.TOP_PROBE_MAX
        logger.info(f'MysteryShop: 顶部检测亮像素 {ratio * 100:.2f}% -> '
                    f'{"已在顶部" if at_top else "滚动过，需要回顶"}')
        return at_top

    def _scroll_to_top(self) -> bool:
        """
        把商品列表拉回最顶部，返回是否确认已在顶部。

        **这里绝不能用「滑一次试试」的做法**：这个界面在已经到顶时继续下拉等于
        下拉关闭，会一级级退出（商店 -> 商城 -> 庭院，23:17 真机踩过）。
        所以每次上滑之前都先用 _at_top() 确认真的滚过，读数说在顶部就一次都不滑。
        """
        for i in range(self.SCROLL_TOP_MAX):
            if self._at_top():
                if i:
                    logger.info(f'MysteryShop: 上滑 {i} 次回到商品顶部')
                return True
            logger.info(f'MysteryShop: 商品列表不在顶部，上滑回顶（第 {i + 1} 次）')
            self._swipe_and_diff(self.S_MS_SCROLL_UP)
            if not self._recover_shop():
                # 上滑把商店关掉过（顶部继续下拉），此时后面所有点击坐标都不可信
                logger.error('MysteryShop: 上滑后离开了商店页，停止本商店')
                return False
        if self._at_top():
            logger.info(f'MysteryShop: 上滑 {self.SCROLL_TOP_MAX} 次回到商品顶部')
            return True
        logger.warning(f'MysteryShop: 上滑 {self.SCROLL_TOP_MAX} 次仍没回到顶部')
        return False

    def _scroll_down_one_page(self) -> bool:
        """
        下滑一大步（见 ms_scroll_down 的 roi：y 轴跨度约 390~470 像素）。
        画面几乎没变化就说明已经到底（或本来只有一屏），返回 False。

        实测阈值标定（16416）：有效滑动画面平均像素差 21.6，到底后再滑只有 0.3~0.6，
        差 40 倍，取 5.0 两边都不会误判。
        """
        if self._swipe_and_diff(self.S_MS_SCROLL_DOWN) < self.SCROLL_MIN_DIFF:
            logger.info('MysteryShop: 已经到底，没有第二屏')
            return False
        return True

    def _swipe_and_diff(self, swipe) -> float:
        """执行一次滑动，返回滑动前后画面的平均像素差（0 表示画面没动）。"""
        self.screenshot()
        before = self.device.image.copy()
        self.swipe(swipe)
        # 滑动不计入「同一按钮连点」防卡死统计（module/device/device.py:31 的
        # click_record = deque(maxlen=15)，同按钮在最近 15 次里占满 10 次就抛
        # GameTooManyClickError，script.py 当成卡死 -> 重启游戏 + 重跑任务）。
        # 一趟要逛自己的店 + 4 家好友 = 5 家，每家固定 2 次下滑（首屏 + 到底确认），
        # 正好 10 次，是必然命中的；11-14 20:59 / 21:01 连崩两次就是这里。
        # 之所以那时才崩：切店判据改准后每店只点 1 次 NEXT、总点击从 21 降到 15，
        # 下滑在窗口里的占比从 9/15 顶到 10/15，刚好破线（20:24 那趟 9 次是侥幸）。
        # 摘掉是安全的：滑动有「到底」（SCROLL_MIN_DIFF）和「到顶」（_at_top 判据 +
        # _scroll_to_top 最多 2 次）双重上界，不存在「点了没反应还一直点」；
        # NEXT / BEFORE / 购买这些点击记录一条不动，真卡死照样拦得住。
        removed = self.device.click_record_remove(swipe.name)
        sleep(1.5)
        self.screenshot()
        diff = float(np.abs(before.astype(np.int16) - self.device.image.astype(np.int16)).mean())
        logger.info(f'MysteryShop: {swipe.name} 后画面变化 {diff:.1f}'
                    f'（已从连点统计摘除 {removed} 条）')
        return diff

    def _shop_level(self, retry: int = 3) -> int:
        """
        读神秘商人等级。Digit 模式读不到时返回 0（见 module/ocr/sub_ocr.py:133），
        而等级最低是 1，所以 0 一律当「本次读取失败」，不能当成「等级 0」。
        """
        for _ in range(retry):
            self.screenshot()
            level = self.O_MS_LEVEL.ocr(self.device.image, log=False)
            if isinstance(level, int) and level > 0:
                return level
            sleep(0.5)
        return 0

    def _left_times(self, index: int, retry: int = 3):
        """
        读第 index 格的「剩余购买次数」。读不到返回 None —— 绝不返回 0，
        否则会和「已售罄」混为一谈（.codebuddy/rules/11-task-code-patterns.md 第 9 条）。
        """
        ocr = getattr(self, f'O_MS_LEFT_{index}')
        for _ in range(retry):
            self.screenshot()
            text = ocr.ocr(self.device.image, log=False)
            if isinstance(text, str):
                match = re.search(r'(\d+)', text)
                if match:
                    return int(match.group(1))
            sleep(0.5)
        return None

    def buy_coin_items(self, shop_config: ShopConfig = None):
        """
        买当前这一屏的金币标价道具，用来把神秘商人等级顶上去。

        等级开关由 run() 进店时读的那一次决定（自己的商店页），这里不再重读：
        好友商店里买金币道具同样能提升等级，所以这个值对每个商店都有效；
        而好友页显示的等级是分享者的，读了只会干扰判断。

        **「购买金币道具」这个勾选是唯一闸门**（11-18 用户要求）：不勾就全程一件不买，
        不管从哪条路调进来（`run_shop._buy_screen` / `_scan_shop`）。
        以前没勾选时只是靠 `coin_level=0` 间接挡住 —— 那是「没读等级」的副作用，
        不是判据，哪天 coin_level 的来源一改就会漏买。所以这里显式判一次。

        **11-18 起每屏都会调一次**（`run_shop._buy_screen` 本来每屏就调，
        `_scan_shop` 也从这时改成每屏调），所以几条早退日志要克制：
        「未勾选」「已达 5 级」整个任务只报一次，否则每屏都刷同一行。

        **11-29 起满级后可继续买**：`buy_coin_item_at_max_level`（默认 False）勾上时，
        Lv5 不再拦截、照常往下买，只在首次打一条 info；不勾则与改动前完全一致。

        **金币不足只跳过当前格**（11-18 用户要求）：同一家店每格价格不同，
        这格买不起不代表下一格买不起，继续往后试。
        """
        if shop_config is None:
            # 兜底：调用方没传配置时自己取，取不到就当没勾选处理（宁可少买，不可乱买）
            try:
                shop_config = self.config.mystery_shop.shop_config
            except Exception:
                logger.debug('MysteryShop: 取不到商店配置，跳过金币道具')
                return 0
        if not getattr(shop_config, 'buy_coin_item', False):
            if not getattr(self, '_coin_off_logged', False):
                self._coin_off_logged = True
                logger.info('MysteryShop: 未勾选「购买金币道具」，本趟全程不买金币道具')
            return 0

        max_level = self.COIN_MAX_LEVEL
        level = getattr(self, 'coin_level', 0)
        if level <= 0:
            logger.debug('MysteryShop: 没有可用的神秘商人等级，跳过金币道具')
            return 0
        if level >= max_level:
            # 11-29 起：满级后买不买由 buy_coin_item_at_max_level 决定。
            # 默认 False ⇒ 走原来那条「整趟不买」的分支，现有配置行为一字不变；
            # 勾上 ⇒ 不 return，继续往下扫这一屏的金币道具。
            if getattr(shop_config, 'buy_coin_item_at_max_level', False):
                if not getattr(self, '_coin_max_continue_logged', False):
                    self._coin_max_continue_logged = True
                    logger.info(f'MysteryShop: 神秘商人 Lv{level} 已满 {max_level} 级，'
                                f'但已勾选「满 5 级后仍然买金币道具」，继续购买')
            else:
                if not getattr(self, '_coin_full_logged', False):
                    self._coin_full_logged = True
                    logger.info(f'MysteryShop: 神秘商人 Lv{level} 已达目标 {max_level} 级，'
                                f'本任务不买金币道具')
                return 0

        # 只扫当前这一屏：多屏的遍历由调用方负责，这里不自己滑动
        coins = self._coin_slots()
        if not coins:
            logger.debug('MysteryShop: 当前屏没有金币道具，跳过')
            return 0

        logger.hr('Buy coin items', 3)
        bought = 0
        self.popup_stuck = False
        for index in coins:
            # 每格开头重置：上一格的金币不足只代表那一格，不能连累下一格（11-18）
            self.coin_shortage = False
            left = self._left_times(index)
            if left is None:
                logger.warning(f'MysteryShop: 第{index}格剩余次数读不到，跳过')
                continue
            if left <= 0:
                logger.info(f'MysteryShop: 第{index}格已售罄，跳过')
                continue
            logger.info(f'MysteryShop: 第{index}格为金币道具，剩余 {left} 次')
            if self._buy_coin_one(index):
                bought += 1
            # 同一 control_name 连点会被判 GameTooManyClickError（≥10 次），每格结束清一次
            self.device.click_record_clear()
            if self.popup_stuck:
                # 弹窗关不掉时后面每一格的坐标都会落在弹窗上，及时收手
                logger.warning('MysteryShop: 弹窗关不掉，本商店剩下的格子不再买')
                break
            if self.coin_shortage:
                # 只跳过这一格：继续看后面的金币格（也许更便宜，买得起）
                logger.warning(f'MysteryShop: 第{index}格金币不足，跳过这一格，'
                               f'继续看后面的金币格')
                continue

        logger.info(f'MysteryShop: 本屏金币道具购买 {bought} 件（进店时 Lv{level}）')
        return bought

    def _coin_slots(self) -> list:
        """
        截一次图，把 8 格全判一遍，返回「是金币道具」的格子编号列表（可能为空）。
        比逐格判断省 7 次截图。
        """
        self.screenshot()
        image = self.device.image
        return [i for i in range(1, 9) if self._is_coin_in(image, i)]

    def _is_coin_in(self, image, index: int) -> bool:
        """
        在给定截图上判断第 index 格是不是金币道具，只看价格牌左侧的金币图标。

        模板分区分度足够：实测金币格 0.975~1.000，勾玉格 0.27~0.40（16416 Lv4 与
        16512 Lv1 两套商店都成立）。旧版还叠了一层「价格牌红色占比 < 5%」的判据，
        结果把 16512 第 1 格（勋章 18 万金币，价格牌偏橙、红色 7.0%）误杀成勾玉道具，
        导致金币格一个都识别不到 —— 已删除，别再叠颜色判据。
        """
        return getattr(self, f'I_MS_COIN_{index}').match(image)

    def _buy_coin_one(self, index: int) -> bool:
        """
        点开第 index 格并买下 1 个。成功判据是「出现了获得奖励」。
        没出现就关弹窗，绝不在同一格反复点：
        - 出现「购买金币」（金币不足）窗口 → 点右上角 X 关掉，**只跳过这一格**
          （11-18 用户要求：不能因为一件买不起就放弃整家店的金币道具，
          便宜的格子也许还买得起）；
        - 出现「已达上限」弹窗 → 点确定继续买（见 _limit_continue），不算失败、继续等奖励；
        - 其他情况 → 点弹窗左侧空白关掉。

        **「最大」按钮**：确认框的数量行最右侧可能有双上箭头圆按钮（I_MS_MAX_BUY），
        点它把这一单直接拉到能买的上限（剩 2 次就一次买 2 份）。勾玉商品那边
        _buy_at 早就这么做了，金币道具以前漏了 —— 用户 11-04 明确要求补上：
        出现就点一次，再点金币购买键。只点一次：按钮点完还留在屏幕上，
        不加标志位每轮循环都会再点，10 次就撞 GameTooManyClickError。
        """
        click = getattr(self, f'C_MS_ITEM_{index}')
        self.click(click)
        sleep(1)

        # 1) 等购买弹窗出现（金币购买按钮 / 限购确认框，任一出现即认为弹窗已开）
        timer = Timer(8).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_MS_COIN_BUY) or self.appear(self.I_UI_CONFIRM_SAMLL):
                break
            if timer.reached():
                logger.warning(f'MysteryShop: 第{index}格购买弹窗未出现，跳过')
                return False
            sleep(0.5)

        # 2) 有确认框先点确认，否则点购买按钮，直到奖励出现
        # 正常点一次购买，1~2 秒就出获得奖励；8 秒够用，不必等满 12 秒白耗时间
        timer = Timer(8).start()
        got_reward = False
        max_clicked = False
        while 1:
            self.screenshot()
            if self.ui_reward_appear_click():
                got_reward = True
                break
            # 金币不足会弹出「购买金币」窗口。这个窗口点左侧空白关不掉，必须点右上角 X；
            # 关掉之后**只跳过这一格**（11-18 用户要求）—— 同一家店里每格价格不同，
            # 这格买不起不代表下一格也买不起。弹窗关不掉时由 popup_stuck 兜底收手。
            if self.appear(self.I_MS_NO_COIN):
                logger.warning(f'MysteryShop: 第{index}格金币不足，关闭「购买金币」窗口，'
                               f'跳过这一格')
                if not self.close_coin_popup():
                    # X 都点不掉 => 窗口还盖在商品上，后续任何点击都不可信
                    self.popup_stuck = True
                self.coin_shortage = True
                return False
            # 「已达上限」必须排在两个点击判据前面：万一它的确定键也能匹配上
            # I_UI_CONFIRM_SAMLL，先按文字判定就不会点错按钮。
            if self._limit_continue():
                if self.popup_stuck:
                    # 连点三次确定都没关掉，弹窗还盖在商品上，剩下的格子不用试了
                    return False
                timer.reset()
                continue
            # 点「最大」只能点一次，理由见方法注释
            if not max_clicked and self.appear(self.I_MS_MAX_BUY):
                if self.click(self.I_MS_MAX_BUY, interval=1):
                    max_clicked = True
                    # 数量和总价是一格一格跳上去的，等它停稳再往下走
                    sleep(0.5)
                    self.screenshot()
                    logger.info(f'MysteryShop: 第{index}格金币弹窗有「最大」按钮，已一次买满')
                else:
                    logger.warning(f'MysteryShop: 第{index}格认出「最大」但没点下去，按数量 1 买')
                continue
            if self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1):
                timer.reset()
                continue
            if self.appear_then_click(self.I_MS_COIN_BUY, interval=2):
                timer.reset()
                continue
            if timer.reached():
                break
            sleep(0.5)

        # 3) 没出奖励（金币不足 / 其他异常）→ 点左侧空白关闭弹窗
        if not got_reward:
            logger.warning(f'MysteryShop: 第{index}格未买到（未出现获得奖励）')
            if not self.close_popup():
                self.popup_stuck = True
        return got_reward

    def _limit_warn_appear(self, image=None) -> bool:
        """
        严格判断屏上是不是「已达上限」弹窗（`当前持有的XX数量已达上限，是否继续？`）。

        **不能直接用 `self.appear(self.O_MS_LIMIT_WARN)`**：OCR 的 `filter()`
        （`module/ocr/base_ocr.py:254-293`）在「整串拼接后包含关键词」失败时，会退化成
        **逐字符匹配** —— 只要 keyword（已达上限）里任意一个字出现在某段文字里就算命中。

        11-04 17:50 douji4 实测就是这么误判的：
            屏上：货架，第 3 格道具名「御行达摩（碎片）」，位置 y231，
                  正好落在 roi (400,230,480,120) 里
            OCR ：['逢魔之魂', '御行达摩（辟片）', '88', '30']
                  OCR [MS_LIMIT_WARN] detected in [1]     ← 命中的是「御行达摩」，就因为含一个「达」
            结果：close_popup 判定「屏上是已达上限弹窗」→ 不关弹窗直接返回 False
        而货架本来就摆着御行达摩（碎片）时，这个误判**每一屏都会发生**。

        这里自己取 OCR 结果，要求「已达上限」四个字**连续**出现在同一串文字里，
        撞上一两个字不算命中。
        """
        rule = self.O_MS_LIMIT_WARN
        if image is None:
            image = self.device.image
        results = rule.detect_and_ocr(image, logDisplay=False)
        if not results:
            return False
        joined = ''.join(r.ocr_text for r in results)
        return self.LIMIT_WARN_KEYWORD in joined

    def _limit_continue(self) -> bool:
        """
        「当前持有的XX数量已达上限，是否继续？」—— 点确定继续买，把神秘商人等级顶上去。

        只在金币道具路径出现，时机是**点完金币购买键之后**（用户 11-04 确认）。
        持有量到顶时游戏会拦一道，点确定才真的扣金币成交；不点就停在弹窗上，
        后面的格子全废。

        **判据用 OCR 认「已达上限」，不用裁图模板**：弹窗第一行是「当前持有的<道具名>
        数量已达上限，是否继续？」，道具一换（樱饼/其它）模板就废；第一行折行位置
        也会跟着道具名长短左右挪，所以 roi 给得比文字本身宽一圈。

        只点确定，**绝不点左边那个「七日内不再提醒」** —— 那是永久改用户的游戏设置。
        返回 True 表示「认出了这个弹窗」（无论最后有没有点掉），调用方据此
        reset 计时并跳过本轮的其他点击判据。
        """
        if not self._limit_warn_appear():
            return False
        logger.warning('MysteryShop: 道具持有量已达上限，点确定继续购买')
        for i in range(3):
            self.click(self.C_MS_LIMIT_OK, interval=1)
            sleep(0.8)
            self.screenshot()
            if not self._limit_warn_appear():
                return True
            logger.warning(f'MysteryShop: 「已达上限」弹窗还在，重点确定（第 {i + 1} 次）')
        logger.error('MysteryShop: 「已达上限」弹窗关不掉，本商店剩下的格子不再买')
        self.popup_stuck = True
        return True

    def close_coin_popup(self, retry: int = 3) -> bool:
        """
        关闭「购买金币」（金币不足）弹窗 —— 只能点右上角 X（C_MS_CLOSE，938,138,41,35）。

        实测（16512 Lv1 商店）：点弹窗左侧空白**关不掉**这个窗口，弹窗照旧盖在商品上，
        随后每一格的模板匹配和点击坐标全错位，所以这里必须点 X 并确认窗口真的消失。
        判据用 I_MS_NO_COIN（窗口标题「购买金币」）是否消失。
        """
        for i in range(retry):
            self.click(self.C_MS_CLOSE)
            sleep(1)
            self.screenshot()
            if not self.appear(self.I_MS_NO_COIN):
                logger.info('MysteryShop: 「购买金币」窗口已关闭')
                return True
            logger.warning(f'MysteryShop: 「购买金币」窗口还在，再点一次 X（第 {i + 1} 次）')
        logger.error('MysteryShop: 「购买金币」窗口关不掉')
        return False

    def close_popup(self, retry: int = 3) -> bool:
        """
        点弹窗左侧空白把它关掉，并确认真的关上了。

        判据：商店页本来就没有 I_MS_COIN_BUY / I_UI_CONFIRM_SAMLL，两个都消失即弹窗已关。
        不确认的话，下一格的道具模板匹配会跑在弹窗画面上，随后的点击坐标也全错位。
        """
        # 「购买金币」窗口点空白关不掉，只能点右上角 X，交给 close_coin_popup()
        self.screenshot()
        if self.appear(self.I_MS_NO_COIN):
            return self.close_coin_popup()
        # 「已达上限」同理：它的确定键多半匹配不上下面那两个模板，点空白之后
        # 两个都判不存在 => 会被误判成「已经关掉了」，实际弹窗还盖在商品上。
        # 这里只**判断**、不点确定 —— close_popup 的语义是「关掉」，按下确定等于
        # 替用户继续付款。勾玉 / 金币路径的弹窗已经在各自循环里处理过了，
        # 还能走到这里说明是不该自动确认的场合，就地收手最安全。
        # 判定必须走 _limit_warn_appear，不能用 appear(O_MS_LIMIT_WARN)：后者会因
        # 货架上「御行达摩」的「达」字误命中，把正常弹窗关不掉（见那个方法的注释）。
        if self._limit_warn_appear():
            logger.warning('MysteryShop: 屏上是「已达上限」弹窗，不自动点确定，就地收手')
            return False
        for i in range(retry):
            self.click(self.C_MS_BLANK)
            sleep(1)
            self.screenshot()
            if not self.appear(self.I_MS_COIN_BUY) and not self.appear(self.I_UI_CONFIRM_SAMLL):
                return True
            logger.warning(f'MysteryShop: 弹窗还在，再点一次空白（第 {i + 1} 次）')
        logger.error('MysteryShop: 弹窗关不掉')
        return False

    def share(self, invite_config: InviteConfig = None):
        logger.hr('Share', 3)
        if len(invite_config.friend_list_v) == 0:
            logger.info('Share is disabled')
            return
        self.ui_click(self.I_MS_SHARE, self.I_INVITE_ENSURE)
        self.invite_friends(invite_config, False, self.I_INVITE_ENSURE)

    def shop_reward(self):
        logger.info('Shop reward')
        self.screenshot()
        number = self.O_MS_RECORDS.ocr(self.device.image)
        if not isinstance(number, int):
            logger.warning('No shop reward')
            return
        logger.info(f'Shop reward {number}')
        if number >= 3:
            self.ui_get_reward(self.I_MS_REWARD_3)
            sleep(0.5)
        if number >= 5:
            self.ui_get_reward(self.I_MS_REWARD_5)
            sleep(0.5)
        if number >= 10:
            self.ui_get_reward(self.I_MS_REWARD_10)
            sleep(0.5)
        logger.info('Shop reward done')

    def next_time(self, success: bool = True):
        """
        重写：开放日（周三/周六）支持当天跑两趟。

        两个时刻都来自配置：
          time_of_mystery    第一趟，默认 00:00:00（= 开放日零点跑，与上游的实际行为一致）
          time_of_mystery_2  同一开放日的第二趟，默认 00:00:00（= 不启用，只跑一趟）

        本趟是第几趟看 `self.pass_index` —— run() 里由 _which_pass() 按配置记下的状态判定，
        与钟点无关。所以「下午 / 半夜才手动运行」也能正确接上第二趟：

          本趟是第一趟、且配了第二次时刻 => **一定**排第二趟
              今天那个时刻还没到   -> 排到那个时刻；
              已经过了那个时刻     -> 改成「现在 + SECOND_PASS_CATCHUP_MINUTES」补跑，
                                      绝不因为晚了几分钟就把当天第二趟丢掉；
              补跑会跨到第二天     -> 跳过（第二天不是开放日，商店已经关了）。
          其余情况（只配一趟 / 本趟已是第二趟 / 不是开放日）=> 排到下一个开放日的第一趟。

        上游的 success 分支这里不用了：它把 target_time 从 time 覆盖成 timedelta
        再去和 time(0,0,0) 比较，那个「00:00:00 表示不使用」的判断恒为 False，
        实际一直是按星期排到下一个开放日，本实现保持同样的结果。
        """
        con = self.config.mystery_shop.shop_config
        first: time = con.time_of_mystery
        second: time = con.time_of_mystery_2
        zero = time(hour=0, minute=0, second=0)
        now = datetime.now()
        # 非开放日那条早退路径（run() 开头）调的是 next_time(False)，此时 pass_index
        # 还没算出来，用 None 兜底 —— 会落进最后那段「排到下一个开放日」。
        pass_index = getattr(self, 'pass_index', None)

        if second != zero and first != zero and second <= first:
            logger.warning('MysteryShop: 第二次运行时间不晚于第一次，'
                           '第一趟跑完必然已过点，第二趟会按补跑处理')

        # ① 本趟是第一趟且配了第二趟 → 一定排第二趟，不看「是不是已经过点」
        if second != zero and pass_index == self.PASS_FIRST:
            today_second = datetime.combine(now.date(), second)
            target = None
            if now < today_second:
                target = today_second
                logger.info(f'MysteryShop: 今天还有第二趟 {second.strftime("%H:%M:%S")}')
            else:
                catchup = now + timedelta(minutes=self.SECOND_PASS_CATCHUP_MINUTES)
                if catchup.date() != now.date():
                    logger.warning(
                        f'MysteryShop: 第一趟跑完时已过第二趟时刻 {second.strftime("%H:%M:%S")}，'
                        f'补跑会跨到第二天（{catchup.strftime("%m-%d %H:%M")}）——'
                        f'第二天不是开放日，今天的第二趟跳过')
                else:
                    target = catchup
                    logger.info(
                        f'MysteryShop: 第一趟跑完时已过第二趟时刻 {second.strftime("%H:%M:%S")}，'
                        f'改为 {catchup.strftime("%H:%M:%S")} 补跑第二趟'
                        f'（{self.SECOND_PASS_CATCHUP_MINUTES} 分钟后）')
            if target is not None:
                self.set_next_run(task='MysteryShop', target=target)
                raise TaskEnd('MysteryShop')

        # ② 排到下一个开放日的第一趟
        target = self._next_open_datetime(now, first)
        logger.info(f'MysteryShop: 下次运行 {target.strftime("%Y-%m-%d %H:%M:%S")}')
        self.set_next_run(task='MysteryShop', target=target)
        raise TaskEnd('MysteryShop')

    def _next_open_datetime(self, after: datetime, target_time: time) -> datetime:
        """严格晚于 after 的、最近的开放日（周三/周六）的 target_time。"""
        for delta in range(0, 8):
            day = (after + timedelta(days=delta)).date()
            if day.weekday() in self.OPEN_WEEKDAYS:
                candidate = datetime.combine(day, target_time)
                if candidate > after:
                    return candidate
        # range(0, 8) 覆盖完整一周，必含一个开放日，正常走不到这里
        return datetime.combine((after + timedelta(days=7)).date(), target_time)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    # t.run_shop(t.config.mystery_shop.shop_config)
    t.run()



