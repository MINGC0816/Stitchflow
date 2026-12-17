"""Long-lived Qwen3-ASR GPU worker using a JSON-lines protocol.

This file is executed by the isolated deps/qwen-asr-env interpreter.  It never
writes the application database; the main process commits a complete result.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault('HF_HUB_OFFLINE', '1')
os.environ.setdefault('TRANSFORMERS_OFFLINE', '1')
os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')

MODEL = None
ALIGNER = None
STRONG_END = re.compile(r'[。！？!?]$')
WEAK_END = re.compile(r'[，,；;：:]$')
ASCII_WORD = re.compile(r'[A-Za-z0-9]')
PUNCTUATION = set('，。！？；：、,.!?;:“”‘’（）()【】[]《》<>…—-~～')


def emit(request_id, kind, **values):
    print(json.dumps({'id': request_id, 'type': kind, **values}, ensure_ascii=False), flush=True)


def load_model(model_dir: Path, aligner_dir: Path):
    global MODEL, ALIGNER
    if MODEL is not None:
        return MODEL
    import torch
    from qwen_asr import Qwen3ASRModel

    if not torch.cuda.is_available():
        raise RuntimeError('Qwen3-ASR 需要可用的 NVIDIA CUDA GPU。')
    if not (model_dir / 'config.json').is_file():
        raise RuntimeError('Qwen3-ASR-1.7B 本地模型不完整。')
    if not (aligner_dir / 'config.json').is_file():
        raise RuntimeError('Qwen3-ForcedAligner-0.6B 本地模型不完整。')
    if ALIGNER is not None:
        ALIGNER = None
        torch.cuda.empty_cache()
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    MODEL = Qwen3ASRModel.from_pretrained(
        str(model_dir),
        forced_aligner=str(aligner_dir),
        device_map='cuda:0',
        dtype=dtype,
        max_inference_batch_size=1,
        max_new_tokens=2048,
        forced_aligner_kwargs={'device_map': 'cuda:0', 'dtype': dtype},
        local_files_only=True,
    )
    return MODEL


def load_aligner(aligner_dir: Path):
    """Return the forced aligner (reusing MODEL.forced_aligner when loaded, or loading lightweight 0.6B aligner)."""
    global ALIGNER
    if MODEL is not None and getattr(MODEL, 'forced_aligner', None) is not None:
        return MODEL.forced_aligner
    if ALIGNER is not None:
        return ALIGNER
    import torch
    from qwen_asr import Qwen3ForcedAligner

    if not torch.cuda.is_available():
        raise RuntimeError('Qwen3-ForcedAligner 需要可用的 NVIDIA CUDA GPU。')
    if not (aligner_dir / 'config.json').is_file():
        raise RuntimeError('Qwen3-ForcedAligner-0.6B 本地模型不完整。')
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    ALIGNER = Qwen3ForcedAligner.from_pretrained(
        str(aligner_dir),
        dtype=dtype,
        device_map='cuda:0',
        local_files_only=True,
    )
    return ALIGNER


def join_units(units):
    text = ''
    for unit in units:
        token = unit['text'].strip()
        if not token:
            continue
        if text and ASCII_WORD.search(text[-1]) and ASCII_WORD.match(token[0]):
            text += ' '
        text += token
    return text.strip()


def clean_alignment(items, duration):
    cleaned = []
    for item in items:
        token = str(item.text).strip()
        if not token:
            continue
        start = min(duration, max(0.0, float(item.start_time)))
        end = min(duration, max(start, float(item.end_time)))
        if cleaned and start < cleaned[-1]['start']:
            start = cleaned[-1]['start']
        cleaned.append({'text': token, 'start': round(start, 3), 'end': round(end, 3)})
    for index, item in enumerate(cleaned):
        if item['end'] <= item['start']:
            next_start = cleaned[index + 1]['start'] if index + 1 < len(cleaned) else duration
            item['end'] = round(min(duration, max(item['start'] + 0.08, next_start)), 3)
    return cleaned


def attach_punctuation(transcript, items):
    """Put punctuation omitted by ForcedAligner back on its preceding unit."""
    raw = str(transcript or '')
    cursor = 0
    restored = []
    for source in items:
        item = dict(source)
        needed = sum(1 for char in item['text'] if not char.isspace() and char not in PUNCTUATION)
        consumed = 0
        while cursor < len(raw) and consumed < needed:
            char = raw[cursor]
            cursor += 1
            if not char.isspace() and char not in PUNCTUATION:
                consumed += 1
        suffix = ''
        while cursor < len(raw) and (raw[cursor].isspace() or raw[cursor] in PUNCTUATION):
            if raw[cursor] in PUNCTUATION:
                suffix += raw[cursor]
            cursor += 1
        item['text'] = item['text'] + suffix
        restored.append(item)
    return restored


def sentence_segments(items):
    """Combine aligned characters/words using punctuation and acoustic pauses."""
    segments = []
    current = []
    for index, item in enumerate(items):
        current.append(item)
        text = join_units(current)
        next_start = items[index + 1]['start'] if index + 1 < len(items) else None
        gap = max(0.0, next_start - item['end']) if next_start is not None else 0.0
        span = max(0.0, item['end'] - current[0]['start'])
        count = len(text)
        boundary = (
            STRONG_END.search(item['text']) is not None
            or gap >= 0.75
            or (WEAK_END.search(item['text']) is not None and (gap >= 0.20 or span >= 3.0 or count >= 18))
            or span >= 15.0
            or count >= 60
            or next_start is None
        )
        if boundary and text:
            segments.append({'start': round(current[0]['start'], 3),
                             'end': round(max(x['end'] for x in current), 3),
                             'text': text})
            current = []
    return segments


def _align_one(aligner, audio: Path, text: str, language: str = 'Chinese'):
    import soundfile as sf
    if not audio.is_file():
        raise RuntimeError(f'待对齐音频不存在：{audio}')
    duration = float(sf.info(str(audio)).duration)
    clean_text = str(text or '').strip()
    if not clean_text or duration <= 0.02:
        return round(duration, 3), []
    aligned_batch = aligner.align(audio=str(audio), text=clean_text, language=language)
    items = list(aligned_batch[0]) if aligned_batch else []
    units = clean_alignment(items, duration)
    return round(duration, 3), units


def process(request):
    request_id = request['id']
    action = request.get('action') or 'transcribe'
    aligner_dir = Path(request['aligner_dir']).resolve()
    if action == 'align':
        aligner = load_aligner(aligner_dir)
        language = request.get('language') or 'Chinese'
        if 'items' in request:
            results = []
            for entry in request.get('items') or []:
                dur, units = _align_one(aligner, Path(entry['audio']).resolve(), entry.get('text') or '', language)
                results.append({'audio': str(entry['audio']), 'duration': dur, 'units': units})
            emit(request_id, 'result', results=results)
            return
        dur, units = _align_one(aligner, Path(request['audio']).resolve(), request.get('text') or '', language)
        emit(request_id, 'result', duration=dur, units=units, aligned_count=len(units))
        return

    audio = Path(request['audio']).resolve()
    model_dir = Path(request['model_dir']).resolve()
    if not audio.is_file():
        raise RuntimeError('待识别 WAV 文件不存在。')
    emit(request_id, 'progress', stage='正在加载本地 Qwen3-ASR 与时间戳模型')
    model = load_model(model_dir, aligner_dir)
    emit(request_id, 'progress', stage='Qwen3-ASR 正在识别中文并生成精确时间戳')
    import soundfile as sf
    duration = float(sf.info(str(audio)).duration)
    result = model.transcribe(
        audio=str(audio),
        language='Chinese',
        context='女装穿搭、服装介绍、商品讲解、直播口播相关词汇。',
        return_time_stamps=True,
    )[0]
    items = list(result.time_stamps.items) if result.time_stamps is not None else []
    aligned = attach_punctuation(result.text, clean_alignment(items, duration))
    emit(request_id, 'progress', stage='正在根据标点和语音停顿智能断句')
    segments = sentence_segments(aligned)
    raw_text = '\n'.join(segment['text'] for segment in segments)
    emit(request_id, 'result', language=result.language or 'Chinese',
         duration=round(duration, 3), raw_text=raw_text, segments=segments,
         units=aligned, aligned_count=len(aligned))


def main():
    for line in sys.stdin:
        try:
            request = json.loads(line)
            process(request)
        except Exception as error:
            request_id = locals().get('request', {}).get('id', '')
            emit(request_id, 'error', error=str(error).splitlines()[0][:500])


if __name__ == '__main__':
    main()
