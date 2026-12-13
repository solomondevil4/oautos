# This Python file uses the following encoding: utf-8
from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass
from time import sleep

import cv2
import numpy as np

from module.atom.click import RuleClick
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.atom.swipe import RuleSwipe
from module.base.timer import Timer
from module.logger import logger
from tasks.Component.QuickLoadout.assets import QuickLoadoutAssets
from tasks.Component.QuickLoadout.config import (
    NamedQuickLoadoutConfig,
    QuickLoadoutConfig,
    QuickLoadoutMode,
)
from tasks.Component.SwitchSoul.assets import SwitchSoulAssets
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.base_task import BaseTask


class QuickLoadoutOcr(RuleOcr):
    """适配快捷配置面板的棕色/橙色文字。"""

    def pre_process(self, image):
        return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)


# 标注帧里「上阵」按钮的位置；导入时快照，运行期匹配会改写 roi_front
QL_UP_TEAM_ROI: tuple[int, int, int, int] = tuple(QuickLoadoutAssets.I_QL_UP_TEAM.roi_front)

# 各任务出战锚点在自己标注帧里的位置；首次用到时快照，之后匹配改写不影响基准
FIGHT_ANCHOR_BASES: dict[str, tuple[int, int, int, int]] = {}


@dataclass(frozen=True)
class QuickLoadoutLayout:
    """面板在当前帧的位移，以及按位移生成的规则。"""

    offset: tuple[int, int]
    group_crop: tuple[int, int, int, int]
    preset_crop: tuple[int, int, int, int]
    group_ocr: RuleOcr | None
    preset_ocr: RuleOcr | None
    preset_numbers: tuple[RuleOcr, ...]
    group_swipe_to_top: RuleSwipe
    group_swipe_down: RuleSwipe
    preset_swipe_down: RuleSwipe


