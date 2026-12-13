import math
import threading

import cv2
import numpy as np
import onnxruntime as ort
import ppocronnx.predict_system

_ORT_INIT_LOCK = threading.Lock()


class TextSystem(ppocronnx.predict_system.TextSystem):
    """封装 ppocronnx.TextSystem，支持 v4 48px 识别输入与 ONNX 线程数限制。"""

    def __init__(
        self,
        use_angle_cls=False,
        box_thresh=0.6,
        unclip_ratio=1.6,
        rec_model_path=None,
        det_model_path=None,
        ort_providers=None,
        rec_image_height: int = 32,
        intra_op_num_threads: int = 0,
        inter_op_num_threads: int = 0,
        allow_spinning: bool = False,
    ):
        self._init_with_thread_limits(
            use_angle_cls=use_angle_cls,
            box_thresh=box_thresh,
            unclip_ratio=unclip_ratio,
            rec_model_path=rec_model_path,
            det_model_path=det_model_path,
            ort_providers=ort_providers,
            intra_op_num_threads=intra_op_num_threads,
            inter_op_num_threads=inter_op_num_threads,
            allow_spinning=allow_spinning,
        )
        if rec_image_height != 32:
            self._patch_rec_height(rec_image_height)

    def _init_with_thread_limits(
        self,
        *,
        intra_op_num_threads: int,
        inter_op_num_threads: int,
        allow_spinning: bool,
        **kwargs,
    ) -> None:
        if intra_op_num_threads <= 0 and inter_op_num_threads <= 0 and allow_spinning:
            super().__init__(**kwargs)
            return

        with _ORT_INIT_LOCK:
            orig_session_options = ort.SessionOptions

            def limited_session_options():
                so = orig_session_options()
                if intra_op_num_threads > 0:
                    so.intra_op_num_threads = int(intra_op_num_threads)
                if inter_op_num_threads > 0:
                    so.inter_op_num_threads = int(inter_op_num_threads)
                if not allow_spinning:
                    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
                    so.add_session_config_entry("session.inter_op.allow_spinning", "0")
                return so

            ort.SessionOptions = limited_session_options
            try:
                super().__init__(**kwargs)
            finally:
                ort.SessionOptions = orig_session_options

    def _patch_rec_height(self, rec_height: int) -> None:
        """适配 PP-OCRv4 等 48px 高度输入的识别模型，绕过 ppocronnx 硬编码的 32。"""
        rec = self.text_recognizer
        rec.rec_image_shape = [3, int(rec_height), 320]

        def resize_norm_img(img, max_wh_ratio):
            imgC, imgH, imgW = rec.rec_image_shape
            assert imgC == img.shape[2]
            if rec.character_type == "ch":
                imgW = int(imgH * max_wh_ratio)
            h, w = img.shape[:2]
            ratio = w / float(h)
            resized_w = imgW if math.ceil(imgH * ratio) > imgW else int(math.ceil(imgH * ratio))
            resized_image = cv2.resize(img, (resized_w, imgH)).astype("float32")
            resized_image = resized_image.transpose((2, 0, 1)) / 255
            resized_image -= 0.5
            resized_image /= 0.5
            padding_im = np.zeros((imgC, imgH, imgW), dtype=np.float32)
            padding_im[:, :, 0:resized_w] = resized_image
            return padding_im

        rec.resize_norm_img = resize_norm_img


def sorted_boxes(dt_boxes):
    """Sort text boxes in order from top to bottom, left to right."""
    num_boxes = dt_boxes.shape[0]
    boxes = sorted(dt_boxes, key=lambda x: (x[0][1], x[0][0]))
    _boxes = list(boxes)

    for i in range(num_boxes - 1):
        for j in range(i, -1, -1):
            if abs(_boxes[j + 1][0][1] - _boxes[j][0][1]) < 10 and (
                _boxes[j + 1][0][0] < _boxes[j][0][0]
            ):
                _boxes[j], _boxes[j + 1] = _boxes[j + 1], _boxes[j]
            else:
                break
    return _boxes


# sorted_boxes() from PaddleOCR 2.6, newer and better than the one in ppocr-onnx
ppocronnx.predict_system.sorted_boxes = sorted_boxes
