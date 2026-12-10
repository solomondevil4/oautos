# This Python file uses the following encoding: utf-8
import json
from datetime import datetime, timedelta

from module.exception import TaskEnd
from module.logger import logger
from module.scrolls.activity import current_activity
from module.scrolls.service import ScrollError, query_for_task
from tasks.base_task import BaseTask


def load_notified_state(raw: str, current_issue: int) -> dict[str, dict]:
    """加载当前期次的已推送记录并自动清理往期键。"""
    try:
        data = json.loads(raw or '{}')
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    prefix = f'{current_issue}:'
    return {
        str(k): v
        for k, v in data.items()
        if str(k).startswith(prefix) and isinstance(v, dict)
    }


def is_scroll_notified(
    state: dict[str, dict],
    issue: int,
    server_id: str,
    scroll_idx: int,
    target: float,
) -> bool:
    """判断本周期内该卷是否已在当前设定阈值下推送过。"""
    key = f'{issue}:{server_id}:{scroll_idx}'
    entry = state.get(key)
    if not isinstance(entry, dict):
        return False
    try:
        return abs(float(entry.get('target', -1.0)) - float(target)) < 1e-6
    except (TypeError, ValueError):
        return False


def completed_issue_matches(completed_key: str, current_issue: int, target_server: str) -> bool:
    """判断本期全卷 100% 停读标记是否匹配当前期次及目标区服。"""
    text = str(completed_key or '').strip()
    if not text:
        return False
    parts = text.split(':', 2)
    if len(parts) < 2 or parts[0] != str(current_issue):
        return False
    target = str(target_server or '').strip()
    if not target:
        return True
    saved_id = parts[1]
    saved_name = parts[2] if len(parts) > 2 else ''
    return target in (saved_id, saved_name)


def compute_next_interval_minutes(
    scrolls: list[dict],
    watched_targets: dict[int, float],
    state: dict[str, dict],
    issue: int,
    server_id: str,
    high_freq_threshold: float,
    normal_minutes: int,
    high_freq_minutes: int,
) -> int:
    """根据未推送完成的关注卷最高进度，返回下一次轮询间隔分钟数。"""
    if watched_targets:
        pending_pcts = [
            float(row.get('percent', 0.0))
            for row in scrolls
            if int(row.get('scroll', 0)) in watched_targets
            and not is_scroll_notified(
                state,
                issue,
                server_id,
                int(row.get('scroll', 0)),
                watched_targets[int(row.get('scroll', 0))],
            )
        ]
        if not pending_pcts:
            return int(normal_minutes)
        ref_pct = max(pending_pcts)
    else:
        ref_pct = max((float(row.get('percent', 0.0)) for row in scrolls), default=0.0)
    return int(high_freq_minutes) if ref_pct >= float(high_freq_threshold) else int(normal_minutes)


def format_rank_score(value) -> str:
    if value is None:
        return '暂缺'
    try:
        return f'{int(round(float(value))):,}'
    except (TypeError, ValueError):
        return str(value)