class QuickLoadout(BaseTask, SwitchSoulAssets):
    """战斗界面内的一键配置组件。

    面板内的点击点、OCR 区域和滑动范围全部来自 `ql/` 素材；
    运行时按「按钮实际位置 - 标注位置」的位移整体平移。
    """

    PANEL_OPEN_TIMEOUT = 8
    PANEL_CLOSE_TIMEOUT = 5
    CONFIRM_TIMEOUT = 1.5
    MAX_GROUP_SWIPES = 10
    MAX_PRESET_SWIPES = 15
    STAGE_NAME_MATCH_THRESHOLD = 0.75
    SWITCH_SOUL_SEARCH_PAD = 5
    # 点预设行前等一下: group 点击后的复位动画/滚动惯性没停稳时点下去会差一行
    PRESET_CLICK_SETTLE = 0.5

    @staticmethod
    def _numbered_assets(prefix: str) -> list:
        """按编号连续收集素材，如 C_QL_TEAM_1..4。"""
        assets = []
        while True:
            asset = getattr(QuickLoadoutAssets, f'{prefix}{len(assets) + 1}', None)
            if asset is None:
                return assets
            assets.append(asset)

    @staticmethod
    def _shift(roi, offset) -> tuple[int, int, int, int]:
        """把标注帧里的 ROI 平移到当前帧。"""
        return roi[0] + offset[0], roi[1] + offset[1], roi[2], roi[3]

    def _shift_click(self, asset: RuleClick, layout: QuickLoadoutLayout):
        """点击素材的当前矩形。"""
        return self._shift(asset.roi_front, layout.offset)

    def _shift_ocr(self, asset: RuleOcr, offset) -> RuleOcr:
        """OCR 素材的当前规则。"""
        return QuickLoadoutOcr(
            name=asset.name,
            mode=asset.mode,
            method=asset.method,
            roi=self._shift(asset.roi, offset),
            area=self._shift(asset.area, offset),
            keyword=asset.keyword,
        )

    def _shift_image(self, asset: RuleImage, offset) -> RuleImage:
        """图片素材的当前规则，搜索区带小余量。"""
        roi = self._shift(asset.roi_front, offset)
        pad = self.SWITCH_SOUL_SEARCH_PAD
        return RuleImage(
            roi_front=roi,
            roi_back=(roi[0] - pad, roi[1] - pad, roi[2] + 2 * pad, roi[3] + 2 * pad),
            method=asset.method,
            threshold=asset.threshold,
            file=asset.file,
        )

    def _shift_swipe(
        self, asset: RuleSwipe, offset, name: str, reverse: bool = False
    ) -> RuleSwipe:
        """滑动素材的当前规则；reverse 得到反向滑动。"""
        front = self._shift(asset.roi_front, offset)
        back = self._shift(asset.roi_back, offset)
        if reverse:
            front, back = back, front
        return RuleSwipe(roi_front=front, roi_back=back, mode=asset.mode, name=name)

    def _click_roi(self, roi, control_name: str) -> None:
        """点击 ROI 中心。"""
        self.device.click(
            roi[0] + roi[2] // 2, roi[1] + roi[3] // 2, control_name=control_name
        )

    def _team_roi(self, layout: QuickLoadoutLayout, slot: int):
        """第 slot 个预设行的点击区。"""
        asset = getattr(QuickLoadoutAssets, f'C_QL_TEAM_{slot}', None)
        return None if asset is None else self._shift_click(asset, layout)

    def _team_center_y(self, layout: QuickLoadoutLayout, slot: int):
        """第 slot 个预设行的中心 y。"""
        roi = self._team_roi(layout, slot)
        return None if roi is None else roi[1] + roi[3] // 2

    def _team_slot_of_y(self, layout: QuickLoadoutLayout, y: int):
        """按行中心 y 找最近的预设槽位。"""
        best = None
        for slot in range(1, len(self._numbered_assets('C_QL_TEAM_')) + 1):
            center = self._team_center_y(layout, slot)
            if center is None:
                continue
            distance = abs(center - y)
            if best is None or distance < best[0]:
                best = (distance, slot)
        return best[1] if best else None

    def _build_layout(self, offset) -> QuickLoadoutLayout | None:
        """按素材和当前位移生成面板规则；列表素材缺失时返回 None。

        名单类 OCR 是可选的：只按编号选组选预设时不需要它们。
        """
        group_click = getattr(QuickLoadoutAssets, 'C_QL_GROUP_1', None)
        team_click = getattr(QuickLoadoutAssets, 'C_QL_TEAM_1', None)
        if group_click is None or team_click is None:
            logger.warning('Quick loadout list assets missing: C_QL_GROUP_1 / C_QL_TEAM_1')
            return None
        group_ocr = getattr(QuickLoadoutAssets, 'O_QL_GROUP_NAME', None)
        preset_ocr = getattr(QuickLoadoutAssets, 'O_QL_PRESET_NAME', None)
        preset_numbers = self._numbered_assets('O_QL_PRESET_NUMBER_')
        if group_ocr is None or preset_ocr is None:
            logger.warning('Quick loadout name OCR missing: only preset numbers work')
        elif not preset_numbers:
            logger.warning('Quick loadout preset number OCR missing: only visible rows work')
        return QuickLoadoutLayout(
            offset=offset,
            group_crop=self._shift(group_click.roi_front, offset),
            preset_crop=self._shift(team_click.roi_front, offset),
            group_ocr=None if group_ocr is None else self._shift_ocr(group_ocr, offset),
            preset_ocr=None if preset_ocr is None else self._shift_ocr(preset_ocr, offset),
            preset_numbers=tuple(
                self._shift_ocr(asset, offset) for asset in preset_numbers
            ),
            group_swipe_to_top=self._shift_swipe(
                QuickLoadoutAssets.S_QL_GROUP_UP, offset, 'quick_loadout_group_to_top'
            ),
            group_swipe_down=self._shift_swipe(
                QuickLoadoutAssets.S_QL_GROUP_UP, offset, 'quick_loadout_group_down', reverse=True
            ),
            preset_swipe_down=self._shift_swipe(
                QuickLoadoutAssets.S_QL_TEAM_UP, offset, 'quick_loadout_preset_down', reverse=True
            ),
        )

    @staticmethod
    def _parse_custom_presets(
        value: str,
    ) -> dict[str, tuple[int, int] | tuple[str, str]]:
        presets = {}
        for raw_item in re.split(r'[;；]+', value):
            item = raw_item.strip()
            if not item:
                continue
            parts = re.split(r'[:：]', item, maxsplit=1)
            if len(parts) != 2 or not parts[0].strip():
                raise ValueError(f'Invalid custom quick loadout item: {item}')
            stage_name, target_text = parts[0].strip(), parts[1].strip()
            try:
                target = ast.literal_eval(target_text)
            except (SyntaxError, ValueError) as exc:
                raise ValueError(f'Invalid custom quick loadout target: {item}') from exc
            if not isinstance(target, (tuple, list)) or len(target) != 2:
                raise ValueError(f'Custom quick loadout target must contain two values: {item}')
            group, preset = target
            is_number_target = (
                isinstance(group, int) and not isinstance(group, bool)
                and isinstance(preset, int) and not isinstance(preset, bool)
            )
            is_ocr_target = isinstance(group, str) and isinstance(preset, str)
            if not is_number_target and not is_ocr_target:
                raise ValueError(
                    f'Custom quick loadout target must be two integers or two strings: {item}'
                )
            if is_number_target and (group < 1 or preset < 1):
                raise ValueError(f'Custom quick loadout numbers must be positive: {item}')
            if is_ocr_target:
                group, preset = group.strip(), preset.strip()
                if not group or not preset:
                    raise ValueError(f'Custom quick loadout target cannot be empty: {item}')
            presets[stage_name] = (group, preset)
        return presets

    def _read_quick_loadout_stage_name(self, name_ocr: RuleOcr) -> str:
        best = ''
        for attempt in range(1, 4):
            self.screenshot()
            value = str(name_ocr.ocr(self.device.image)).strip()
            if len(self._normalize_name(value)) > len(self._normalize_name(best)):
                best = value
            logger.info(f'Quick loadout stage OCR {attempt}/3: {value}')
            if best:
                break
            sleep(0.3)
        return best

    @classmethod
    def _match_custom_preset(cls, stage_name, presets):
        """显式关卡名优先；没有显式匹配时使用 ALL。"""
        best_name = None
        best_target = None
        best_score = 0.0
        all_target = None
        for candidate, target in presets.items():
            if candidate.upper() == 'ALL':
                all_target = target
                continue
            score = cls._name_similarity(stage_name, candidate)
            if score > best_score:
                best_name, best_target, best_score = candidate, target, score
        if best_target is not None and best_score >= cls.STAGE_NAME_MATCH_THRESHOLD:
            return best_name, best_target, best_score
        if all_target is not None:
            return 'ALL', all_target, 1.0
        return None, None, 0.0

    def _resolve_named_quick_loadout(
        self,
        config: NamedQuickLoadoutConfig,
        name_ocr: RuleOcr,
    ) -> QuickLoadoutConfig:
        stage_name = self._read_quick_loadout_stage_name(name_ocr)
        if not self._normalize_name(stage_name):
            logger.warning('Quick loadout stage name OCR is empty, use default preset')
            return config

        try:
            presets = self._parse_custom_presets(config.custom_preset)
        except ValueError as exc:
            logger.warning(str(exc))
            return config

        best_name, best_target, best_score = self._match_custom_preset(stage_name, presets)
        if best_target is None:
            logger.info(f'No custom quick loadout for stage {stage_name}, use default preset')
            return config

        group, preset = best_target
        if isinstance(group, int) and isinstance(preset, int):
            updates = {
                'mode': QuickLoadoutMode.NUMBER,
                'group_number': group,
                'preset_number': preset,
            }
        else:
            updates = {
                'mode': QuickLoadoutMode.OCR,
                'group_name': group,
                'preset_name': preset,
            }
        logger.info(
            f'Custom quick loadout matched stage {stage_name} -> '
            f'({group}, {preset}) [{best_score:.2f}]'
        )
        return config.model_copy(update=updates)

    @staticmethod
    def _result_center_y(result, roi_top: int) -> int:
        return int(round(float(np.mean(result.box[:, 1])))) + roi_top

    @staticmethod
    def _normalize_name(value: str) -> str:
        return re.sub(r'[\s·•,，.。:：_\-—]+', '', str(value)).strip()

    @classmethod
    def _name_similarity(cls, actual: str, expected: str) -> float:
        actual = cls._normalize_name(actual)
        expected = cls._normalize_name(expected)
        if not actual or not expected:
            return 0.0
        if expected in actual or actual in expected:
            return 1.0
        return difflib.SequenceMatcher(None, actual, expected).ratio()

    def _open_quick_loadout(self, entry: RuleImage, fight_anchor: RuleImage) -> str | None:
        """打开面板；返回命中信号的来源（'up_team' / 'fight'），失败返回 None。"""
        logger.info('Open quick loadout panel')
        timer = Timer(self.PANEL_OPEN_TIMEOUT).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(QuickLoadoutAssets.I_QL_UP_TEAM):
                return 'up_team'
            if self.appear(fight_anchor):
                return 'fight'
            self.appear_then_click(entry, interval=1)
        logger.warning('Cannot open quick loadout panel')
        return None

    def _panel_offset(self, signal: str, fight_anchor: RuleImage, base) -> tuple[int, int]:
        """面板相对标注帧的位移。"""
        if signal == 'up_team':
            matched = QuickLoadoutAssets.I_QL_UP_TEAM.roi_front
            return matched[0] - QL_UP_TEAM_ROI[0], matched[1] - QL_UP_TEAM_ROI[1]
        matched = fight_anchor.roi_front
        return matched[0] - base[0], matched[1] - base[1]

    def _dismiss_quick_loadout(self, target: RuleImage, dismiss: RuleClick) -> bool:
        timer = Timer(self.PANEL_CLOSE_TIMEOUT).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(target):
                return True
            self.click(dismiss, interval=1)
        logger.warning('Cannot close quick loadout panel safely')
        return False

    def _rewind_list(
        self, ocr, crop, swipe: RuleSwipe, max_swipes: int, label: str = 'list'
    ) -> None:
        """把列表滑回顶部；label 只用于日志。"""
        logger.info(f'Quick loadout {label} list rewind to top')
        previous_text = None
        previous_visual = None
        stable_count = 0
        for attempt in range(max_swipes):
            self.screenshot()
            normalized_results = []
            if ocr is not None:
                results = ocr.detect_and_ocr(self.device.image, logDisplay=False)
                for result in results:
                    normalized = self._normalize_name(result.ocr_text)
                    if normalized:
                        normalized_results.append(normalized)
            current_text = tuple(sorted(normalized_results))

            x, y, width, height = crop
            current_visual = cv2.cvtColor(
                self.device.image[y:y + height, x:x + width],
                cv2.COLOR_RGB2GRAY,
            )
            current_visual = cv2.resize(current_visual, (64, 64))

            text_stable = bool(
                current_text
                and previous_text is not None
                and current_text == previous_text
            )
            visual_stable = bool(
                previous_visual is not None
                and cv2.absdiff(current_visual, previous_visual).mean() < 2.5
            )
            if text_stable or visual_stable:
                stable_count += 1
                if stable_count >= 2:
                    logger.info(f'Quick loadout list reached top after {attempt} swipes')
                    return
            else:
                stable_count = 0

            previous_text = current_text
            previous_visual = current_visual
            self.swipe(swipe)
            # Rewinding is an intentional bounded repeated action. Keep other
            # click history intact while preventing the global loop guard from
            # treating these swipes as an uncontrolled click loop.
            self.device.click_record_remove(swipe.name)
            sleep(0.45)

        logger.warning(f'Quick loadout rewind reached safety limit: {max_swipes}')

    def _find_name_y(self, ocr: RuleOcr, target: str, results=None):
        best_y = None
        best_score = 0.0
        if results is None:
            results = ocr.detect_and_ocr(self.device.image)
        for result in results:
            score = self._name_similarity(result.ocr_text, target)
            if score > best_score:
                best_score = score
                best_y = self._result_center_y(result, ocr.roi[1])
        return best_y, best_score

    def _find_visible_preset(self, layout: QuickLoadoutLayout, target: int):
        """在可见编号里找目标预设，返回 (槽位, 行中心 y)。"""
        for slot, number_ocr in enumerate(layout.preset_numbers, start=1):
            if number_ocr.ocr(self.device.image) != target:
                continue
            center = self._team_center_y(layout, slot)
            if center is not None:
                return slot, center
        return None

    def _preset_column_roi(self, layout: QuickLoadoutLayout) -> tuple:
        """预设列整列区域（覆盖所有行），用来统计滚动行数。"""
        rects = []
        for slot in range(1, len(self._numbered_assets('C_QL_TEAM_')) + 1):
            asset = getattr(QuickLoadoutAssets, f'C_QL_TEAM_{slot}', None)
            if asset is not None:
                rects.append(self._shift(asset.roi_front, layout.offset))
        if not rects:
            return layout.preset_crop
        left = min(rect[0] for rect in rects)
        top = min(rect[1] for rect in rects)
        right = max(rect[0] + rect[2] for rect in rects)
        bottom = max(rect[1] + rect[3] for rect in rects)
        return left, top, right - left, bottom - top

    def _preset_row_height(self, layout: QuickLoadoutLayout) -> float:
        """相邻预设行的中心间距，像素。"""
        first = self._team_center_y(layout, 1)
        second = self._team_center_y(layout, 2)
        if first is None or second is None:
            return 0.0
        return float(second - first)

    def _crop_gray(self, roi):
        x, y, width, height = roi
        return cv2.cvtColor(
            self.device.image[y:y + height, x:x + width], cv2.COLOR_RGB2GRAY
        )

    @staticmethod
    def _vertical_shift_rows(previous, current, row_height: float) -> int:
        """估两帧之间竖直滚过的行数；正数表示列表向上滚（看到更后面的预设）。"""
        if previous is None or current is None or row_height <= 0:
            return 0
        height = previous.shape[0]
        # 只取中间 30% 的一条做模板: 上下各留一行余量, 一整行位移后仍能完整匹配
        band_top, band_bottom = int(height * 0.35), int(height * 0.65)
        template = previous[band_top:band_bottom, :]
        if template.size == 0:
            return 0
        if current.shape[0] < template.shape[0] or current.shape[1] < template.shape[1]:
            return 0
        result = cv2.matchTemplate(current, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        if score < 0.6:
            return 0
        moved = int(round((band_top - location[1]) / row_height))
        # 一次滑动最多看两三行, 估出的离谱值一律当没动
        return moved if abs(moved) <= 2 else 0

    def _select_preset_by_scroll(self, layout: QuickLoadoutLayout, target: int):
        """没有编号 OCR 时：从最上面按行位点，超出可见行数就按估出的滚动行数折算。"""
        slots = len(self._numbered_assets('C_QL_TEAM_'))
        row_height = self._preset_row_height(layout)
        roi = self._preset_column_roi(layout)
        self.screenshot()
        previous = self._crop_gray(roi)
        offset = 0
        for _ in range(self.MAX_PRESET_SWIPES + 1):
            row = target - offset
            if 1 <= row <= slots:
                center = self._team_center_y(layout, row)
                if center is not None:
                    logger.info(f'Quick loadout preset {target} at row {row}')
                    return row, center
            self.swipe(layout.preset_swipe_down)
            sleep(0.5)
            # 回顶/下翻是有意的有限次滑动，别让点击循环守护把它算成失控点击
            self.device.click_record_remove(layout.preset_swipe_down.name)
            self.screenshot()
            current = self._crop_gray(roi)
            moved = self._vertical_shift_rows(previous, current, row_height)
            previous = current
            if moved <= 0:
                logger.info(f'Quick loadout preset list ended before {target}')
                return None
            offset += moved
        logger.warning(f'Quick loadout preset {target} not found within scroll limit')
        return None

    def _select_preset_by_number(self, layout: QuickLoadoutLayout, target: int):
        """有编号 OCR 时：逐行核对编号，找不到就向下翻。"""
        previous = None
        stable_count = 0
        for _ in range(self.MAX_PRESET_SWIPES + 1):
            self.screenshot()
            found = self._find_visible_preset(layout, target)
            if found is not None:
                return found
            current = tuple(
                number_ocr.ocr(self.device.image) for number_ocr in layout.preset_numbers
            )
            stable_count = stable_count + 1 if current and current == previous else 0
            if stable_count >= 2:
                break
            previous = current
            self.swipe(layout.preset_swipe_down)
            sleep(0.6)
        logger.warning(f'Quick loadout preset not found: {target}')
        return None

    def _select_preset_by_name(self, layout: QuickLoadoutLayout, config: QuickLoadoutConfig):
        if layout.preset_ocr is None:
            logger.warning('Quick loadout preset name OCR missing, cannot select by name')
            return None
        previous = None
        stable_count = 0
        for _ in range(self.MAX_PRESET_SWIPES + 1):
            self.screenshot()
            results = layout.preset_ocr.detect_and_ocr(self.device.image, logDisplay=False)
            current = tuple(result.ocr_text for result in results)
            y, score = self._find_name_y(layout.preset_ocr, config.preset_name, results)
            if y is not None and score >= 0.55:
                slot = self._team_slot_of_y(layout, y)
                if slot is not None:
                    return slot, y
            stable_count = stable_count + 1 if current and current == previous else 0
            if stable_count >= 2:
                break
            previous = current
            self.swipe(layout.preset_swipe_down)
            sleep(0.6)
        logger.warning(f'Quick loadout preset not found: {config.preset_name}')
        return None

    def _select_group(self, layout: QuickLoadoutLayout, config: QuickLoadoutConfig) -> bool:
        self._rewind_list(
            layout.group_ocr, layout.group_crop, layout.group_swipe_to_top,
            self.MAX_GROUP_SWIPES, label='group',
        )
        if config.mode == QuickLoadoutMode.NUMBER:
            asset = getattr(QuickLoadoutAssets, f'C_QL_GROUP_{config.group_number}', None)
            if asset is None:
                logger.warning(f'Quick loadout group asset missing: {config.group_number}')
                return False
            self._click_roi(self._shift_click(asset, layout), 'QUICK_LOADOUT_GROUP')
            sleep(0.6)
            return True

        if layout.group_ocr is None:
            logger.warning('Quick loadout group name OCR missing, cannot select by name')
            return False
        previous = None
        stable_count = 0
        for _ in range(self.MAX_GROUP_SWIPES + 1):
            self.screenshot()
            results = layout.group_ocr.detect_and_ocr(self.device.image, logDisplay=False)
            current = tuple(result.ocr_text for result in results)
            y, score = self._find_name_y(layout.group_ocr, config.group_name, results)
            if y is not None and score >= 0.55:
                roi = self._shift_click(QuickLoadoutAssets.C_QL_GROUP_1, layout)
                self.device.click(
                    roi[0] + roi[2] // 2, y, control_name='QUICK_LOADOUT_GROUP_OCR'
                )
                sleep(0.6)
                return True
            stable_count = stable_count + 1 if current and current == previous else 0
            if stable_count >= 2:
                break
            previous = current
            self.swipe(layout.group_swipe_down)
            sleep(0.6)
        logger.warning(f'Quick loadout group not found: {config.group_name}')
        return False

    def _select_preset_row(self, layout: QuickLoadoutLayout, config: QuickLoadoutConfig):
        """返回 (槽位, 行中心 y)；找不到返回 None。

        点过 group 之后游戏会把右边的队伍列表复位到最上面, 这里不用再滑回顶部,
        编号模式直接按行位点; 名字模式找不到时才向下翻。
        """
        if config.mode == QuickLoadoutMode.NUMBER:
            if layout.preset_numbers:
                return self._select_preset_by_number(layout, config.preset_number)
            return self._select_preset_by_scroll(layout, config.preset_number)
        return self._select_preset_by_name(layout, config)

    def _equip_quick_loadout_souls(self, layout: QuickLoadoutLayout, slot: int) -> None:
        """按行位识别换御魂图标再点。"""
        asset = getattr(QuickLoadoutAssets, f'I_QL_SWITCH_SOUL_{slot}', None)
        if asset is None:
            logger.warning(f'Quick loadout switch soul asset missing: slot {slot}')
            return
        rule = self._shift_image(asset, layout.offset)
        if self.appear(rule):
            self.click(rule)
            logger.info(f'Quick loadout switch soul by image: slot {slot}')
        else:
            # 图标没认出来（最后一行常被裁切）就点它本该在的位置
            logger.warning(f'Quick loadout switch soul icon missed, click by layout: slot {slot}')
            self._click_roi(tuple(rule.roi_front), 'QUICK_LOADOUT_EQUIP_SOUL')
        timer = Timer(self.CONFIRM_TIMEOUT).start()
        while not timer.reached():
            self.screenshot()
            if not self.appear(self.I_SOU_SWITCH_SURE):
                sleep(0.15)
                continue
            self.ui_click_until_disappear(self.I_SOU_SWITCH_SURE, interval=0.6)
            return
        logger.info('Quick loadout soul confirmation did not appear; preset may already be equipped')

    def _deploy_quick_loadout(self, layout, target, dismiss, slot: int) -> bool:
        roi = self._team_roi(layout, slot)
        if roi is not None:
            # 等版面停稳再点, 防止 group 切换动画/滚动惯性导致点错一行
            sleep(self.PRESET_CLICK_SETTLE)
            self.screenshot()
            self._click_roi(roi, 'QUICK_LOADOUT_PRESET')
        else:
            logger.warning(f'Quick loadout preset row asset missing: slot {slot}')
        sleep(0.4)
        self.click(target)
        timer = Timer(self.PANEL_CLOSE_TIMEOUT).start()
        while not timer.reached():
            self.screenshot()
            # 出战后的通用确认弹窗（新版游戏会把确认挡在面板上方），必须点掉
            # 否则弹窗盖住出战锚点，等待面板关闭的循环会误报部署失败
            if self.appear(GlobalGameAssets.I_UI_CONFIRM):
                logger.info('Generic confirm popup after fight, click it')
                self.ui_click_until_disappear(GlobalGameAssets.I_UI_CONFIRM, interval=0.6)
                continue
            if not self.appear(target):
                logger.info('Quick loadout deployed')
                return True
            sleep(0.2)
        logger.warning('Quick loadout deploy did not close panel')
        self._dismiss_quick_loadout(target, dismiss)
        return False

    def run_quick_loadout(
        self,
        config: QuickLoadoutConfig,
        *,
        entry: RuleImage,
        fight_anchor: RuleImage,
        dismiss: RuleClick,
        name_ocr: RuleOcr | None = None,
        equip_souls: bool = True,
    ) -> bool:
        """装配目标预设御魂并将该预设上阵；equip_souls=False 只上阵。"""
        if not config.enable:
            return True
        if isinstance(config, NamedQuickLoadoutConfig) and config.custom_preset_enable:
            if name_ocr is None:
                logger.warning('Named quick loadout enabled without a stage-name OCR rule')
            else:
                config = self._resolve_named_quick_loadout(config, name_ocr)
        config.validate_target()
        logger.hr('Quick loadout', 2)
        base = FIGHT_ANCHOR_BASES.setdefault(
            fight_anchor.file, tuple(fight_anchor.roi_front)
        )
        signal = self._open_quick_loadout(entry, fight_anchor)
        if signal is None:
            return False
        offset = self._panel_offset(signal, fight_anchor, base)
        target = QuickLoadoutAssets.I_QL_UP_TEAM if signal == 'up_team' else fight_anchor
        try:
            layout = self._build_layout(offset)
            if layout is None:
                self._dismiss_quick_loadout(target, dismiss)
                return False
            if not self._select_group(layout, config):
                self._dismiss_quick_loadout(target, dismiss)
                return False
            row = self._select_preset_row(layout, config)
            if row is None:
                self._dismiss_quick_loadout(target, dismiss)
                return False
            slot, _ = row
            if equip_souls:
                self._equip_quick_loadout_souls(layout, slot)
            else:
                logger.info('Quick loadout skip equip souls')
            return self._deploy_quick_loadout(layout, target, dismiss, slot)
        except Exception:
            self._dismiss_quick_loadout(target, dismiss)
            raise