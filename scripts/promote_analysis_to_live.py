"""Promote completed real-analysis results into the application's live data.

The application has one data environment. This one-time migration merges the
completed rows from the former acceptance run into ``data/`` without replacing
existing rows or deleting anything. New rows keep their original IDs/timestamps
and the evidence directories are copied alongside them.
"""
import json
import os
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / 'data'
SOURCE = LIVE / 'real-video-acceptance-20261128'


def copy_tree(src, dst):
    if not src.exists() or dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    return True


def table_columns(db, table):
    return [r[1] for r in db.execute(f'PRAGMA table_info({table})')]


def promote_production():
    src_path = SOURCE / 'production' / 'production.db'
    dst_path = LIVE / 'production' / 'production.db'
    src = sqlite3.connect(src_path); src.row_factory = sqlite3.Row
    dst = sqlite3.connect(dst_path); dst.row_factory = sqlite3.Row
    inserted_runs = inserted_clips = copied = skipped = 0
    try:
        # Keep failed runs too: the frontend can then show the actual failure
        # and offer its existing retry action instead of misleadingly calling
        # the asset "未分析".
        rows = src.execute("SELECT * FROM production_visual_runs WHERE status IN ('done','failed')").fetchall()
        dst_ids = {r[0] for r in dst.execute('SELECT id FROM production_visual_runs')}
        asset_fingerprints = {r[0]: r[1] for r in dst.execute('SELECT id,fingerprint FROM video_assets')}
        cols = table_columns(dst, 'production_visual_runs')
        marks = ','.join('?' for _ in cols)
        for row in rows:
            if row['id'] in dst_ids:
                skipped += 1; continue
            if asset_fingerprints.get(row['asset_id']) != row['fingerprint']:
                skipped += 1; continue
            dst.execute(f'INSERT INTO production_visual_runs ({",".join(cols)}) VALUES ({marks})', tuple(row[c] for c in cols))
            inserted_runs += 1; dst_ids.add(row['id'])
            clips = src.execute('SELECT * FROM production_visual_clips WHERE analysis_id=?', (row['id'],)).fetchall()
            ccols = table_columns(dst, 'production_visual_clips')
            cm = ','.join('?' for _ in ccols)
            for clip in clips:
                dst.execute(f'INSERT OR IGNORE INTO production_visual_clips ({",".join(ccols)}) VALUES ({cm})', tuple(clip[c] for c in ccols))
                inserted_clips += 1
            if copy_tree(SOURCE / 'production' / 'visual' / row['id'], LIVE / 'production' / 'visual' / row['id']):
                copied += 1
        dst.commit()
    finally:
        src.close(); dst.close()
    return dict(inserted_runs=inserted_runs, inserted_clips=inserted_clips, copied_evidence_dirs=copied, skipped=skipped)


def promote_reference():
    src_path = SOURCE / 'reference_av.db'; dst_path = LIVE / 'reference_av.db'
    src = sqlite3.connect(src_path); src.row_factory = sqlite3.Row
    dst = sqlite3.connect(dst_path); dst.row_factory = sqlite3.Row
    inserted_preprocess = inserted_learning = inserted_visual = inserted_cases = copied = 0
    try:
        existing_runs = {r[0] for r in dst.execute('SELECT run_id FROM av_analysis_runs')}
        run_cols = table_columns(dst, 'av_analysis_runs')
        snap_cols = table_columns(dst, 'av_source_snapshots')
        shot_cols = table_columns(dst, 'av_shots')
        frame_cols = table_columns(dst, 'av_frames')
        align_cols = table_columns(dst, 'av_alignments')
        for row in src.execute("SELECT * FROM av_analysis_runs WHERE status='done'").fetchall():
            rid = row['run_id']
            if rid not in existing_runs:
                dst.execute(f'INSERT INTO av_analysis_runs ({",".join(run_cols)}) VALUES ({",".join("?" for _ in run_cols)})', tuple(row[c] for c in run_cols))
                snap = src.execute('SELECT * FROM av_source_snapshots WHERE run_id=?', (rid,)).fetchone()
                if snap: dst.execute(f'INSERT OR IGNORE INTO av_source_snapshots ({",".join(snap_cols)}) VALUES ({",".join("?" for _ in snap_cols)})', tuple(snap[c] for c in snap_cols))
                for table, cols, key in [('av_shots',shot_cols,'run_id'),('av_frames',frame_cols,'run_id'),('av_alignments',align_cols,'run_id')]:
                    for child in src.execute(f'SELECT * FROM {table} WHERE {key}=?',(rid,)).fetchall():
                        dst.execute(f'INSERT OR IGNORE INTO {table} ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})', tuple(child[c] for c in cols))
                existing_runs.add(rid); inserted_preprocess += 1
                if copy_tree(SOURCE / 'reference_av' / rid, LIVE / 'reference_av' / rid): copied += 1
        existing_learning = {r[0] for r in dst.execute('SELECT learning_id FROM av_learning_runs')}
        lcols = table_columns(dst, 'av_learning_runs')
        vcols = table_columns(dst, 'av_visual_segments')
        ecols = table_columns(dst, 'av_expression_cases')
        for row in src.execute("SELECT * FROM av_learning_runs WHERE status='done'").fetchall():
            lid = row['learning_id']
            if lid in existing_learning or row['preprocess_id'] not in existing_runs:
                continue
            dst.execute(f'INSERT INTO av_learning_runs ({",".join(lcols)}) VALUES ({",".join("?" for _ in lcols)})', tuple(row[c] for c in lcols)); inserted_learning += 1
            for table, cols, counter in [('av_visual_segments',vcols,'visual'),('av_expression_cases',ecols,'cases')]:
                for child in src.execute(f'SELECT * FROM {table} WHERE learning_id=?',(lid,)).fetchall():
                    dst.execute(f'INSERT OR IGNORE INTO {table} ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})', tuple(child[c] for c in cols))
                    if counter == 'visual': inserted_visual += 1
                    else: inserted_cases += 1
            existing_learning.add(lid)
        dst.commit()
    finally:
        src.close(); dst.close()
    return dict(inserted_preprocess=inserted_preprocess, inserted_learning=inserted_learning,
                inserted_visual_segments=inserted_visual, inserted_expression_cases=inserted_cases,
                copied_evidence_dirs=copied)


def main():
    report = {'production': promote_production(), 'reference': promote_reference()}
    (LIVE / 'real-analysis-promotion.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
