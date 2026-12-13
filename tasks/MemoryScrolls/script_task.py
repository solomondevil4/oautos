# This Python file uses the following encoding: utf-8
# @author ghg11
# github https://github.com/ghg11
from datetime import datetime, timedelta
import json
import re
from time import sleep

from module.atom.image import RuleImage
from module.base.timer import Timer
from module.config.config import Config
from module.config.utils import convert_to_underscore
from module.exception import GamePageUnknownError, GameStuckError, GameTooManyClickError, TaskEnd
from module.logger import logger
from module.scrolls.activity import current_activity
from module.scrolls.service import ScrollError, query_for_task
from module.server.config_manager import ConfigManager
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_summon
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.MemoryScrolls.assets import MemoryScrollsAssets
from tasks.MemoryScrolls.config import (
    ScrollNotifyMode,
    ScrollNumber,
    ScrollSelfScoreMode,
)
from tasks.Restart.assets import RestartAssets
from tasks.ScrollScore.script_task import (
    format_rank_score,
    is_scroll_notified,
    load_notified_state,
)

DEFAULT_FRAGMENT_POINTS = {'small': 10, 'medium': 20, 'large': 100}
DEFAULT_SCROLL_ORDER = '162534'

SCROLL_INDEX_MAP = {
    ScrollNumber.ONE: 1,
    ScrollNumber.TWO: 2,
    ScrollNumber.THREE: 3,
    ScrollNumber.FOUR: 4,
    ScrollNumber.FIVE: 5,
    ScrollNumber.SIX: 6,
}

INDEX_SCROLL_MAP = {idx: enum for enum, idx in SCROLL_INDEX_MAP.items()}

_SCROLL_TOKEN_MAP = {
    '1': 1,
    '一': 1,
    '2': 2,
    '二': 2,
    '3': 3,
    '三': 3,
    '4': 4,
    '四': 4,
    '5': 5,
    '五': 5,
    '6': 6,
    '六': 6,
}


def parse_scroll_order(raw: str) -> list[int]:
    """解析分卷顺序，支持紧凑写法（如 `162534`）与分隔写法（如 `1,6,2,5` / `卷一,卷六`）。"""
    text = str(raw or '').strip()
    if not text:
        return []
    result: list[int] = []
    seen: set[int] = set()
    parts = re.split(r'[,，/|\s;；、]+', text)
    for part in parts:
        tok = part.strip()
        if not tok:
            continue
        if tok.startswith('卷') and len(tok) > 1:
            tok = tok[1:].strip()
        if tok in _SCROLL_TOKEN_MAP:
            idx = _SCROLL_TOKEN_MAP[tok]
            if idx not in seen:
                seen.add(idx)
                result.append(idx)
            continue
        # 兼容紧凑书写如 "162534" 或 "1625"
        had_valid = False
        for ch in tok:
            if ch == '卷':
                continue
            idx = _SCROLL_TOKEN_MAP.get(ch)
            if idx is not None:
                had_valid = True
                if idx not in seen:
                    seen.add(idx)
                    result.append(idx)
            else:
                logger.warning(f'MemoryScrolls: 顺序字符 "{ch}" 无效（仅支持 1~6 或 卷一~卷六），已忽略')
        if not had_valid:
            logger.warning(f'MemoryScrolls: 分卷 "{part}" 无效（仅支持 1~6 或 卷一~卷六），已忽略')
    return result


def parse_backup_scrolls(raw: str) -> list[ScrollNumber]:
    """解析备选分卷列表并去重保序（支持 `5,6` / `卷五,卷六` / `5/6` / `56`）。"""
    return [INDEX_SCROLL_MAP[idx] for idx in parse_scroll_order(raw)]


def parse_ocr_digits(raw: str) -> int | None:
    """从 OCR 文本中提取非负整数（兼容千分位逗号），无数字返回 None。"""
    text = str(raw or '').replace(',', '').replace('，', '').replace(' ', '').strip()
    match = re.search(r'(\d+)', text)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def compute_fragment_points(counts: dict[str, int], fragment_points: dict[str, int] | None = None) -> int:
    pts = fragment_points or DEFAULT_FRAGMENT_POINTS
    return (
        int(counts.get('small', 0)) * int(pts.get('small', 10))
        + int(counts.get('medium', 0)) * int(pts.get('medium', 20))
        + int(counts.get('large', 0)) * int(pts.get('large', 100))
    )


