"""Shared source identity, batching and evidence validation for corpus learning."""
import hashlib
import json
MAX_BATCH_CHARS=80000


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def originals(rows):
    seen=set();result=[]
    for r in sorted(rows,key=lambda x:x['source_id']):
        text=r.get('content','').strip()
        canonical=''.join(text.split())
        if not text or '无效素材' in r.get('content_types',[]) or canonical in seen:continue
        seen.add(canonical);result.append({'source_id':r['source_id'],'content':text})
    return result


def batches(rows,budget=MAX_BATCH_CHARS):
    group=[];size=0
    for row in rows:
        n=len(json.dumps(row,ensure_ascii=False))
        if group and size+n>budget:
            yield group;group=[];size=0
        group.append(row);size+=n
    if group:yield group


def validate_notes(parsed,rows):
    if not isinstance(parsed,dict) or not isinstance(parsed.get('insights'),list):
        raise ValueError('语料学习结果缺少insights。')
    by_id={r['source_id']:r['content'] for r in rows};notes=[]
    for item in parsed['insights']:
        if not isinstance(item,dict):continue
        text=item.get('insight');evidence=item.get('evidence')
        if not isinstance(text,str) or not text.strip() or not isinstance(evidence,list):continue
        valid=[]
        for e in evidence:
            if not isinstance(e,dict):continue
            sid=e.get('source_id');q=e.get('quote')
            if isinstance(sid,str) and sid in by_id and isinstance(q,str) and len(q.strip())>=4 and q in by_id[sid] and {'source_id':sid,'quote':q} not in valid:
                valid.append({'source_id':sid,'quote':q})
        if valid:
            notes.append({'insight':text.strip(),'evidence':valid})
    if not notes:raise ValueError('语料学习未返回可核实的原文依据。')
    return notes
