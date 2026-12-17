"""Re-analyze preserved transcripts with the single audience schema, without strategies."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor,as_completed
from app.analysis.audience_schema import source_quality


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--workers',type=int,default=2)
    args=parser.parse_args()
    import app.server as server
    context=server.TEMPLATES.context(server.TEMPLATES.single_template_id)
    with server.TRANSCRIPTS.connect() as db:
        rows=[dict(r) for r in db.execute("SELECT video_id,COALESCE(NULLIF(corrected_text,''),raw_text) content FROM transcripts WHERE status='done' ORDER BY video_id")]
    valid=[];excluded=[]
    for row in rows:
        reason=source_quality(row['content'])
        if reason:excluded.append({'video_id':row['video_id'],'reason':reason});continue
        valid.append(row)
    if args.limit:valid=valid[:args.limit]
    tasks=[]
    for row in valid:
        outcome=context.analysis.queue_transcript(row['video_id'],submit=False)
        if outcome.get('queued'):tasks.append(outcome['task_id'])
    print(json.dumps({'queued':len(tasks),'excluded':excluded,'valid':len(valid)},ensure_ascii=False),flush=True)
    failures=[]
    with ThreadPoolExecutor(max_workers=max(1,min(args.workers,3))) as executor:
        futures={executor.submit(context.analysis.run_task,task):task for task in tasks}
        for future in as_completed(futures):
            result=future.result()
            if result['status']!='done':failures.append(result)
            print(json.dumps(result,ensure_ascii=False),flush=True)
    print(json.dumps({'cases':len(server.CONTENT.catalog.knowledge()),'failed':failures},ensure_ascii=False),flush=True)
    return 1 if failures else 0


if __name__=='__main__':raise SystemExit(main())
