"""Offline visual exclusion groups and use-specific source windows.

This sidecar reuses extracted frames and existing raw_visual vectors. Online
matching reads its small projection; it never decodes images or builds groups.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import numpy as np
from PIL import Image

VERSION = 'visual-layout.1'
SIMILARITY_VERSION = 'perceptual.3'
_LOCK = threading.RLock()


def load(root, full=False):
    try:
        result = json.loads((Path(root) / ('visual-layout.json' if full else 'visual-layout-projection.json')).read_text(encoding='utf8'))
        return result if result.get('version') == VERSION else {'version': VERSION, 'clips': {}}
    except (OSError, ValueError):
        return {'version': VERSION, 'clips': {}}


def projection(clip, layout):
    saved = layout.get('clips', {}).get(clip['clip_id'])
    if not saved:
        return clip
    uses = []
    for use in clip.get('suitable_contents', []):
        ranges = use.get('action_ranges') or saved.get('uses', {}).get(use['use_id'], [])
        use_key=clip['clip_id']+'@'+use['use_id'];known=layout.get('clips',{})
        identity=known.get(use_key,saved)
        uses.append(dict(use, action_ranges=ranges,visual_key=use_key if use_key in known else clip['clip_id'],
            visual_group_id=identity['group_id'],visual_conflicts=identity.get('conflicts',[]),content_key=clip['clip_id'],content_group_id=saved.get('content_group_id',clip['clip_id']),content_conflicts=saved.get('content_conflicts',[])))
    return dict(clip, visual_key=clip['clip_id'],visual_group_id=saved['group_id'], visual_conflicts=saved.get('conflicts',[]),content_key=clip['clip_id'],content_group_id=saved.get('content_group_id',clip['clip_id']),content_conflicts=saved.get('content_conflicts',[]),suitable_contents=uses)


def for_use(clip,content=False):
    """模板使用content=True；原宽泛视觉互斥分支为废案，保留供历史查阅。"""
    if content:
        return dict(clip,visual_key=clip.get('content_key',clip['clip_id']),visual_group_id=clip.get('content_group_id',clip['clip_id']),visual_conflicts=clip.get('content_conflicts',[]))
    selected=next((u for u in clip.get('suitable_contents',[]) if u['use_id']==clip.get('selected_use_id')),None)
    if selected is None:
        matched=next(iter(clip.get('matched_uses',[])),None)
        selected=next((u for u in clip.get('suitable_contents',[]) if matched and u['use_id']==matched['use_id']),matched)
    if selected is None:selected=next(iter(clip.get('suitable_contents',[])),None)
    if selected and selected.get('visual_group_id'):
        return dict(clip,**{key:selected[key] for key in ('visual_key','visual_group_id','visual_conflicts')})
    return clip


def fingerprint(path):
    with Image.open(path) as image:
        gray = np.asarray(image.convert('L').resize((32, 32)), dtype=float)
        k = np.arange(32)
        basis = np.cos(np.pi * (k + .5)[None, :] * k[:, None] / 32)
        values = (basis @ gray @ basis.T)[:8, :8].ravel()[1:]
        bits = values > np.median(values)
        phash = sum(int(bit) << i for i, bit in enumerate(bits))
        colors = np.asarray(image.convert('RGB').resize((8, 8)), dtype=np.uint8)
    return dict(phash=phash, colors=colors.ravel().tolist())


def similar(left, right, semantic=None):
    """废案：宽泛视觉风格互斥。当前模板采用content_groups的实际内容重复关系。"""
    if not left or not right:
        return False
    if semantic is not None and semantic < .60:
        return False
    # Several representative frames cover small camera moves and partial ranges.
    for a in left:
        for b in right:
            distance = (a['phash'] ^ b['phash']).bit_count()
            aa=a['_colors'] if '_colors' in a else np.asarray(a['colors'],dtype=float)
            bb=b['_colors'] if '_colors' in b else np.asarray(b['colors'],dtype=float)
            color = float(np.mean(np.abs(aa-bb))) / 255
            if distance <= 10 and color <= .10 and (semantic is None or semantic >= .60):
                return True
            if semantic is not None and semantic >= .60 and color <= .125 and distance <= 36:
                return True
            if semantic is not None and semantic >= .72 and color <= .23 and distance <= 26:
                return True
    return False


def evidence_ranges(clip, manifest):
    """Existing uses get short windows centered on their real evidence frames."""
    frames = {f['frame_id']: f for f in manifest['frames']}
    result = {}
    for use in clip.get('suitable_contents', []):
        if use.get('action_ranges'):
            result[use['use_id']] = use['action_ranges']
            continue
        ranges = []
        for fid in use.get('evidence_frame_ids', []):
            frame = frames.get(fid)
            if frame is None:
                continue
            center = int(frame['timestamp_ms'])
            lo = max(clip['start_ms'], min(center - 2000, clip['end_ms'] - 4000))
            hi = min(clip['end_ms'], lo + 4000)
            if hi > lo:
                ranges.append(dict(start_ms=lo, end_ms=hi, evidence_frame_ids=[fid]))
        # The final node is often the completed state. Preserve chronological
        # nodes, rather than converting a long process into one opening window.
        if re.search('成套|整套|配好|完成|收尾|选购结果|打包带走', use.get('content','')):
            ranges.reverse()
        result[use['use_id']] = ranges
    return result


def content_groups(entries):
    """Strict content repeats; a shared table or shooting style stays reusable."""
    roots=sorted(cid for cid in entries if '@' not in cid);groups=[];pairs=set()
    for i,cid in enumerate(roots):
        entries[cid]['content_conflicts']=[]
        for other in roots[:i]:
            matches=False
            for a in entries[cid]['samples']:
                for b in entries[other]['samples']:
                    if (a['phash']^b['phash']).bit_count()>6:continue
                    if np.mean(abs(np.asarray(a['colors'],float)-b['colors']))/255<=.06:matches=True;break
                if matches:break
            if matches:
                pairs.add((other,cid));entries[cid]['content_conflicts'].append(other);entries[other]['content_conflicts'].append(cid)
    for cid in roots:
        group=next((g for g in groups if all((other,cid) in pairs for other in g)),None)
        if group is None:group=[];groups.append(group)
        group.append(cid)
    for group in groups:
        gid='CG:'+hashlib.sha256(group[0].encode()).hexdigest()[:20]
        for cid in group:entries[cid]['content_group_id']=gid


def rebuild(root, store, index_path, include=None, generation_id=None):
    root = Path(root)
    with _LOCK:
        prior = load(root,full=True)
        with store.connect() as db:
            rows = db.execute("SELECT id,asset_id,fingerprint,body FROM production_visual_runs WHERE version='v2.0.raw' AND status='done' ORDER BY created_at DESC,rowid DESC").fetchall()
        jobs = {}
        if include:
            jobs[include['asset_id']] = dict(id=include['id'], asset_id=include['asset_id'], fingerprint=include['fingerprint'], body=include['result'])
        for row in rows:
            if row['asset_id'] not in jobs:
                jobs[row['asset_id']] = dict(row, body=json.loads(row['body']))
        entries = {}; extracted = 0; changed=set()
        for job in jobs.values():
            body = job['body']; saved = body.get('preprocess')
            if not saved:
                continue
            folder = (root / saved['directory']).resolve()
            if not folder.is_relative_to(root.resolve()):
                raise ValueError('视觉分组证据路径无效')
            manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
            if manifest.get('source_sha256') != job['fingerprint']:
                raise ValueError('视觉分组源指纹已变化')
            for clip in body.get('clips', []):
                cid = job['id'] + ':' + clip['clip_id']
                key = hashlib.sha256(json.dumps([job['fingerprint'], saved['manifest_hash'], clip], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                cached = prior['clips'].get(cid)
                if cached and cached.get('key') == key:
                    entries[cid] = dict(cached)
                else:
                    frames = [f for f in manifest['frames'] if clip['start_ms'] <= f['timestamp_ms'] < clip['end_ms']]
                    positions = sorted(set(round((len(frames)-1)*x/4) for x in range(5))) if frames else []
                    entries[cid] = dict(key=key, asset_id=job['asset_id'], samples=[fingerprint(folder/frames[i]['image_path']) for i in positions],uses=evidence_ranges(clip, manifest))
                    changed.add(cid);extracted += 1
                for use_id,ranges in entries[cid]['uses'].items():
                    if not ranges:continue
                    uid=cid+'@'+use_id;key_use=key+json.dumps(ranges[:1],sort_keys=True)
                    cached_use=prior['clips'].get(uid)
                    if cached_use and cached_use.get('key')==key_use:
                        entries[uid]=dict(cached_use);continue
                    span=ranges[0];frames=[f for f in manifest['frames'] if span['start_ms']<=f['timestamp_ms']<span['end_ms']]
                    positions=sorted(set(round((len(frames)-1)*x/2) for x in range(3))) if frames else []
                    entries[uid]=dict(key=key_use,asset_id=job['asset_id'],samples=[fingerprint(folder/frames[i]['image_path']) for i in positions],uses={})
                    changed.add(uid);extracted+=1
        vectors = {}; identity=None
        if Path(index_path).exists():
            with closing(sqlite3.connect('file:' + Path(index_path).resolve().as_posix() + '?mode=ro', uri=True)) as db:
                gid=generation_id or next(iter(db.execute("SELECT generation_id FROM vector_active WHERE kind='raw_visual'")),[None])[0]
                identity=next(iter(db.execute('SELECT provider_model_id FROM vector_generations WHERE generation_id=?',(gid,))),[None])[0]
                for cid, value in db.execute('SELECT document_id,vector FROM vector_documents WHERE generation_id=?',(gid,)):
                    vectors[cid] = np.frombuffer(value, dtype='<f4')
        for uid in entries:
            if '@' in uid and uid.split('@')[0] in vectors:vectors[uid]=vectors[uid.split('@')[0]]
        prepared={cid:[dict(sample,_colors=np.asarray(sample['colors'],dtype=float)) for sample in entry['samples']] for cid,entry in entries.items()}
        ids = sorted(entries); groups=[]; pairs=set()
        for i,cid in enumerate(ids):
            entries[cid]['conflicts']=[]
            for other in ids[:i]:
                if cid not in changed and other not in changed and prior.get('embedding_identity')==identity and prior.get('similarity_version')==SIMILARITY_VERSION:
                    matches=other in prior['clips'][cid].get('conflicts',[])
                else:
                    semantic = float(vectors[cid] @ vectors[other]) if cid in vectors and other in vectors else None
                    matches=similar(prepared[cid],prepared[other],semantic)
                if matches:
                    pairs.add((other,cid));entries[cid]['conflicts'].append(other);entries[other]['conflicts'].append(cid)
        # Complete-link membership prevents A~B~C chains from turning an entire
        # store library into a single exclusion group when A and C look different.
        for cid in ids:
            matched=None
            for group in groups:
                for other in group:
                    if (other,cid) not in pairs:
                        break
                else:
                    matched=group;break
            if matched is None:
                matched=[];groups.append(matched)
            matched.append(cid)
        for group in groups:
            gid='VG:' + hashlib.sha256(group[0].encode()).hexdigest()[:20]
            for cid in group:entries[cid]['group_id']=gid
        content_groups(entries)
        result = dict(version=VERSION, similarity_version=SIMILARITY_VERSION, embedding_identity=identity, clips=entries, group_count=len({e['group_id'] for e in entries.values()}))
        root.mkdir(parents=True, exist_ok=True)
        target = root / 'visual-layout.json'; temp = target.with_suffix('.tmp')
        temp.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
        os.replace(temp, target)
        online=dict(version=VERSION,clips={cid:{k:value for k,value in entry.items() if k in ('group_id','uses','conflicts','content_group_id','content_conflicts')} for cid,entry in entries.items()},group_count=result['group_count'])
        target=root/'visual-layout-projection.json';temp=target.with_suffix('.tmp')
        temp.write_text(json.dumps(online,ensure_ascii=False,separators=(',',':')),encoding='utf8');os.replace(temp,target)
        return dict(clips=sum('@' not in cid for cid in entries), use_windows=sum('@' in cid for cid in entries), groups=result['group_count'], refreshed_clips=extracted, joined_edges=len(entries)-len(groups))
