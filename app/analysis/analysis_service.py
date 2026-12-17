"""Orchestrate automatic copywriting analysis without coupling it to ASR."""

from __future__ import annotations
from app.paths import PROMPTS_DIR

import json
from pathlib import Path

from app.analysis.analysis_engine import AnalysisValidationError, analyze_document
from app.analysis.analysis_fields import MANAGED_RESULT_VERSION
from app.analysis.analysis_store import utc_now


ANALYSIS_PROMPT = PROMPTS_DIR / 'copywriting_extractor_v2.md'


class AnalysisService:
    def __init__(self, store, llm, prompt_file: Path = ANALYSIS_PROMPT, executor=None):
        self.store = store
        self.llm = llm
        self.prompt_file = Path(prompt_file)
        self.executor = executor
        self.store.configure_fields(self.prompt_file, initialize=True)
        self.strategy_service = None

    def set_strategy_service(self, service):
        self.strategy_service = service

    def save_fields(self, payload):
        return self.store.configure_fields(self.prompt_file, payload)

    def queue_document(self, document_id: str, *, submit=True, force=False) -> dict:
        config = self.llm.get(include_key=True)
        if not config.get('api_key'):
            raise ValueError('尚未配置大模型 API Key，无法自动分析。')
        queued = self.store.queue(document_id, config, force=force)
        if queued.get('queued') and submit:
            if self.executor is None:
                raise RuntimeError('分析执行器未启动。')
            self.executor.submit(self.run_task, queued['task_id'])
        return queued

    def queue_transcript(self, video_id: str, *, submit=True) -> dict:
        document = self.store.sync_transcript(video_id)
        if not document:
            return {'queued': False, 'reason': 'no_speech'}
        if getattr(self.store,'analysis_mode',None)=='audience':
            from app.analysis.audience_schema import source_quality
            problem=source_quality(document['content'])
            if problem:return {'queued':False,'reason':'transcript_quality','error':problem}
        return self.queue_document(document['document_id'], submit=submit)

    def run_task(self, task_id: str) -> dict:
        task = self.store.task(task_id)
        if not task:
            raise ValueError('分析任务不存在。')
        if task['status'] not in ('queued', 'interrupted'):
            return {'task_id': task_id, 'status': task['status']}
        # Atomically claim queued work so a CLI rebuild and the server cannot
        # both charge for the same analysis task.
        with self.store.connect() as db:
            claimed=db.execute("""UPDATE analysis_tasks SET status='running',stage='大模型正在提取文案知识',
                started_at=COALESCE(started_at,?) WHERE task_id=? AND status IN ('queued','interrupted')""",
                (utc_now(),task_id)).rowcount
        if not claimed:
            current=self.store.task(task_id)
            return {'task_id':task_id,'status':current['status']}
        try:
            document = self.store.document(task['document_id'])
            if not document:
                raise ValueError('分析文档不存在。')
            if document['content_hash'] != task['content_hash']:
                raise ValueError('文案已更新，本任务不再适用。')
            prompt = self.store.prompt(task['prompt_hash'])
            if 'fields' in prompt and prompt['version'] != MANAGED_RESULT_VERSION:
                raise ValueError('知识卡版本已更新，请重新提交分析。')
            overrides = json.loads(task['config_json'])
            result = analyze_document(self.llm, prompt, document, overrides=overrides)
            analysis_id = self.store.complete(task_id, result)
            # Only wake the independent worker; never learn inside analysis.
            try:
                callback=getattr(self,'knowledge_changed',None)
                if callback:callback()
            except Exception:
                pass
            # Strategy matching is an independent follow-up task. A failure to
            # enqueue it must never invalidate an already valid analysis result.
            if self.strategy_service is not None:
                try:
                    self.strategy_service.on_analysis_completed(analysis_id, submit=True)
                except Exception as error:
                    self.strategy_service.record_enqueue_failure(analysis_id, error)
            return {'task_id': task_id, 'status': 'done', 'analysis_id': analysis_id,
                    'latency_ms': result['latency_ms']}
        except AnalysisValidationError as error:
            self.store.fail(task_id, error, error.raw_response, error.validation_errors)
            return {'task_id': task_id, 'status': 'failed', 'error': str(error),
                    'validation_errors': error.validation_errors}
        except Exception as error:
            self.store.fail(task_id, str(error).splitlines()[0][:600])
            return {'task_id': task_id, 'status': 'failed',
                    'error': str(error).splitlines()[0][:600]}

    def sync_history_without_queueing(self) -> list[dict]:
        return self.store.sync_existing_transcripts()