class ScriptTask(GameUi, MemoryScrollsAssets):

    @staticmethod
    def _get_target_scrolls(con) -> list[ScrollNumber]:
        enabled_map = {
            idx: bool(getattr(con, f'scroll_{idx}_enable', True))
            for idx in range(1, 7)
        }
        has_order_attr = hasattr(con, 'scroll_order')
        raw_order = str(getattr(con, 'scroll_order', '') or '').strip() if has_order_attr else ''
        if raw_order:
            ordered_indices = [idx for idx in parse_scroll_order(raw_order) if enabled_map.get(idx, True)]
            return [INDEX_SCROLL_MAP[idx] for idx in ordered_indices]

        # 兼容旧配置或手动清空 scroll_order 时的回退逻辑
        primary = getattr(con, 'scroll_number', ScrollNumber.ONE)
        ordered: list[ScrollNumber] = []
        if primary in SCROLL_INDEX_MAP and enabled_map.get(SCROLL_INDEX_MAP[primary], True):
            ordered.append(primary)
        for extra in parse_backup_scrolls(getattr(con, 'backup_scrolls', '')):
            if extra not in ordered and enabled_map.get(SCROLL_INDEX_MAP[extra], True):
                ordered.append(extra)
        return ordered

    def run(self):
        self._rank_gate_cache = {}
        self._rank_source_scrolls = None
        self._rank_source_error = None
        self._self_memory_result = None
        self._fragment_points_map = None
        self._exploration_rescheduled_tomorrow = False
        con = self.config.memory_scrolls.memory_scrolls_config
        finish_cfg = self.config.memory_scrolls.memory_scrolls_finish
        target_scrolls = self._get_target_scrolls(con)

        if not target_scrolls:
            logger.warning('MemoryScrolls: 未勾选任何目标分卷，自动关闭绘卷任务并恢复原任务')
            self._finalize_and_restore(status='no_scrolls')
            raise TaskEnd

        # 预先读取第 m 名参考榜单 +（若选用内存方式）快速读取自身积分与碎片库存
        if (
            getattr(con, 'rank_gate_enable', False)
            and con.auto_contribute_memoryscrolls
            and not finish_cfg.auto_finish_exploration
        ):
            pre_outcome, narrowed_scrolls = self._evaluate_pre_navigation(con, target_scrolls)
            if pre_outcome == 'all_full':
                logger.info('MemoryScrolls: 检查到目标区服/候选绘卷已全部 100%，自动关闭绘卷任务')
                if con.auto_close_exploration and hasattr(self.config.model, 'exploration'):
                    self.config.model.exploration.scheduler.enable = False
                self._finalize_and_restore(status='all_full')
                raise TaskEnd
            if pre_outcome == 'gate_fail':
                self._finalize_and_restore(status='gate_fail')
                raise TaskEnd
            if narrowed_scrolls:
                target_scrolls = narrowed_scrolls

        self._target_scrolls_override = target_scrolls
        try:
            self.goto_page(page_summon)
        except (GamePageUnknownError, GameStuckError, GameTooManyClickError) as exc:
            logger.warning(
                f'MemoryScrolls: 抢占后直接切召唤页受阻 ({type(exc).__name__}: {exc})，执行零重启计数安全重登后继续'
            )
            self._preempt_clean_restart()
            self.goto_page(page_summon)

        con = self.config.memory_scrolls.memory_scrolls_config
        # 进入绘卷主界面
        self.goto_memoryscrolls_main(con)
        # 返回主界面
        self.goto_page(page_main)
        raise TaskEnd

    def _preempt_clean_restart(self) -> None:
        """抢占进入未知深层子页面时，就地清洁重启到庭院且不消耗 3 次重启配额。"""
        from tasks.Restart.script_task import ScriptTask as RestartTask

        restart_task = RestartTask(config=self.config, device=self.device)
        restart_task.recover_app()
        try:
            self.set_next_run(task='Restart', success=True, finish=True, server=True)
        except Exception as exc:
            logger.warning(f'MemoryScrolls: 清洁重登后刷新 Restart 计划时间失败 ({exc})')

    def _get_fragment_points_map(self) -> dict[str, int]:
        cached = getattr(self, '_fragment_points_map', None)
        if cached is not None:
            return cached
        try:
            activity = current_activity()
            pts = dict(activity.fragment_points or DEFAULT_FRAGMENT_POINTS)
        except Exception as exc:
            logger.warning(f'MemoryScrolls: 获取碎片分值配置失败 ({exc})，使用默认 10/20/100')
            pts = dict(DEFAULT_FRAGMENT_POINTS)
        self._fragment_points_map = pts
        return pts

    def _load_rank_source_scrolls(self, con) -> list[dict] | None:
        cached = getattr(self, '_rank_source_scrolls', None)
        if cached is not None:
            return cached
        if getattr(self, '_rank_source_error', None) is not None:
            return None
        src_cfg = self._resolve_rank_source_config(con)
        sc_cfg = src_cfg.scroll_score.scroll_score_config
        try:
            activity = current_activity()
            response = query_for_task(
                src_cfg,
                source_serial=sc_cfg.source_serial,
                source_config=sc_cfg.source_config,
                target_server=sc_cfg.target_server,
                target_character=sc_cfg.target_character,
                activity=activity,
            )
            scrolls = list((response.get('result') or {}).get('scrolls') or [])
            self._rank_source_scrolls = scrolls
            return scrolls
        except Exception as exc:
            self._rank_source_error = exc
            explicit = str(getattr(con, 'rank_gate_source_config', '') or '').strip()
            triggered = str(getattr(con, 'triggered_source_config', '') or '').strip()
            hint = ''
            if not explicit and not triggered:
                hint = '；请先在「查分来源配置名」填写独立查分配置（如 绘卷分数读取），或通过 ScrollScore 联动触发'
            logger.warning(
                f'绘卷分数门槛：获取排行榜来源数据失败 ({type(exc).__name__}: {exc}){hint}'
            )
            return None

    def _load_self_memory_result(self) -> dict | None:
        cached = getattr(self, '_self_memory_result', None)
        if cached is not None:
            return cached
        try:
            activity = current_activity()
            sc_cfg = getattr(getattr(self.config, 'scroll_score', None), 'scroll_score_config', None)
            response = query_for_task(
                self.config,
                target_server=getattr(sc_cfg, 'target_server', '') if sc_cfg is not None else '',
                target_character=getattr(sc_cfg, 'target_character', '') if sc_cfg is not None else '',
                activity=activity,
            )
            result = response.get('result') or {}
            inventory = result.get('inventory')
            scrolls = result.get('scrolls') or []
            if (
                result.get('source') == 'game_memory'
                and isinstance(inventory, dict)
                and any(r.get('self_score') is not None for r in scrolls)
            ):
                self._self_memory_result = result
                return result
            logger.info('MemoryScrolls: 本机读取未命中当前在线内存缓存，回退至 OCR 识图读取')
        except Exception as exc:
            logger.info(f'MemoryScrolls: 本机内存快速读取不可用 ({type(exc).__name__}: {exc})，回退至 OCR 识图读取')
        return None

    def _evaluate_pre_navigation(
        self, con, target_scrolls: list[ScrollNumber]
    ) -> tuple[str, list[ScrollNumber] | None]:
        """进入游戏 UI 前预检查：全部满卷直接收尾，或用内存模式快判门槛。"""
        rank_scrolls = self._load_rank_source_scrolls(con)
        rank_by_idx = {int(r.get('scroll', 0)): r for r in (rank_scrolls or [])}
        target_indices = [SCROLL_INDEX_MAP[s] for s in target_scrolls]

        if rank_by_idx:
            all_server_full = len(rank_by_idx) >= 6 and all(
                float(r.get('percent', 0.0)) >= 100.0 for r in rank_by_idx.values()
            )
            all_checked_full = all(
                float((rank_by_idx.get(idx) or {}).get('percent', 0.0)) >= 100.0
                for idx in target_indices
                if idx in rank_by_idx
            ) and all(idx in rank_by_idx for idx in target_indices)
            if all_server_full or all_checked_full:
                return 'all_full', None

        if getattr(con, 'self_score_mode', ScrollSelfScoreMode.OCR) != ScrollSelfScoreMode.MEMORY:
            return 'proceed', None

        mem_result = self._load_self_memory_result()
        if mem_result is None or not rank_by_idx:
            return 'proceed', None

        inventory = mem_result.get('inventory') or {}
        pts_map = self._get_fragment_points_map()
        frag_pts = compute_fragment_points(inventory, pts_map)
        frag_total = int(inventory.get('small', 0)) + int(inventory.get('medium', 0)) + int(inventory.get('large', 0))
        if frag_total <= 0:
            logger.info('MemoryScrolls [内存模式]: 当前背包小/中/大碎片均为 0，跳过进图捐献')
            return 'gate_fail', None

        mem_by_idx = {int(r.get('scroll', 0)): r for r in (mem_result.get('scrolls') or [])}
        rank_m = max(1, min(100, int(getattr(con, 'rank_gate_rank', 20) or 20)))
        extra_n = max(0, int(getattr(con, 'rank_gate_min_score', 0) or 0))

        passed_indices: list[int] = []
        for idx in target_indices:
            rank_row = rank_by_idx.get(idx)
            mem_row = mem_by_idx.get(idx)
            if rank_row is not None and float(rank_row.get('percent', 0.0)) >= 100.0:
                continue
            rank_score = self._extract_rank_score(rank_row, rank_m) if rank_row is not None else None
            self_score = mem_row.get('self_score') if mem_row is not None else None
            if rank_score is None or self_score is None:
                # 缺榜单或个人分时保守进 UI 走 OCR 复核
                return 'proceed', None
            projected = float(self_score) + float(frag_pts)
            threshold = float(rank_score) + float(extra_n)
            passed = projected > threshold
            logger.info(
                f'绘卷门槛[内存]: 卷{idx} 个人{int(self_score):,} + 碎片{frag_pts:,}'
                f'(小{inventory.get("small", 0)}/中{inventory.get("medium", 0)}/大{inventory.get("large", 0)}) '
                f'= {int(projected):,} {">" if passed else "<="} 第{rank_m}名({int(rank_score):,}) + {extra_n:,} '
                f'-> {"通过" if passed else "不通过"}'
            )
            self._rank_gate_cache[(idx, rank_m, extra_n)] = passed
            if passed:
                passed_indices.append(idx)

        if not passed_indices:
            return 'gate_fail', None
        return 'proceed', [INDEX_SCROLL_MAP[idx] for idx in passed_indices]

    def _detect_ms_enter(self):
        if self.appear(self.I_MS_ENTER):
            return self.I_MS_ENTER
        if self.appear(self.I_MS_ENTER_LEGACY):
            return self.I_MS_ENTER_LEGACY
        ocr_text = self.O_MS_ENTER.ocr(self.device.image, log=False) or ''
        if '绘卷' in ocr_text:
            return self.O_MS_ENTER
        return None

    def _detect_double_scrolls_enter(self):
        if self.appear(self.I_MS_DOUBLE_SCROLLS_ENTER):
            return self.I_MS_DOUBLE_SCROLLS_ENTER
        ocr_text = self.O_MS_DOUBLE_SCROLLS_ENTER.ocr(self.device.image, log=False) or ''
        if '前往绘卷' in ocr_text:
            return self.O_MS_DOUBLE_SCROLLS_ENTER
        return None

    def goto_memoryscrolls_main(self, con):
        # 循环寻找&点击绘卷入口（新版高清模板 + 旧亮底模板 + OCR 三重兜底）
        enter_timer = Timer(30).start()
        while 1:
            if enter_timer.reached():
                logger.error('Failed to enter Memory Scrolls main page')
                self._clear_preempt_flags()
                self.set_next_run(task='MemoryScrolls', success=False)
                raise TaskEnd
            self.screenshot()
            # 首次进入当期绘卷会弹开篇剧情对话，先点掉再判断是否抵达干净主界面
            skip_text = self.O_MS_STORY_SKIP.ocr(self.device.image, log=False) or ''
            if '跳过' in skip_text:
                logger.info('Memory Scrolls story dialog detected, clicking skip')
                self.click(self.O_MS_STORY_SKIP, interval=1.2)
                continue
            if self.appear(GlobalGameAssets.I_UI_BACK_RED):
                self.click(GlobalGameAssets.I_UI_BACK_RED, interval=1)
                continue
            if self.appear(self.I_MS_MAIN) and self.appear(self.I_MS_FRAGMENT_S):
                logger.info('Entered Memory Scrolls main page')
                break
            # 右上角绘卷铃铛
            enter_target = self._detect_ms_enter()
            if enter_target is not None:
                self.click(enter_target, interval=1)
                continue
            # 周年庆等时期会先弹出双绘卷选择页（在召唤页入口已消失后检查，避免平时增加多余 OCR）
            double_target = self._detect_double_scrolls_enter()
            if double_target is not None:
                logger.info('Using Double Memory Scrolls')
                if con.double_scrolls == con.double_scrolls.ONE:
                    logger.info('Choose Double Memory Scrolls One')
                else:
                    logger.info('Choose Double Memory Scrolls Two')
                    self.click(self.C_MS_DOUBLE_SCROLLS_2, interval=1)
                    sleep(0.6)
                self.click(double_target, interval=1)
                continue
        # 如果每天只刷小绘卷50，则先检测小绘卷数量
        if self.config.memory_scrolls.memory_scrolls_finish.auto_finish_exploration:
            self.ui_click(self.I_MS_FRAGMENT_S, self.I_MS_FRAGMENT_S_VERIFICATION, interval=1.5)
            self.screenshot()  # 再次截图刷新图像帧
            if self.appear(self.I_MS_FRAGMENT_S_50):
                logger.info('Small Memory Scrolls fragments reached 50, planning tomorrow exploration')
                # 安排下次探索
                self.custom_next_run(
                    task='Exploration',
                    custom_time=self.config.memory_scrolls.memory_scrolls_finish.next_exploration_time,
                    time_delta=1,
                )
                self._exploration_rescheduled_tomorrow = True
            else:
                logger.warning('Small Memory Scrolls fragments not reached 50, task failed')
                # 先返回绘卷主界面
                self.ui_click_until_disappear(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1.5)
                # 再返回庭院主界面
                self.goto_page(page_main)
                self._clear_preempt_flags()
                self.set_next_run(task='MemoryScrolls', success=False)
                raise TaskEnd
            self.ui_click_until_smt_disappear(
                self.I_MS_FRAGMENT_S,
                stop=self.I_MS_FRAGMENT_S_VERIFICATION,
                interval=1.5,
            )
        # 进入指定分卷
        self.goto_scroll(con)
        # 返回召唤界面
        self.ui_click_until_disappear(GlobalGameAssets.I_UI_BACK_YELLOW, interval=1)
        logger.info('Return to Summon page')

    def goto_scroll(self, con):
        """
        按顺位进入勾选分卷，若分卷已满 100% 或未满足积分门槛则跳过继续，
        一旦某一分卷达标并完成捐献即结束本轮；若全都不达标或全卷 100%，自动关闭绘卷并恢复原任务。
        :param con: MemoryScrollsConfig
        """
        click_map = {
            ScrollNumber.ONE: self.C_MS_SCROLL_1,
            ScrollNumber.TWO: self.C_MS_SCROLL_2,
            ScrollNumber.THREE: self.C_MS_SCROLL_3,
            ScrollNumber.FOUR: self.C_MS_SCROLL_4,
            ScrollNumber.FIVE: self.C_MS_SCROLL_5,
            ScrollNumber.SIX: self.C_MS_SCROLL_6,
        }
        target_scrolls = getattr(self, '_target_scrolls_override', None) or self._get_target_scrolls(con)
        if not target_scrolls:
            logger.warning('MemoryScrolls: 未选择任何分卷，结束任务并关闭')
            self._finalize_and_restore(status='no_scrolls')
            return

        rank_scrolls = self._load_rank_source_scrolls(con) if getattr(con, 'rank_gate_enable', False) else None
        rank_by_idx = {int(r.get('scroll', 0)): r for r in (rank_scrolls or [])}

        donated_done = False
        saw_timeout = False
        saw_uncompleted = False
        saw_gate_fail = False
        saw_completed = False
        checked_indices = [SCROLL_INDEX_MAP[s] for s in target_scrolls]
        completed_indices: set[int] = set()

        for pos, scroll_enum in enumerate(target_scrolls):
            scroll_idx = SCROLL_INDEX_MAP[scroll_enum]
            target_click = click_map.get(scroll_enum)
            if target_click is None:
                continue

            # 若来源查分已知该卷 100%，免进页面直接标记已满
            known_row = rank_by_idx.get(scroll_idx)
            if known_row is not None and float(known_row.get('percent', 0.0)) >= 100.0:
                saw_completed = True
                completed_indices.add(scroll_idx)
                logger.info(f'Scroll {scroll_enum.value} 来源查分已满 100%，跳过')
                continue

            while 1:
                self.screenshot()
                if self.appear(GlobalGameAssets.I_UI_BACK_RED):
                    logger.info(f'Entered Memory Scrolls contribution page ({scroll_enum.value})')
                    sleep(0.5)
                    self.screenshot()
                    break
                self.click(target_click, interval=1)

            page_pct = self._read_scroll_progress_percent()
            self._handle_scroll_notification(con, scroll_enum, scroll_idx, page_pct)

            is_completed = (page_pct is not None and page_pct >= 100.0) or (
                not self.appear(self.I_MS_CONTRIBUTE) and self.appear(self.I_MS_COMPLETE)
            )
            has_next = pos < len(target_scrolls) - 1

            if is_completed:
                saw_completed = True
                completed_indices.add(scroll_idx)
                logger.info(f'Scroll {scroll_enum.name} is already completed')
            else:
                saw_uncompleted = True
                if con.auto_contribute_memoryscrolls:
                    if getattr(con, 'rank_gate_enable', False) and not self._passes_rank_gate(con, scroll_idx):
                        saw_gate_fail = True
                        logger.info(f'Scroll {scroll_enum.value} 未达积分门槛' + ('，尝试下一候选分卷' if has_next else ''))
                    else:
                        logger.info(f'Contributing Memory Scrolls for scroll {scroll_enum.value}')
                        contrib_status = self.contribute_memoryscrolls()
                        if contrib_status == 'timeout':
                            saw_timeout = True
                            logger.warning(f'Scroll {scroll_enum.value} 捐献超时未正常结算，本次不视为完成捐献')
                        else:
                            if contrib_status == 'scroll_full':
                                completed_indices.add(scroll_idx)
                                saw_completed = True
                                logger.info(f'Scroll {scroll_enum.value} 捐献途中已满 100%，按规则结束本轮不再顺延')
                            donated_done = True

            # 返回绘卷主界面（先清可能延迟弹出的奖励/欧皇弹窗，防满卷或遮挡时卡死）
            self._close_scroll_contribution_page()
            logger.info('Closed Memory Scrolls contribution page')

            if donated_done or saw_timeout or (not con.auto_contribute_memoryscrolls and not is_completed):
                break

        all_server_full = bool(rank_by_idx) and len(rank_by_idx) >= 6 and all(
            float(r.get('percent', 0.0)) >= 100.0 for r in rank_by_idx.values()
        )
        all_checked_full = bool(checked_indices) and all(idx in completed_indices for idx in checked_indices)

        if saw_timeout:
            self._finalize_and_restore(status='timeout')
        elif all_server_full or (saw_completed and not saw_uncompleted and not saw_gate_fail and all_checked_full):
            if con.auto_close_exploration and hasattr(self.config.model, 'exploration'):
                logger.info('Auto close exploration task after Memory Scrolls completion')
                self.config.model.exploration.scheduler.enable = False
            self._finalize_and_restore(status='all_full')
        elif donated_done or (not con.auto_contribute_memoryscrolls and saw_uncompleted):
            self._finalize_and_restore(status='donated')
        elif saw_gate_fail:
            self._finalize_and_restore(status='gate_fail')
        elif saw_completed:
            if con.auto_close_exploration and hasattr(self.config.model, 'exploration'):
                logger.info('Auto close exploration task after Memory Scrolls completion')
                self.config.model.exploration.scheduler.enable = False
            self._finalize_and_restore(status='all_full')
        else:
            self._finalize_and_restore(status='donated')

    def _close_scroll_contribution_page(self) -> None:
        """安全退出分卷捐献页（限 15 秒，退出前优先清理延迟弹出的奖励/欧皇弹窗防卡死）。"""
        close_timer = Timer(15).start()
        while not close_timer.reached():
            self.screenshot()
            if self._handle_contribute_popups():
                sleep(0.4)
                continue
            if self.appear(self.I_MS_MAIN) and not self.appear(GlobalGameAssets.I_UI_BACK_RED):
                return
            if not self.appear(GlobalGameAssets.I_UI_BACK_RED):
                return
            self.click(GlobalGameAssets.I_UI_BACK_RED, interval=1)
        logger.warning('MemoryScrolls: 退出分卷捐献页超时，退回上层页面流程')

    def _read_page_fragments_and_self_score(self) -> tuple[dict[str, int], int | None]:
        """在分卷捐献页读取右上角小/中/大碎片数量及右下角当前个人累计积分。"""
        image = self.device.image
        counts: dict[str, int] = {}
        for size, zero_rule, ocr_rule in (
            ('small', self.I_MS_ZERO_S, self.O_MS_FRAG_S),
            ('medium', self.I_MS_ZERO_M, self.O_MS_FRAG_M),
            ('large', self.I_MS_ZERO_L, self.O_MS_FRAG_L),
        ):
            if self.appear(zero_rule):
                counts[size] = 0
                continue
            parsed = parse_ocr_digits(ocr_rule.ocr(image, log=False) or '')
            counts[size] = parsed if parsed is not None else 0

        self_score = parse_ocr_digits(self.O_MS_SELF_SCORE.ocr(image, log=False) or '')
        return counts, self_score

    def _clear_preempt_flags(self) -> None:
        model = getattr(self.config, 'model', None)
        ms = getattr(model, 'memory_scrolls', None) if model is not None else None
        ms_cfg = getattr(ms, 'memory_scrolls_config', None) if ms is not None else None
        if ms_cfg is not None:
            ms_cfg.preempt_pending = False
            ms_cfg.preempted_task = ''
            ms_cfg.resume_exploration_once = False
            self._save_config()

    def _restore_preempted_task(self, disable_ms: bool) -> None:
        model = getattr(self.config, 'model', None)
        ms = getattr(model, 'memory_scrolls', None) if model is not None else None
        ms_sched = getattr(ms, 'scheduler', None) if ms is not None else None
        ms_cfg = getattr(ms, 'memory_scrolls_config', None) if ms is not None else None
        if ms is None or ms_sched is None or ms_cfg is None:
            return

        now_dt = datetime.now().replace(microsecond=0)
        if disable_ms:
            ms_sched.enable = False

        preempted_cmd = str(getattr(ms_cfg, 'preempted_task', '') or '').strip()
        resumed_exp = bool(getattr(ms_cfg, 'resume_exploration_once', False))
        ms_cfg.preempt_pending = False
        ms_cfg.preempted_task = ''
        ms_cfg.resume_exploration_once = False

        if preempted_cmd and preempted_cmd not in ('MemoryScrolls', 'Restart'):
            attr_name = convert_to_underscore(preempted_cmd)
            target_obj = getattr(model, attr_name, None)
            target_sched = getattr(target_obj, 'scheduler', None) if target_obj is not None else None
            skip_exp = preempted_cmd == 'Exploration' and getattr(self, '_exploration_rescheduled_tomorrow', False)
            if target_sched is not None and target_sched.enable and not skip_exp:
                if target_sched.next_run > now_dt:
                    target_sched.next_run = now_dt
                logger.info(f'MemoryScrolls: 恢复被抢占任务 `{preempted_cmd}` 调度状态')

        if resumed_exp and preempted_cmd != 'Exploration':
            exp = getattr(model, 'exploration', None)
            exp_sched = getattr(exp, 'scheduler', None) if exp is not None else None
            if (
                exp_sched is not None
                and exp_sched.enable
                and not getattr(self, '_exploration_rescheduled_tomorrow', False)
                and exp_sched.next_run <= now_dt + timedelta(minutes=5)
            ):
                exp_sched.next_run = now_dt
                logger.info('MemoryScrolls: 恢复探索让路状态，Exploration 立即恢复调度')

        self._save_config()

    def _finalize_and_restore(self, *, status: str) -> None:
        """统一处理结束排期（关任务/推迟下次）与恢复被抢占的原任务（注意避免 set_next_run 内 reload 覆盖）。"""
        con = self.config.memory_scrolls.memory_scrolls_config
        now_dt = datetime.now().replace(microsecond=0)
        if status == 'donated':
            self.set_next_run(task='MemoryScrolls', success=True)
            self._restore_preempted_task(disable_ms=False)
            return
        if status in ('all_full', 'no_scrolls'):
            self.set_next_run(task='MemoryScrolls', success=False)
            self._restore_preempted_task(disable_ms=True)
            return
        if status == 'timeout':
            self.set_next_run(task='MemoryScrolls', success=False)
            self._restore_preempted_task(disable_ms=False)
            return
        if status == 'gate_fail':
            auto_close = bool(getattr(con, 'auto_close_on_gate_fail', True))
            if auto_close:
                logger.info('MemoryScrolls: 所有勾选分卷均未超过第m名+n分门槛，关闭绘卷任务等待下次推送再开启')
                self._restore_preempted_task(disable_ms=True)
            else:
                self.set_next_run(
                    task='MemoryScrolls',
                    server=False,
                    target=now_dt + timedelta(minutes=10),
                )
                self._restore_preempted_task(disable_ms=False)
            return
        self.set_next_run(task='MemoryScrolls', success=True)
        self._restore_preempted_task(disable_ms=False)

    def _save_config(self) -> None:
        save_fn = getattr(self.config, 'save', None)
        if callable(save_fn):
            save_fn()

    def _resolve_rank_source_config(self, con):
        explicit = str(getattr(con, 'rank_gate_source_config', '') or '').strip()
        triggered = str(getattr(con, 'triggered_source_config', '') or '').strip()
        self_name = getattr(self.config, 'config_name', '')
        for candidate in (explicit, triggered):
            if not candidate or candidate == self_name:
                continue
            try:
                validated = ConfigManager.validate_config_name(candidate, allow_template=False)
                if ConfigManager.config_path(validated).exists():
                    return Config(validated)
                logger.warning(f'绘卷门槛查分来源配置 [{validated}] 不存在，回退当前配置')
            except Exception as exc:
                logger.warning(f'绘卷门槛查分来源配置 [{candidate}] 加载失败 ({exc})，回退当前配置')
        return self.config

    @staticmethod
    def _extract_rank_score(row: dict, rank_n: int) -> float | None:
        rankings = row.get('rankings') or []
        if isinstance(rankings, list) and rankings:
            for entry in rankings:
                if isinstance(entry, dict) and entry.get('rank') == rank_n and entry.get('score') is not None:
                    return float(entry['score'])
            if 1 <= rank_n <= len(rankings) and isinstance(rankings[rank_n - 1], dict):
                val = rankings[rank_n - 1].get('score')
                if val is not None:
                    return float(val)
        if rank_n == 20 and row.get('rank_20_score') is not None:
            return float(row['rank_20_score'])
        if rank_n == 100 and row.get('rank_100_score') is not None:
            return float(row['rank_100_score'])
        return None

    def _passes_rank_gate(self, con, scroll_idx: int) -> bool:
        rank_m = max(1, min(100, int(getattr(con, 'rank_gate_rank', 20) or 20)))
        extra_n = max(0, int(getattr(con, 'rank_gate_min_score', 0) or 0))
        cache_key = (scroll_idx, rank_m, extra_n)
        if cache_key in getattr(self, '_rank_gate_cache', {}):
            return self._rank_gate_cache[cache_key]

        scrolls = self._load_rank_source_scrolls(con)
        if scrolls is None:
            logger.warning(f'绘卷分数门槛：卷{scroll_idx} 查分数据不可用，安全跳过捐献')
            self._rank_gate_cache[cache_key] = False
            return False

        row = next((r for r in scrolls if int(r.get('scroll', 0)) == scroll_idx), None)
        rank_score = self._extract_rank_score(row, rank_m) if row is not None else None
        if rank_score is None:
            logger.warning(f'绘卷分数门槛：卷{scroll_idx} 暂未取得第 {rank_m} 名榜单分数，安全跳过捐献')
            self._rank_gate_cache[cache_key] = False
            return False

        counts, self_score = self._read_page_fragments_and_self_score()
        frag_total = counts.get('small', 0) + counts.get('medium', 0) + counts.get('large', 0)
        if frag_total <= 0:
            logger.info(f'绘卷门槛[OCR]：卷{scroll_idx} 当前背包无可用碎片（0/0/0），跳过捐献')
            self._rank_gate_cache[cache_key] = False
            return False

        if self_score is None:
            logger.warning(f'绘卷门槛[OCR]：卷{scroll_idx} 右下角个人累计积分识别失败，安全跳过捐献')
            self._rank_gate_cache[cache_key] = False
            return False

        pts_map = self._get_fragment_points_map()
        frag_pts = compute_fragment_points(counts, pts_map)
        projected = float(self_score) + float(frag_pts)
        threshold = float(rank_score) + float(extra_n)
        passed = projected > threshold
        cmp_text = '>' if passed else '<='
        action_text = '允许捐献' if passed else '未达门槛，跳过捐献'
        logger.info(
            f'绘卷门槛[OCR]：卷{scroll_idx} 个人{self_score:,} + 碎片{frag_pts:,}'
            f'(小{counts["small"]}/中{counts["medium"]}/大{counts["large"]}) = {int(projected):,} '
            f'{cmp_text} 第{rank_m}名({int(rank_score):,}) + {extra_n:,}({int(threshold):,})，{action_text}'
        )
        self._rank_gate_cache[cache_key] = passed
        return passed

    def _read_scroll_progress_percent(self) -> float | None:
        raw = self.O_MS_PROGRESS_PCT.ocr(self.device.image, log=False) or ''
        match = re.search(r'(\d+(?:\.\d+)?)', str(raw))
        if not match:
            return None
        try:
            pct = float(match.group(1))
        except ValueError:
            return None
        return pct if 0.0 <= pct <= 100.0 else None

    def _is_scroll_at_95(self, page_pct: float | None) -> bool:
        if page_pct is not None:
            return page_pct >= 95.0
        # 修复历史逻辑反转：I_MS_COMPLETE_95 匹配“已填满 95% 刻度”的红橙色进度条，appear() 为真才是达到 95%
        return bool(self.appear(self.I_MS_COMPLETE_95))

    def _handle_scroll_notification(self, con, scroll_enum: ScrollNumber, scroll_idx: int, page_pct: float | None) -> None:
        if page_pct is not None:
            logger.info(f'Memory Scrolls {scroll_enum.value} current progress: {page_pct:.2f}%')
        if not con.notification_95:
            return

        if not self._is_scroll_at_95(page_pct):
            logger.info(
                f'Memory Scrolls {scroll_enum.value} has not reached 95%, skip notification'
            )
            return

        mode = getattr(con, 'notify_mode', ScrollNotifyMode.SCROLL_SCORE)
        if mode == ScrollNotifyMode.SCROLL_SCORE:
            self._notify_via_scroll_score(scroll_enum, scroll_idx, page_pct)
            return
        self._notify_via_page_95(scroll_enum, scroll_idx, page_pct)

    def _notify_via_scroll_score(self, scroll_enum: ScrollNumber, scroll_idx: int, page_pct: float | None) -> None:
        sc_cfg = self.config.scroll_score.scroll_score_config
        try:
            activity = current_activity()
            issue = activity.issue
        except Exception as exc:
            logger.warning(f'ScrollScore 公开期次读取失败 ({type(exc).__name__}: {exc})，退回页面 95% 通知')
            self._notify_via_page_95(scroll_enum, scroll_idx, page_pct)
            return

        state = load_notified_state(sc_cfg.notified_state, issue)
        try:
            response = query_for_task(
                self.config,
                source_serial=sc_cfg.source_serial,
                source_config=sc_cfg.source_config,
                target_server=sc_cfg.target_server,
                target_character=sc_cfg.target_character,
                activity=activity,
            )
        except ScrollError as exc:
            logger.info(f'ScrollScore 精确查分不可用 ({exc.code}: {exc.message})，使用页面 95% 兼容通知')
            self._notify_page_with_issue_dedup(sc_cfg, issue, scroll_idx, scroll_enum, page_pct, state)
            return
        except Exception as exc:
            logger.warning(f'ScrollScore 兼容查询异常 ({type(exc).__name__}: {exc})，退回页面 95% 兼容通知')
            self._notify_page_with_issue_dedup(sc_cfg, issue, scroll_idx, scroll_enum, page_pct, state)
            return

        result = response['result']
        identity = result.get('identity') or {}
        server_id = str(identity.get('server_id') or '')
        server_name = str(identity.get('server_name') or server_id)
        role_name = str(identity.get('name') or '')
        queried_at = str(result.get('queried_at') or '')
        scrolls = sorted(result.get('scrolls') or [], key=lambda row: int(row.get('scroll', 0)))
        row = next((r for r in scrolls if int(r.get('scroll', 0)) == scroll_idx), None)
        if row is None:
            self._notify_page_with_issue_dedup(sc_cfg, issue, scroll_idx, scroll_enum, page_pct, state)
            return

        sc_target = float(getattr(sc_cfg, f'scroll_{scroll_idx}_target', 0.0) or 0.0)
        notify_target = sc_target if sc_target > 0.0 else 95.0
        pct = float(row.get('percent', 0.0))
        if pct < notify_target:
            logger.info(
                f'ScrollScore 实测卷{scroll_idx} 当前 {pct:.2f}% 低于阈值 {notify_target:g}%，跳过通知'
            )
            return
        if is_scroll_notified(state, issue, server_id, scroll_idx, notify_target):
            logger.info(f'ScrollScore 第 {issue} 期 [{server_name}] 卷{scroll_idx} 已推送过，跳过重复通知')
            return

        source_label = '离线直连' if result.get('source') == 'independent' else '游戏内存'
        r20 = format_rank_score(row.get('rank_20_score'))
        r100 = format_rank_score(row.get('rank_100_score'))
        lines = [
            f'[{server_name}] 第 {issue} 期绘卷进度达标（{source_label} · {queried_at}，角色：{role_name}）',
            '',
            '本次达标：',
            f'- 卷{scroll_idx}：{pct:.2f}%（目标 {notify_target:g}%） | 前20线：{r20} | 前100线：{r100}',
            '',
            '全部绘卷总览：',
        ]
        for item in scrolls:
            idx = int(item.get('scroll', 0))
            item_pct = float(item.get('percent', 0.0))
            lines.append(
                f'- 卷{idx}：{item_pct:.2f}% | 前20线：{format_rank_score(item.get("rank_20_score"))} '
                f'| 前100线：{format_rank_score(item.get("rank_100_score"))}'
            )
        title = f'绘卷进度达标：{server_name} 卷{scroll_idx}'
        if self.config.notifier.push(title=title, content='\n'.join(lines)):
            key = f'{issue}:{server_id}:{scroll_idx}'
            state[key] = {
                'target': notify_target,
                'percent': pct,
                'at': queried_at,
            }
            sc_cfg.notified_state = json.dumps(state, ensure_ascii=False)
            self.config.save()

    def _notify_page_with_issue_dedup(self, sc_cfg, issue: int, scroll_idx: int, scroll_enum: ScrollNumber, page_pct: float | None, state: dict):
        if is_scroll_notified(state, issue, 'page', scroll_idx, 95.0):
            logger.info(f'第 {issue} 期 {scroll_enum.value} 页面 95% 通知已推送过，跳过重复通知')
            return
        title, content = self._build_page_95_message(scroll_enum, page_pct)
        if self.config.notifier.push(title=title, content=content):
            state[f'{issue}:page:{scroll_idx}'] = {
                'target': 95.0,
                'percent': page_pct if page_pct is not None else 95.0,
                'at': datetime.now().replace(microsecond=0).isoformat(),
            }
            sc_cfg.notified_state = json.dumps(state, ensure_ascii=False)
            self.config.save()

    def _notify_via_page_95(self, scroll_enum: ScrollNumber, scroll_idx: int, page_pct: float | None) -> None:
        sc_cfg = self.config.scroll_score.scroll_score_config
        today = datetime.now().date().isoformat()
        try:
            raw_state = json.loads(sc_cfg.notified_state or '{}')
            if not isinstance(raw_state, dict):
                raw_state = {}
        except (ValueError, TypeError):
            raw_state = {}
        dedup_key = f'page95:{scroll_idx}'
        if isinstance(raw_state.get(dedup_key), dict) and raw_state[dedup_key].get('date') == today:
            logger.info(f'今日 {scroll_enum.value} 页面 95% 通知已发送过，跳过重复推送')
            return
        title, content = self._build_page_95_message(scroll_enum, page_pct)
        if self.config.notifier.push(title=title, content=content):
            raw_state[dedup_key] = {
                'date': today,
                'percent': page_pct if page_pct is not None else 95.0,
            }
            sc_cfg.notified_state = json.dumps(raw_state, ensure_ascii=False)
            self.config.save()

    def _build_page_95_message(self, scroll_enum: ScrollNumber, page_pct: float | None) -> tuple[str, str]:
        if page_pct is not None:
            if page_pct >= 100.0:
                return (
                    f'追忆绘卷 {scroll_enum.value} 已满 100%',
                    f'{scroll_enum.value} 当前进度已达 {page_pct:.2f}%（已满卷）。',
                )
            return (
                f'追忆绘卷 {scroll_enum.value} 进度达 {page_pct:.2f}%',
                f'{scroll_enum.value} 当前进度已达 {page_pct:.2f}%（>=95%），请立即空降。',
            )
        if self.appear(self.I_MS_COMPLETE):
            return (
                f'追忆绘卷 {scroll_enum.value} 已满 100%',
                f'{scroll_enum.value} 已检测到满卷（100%）。',
            )
        return (
            f'追忆绘卷 {scroll_enum.value} 进度95%',
            f'{scroll_enum.value} 进度条已达95%刻度，请立即空降。',
        )

    def _is_contribute_reward_popup(self) -> bool:
        if self.appear(self.I_MS_CONTRIBUTED):
            return True
        text = self.O_MS_CONTRIBUTED.ocr(self.device.image, log=False) or ''
        return '贡献奖励' in text

    def _get_inner_popup_red_rules(self) -> tuple[RuleImage, RuleImage]:
        """仅扫描居中弹窗内侧区域 (x=720..1140)，物理隔离绘卷页自身右上角退出键 (1213, 97)。"""
        rules = getattr(self, '_inner_popup_red_rules', None)
        if rules is None:
            inner_roi = (720, 40, 420, 260)
            rules = (
                RuleImage(
                    roi_front=(992, 92, 34, 38),
                    roi_back=inner_roi,
                    method=GlobalGameAssets.I_UI_BACK_RED.method,
                    threshold=0.8,
                    file=GlobalGameAssets.I_UI_BACK_RED.file,
                ),
                RuleImage(
                    roi_front=(989, 109, 34, 38),
                    roi_back=inner_roi,
                    method=RestartAssets.I_LOGIN_RED_CLOSE.method,
                    threshold=0.8,
                    file=RestartAssets.I_LOGIN_RED_CLOSE.file,
                ),
            )
            self._inner_popup_red_rules = rules
        return rules

    def _handle_contribute_popups(self) -> bool:
        """仅处理图1「贡献奖励」与图2「欧皇降临」两类弹窗；内侧红叉严格限定 x<=1140，防止误点右上角关掉捐献页。"""
        if self._is_contribute_reward_popup():
            self.click(self.C_MS_CONTRIBUTED, interval=1)
            return True

        lucky_text = str(self.O_MS_LUCKY_POPUP.ocr(self.device.image, log=False) or '').replace(' ', '')
        if '欧皇降临' in lucky_text or '更多数据' in lucky_text:
            for red_rule in self._get_inner_popup_red_rules():
                if self.appear_then_click(red_rule, interval=1.2):
                    logger.info('Memory Scrolls: closed lucky popup via inner red close button')
                    return True
            logger.info('Memory Scrolls: lucky popup detected, dismissing via bottom area')
            self.click(self.C_MS_CONTRIBUTED, interval=1)
            return True
        return False

    def contribute_memoryscrolls(self) -> str:
        """
        捐献碎片（使用右侧上限点击拉满，处理贡献奖励/欧皇降临弹窗与中途满卷）
        :return: 'zero' | 'scroll_full' | 'timeout'
        """
        total_timer = Timer(120).start()
        while 1:
            if total_timer.reached():
                logger.warning('Memory Scrolls contribution timed out after 120s, aborting loop safely')
                return 'timeout'
            self.screenshot()
            if self._handle_contribute_popups():
                sleep(0.5)
                continue
            if self.appear(self.I_MS_COMPLETE) and not self.appear(self.I_MS_CONTRIBUTE):
                logger.info('Memory Scrolls reached 100% during contribution')
                return 'scroll_full'
            zero_s = self.appear(self.I_MS_ZERO_S)
            zero_m = self.appear(self.I_MS_ZERO_M)
            zero_l = self.appear(self.I_MS_ZERO_L)
            if zero_s and zero_m and zero_l:
                logger.info('Memory Scrolls contribution is already completed')
                return 'zero'
            if not zero_s:
                self.click(self.C_MS_MAX_S, interval=0.5)
            if not zero_m:
                self.click(self.C_MS_MAX_M, interval=0.5)
            if not zero_l:
                self.click(self.C_MS_MAX_L, interval=0.5)
            if self.appear_then_click(self.I_MS_CONTRIBUTE, interval=3):
                logger.info('Contributed Memory Scrolls')
                # 等待捐献动画与「贡献奖励」或「欧皇降临」弹窗出现并关闭
                wait_timer = Timer(5).start()
                while not wait_timer.reached():
                    self.screenshot()
                    if self._handle_contribute_popups():
                        sleep(0.5)
                        break
                    if self.appear(self.I_MS_COMPLETE) and not self.appear(self.I_MS_CONTRIBUTE):
                        sleep(0.4)
                        self.screenshot()
                        self._handle_contribute_popups()
                        break
