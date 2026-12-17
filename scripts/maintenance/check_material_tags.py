"""Report tagging gaps that stop 视频创作 from finding differentiated footage.

Usage:
    python -m scripts.maintenance.check_material_tags
    python -m scripts.maintenance.check_material_tags --store gaoxin
"""
from __future__ import annotations

import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.video.video_product_sequence import OCCUPATION_PROFILES, OUTFIT_PROFILES, OUTFIT_NEEDS

OCCUPATION_NAMES = {o for o, _p, _l in OCCUPATION_PROFILES}
KNOWN = set()
for _occupation, _pattern, _labels in OCCUPATION_PROFILES:
    KNOWN.update(_labels)
for _pattern, _labels in OUTFIT_PROFILES:
    KNOWN.update(_labels)
for _pattern, _labels in OUTFIT_NEEDS:
    KNOWN.update(_labels)

# Every customer story needs these beats; missing them fails assembly.
REQUIRED_SCENES = ('门店空镜', '顾客出门')
USEFUL_SCENES = ('服装展示', '衣物细节', '叠穿搭配', '整理叠衣', '熨烫',
                 '打包发货', '配货', '扫码核对', '试穿', '日常出行')


def split(tags):
    scenes, jobs, stray = [], [], []
    for tag in tags or []:
        text = str(tag).strip()
        if text.startswith(('场景：', '场景:')):
            scenes.append(text[3:].strip())
        elif text.startswith(('职业：', '职业:')):
            jobs.append(text[3:].strip())
        else:
            stray.append(text)
    return scenes, jobs, stray


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', default='data/production/production.db')
    parser.add_argument('--store', default='')
    args = parser.parse_args()

    db = sqlite3.connect(args.data)
    db.row_factory = sqlite3.Row
    rows = db.execute('SELECT id, name, tags, metadata FROM video_assets').fetchall()

    by_store = collections.defaultdict(list)
    for row in rows:
        meta = json.loads(row['metadata'] or '{}')
        by_store[meta.get('store_id') or '(未归属)'].append(row)

    for store in sorted(by_store):
        if args.store and store != args.store:
            continue
        assets = by_store[store]
        scene_counts, job_counts = collections.Counter(), collections.Counter()
        no_prefixed = 0
        unknown_style = collections.Counter()
        for row in assets:
            scenes, jobs, stray = split(json.loads(row['tags'] or '[]'))
            if not scenes and not jobs:
                no_prefixed += 1
            scene_counts.update(scenes)
            job_counts.update(jobs)
            for tag in stray:
                pass
        print('=' * 62)
        print(f'店铺 {store}  素材 {len(assets)} 个')
        print(f'  无 职业：/场景： 前缀的素材: {no_prefixed} 个'
              f'{"  ← 不会进入创作检索" if no_prefixed else ""}')
        missing_required = [s for s in REQUIRED_SCENES if not scene_counts.get(s)]
        if missing_required:
            print(f'  ✗ 缺少结构必需场景: {"、".join(missing_required)}')
            print('    （每支视频都需要开头空镜和顾客出门，否则报素材不足）')
        else:
            print('  ✓ 结构必需场景齐备')
        print('  --- 场景覆盖 ---')
        for scene in USEFUL_SCENES:
            count = scene_counts.get(scene, 0)
            mark = '✓' if count else '✗'
            print(f'    {mark} {scene:8s} {count:4d}')
        print('  --- 职业标签覆盖 ---')
        if job_counts:
            for name, count in job_counts.most_common():
                # A job name is itself a scoring key (weight 24), so it is valid.
                valid = name in KNOWN or name in OCCUPATION_NAMES
                flag = '' if valid else '  ⚠ 不在系统词表'
                print(f'    {name:12s} {count:4d}{flag}')
        else:
            print('    (无)  ← 素材没有人群定向，只能按动作选，容易跨视频复用')

        # Which occupations have no素材 at all.
        covered = set(job_counts)
        uncovered = [o for o, _p, labels in OCCUPATION_PROFILES
                     if not ({o} | set(labels)) & set(job_counts)]
        if uncovered:
            print(f'  --- 未覆盖职业 {len(uncovered)} 个 ---')
            print('    ' + '、'.join(uncovered[:12]) + ('…' if len(uncovered) > 12 else ''))
    print('=' * 62)
    print(f'系统认得的风格标签 {len(KNOWN)} 个:')
    print('  ' + ' '.join(sorted(KNOWN)))


if __name__ == '__main__':
    main()
