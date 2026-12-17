"""离线 MP4 -> WAV -> Qwen3-ASR + ForcedAligner 精确时间戳。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from itertools import chain
from pathlib import Path

from app.media.transcription_store import TranscriptStore
from app.media.qwen_asr_client import QwenASRError, client_for

VIDEO_NAME = re.compile(r'^(?:douyin-(\d{15,22})|(xhs-[0-9a-f]{24})|(wechat-[0-9]{1,20}))\.mp4$', re.IGNORECASE)
VIDEO_ID = re.compile(r'^(?:\d{15,22}|xhs-[0-9a-f]{24}|wechat-[0-9]{1,20})$')


class TranscriptionError(RuntimeError):
    pass


def media_in_data(data_dir: Path, relative: str) -> tuple[Path, str]:
    """只接受 data/ 内已下载的视频；拒绝目录跳出/符号链接/任意其他格式。"""
    root = data_dir.resolve()
    if not isinstance(relative, str) or len(relative) > 800 or '\x00' in relative:
        raise ValueError('无效的本地视频路径。')
    requested = Path(relative.replace('\\', '/'))
    if requested.is_absolute() or '..' in requested.parts or not requested.parts:
        raise ValueError('仅允许选择 data/ 中的视频。')
    matched = VIDEO_NAME.fullmatch(requested.name)
    if not matched:
        raise ValueError('仅支持已下载的抖音、小红书或微信视频号 MP4。')
    candidate = data_dir / requested
    if candidate.is_symlink() or any(parent.is_symlink() for parent in list(candidate.parents) if parent != root):
        raise ValueError('不允许软链接视频。')
    path = candidate.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('本地视频不存在或不在 data/ 目录内。')
    if path.stat().st_size < 128:
        raise ValueError('MP4 文件太小，可能下载不完整。')
    return path, (matched.group(1) or matched.group(2) or matched.group(3)).lower()


def available_videos(data_dir: Path, limit=200):
    """本地文件列表。包括 data/real_tests 的测试视频，不访问网络。"""
    root = data_dir.resolve()
    rows = []
    # 只有归档目录下的 MP4，不扫描其他磁盘。
    for path in chain(data_dir.rglob('douyin-*.mp4'), data_dir.rglob('xhs-*.mp4'),
                      data_dir.rglob('wechat-*.mp4')):
        if len(rows) >= 3000:
            break
        try:
            relative = path.relative_to(data_dir).as_posix()
            local, video_id = media_in_data(data_dir, relative)
            stat = local.stat()
            rows.append({'video_id': video_id, 'media_path': relative,
                         'byte_size': stat.st_size, 'modified_at': stat.st_mtime})
        except (ValueError, OSError):
            continue
    # 保留多次下载的不同本地文件，优先较新的。
    return sorted(rows, key=lambda x: x['modified_at'], reverse=True)[:limit]


def choose_ffmpeg():
    native = shutil.which('ffmpeg')
    if native:
        return native
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, OSError) as error:
        raise TranscriptionError('找不到 FFmpeg。请检查 ffmpeg -version 或安装 imageio-ffmpeg。') from error


def local_setting(name: str, root: Path, default: str = ''):
    """Read safe ASR settings from env or project .env, without exporting API keys."""
    value = os.environ.get(name)
    if value is not None:
        return value.strip()
    path = root / '.env'
    if path.is_file():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if line.lstrip().startswith('#') or '=' not in line:
                continue
            key, value = line.split('=',1)
            if key.strip() == name:
                return value.strip().strip('"\'')
    return default


def _model_selection(root: Path, model: str | None = None):
    selected = (model or 'qwen3-asr-1.7b').strip().lower()
    if selected not in ('qwen3-asr-1.7b','qwen3'):
        raise ValueError('当前仅支持 Qwen3-ASR-1.7B。')
    return 'Qwen3-ASR-1.7B + Qwen3-ForcedAligner-0.6B'


def convert_audio(media: Path, wav: Path, ffmpeg_path: str | None = None):
    ffmpeg = ffmpeg_path or choose_ffmpeg()
    wav.parent.mkdir(parents=True, exist_ok=True)
    command = [ffmpeg, '-hide_banner','-loglevel','error','-nostdin','-y',
               '-i',str(media),'-map','0:a:0','-vn','-ac','1','-ar','16000',
               '-c:a','pcm_s16le',str(wav)]
    try:
        run = subprocess.run(command,capture_output=True,text=True,errors='replace',timeout=900)
    except subprocess.TimeoutExpired as error:
        raise TranscriptionError('FFmpeg 音频提取超时。') from error
    except OSError as error:
        raise TranscriptionError('FFmpeg 运行失败，请检查本地安装。') from error
    if run.returncode:
        message = run.stderr.lower()
        if 'matches no streams' in message or 'does not contain any stream' in message:
            return False
        raise TranscriptionError('FFmpeg 提取音轨失败：' + run.stderr.strip().splitlines()[-1][:200]
                                 if run.stderr.strip() else 'FFmpeg 音频提取失败。')
    if not wav.is_file() or wav.stat().st_size <= 44:
        raise TranscriptionError('音轨为空或提取不完整。')
    return True


def _timecode(value):
    ms = max(0, round(float(value)*1000))
    h, remain = divmod(ms, 3600000)
    m, remain = divmod(remain, 60000)
    s, ms = divmod(remain, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def to_srt(segments):
    return ''.join(f"{i}\n{_timecode(row['start'])} --> {_timecode(row['end'])}\n{row['text']}\n\n"
                   for i,row in enumerate(segments, 1))


def _atomic_write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name+'.part')
    try:
        temp.write_text(content,encoding='utf-8')
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def publish_files(data_dir, record):
    root = data_dir / 'transcripts' / record['video_id']
    # JSON 对应原始识别结果，便于按时间戳抽查；不包含 Token 或播放链接。
    exported = {k:record[k] for k in ('video_id','media_path','model','language','duration',
                                       'status','raw_text','segments')}
    _atomic_write(root/'transcript.json',json.dumps(exported,ensure_ascii=False,indent=2)+'\n')
    _atomic_write(root/'transcript.txt',record['raw_text']+'\n' if record['raw_text'] else '')
    _atomic_write(root/'transcript.srt',to_srt(record['segments']))


def transcript_one(data_dir: Path, media_path: str, store: TranscriptStore,
                   model: str | None = None, force=False, stage=None, asr_factory=None,
                   ffmpeg_path=None):
    """同步转写一条；异步队列在 HTTP 层提供。asr_factory/ffmpeg_path 用于纯离线测试。"""
    data_dir = Path(data_dir)
    path, video_id = media_in_data(data_dir, media_path)
    media_relative = path.relative_to(data_dir.resolve()).as_posix()
    stat = path.stat()
    selected_model = _model_selection(data_dir.parent, model)
    cached = store.get(video_id)
    if (not force and cached and cached['media_path'] == media_relative and
        cached['media_size'] == stat.st_size and cached['media_mtime_ns'] == stat.st_mtime_ns and
        cached['model'] == selected_model and cached['status'] in ('done','no_speech')):
        record = {**cached, 'segments': [{'start':s['start'],'end':s['end'],'text':s['raw_text']}
                                           for s in cached['segments']]}
        publish_files(data_dir, record)
        return {**record, 'cached': True}
    wav = data_dir / 'transcripts' / video_id / 'audio.wav'
    try:
        if stage: stage('正在使用 FFmpeg 提取完整音轨')
        has_audio = convert_audio(path,wav,ffmpeg_path)
        duration = 0.0
        segments = []
        language = 'zh'
        if has_audio:
            if asr_factory:  # Retained only for lightweight engine tests.
                asr = asr_factory(selected_model)
                raw_segments, info = asr.transcribe(str(wav),language='zh',vad_filter=True,
                                                    beam_size=3,condition_on_previous_text=False)
                duration = max(0.0,float(info.duration or 0))
                for segment in raw_segments:
                    text = str(segment.text).strip()
                    start, end = max(0.0,float(segment.start)),max(0.0,float(segment.end))
                    if text and end > start:
                        segments.append({'start':round(start,3),'end':round(end,3),'text':text})
            else:
                try:
                    result = client_for(data_dir.parent).transcribe(wav, stage=stage)
                except QwenASRError as error:
                    raise TranscriptionError(str(error)) from error
                duration = max(0.0,float(result.get('duration') or 0))
                language = result.get('language') or 'Chinese'
                for segment in result.get('segments') or []:
                    text = str(segment.get('text') or '').strip()
                    start = max(0.0,float(segment.get('start') or 0))
                    end = max(0.0,float(segment.get('end') or 0))
                    if text and end > start:
                        segments.append({'start':round(start,3),'end':round(end,3),'text':text})
        text = '\n'.join(s['text'] for s in segments)
        record = {'video_id':video_id,'media_path':media_relative,
                  'media_size':stat.st_size,'media_mtime_ns':stat.st_mtime_ns,
                  'model':selected_model,'language':language,'duration':round(duration,3),
                  'status':'done' if segments else 'no_speech','raw_text':text,
                  'segments':segments}
        if stage: stage('正在保存逐句时间戳及 TXT/SRT/JSON')
        publish_files(data_dir,record)
        store.save(record)
        return {**record, 'cached': False}
    finally:
        if local_setting('FASHION_KEEP_AUDIO',data_dir.parent,'0') != '1':
            wav.unlink(missing_ok=True)

