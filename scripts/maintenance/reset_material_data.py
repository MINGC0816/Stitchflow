"""Explicit reset of active knowledge cards and creative sessions; sources/config remain.

Historical acceptance runs and migration snapshots are not active stores.
Run only with application workers stopped. --apply performs the authorized reset.
"""
from app.paths import PROJECT_ROOT
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

ROOT=PROJECT_ROOT/'data'
TARGETS=('document_analyses','analysis_tasks',
    'creative_v2_messages','creative_v2_task_events','creative_v2_versions','creative_v2_drafts',
    'creative_v2_batches','creative_v2_tasks','creative_v2_configs','creative_v2_sessions',
    'creative_run_events','creative_runs','creative_requests','creative_messages','creative_drafts','creative_sessions',
    'strategy_template_sources','strategy_sources','strategy_candidates','strategy_card_versions','strategy_cards',
    'strategy_templates','strategy_tasks','strategy_operation_logs',
    'common_strategy_versions','common_strategy_tasks','common_strategies')
PROTECTED=('videos','media_assets','transcripts','transcript_segments','llm_settings','analysis_documents',
           'analysis_prompt_versions','analysis_templates','analysis_template_versions')


def digest(db,table):
    rows=db.execute('SELECT * FROM ['+table+'] ORDER BY rowid').fetchall()
    return {'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,ensure_ascii=False,default=str).encode()).hexdigest()}


def reset(apply=False):
    paths=[ROOT/'collections.db',ROOT/'content_workbench.db',*sorted((ROOT/'analysis_templates').glob('*.db'))]
    report=[]
    # Preflight every active store before deleting any records.
    for p in paths:
        with sqlite3.connect(p) as db:
            names={n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in names:
                if name.endswith(('_tasks','_runs')) and 'status' in [r[1] for r in db.execute('PRAGMA table_info(['+name+'])')]:
                    if db.execute('SELECT count(*) FROM ['+name+"] WHERE status IN ('queued','running')").fetchone()[0]:
                        raise RuntimeError(f'存在进行中的任务：{p.name}/{name}')
    for p in paths:
        assert p.resolve().is_relative_to(ROOT.resolve())
        with sqlite3.connect(p) as db:
            db.execute('BEGIN IMMEDIATE')
            names={n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            before={n:digest(db,n) for n in PROTECTED if n in names}
            removed={n:db.execute('SELECT count(*) FROM ['+n+']').fetchone()[0] for n in TARGETS if n in names}
            if apply:
                # Cyclic session/version pointers are reset together in one transaction.
                # sqlite3 foreign keys default off; enforce integrity again before commit.
                for n in removed:db.execute('DELETE FROM ['+n+']')
                after={n:digest(db,n) for n in before}
                if after!=before:raise RuntimeError('原始素材或配置被改变，回滚')
                if db.execute('PRAGMA foreign_key_check').fetchall():raise RuntimeError('引用完整性检查未通过，回滚')
            report.append({'database':str(p),'removed' if apply else 'would_remove':removed,'preserved':before})
    if apply:(ROOT/'material-reset-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();print(json.dumps(reset(args.apply),ensure_ascii=False,indent=2))
