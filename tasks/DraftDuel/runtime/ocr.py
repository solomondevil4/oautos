"""协同对弈专用 OCR 与金币消耗识别。"""

import re

from module.logger import logger


class DraftDuelOcrMixin:
    def _ocr_crop(self, crop) -> tuple[str, float]:
        """对任意裁剪区域直接调用本地全局 OCR，返回 (text, score)。"""
        if crop is None or getattr(crop, 'size', 0) == 0:
            return '', 0.0
        try:
            image = self.O_GOLD.pre_process(crop)
            text, score = self.O_GOLD.model.ocr_single_line(image)
            return (text or '').strip(), float(score)
        except Exception as e:
            logger.warning(f'DraftDuel: local crop OCR failed: {e}')
            return '', 0.0

    def _ocr_text(self, rule) -> str:
        """直接调用本地全局 OCR 识别规则区域。"""
        return (rule.ocr(self.device.image) or '').strip()

    def _cost_state(self) -> str:
        text = self._ocr_text(self.O_GOLD)
        state = self._parse_cost_text(text)
        logger.info(f'DraftDuel: cost OCR [{text}] -> {state}')
        return state

    @classmethod
    def _parse_cost_text(cls, text: str) -> str:
        text = (text or '').replace(' ', '').replace('\u3000', '')
        if '免费' in text:
            return 'available'
        # 去掉标点，只留数字和万/亿
        amount = re.sub(r'[^\d万亿]', '', text)
        if amount in cls.AVAILABLE_AMOUNTS:
            return 'available'
        if amount in cls.FULL_AMOUNTS:
            return 'full'
        return 'unknown'