class ScriptTask(BaseTask):
    """肝帝专属：离线直连/内存读绘卷进度、达标单次推送与动态调度。"""

    def run(self):
        logger.hr('ScrollScore', level=0)
        cfg = self.config.scroll_score.scroll_score_config
        now = datetime.now().replace(microsecond=0)

        try:
            activity = current_activity()
        except Exception as exc:
            logger.warning(f'绘卷分数：获取当期公开活动期次失败 ({type(exc).__name__}: {exc})，15 分钟后重试')
            self.set_next_run(task='ScrollScore', server=False, target=now + timedelta(minutes=15))
            raise TaskEnd('ScrollScore')

        if cfg.completed_issue_key and not cfg.completed_issue_key.startswith(f'{activity.issue}:'):
            cfg.completed_issue_key = ''

        if cfg.stop_when_all_full and completed_issue_matches(
            cfg.completed_issue_key, activity.issue, cfg.target_server
        ):
            logger.info(
                f'绘卷分数：第 {activity.issue} 期目标区服全部绘卷已达 100% ({cfg.completed_issue_key})，'
                '跳过本期查询，等待换期'
            )
            self._save_config()
            self.set_next_run(task='ScrollScore', server=False, target=now + timedelta(hours=2))
            raise TaskEnd('ScrollScore')

        try:
            response = query_for_task(
                self.config,
                source_serial=cfg.source_serial,
                source_config=cfg.source_config,
                target_server=cfg.target_server,
                target_character=cfg.target_character,
                activity=activity,
            )
        except ScrollError as exc:
            retry_minutes = self._handle_scroll_error(cfg, exc, now)
            self._save_config()
            self.set_next_run(task='ScrollScore', server=False, target=now + timedelta(minutes=retry_minutes))
            raise TaskEnd('ScrollScore')
        except Exception as exc:
            logger.warning(f'绘卷分数：查询异常 ({type(exc).__name__}: {exc})，15 分钟后重试')
            self._save_config()
            self.set_next_run(task='ScrollScore', server=False, target=now + timedelta(minutes=15))
            raise TaskEnd('ScrollScore')

        result = response['result']
        identity = result.get('identity') or {}
        server_id = str(identity.get('server_id') or '')
        server_name = str(identity.get('server_name') or server_id)
        role_name = str(identity.get('name') or '')
        scrolls = sorted(result.get('scrolls') or [], key=lambda row: int(row.get('scroll', 0)))

        watched_targets = self._watched_targets(cfg)
        self._log_summary(cfg, activity.issue, server_name, role_name, result, scrolls, watched_targets)

        state = load_notified_state(cfg.notified_state, activity.issue)
        hits = self._collect_new_hits(scrolls, watched_targets, state, activity.issue, server_id)
        if hits:
            self._notify_hits(cfg, activity.issue, server_name, role_name, result, scrolls, hits, state)
        else:
            pruned_json = json.dumps(state, ensure_ascii=False)
            if cfg.notified_state != pruned_json:
                cfg.notified_state = pruned_json

        all_full = bool(scrolls) and all(float(row.get('percent', 0.0)) >= 100.0 for row in scrolls)
        if cfg.stop_when_all_full and all_full:
            cfg.completed_issue_key = f'{activity.issue}:{server_id}:{server_name}'
            logger.info(
                f'绘卷分数：第 {activity.issue} 期 [{server_name}] 全部 {len(scrolls)} 卷已达 100%，'
                '本期停止继续读取（后续仅轻量检查 CDN 期次变化）'
            )
            self._save_config()
            self.set_next_run(task='ScrollScore', server=False, target=now + timedelta(hours=2))
            raise TaskEnd('ScrollScore')

        interval_minutes = compute_next_interval_minutes(
            scrolls=scrolls,
            watched_targets=watched_targets,
            state=state,
            issue=activity.issue,
            server_id=server_id,
            high_freq_threshold=cfg.high_freq_threshold,
            normal_minutes=cfg.normal_interval_minutes,
            high_freq_minutes=cfg.high_freq_interval_minutes,
        )
        next_target = now + timedelta(minutes=interval_minutes)
        logger.info(f'绘卷分数：下次读取安排在 {next_target}（间隔 {interval_minutes} 分钟）')
        self._save_config()
        self.set_next_run(task='ScrollScore', server=False, target=next_target)
        raise TaskEnd('ScrollScore')

    def _save_config(self) -> None:
        save_fn = getattr(self.config, 'save', None)
        if callable(save_fn):
            save_fn()

    @staticmethod
    def _watched_targets(cfg) -> dict[int, float]:
        targets = {}
        for idx in range(1, 7):
            value = float(getattr(cfg, f'scroll_{idx}_target', 0.0) or 0.0)
            if value > 0.0:
                targets[idx] = value
        return targets

    @staticmethod
    def _log_summary(cfg, issue: int, server_name: str, role_name: str, result: dict, scrolls: list[dict], targets: dict[int, float]):
        source_label = '离线直连' if result.get('source') == 'independent' else '游戏内存'
        header = f'第{issue}期 [{server_name}] 角色={role_name} 来源={source_label} 时间={result.get("queried_at", "")}'
        logger.info(f'绘卷分数：{header}')
        brief_parts = []
        for row in scrolls:
            idx = int(row.get('scroll', 0))
            pct = float(row.get('percent', 0.0))
            r20 = format_rank_score(row.get('rank_20_score'))
            r100 = format_rank_score(row.get('rank_100_score'))
            target = targets.get(idx)
            target_text = f' / 目标{target:g}%' if target is not None else ''
            logger.info(f'  卷{idx}: {pct:6.2f}%{target_text} | 前20线={r20} | 前100线={r100}')
            brief_parts.append(f'卷{idx}:{pct:.1f}%')
        cfg.last_result_summary = f'{header} | ' + ' '.join(brief_parts)

    @staticmethod
    def _collect_new_hits(
        scrolls: list[dict],
        watched_targets: dict[int, float],
        state: dict[str, dict],
        issue: int,
        server_id: str,
    ) -> list[dict]:
        hits = []
        for row in scrolls:
            idx = int(row.get('scroll', 0))
            pct = float(row.get('percent', 0.0))
            target = watched_targets.get(idx)
            if target is None or pct < target:
                continue
            if is_scroll_notified(state, issue, server_id, idx, target):
                continue
            hits.append({
                'scroll': idx,
                'percent': pct,
                'target': target,
                'score': row.get('score'),
                'rank_20_score': row.get('rank_20_score'),
                'rank_100_score': row.get('rank_100_score'),
            })
        return hits

    def _notify_hits(
        self,
        cfg,
        issue: int,
        server_name: str,
        role_name: str,
        result: dict,
        scrolls: list[dict],
        hits: list[dict],
        state: dict[str, dict],
    ) -> None:
        server_id = str((result.get('identity') or {}).get('server_id') or '')
        queried_at = str(result.get('queried_at') or '')
        source_label = '离线直连' if result.get('source') == 'independent' else '游戏内存'

        title_scrolls = '、'.join(f'卷{h["scroll"]}' for h in hits)
        title = f'绘卷进度达标：{server_name} {title_scrolls}'
        lines = [
            f'[{server_name}] 第 {issue} 期绘卷进度达标（{source_label} · {queried_at}，角色：{role_name}）',
            '',
            '本次达标：',
        ]
        for h in hits:
            r20 = format_rank_score(h['rank_20_score'])
            r100 = format_rank_score(h['rank_100_score'])
            lines.append(
                f'- 卷{h["scroll"]}：{h["percent"]:.2f}%（目标 {h["target"]:g}%）'
                f' | 前20线：{r20} | 前100线：{r100}'
            )
        lines.extend(['', '全部绘卷总览：'])
        for row in scrolls:
            idx = int(row.get('scroll', 0))
            pct = float(row.get('percent', 0.0))
            r20 = format_rank_score(row.get('rank_20_score'))
            r100 = format_rank_score(row.get('rank_100_score'))
            lines.append(f'- 卷{idx}：{pct:.2f}% | 前20线：{r20} | 前100线：{r100}')

        if not cfg.notify_enable:
            logger.info('绘卷分数：达标推送开关未开启，跳过发送消息')
            return

        sent = self.config.notifier.push(title=title, content='\n'.join(lines))
        if not sent:
            logger.warning('绘卷分数：消息推送未启用或发送失败，保留待推送状态以便下次重试')
            return

        for h in hits:
            key = f'{issue}:{server_id}:{h["scroll"]}'
            state[key] = {
                'target': h['target'],
                'percent': h['percent'],
                'at': queried_at,
            }
        cfg.notified_state = json.dumps(state, ensure_ascii=False)

    def _handle_scroll_error(self, cfg, err: ScrollError, now: datetime) -> int:
        logger.warning(f'绘卷分数：{err.message} (code={err.code})')
        if err.code == 'authorization_expired':
            today = now.date().isoformat()
            if cfg.notify_enable and cfg.auth_expired_notified_date != today:
                target_desc = cfg.target_server or cfg.source_serial or self.config.config_name
                sent = self.config.notifier.push(
                    title=f'绘卷查询凭证失效提醒（{target_desc}）',
                    content=f'{err.message}\n请在对应模拟器重新登录一次查分角色即可自动恢复。',
                )
                if sent:
                    cfg.auth_expired_notified_date = today
            return 30
        if err.code in ('query_busy', 'game_restarted', 'cache_unavailable', 'game_started'):
            return 3
        return 15
