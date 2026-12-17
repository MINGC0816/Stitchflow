"""Isolated real-model smoke test. Never writes generated stories into original cases."""
import json
import sqlite3
from pathlib import Path
from app.shared.llm_settings import LLMSettings
from tests.test_material_workflow import MaterialTests
from app.analysis.analysis_store import stable_hash, utc_now


def main():
    test=MaterialTests();test.setUp();report={}
    destination=Path('data/material-live-validation.json')
    try:
        llm=LLMSettings(Path('data/collections.db'))
        with sqlite3.connect('data/collections.db') as db:
            db.row_factory=sqlite3.Row
            # Use an actual transcript, retaining its text verbatim in the isolated test.
            columns=[r[1] for r in db.execute('pragma table_info(transcripts)')]
            text_col='raw_text'
            row=db.execute(f'SELECT video_id,[{text_col}] text FROM transcripts WHERE status=\'done\' AND [{text_col}] LIKE \'%老师%\' LIMIT 1').fetchone()
        store=test.context.analysis_store;now=utc_now();text=row['text']
        with store.connect() as db:
            db.execute("INSERT INTO analysis_documents(document_id,source_type,source_ref,title,content,content_hash,created_at,updated_at) VALUES ('live','test_text','live','真实转写隔离验收',?,?,?,?)",(text,stable_hash(text),now,now))
        test.context.analysis.llm=llm
        print('开始真实模型分析（一次流式请求）',flush=True)
        job=test.context.analysis.queue_document('live',submit=False)
        report['analysis']=test.context.analysis.run_task(job['task_id'])
        if report['analysis']['status']!='done':raise RuntimeError(str(report['analysis']))
        report['case']=test.hub.catalog.knowledge()[0]
        # Four controlled fixture originals supplement the one real transcript.
        test.context.analysis.llm=test.fixture.model
        for i in range(4):test.seed(i)
        test.hub.creative.llm=llm
        brief={'duration_seconds':30,'directions':{'audience_identity':['教育科研'],'desired_effect':['省心好搭']}}
        report['preview']=test.hub.creative.preview(brief)
        print('分析通过，开始真实模型规划、生成与成稿检查',flush=True)
        report['outputs']=test.hub.creative.generate(brief,count=1)
        assert 3<=len(report['outputs'][0]['plan']['reference_sources'])<=5
        assert report['outputs'][0]['quality']['visual_dependency']['level']=='低'
        report['passed']=True
        print('真实模型完整链路通过',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:
        destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        test.tearDown()


if __name__=='__main__':main()
