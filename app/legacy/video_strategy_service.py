"""Queue evidence-based video strategy generation from stored knowledge cards."""

from __future__ import annotations

import json
import logging

from app.analysis.analysis_store import stable_hash
from app.legacy.strategy_store import VIDEO_STRATEGY_ORIGIN
from app.legacy.video_strategy_engine import VideoStrategyGenerator
from app.legacy.video_strategy_evidence import StrategyDictionary


LOG = logging.getLogger(__name__)


def knowledge_card_from_analysis(row):
    """Adapt the existing per-product analysis to a single unambiguous strategy subject."""
    result = row['result']
    products = result.get('fashion_domain', {}).get('products', [])
    if not products:
        raise ValueError('缺少主商品')
    product_index, fashion = 0, products[0].get('fashion_fields', {})
    relations = result.get('knowledge_relations') or []
    return {
        'card_id': row['document_id'],
        'attributes': {'fashion': fashion, 'shooting': result.get('managed_fields', {}).get('shooting') or {}},
        'relations': [item for item in relations if isinstance(item, dict) and (
            item.get('product_index') is None or (type(item['product_index']) is int and
                                                 item['product_index'] == product_index))],
        'content_sequence': result.get('content_sequence') or [],
        'focus_tags': result.get('focus_tags'),
    }


class VideoStrategyService:
    def __init__(self, analysis_store, strategy_store, llm, *, executor=None):
        self.analysis_store = analysis_store
        self.store = strategy_store
        self.llm = llm
        self.executor = executor

    def _dictionary(self, *, connection=None):
        prompt = self.analysis_store.current_task_prompt(connection=connection)
        return {key: prompt[key] for key in ('fields', 'content_functions', 'relation_types')}

    def queue_generate(self, document_ids, *, batch_size=20, model=None, retries=1, force=False, submit=True):
        if (not isinstance(document_ids, list) or not document_ids
                or any(not isinstance(item, str) or not item.strip() for item in document_ids)):
            raise ValueError('document_ids 必须是非空的知识卡 ID 数组')
        if type(force) is not bool:
            raise ValueError('force 必须为布尔值')
        if submit and self.executor is None:
            raise RuntimeError('策略任务执行器未启动。')
        config = self.llm.get()
        model = config['model'] if model is None else model
        generator = VideoStrategyGenerator(self.llm, batch_size=batch_size, model=model, retries=retries)
        dictionary = self._dictionary()
        StrategyDictionary(dictionary)
        document_ids = sorted(set(document_ids))
        versions = {row['document_id']: row['analysis_id'] for row in self.store.analysis_rows(
            document_ids, current_only=True, focus_only=True)}
        payload = {'document_ids': document_ids, 'analysis_ids': versions,
                   'dictionary_hash': stable_hash(dictionary), 'batch_size': batch_size,
                   'model': model, 'retries': retries}
        prompts = {key: prompt['hash'] for key, prompt in generator.prompts.items()}
        settings = {key: config.get(key) for key in ('base_url', 'temperature', 'max_tokens', 'timeout_seconds')}
        queued = self.store.create_task(VIDEO_STRATEGY_ORIGIN,
                                        batch_hash=stable_hash([payload, prompts, settings]),
                                        input_data=payload, force=force)
        if not queued['queued']:
            return {**queued, 'task_id': queued['task']['task_id']}
        if submit:
            self.executor.submit(self.run_task, queued['task_id'])
        return queued

    def run_task(self, task_id):
        task = self.store.task(task_id)
        if not task or task['task_type'] != VIDEO_STRATEGY_ORIGIN:
            raise LookupError('视频策略任务不存在。')
        if not self.store.claim_video_strategy_task(task_id):
            return self.task(task_id)
        try:
            payload = json.loads(task['input_json'])
            dictionary = self._dictionary()
            if stable_hash(dictionary) != payload['dictionary_hash']:
                raise ValueError('任务排队期间知识卡字典已变更，请重新提交。')
            expected = payload['analysis_ids']
            ids = payload['document_ids']
            rows = {row['document_id']: row for row in self.store.analysis_rows(
                ids, current_only=True, focus_only=True)}
            knowledge_cards, skipped = [], []
            for card_id in ids:
                row = rows.get(card_id)
                if row is None or row['analysis_id'] != expected.get(card_id):
                    reason = '知识卡不存在或排队期间已更新，请重新提交该来源'
                else:
                    try:
                        knowledge_cards.append(knowledge_card_from_analysis(row))
                        continue
                    except ValueError as exc:
                        reason = str(exc)
                skipped.append({'card_id': card_id, 'reason': reason})
                LOG.info('任务 %s 跳过知识卡 %s %s', task_id, card_id, reason)
            generator = VideoStrategyGenerator(self.llm, batch_size=payload['batch_size'],
                                                model=payload['model'], retries=payload['retries'])
            report = generator.generate(knowledge_cards, dictionary)
            report['skipped'] = skipped + report['skipped']
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if stable_hash(self._dictionary(connection=db)) != payload['dictionary_hash']:
                    raise ValueError('生成期间知识卡字典已变更，请重新提交。')
                self.store.finish_video_strategy_task(db, task_id, report, expected)
        except (ValueError, RuntimeError) as exc:
            message = str(exc).split('\n', 1)[0][:800]
            LOG.error('视频策略任务 %s 失败 %s', task_id, message)
            self.store.set_task(task_id, 'failed', '视频策略生成失败', error=message)
        except Exception:
            LOG.exception('视频策略任务 %s 内部错误', task_id)
            self.store.set_task(task_id, 'failed', '视频策略生成失败', error='内部错误，详见服务日志。')
        return self.task(task_id)

    def task(self, task_id):
        task = self.store.task(task_id)
        if not task or task['task_type'] != VIDEO_STRATEGY_ORIGIN:
            return None
        return {**{key: task[key] for key in ('task_id', 'status', 'stage', 'error', 'created_at',
                                             'started_at', 'finished_at')},
                'result': json.loads(task['result_json']) if task['result_json'] else None}
