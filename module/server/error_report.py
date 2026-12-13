# This Python file uses the following encoding: utf-8
"""把错误现场拼装成 Markdown 报告。"""
import base64
from datetime import datetime
from enum import Enum
from io import BytesIO

import inflection
from PIL import Image

from module.server.i18n import I18n

_IMAGE_NOTE = '图片内嵌于本文件；请使用支持 data URI 的 Markdown 阅读器。'
_SETTINGS_NOTE = '> 以下为导出时保存的任务设置（已脱敏），不是报错时的历史快照。'


def _json_translations() -> dict:
    """assets 词条 + OASX dump(完整词典), 字段名与分组标题的主来源。"""
    return I18n.load_json_zh_cn()


def _qt_translations() -> dict:
    """Qt 翻译源 zh_CN.xml, 只作为分组标题的兜底。"""
    return I18n.load_qt_zh_cn()


def _field_label(name: str, title: str, translations: dict) -> str:
    """字段名优先按字段 key(name) 查 json, 与 OASX 的取值方式一致。

    OASX 用字段名(snake_case)查词(`cn_*_config.dart` 的键就是 `enable`/`totem_pass`),
    所以先查 name; 再退到 title 的 json 条目, 都没有才保留原 title。
    """
    return translations.get(name) or translations.get(title) or title or name


def _group_label(group: str, translations: dict, qt_translations: dict) -> str:
    """分组标题优先查 json(更准), 再按 Qt 的类名约定兜底, 都没有则保留原 key。"""
    return (
        translations.get(group)
        or qt_translations.get(inflection.camelize(group))
        or group
    )


def _format_value(value, translations: dict) -> str:
    """把配置值渲染成表格单元格。"""
    if isinstance(value, bool):
        return '开启' if value else '关闭'
    if isinstance(value, Enum):
        key = str(value.value)
        return translations.get(key) or key
    return str(value)


def _format_settings(config, task: str, translations: dict, qt_translations: dict) -> list:
    """把任务配置渲染成分组表格。"""
    try:
        groups = config.model.script_task(task)
    except Exception:
        groups = {}
    lines = []
    for group, items in groups.items():
        lines.append(f'### {_group_label(group, translations, qt_translations)}')
        lines.append('')
        lines.append('| 设置项 | 当前值 |')
        lines.append('| :--- | :--- |')
        for item in items:
            name = item.get('name', '')
            title = item.get('title') or name
            value = _format_value(item.get('value'), translations)
            label = _field_label(name, title, translations)
            lines.append(f'| {label} | {value} |')
        lines.append('')
    return lines


def _encode_png_base64(image) -> str:
    """把 RGB 截图编码成 PNG base64。"""
    buffer = BytesIO()
    Image.fromarray(image).save(buffer, format='PNG')
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def build_error_report(
    config_name: str,
    task: str,
    error=None,
    config=None,
    image=None,
    log_text: str = '',
) -> str:
    """拼装错误报告 Markdown: 头信息、任务设置、最新截图与脱敏日志。"""
    translations = _json_translations()
    qt_translations = _qt_translations()
    error_text = '' if error is None else f'{type(error).__name__}: {error}'
    lines = [
        '# OASX 错误报告',
        '',
        f'- 配置：{config_name}',
        f'- 任务：{task}',
        f'- 时间：{datetime.now().astimezone().isoformat(timespec="milliseconds")}',
        f'- 错误类型：{error_text}',
        '',
        '## 任务详细设置',
        '',
        _SETTINGS_NOTE,
        '',
    ]
    if config is not None:
        lines.extend(_format_settings(config, task, translations, qt_translations))
    lines.extend(['## 截图', '', _IMAGE_NOTE, ''])
    if image is not None:
        lines.append(f'![错误截图 1](data:image/png;base64,{_encode_png_base64(image)})')
        lines.append('')
    lines.extend(['## 日志', '', '```text', log_text.rstrip('\n'), '```', ''])
    return '\n'.join(lines)