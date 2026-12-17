"""Assign directory ownership to existing assets after checking file hashes."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from app.production.production_stores import directory_store,store_name
from app.production.production_media import fingerprint


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--directory',type=Path,required=True);parser.add_argument('--data',type=Path,default=Path('data'));args=parser.parse_args()
    folder=args.directory.resolve();report_dir=args.data/'store-template-design-20261203';report_dir.mkdir(exist_ok=True)
    sources={};conflicts=[]
    for source in sorted(folder.rglob('*')):
        if not source.is_file() or source.suffix.lower() not in ('.mp4','.mov','.m4v','.mkv','.webm'):continue
        sid=directory_store(source)
        if not sid:continue
        key=fingerprint(source)
        if key in sources and sources[key]['store_id']!=sid:conflicts.append([sources[key]['source'],str(source)])
        sources[key]=dict(store_id=sid,source=str(source),category=source.relative_to(folder).parts[1] if len(source.relative_to(folder).parts)>2 else '')
    if conflicts:raise ValueError('同一内容存在跨店目录归属：'+json.dumps(conflicts,ensure_ascii=False))
    database=args.data/'production/production.db';backup=report_dir/'production-before-store-assignment.db'
    with closing(sqlite3.connect(database)) as db:
        db.row_factory=sqlite3.Row
        if not backup.exists():
            with closing(sqlite3.connect(backup)) as destination:db.backup(destination)
        mapping=[];unmatched=[]
        with db:
            for row in db.execute('SELECT id,name,fingerprint,metadata,category FROM video_assets').fetchall():
                source=sources.get(row['fingerprint'])
                if not source:unmatched.append(dict(id=row['id'],name=row['name']));continue
                meta=json.loads(row['metadata']);meta.update(store_id=source['store_id'],store_name=store_name(source['store_id']),source_directory=str(Path(source['source']).parent))
                db.execute('UPDATE video_assets SET metadata=?,category=? WHERE id=?',(json.dumps(meta,ensure_ascii=False),row['category'] or source['category'],row['id']))
                mapping.append(dict(asset_id=row['id'],name=row['name'],**source))
    result=dict(assigned=len(mapping),stores=dict(Counter(x['store_id'] for x in mapping)),unmatched=unmatched,mapping=mapping,model_calls=0)
    (report_dir/'store-mapping.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='mapping'},ensure_ascii=False),flush=True)
