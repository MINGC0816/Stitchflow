"""Copy confirmed clips' original files to the integration-only archive."""
import argparse
import json
import shutil
from datetime import date

from app.paths import PROJECT_ROOT
from app.production.production_media import fingerprint
from app.production.production_store import ProductionStore
from app.production.production_stores import STORES, store_id
from app.video.video_material_integration import (
    POV_CATEGORY, STAGE_DIRECTORIES, archive_root, clips,
)


def archive(store, day):
    store_id(store)
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('日期格式应为 YYYY-MM-DD')
    production_root = PROJECT_ROOT / 'data' / 'production'
    database = ProductionStore(production_root / 'production.db')
    folder = archive_root(store) / day
    for stage in STAGE_DIRECTORIES.values():
        (folder / stage).mkdir(parents=True, exist_ok=True)
    index = folder / '核对清单.json'
    entries = json.loads(index.read_text(encoding='utf-8')) if index.is_file() else []
    numbers = {item['outfit_id']:item['number'] for item in entries}
    rows = clips(database, store, POV_CATEGORY)
    selected = {}
    for row in rows:
        if (not row.get('confirmed_stage') or not row.get('outfit_id') or
                not str(row.get('shoot_batch') or '').startswith(day)):
            continue
        selected.setdefault(row['outfit_id'], {}).setdefault(row['stage'], row)
    for outfit, stages in sorted(selected.items()):
        if not {'pick', 'fold'} <= stages.keys():
            continue
        number = numbers.setdefault(outfit, max(numbers.values(), default=0)+1)
        for stage, clip in stages.items():
            if any(item['outfit_id']==outfit and item['stage']==stage for item in entries):
                continue
            source = production_root / clip['path']
            suffix = source.suffix.lower()
            label = STAGE_DIRECTORIES[stage]
            target = folder / label / f'款式{number}_{label}{suffix}'
            if target.exists():
                if fingerprint(target) != fingerprint(source):
                    raise FileExistsError(f'归档文件已存在且内容不同：{target}')
            else:
                temporary = target.with_suffix(suffix+'.tmp')
                shutil.copy2(source, temporary)
                temporary.replace(target)
            entries.append(dict(asset_id=clip['asset_id'], outfit_id=outfit, number=number,
                                description=outfit.split(' ',1)[-1], stage=stage, suffix=suffix,
                                start_ms=clip['start_ms'], end_ms=clip['end_ms'],
                                file_size=target.stat().st_size, file_mtime_ns=target.stat().st_mtime_ns))
    pending = index.with_suffix('.tmp')
    pending.write_text(json.dumps(entries, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    pending.replace(index)
    return len(entries)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('store', choices=[store['id'] for store in STORES])
    parser.add_argument('date')
    args = parser.parse_args()
    print(archive(args.store, args.date))
