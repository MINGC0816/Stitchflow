"""本地口播转写 CLI：不访问 TikHub，不调用 OCR/LLM。"""
from __future__ import annotations
from app.paths import PROJECT_ROOT

import argparse
import json
import sys
from pathlib import Path

from app.media.transcription_engine import available_videos, media_in_data, transcript_one
from app.media.transcription_store import TranscriptStore

ROOT = PROJECT_ROOT


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='本地 MP4 -> 口播文字 + 时间戳，离线运行。')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--list', action='store_true', help='列出 data/ 下可处理的 MP4；无需模型或 FFmpeg')
    mode.add_argument('--media', action='append', metavar='REL_PATH',
                      help='data/ 内的 MP4 相对路径；可多次传入，最多 10 条')
    parser.add_argument('--model', choices=['qwen3-asr-1.7b'], default=None,
                        help='本地 Qwen3-ASR 模型（默认 Qwen3-ASR-1.7B）')
    parser.add_argument('--force', action='store_true', help='强制重识别并覆盖同一视频已有转写')
    return parser.parse_args(argv)


def main(argv=None, *, root=ROOT):
    args = parse_args(argv)
    data = root / 'data'
    store = TranscriptStore(data / 'collections.db')
    if args.list:
        print(json.dumps(available_videos(data), ensure_ascii=True, indent=2))
        return 0
    if not 1 <= len(args.media) <= 10:
        print('Choose between one and ten local video files.', file=sys.stderr)
        return 2
    try:
        requested = [(media_in_data(data, name)[1],name) for name in args.media]
        if len({entry[0] for entry in requested}) != len(requested):
            raise ValueError('同批次不可重复处理相同作品 ID。')
        errors = 0
        for video_id, name in requested:
            try:
                result = transcript_one(data,name,store,model=args.model,force=args.force,
                                        stage=lambda stage: print(f'[{video_id}] {stage}',file=sys.stderr))
                print(json.dumps({'video_id':video_id,'status':result['status'],
                                  'segments':len(result['segments']),'cached':result['cached'],
                                  'export_dir':f'data/transcripts/{video_id}'},ensure_ascii=True))
            except Exception as error:
                errors += 1
                print(json.dumps({'video_id':video_id,'error':str(error).splitlines()[0][:250]},ensure_ascii=True),file=sys.stderr)
        return 1 if errors else 0
    except (ValueError,OSError) as error:
        print(str(error),file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
