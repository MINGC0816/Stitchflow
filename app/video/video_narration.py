"""Voice-over and background music for export, spoken continuously in natural whole sentences.

Comma-linked script segments are merged into complete sentences before synthesis
so Qwen3-TTS preserves natural human breath, phrasing, and intonation, while
sentences flow continuously with short natural breath pauses (never 1-2s dead air)
and subtitle timings stay millisecond-synced to every spoken segment.

Engines
  qwen3  (default) Local Qwen3-TTS (1.7B-Base for voice clone when active-clone.wav
         is present, or 1.7B-CustomVoice otherwise), runs on local GPU in
         deps/qwen-tts-env (scripts/maintenance/qwen_tts_worker.py).
  edge   Microsoft zh-CN-XiaoxiaoNeural via edge-tts (online service); kept as
         an alternative.
Clips are cached by (engine settings, text), so re-exports do not repeat work.
"""
import asyncio
import contextlib
import hashlib
import json
import math
import os
import subprocess
import threading
import uuid
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None

_LOCAL_TTS_LOCK = threading.Lock()
_PREVIEW_BUILD_LOCKS = {}
_PREVIEW_BUILD_LOCKS_GUARD = threading.Lock()
_MEASURE_CACHE = {}
_MEASURE_CACHE_LOCK = threading.Lock()


def _preview_key_lock(key):
    with _PREVIEW_BUILD_LOCKS_GUARD:
        lock = _PREVIEW_BUILD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PREVIEW_BUILD_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def _cache_lock(cache_dir):
    """Serialize local GPU TTS synthesis across threads and processes to prevent temp-file races and double GPU loads."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with _LOCAL_TTS_LOCK:
        if fcntl is None:
            yield
            return
        lock_path = cache_dir / '.qwen3.lock'
        with lock_path.open('a+b') as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _unique_part(path):
    """Unique staging filename so concurrent writers never collide on a shared .part file."""
    return path.with_name(f'{path.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.part{path.suffix}')

from app.paths import PROJECT_ROOT
from app.shared.venv_python import venv_python
from app.production.production_media import binary, run

ENGINE = 'qwen3'
QWEN = dict(model_dir=PROJECT_ROOT / 'models/qwen3-tts-12hz-1.7b-customvoice',
            python=venv_python(PROJECT_ROOT, 'qwen-tts-env'),
            # Closest local match to the benchmark creator's voice (speaker-embedding test, 2026-12-05).
            speaker='Vivian',
            instruct='像抖音种草博主对着镜头跟好朋友聊天推荐衣服，口语化，轻松自然，带一点笑意，正常人日常聊天的从容语速，句子之间有自然的换气停顿，不要播音腔，不要念稿感')
VOICE = 'zh-CN-XiaoxiaoNeural'
MIN_RATE, MAX_RATE = -15, 40      # percent (edge); keeps the voice natural
MIN_TEMPO = 0.94                  # tiny ceiling nudge only for outlier fast lines (preserves 100% pure neural timbre)
MAX_STRETCH = 1.18                # local engine: gentle time-stretch ceiling (avoids distortion)
TARGET_MAX_CPS = 5.35             # keep native 1.0x Qwen3-TTS cadence (~4.6-5.2 ch/s); never double-stretch vowels
REF_MAX_CPS = 5.40                # gently pace fast reference prompts (~6.7 -> 5.38 ch/s) so TTS speaks natively at human pace
REF_MIN_TEMPO = 0.80              # calibrated on auditioned Sample B: crisp, warm, natural human rhythm
FILL = .96                        # target share of each slot that speech occupies
COMMA_PAUSE_MS = 180              # used only by edge engine when clauses are synthesized separately
SENTENCE_PAUSE_MS = 300           # crisp natural human breath between complete sentences (0.30s)
INTRO_LEAD_MS = 150               # crisp 0.15s breath right after 3-frame (0.10s) instant-cut cover before voice enters
OUTRO_TAIL_MS = 350               # short breathing room after final word before video ends
# Trim leading/trailing dead air at -38dB (cleanly removes clone noise-floor lead/tail while preserving soft endings).
SILENCE_TRIM_FILTER = (
    'silenceremove=start_periods=1:start_duration=0.02:start_threshold=-38dB:start_silence=0.02,'
    'areverse,'
    'silenceremove=start_periods=1:start_duration=0.02:start_threshold=-38dB:start_silence=0.04,'
    'areverse'
)
SAMPLE_RATE = 48000
VOICE_LUFS = -16                  # typical short-video speech loudness
MUSIC_LUFS = -21.5                # matched to 博主讲解 BGM loudness (clearly audible boutique bed under -16 LUFS voice)
MUSIC_DUCK = 'sidechaincompress=threshold=0.09:ratio=1.45:attack=45:release=450:knee=6'
CROSSFADE = 3                     # seconds, when a short track has to loop


def duration_ms(path):
    out = run([binary('ffprobe'), '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)], 60)
    return round(float(json.loads(out)['format']['duration']) * 1000)


# ---- edge (online) -------------------------------------------------------

def synthesize(text, voice, rate, target):
    import edge_tts
    async def speak():
        await edge_tts.Communicate(text, voice, rate=f'{rate:+d}%').save(str(target))
    asyncio.run(speak())
    if not target.is_file() or target.stat().st_size == 0:
        raise ValueError('配音生成失败：' + text[:20])


def spoken(cache, text, voice, rate):
    key = hashlib.sha256(json.dumps([voice, rate, text], ensure_ascii=False).encode()).hexdigest()[:32]
    path = cache / (key + '.mp3')
    if not path.is_file():
        tmp = _unique_part(path)
        try:
            synthesize(text, voice, rate, tmp)
            tmp.replace(path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
    return path


def fit_rate(natural_ms, slot_ms):
    """Rate (percent) that makes a line of natural_ms fill about FILL of its slot."""
    wanted = slot_ms * FILL
    if natural_ms <= wanted and natural_ms >= wanted * .85:
        return 0
    rate = round((natural_ms / wanted - 1) * 100)
    return max(MIN_RATE, min(MAX_RATE, rate))


# ---- qwen3 (local) -------------------------------------------------------

def _spoken_chars(text):
    """Count spoken Chinese/alphanumeric characters (ignoring punctuation and whitespace)."""
    return sum(1 for ch in (text or '') if ch not in '，,。！？!?、；;：:“”"\'（）()《》【】—-… \t\r\n')


def _paced_reference(reference, reference_text, fingerprint, root):
    """If the user's reference voice speaks very fast (> REF_MAX_CPS), create a cached gently-paced copy
    (without modifying the user's original file) so Qwen3-TTS natively clones a calmer human cadence."""
    chars = _spoken_chars(reference_text)
    if chars < 8:
        return reference, 'orig'
    try:
        dur_s = duration_ms(reference) / 1000.0
    except Exception:
        return reference, 'orig'
    if dur_s <= 0.5:
        return reference, 'orig'
    ref_cps = chars / dur_s
    if ref_cps <= REF_MAX_CPS:
        return reference, 'orig'
    tempo = max(REF_MIN_TEMPO, min(0.95, REF_MAX_CPS / ref_cps))
    paced_dir = Path(root) / 'narration_cache'
    paced_dir.mkdir(parents=True, exist_ok=True)
    tag = f'refpace-{tempo:.3f}'
    out = paced_dir / f'ref-{fingerprint[:16]}-{tempo:.3f}.wav'
    if not out.is_file():
        with _cache_lock(paced_dir):
            if not out.is_file():
                tmp = _unique_part(out)
                try:
                    run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(reference),
                         '-af', f'atempo={tempo:.4f}', str(tmp)], 120)
                    if tmp.is_file() and tmp.stat().st_size > 1000:
                        tmp.replace(out)
                except Exception:
                    return reference, 'orig'
                finally:
                    if tmp.exists():
                        tmp.unlink(missing_ok=True)
    return (out.resolve(), tag) if out.is_file() else (reference, 'orig')


def local_settings(root):
    reference = Path(root) / 'voices' / 'active-clone.wav'
    if not reference.is_file():
        return QWEN
    with reference.open('rb') as audio:
        fingerprint = hashlib.file_digest(audio, 'sha256').hexdigest()
    transcript = reference.with_suffix('.txt')
    reference_text = transcript.read_text(encoding='utf-8').strip() if transcript.is_file() else ''
    paced_ref, pace_tag = _paced_reference(reference.resolve(), reference_text, fingerprint, root)
    return dict(QWEN, model_dir=PROJECT_ROOT / 'models/qwen3-tts-12hz-1.7b-base',
                reference=paced_ref, reference_fingerprint=fingerprint, reference_text=reference_text,
                reference_pace=pace_tag)


def voice_cache_identity(settings):
    if settings.get('reference'):
        return ['clone', Path(settings['model_dir']).name, settings['reference_fingerprint'],
                settings.get('reference_text', ''), settings.get('reference_pace', 'orig'), 'natural-v5-calibrated']
    return [settings['speaker'], settings['instruct'], 'natural-v5-calibrated']


def local_key(text, settings=QWEN):
    identity = ['qwen3', *voice_cache_identity(settings), text]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:32]


def local_batch(items, settings=QWEN):
    """Synthesize [(text, path)] in one worker run (model loaded once)."""
    if not Path(settings['python']).is_file() or not (Path(settings['model_dir']) / 'config.json').is_file():
        raise ValueError('本地 Qwen3-TTS 运行环境或模型缺失')
    request = dict(model_dir=str(settings['model_dir']), speaker=settings['speaker'], instruct=settings['instruct'],
                   items=[dict(text=t, out=str(p)) for t, p in items])
    if settings.get('reference'):
        request.update(reference=str(settings['reference']), reference_text=settings.get('reference_text', ''))
    env = dict(os.environ, PYTHONPATH='', HF_HUB_OFFLINE='1', PYTHONUTF8='1')
    done = subprocess.run([str(settings['python']), '-m', 'scripts.maintenance.qwen_tts_worker'], input=json.dumps(request, ensure_ascii=False),
                          capture_output=True, text=True, encoding='utf8', cwd=str(PROJECT_ROOT), env=env, timeout=3600,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if done.returncode:
        raise ValueError('本地配音生成失败：' + (done.stderr or '')[-600:])
    for _, path in items:
        if not Path(path).is_file():
            raise ValueError('本地配音缺少输出：' + str(path))


def local_clips(cache, texts, settings=QWEN):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    paths = {t: cache / ('qwen3-' + local_key(t, settings) + '.wav') for t in texts}
    if all(p.is_file() for p in paths.values()):
        return paths
    with _cache_lock(cache):
        missing = [(t, p) for t, p in paths.items() if not p.is_file()]
        if missing:
            staged = [(t, _unique_part(p)) for t, p in missing]
            try:
                local_batch(staged, settings)
                for (_, p), (_, tmp) in zip(missing, staged):
                    Path(tmp).replace(p)
            finally:
                for _, tmp in staged:
                    tmp_path = Path(tmp)
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)
    return paths


# ---- timeline ------------------------------------------------------------

def trim_silence(src, dst):
    """Gently trim dead leading/trailing silence while preserving breaths and soft endings."""
    try:
        run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(src),
             '-af', SILENCE_TRIM_FILTER, '-ar', str(SAMPLE_RATE), '-ac', '1', str(dst)], 120)
        if dst.is_file() and dst.stat().st_size > 1000 and duration_ms(dst) >= 150:
            return dst
    except Exception:
        pass
    return src


def _group_sentences(items):
    """Group comma-linked consecutive segments into natural complete sentences."""
    groups, cur = [], []
    for item in items:
        cur.append(item)
        text = item['text']
        if not text or text[-1] not in '，,、；;：:':
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _clause_weight(text):
    """Approximate spoken weight of a clause (spoken chars + slight punctuation pause)."""
    spoken_chars = sum(1 for ch in text if ch not in '，,。！？!?、；;：:“”"\'（）()《》【】—-… \t')
    punct_pause = sum(1.4 for ch in text if ch in '，,、；;：:')
    return max(1.0, spoken_chars + punct_pause)


def speech_end_ms(report):
    """End timestamp of the final spoken sentence in milliseconds."""
    return max((int(r.get('spoken_end_ms') or 0) for r in (report or [])), default=0)


def _trimmed_duration_ms(src_clip, cache_dir):
    """Measure trimmed natural duration of a cached TTS wav, with sidecar cache so repeat queries are <1ms."""
    src_clip = Path(src_clip)
    key = hashlib.sha256(json.dumps(['trimdur-v1', src_clip.name, SILENCE_TRIM_FILTER], ensure_ascii=False).encode()).hexdigest()[:24]
    meta_path = Path(cache_dir) / f'trimdur-{key}.json'
    if meta_path.is_file():
        try:
            val = int(json.loads(meta_path.read_text(encoding='utf-8')).get('duration_ms') or 0)
            if val >= 150:
                return val
        except Exception:
            pass
    import tempfile
    with tempfile.TemporaryDirectory(prefix='dur-', dir=str(cache_dir)) as tmp:
        trimmed = trim_silence(src_clip, Path(tmp) / 'trim.wav')
        dur = max(150, int(duration_ms(trimmed)))
    try:
        tmp_meta = _unique_part(meta_path)
        tmp_meta.write_text(json.dumps({'duration_ms': dur}), encoding='utf-8')
        tmp_meta.replace(meta_path)
    except OSError:
        pass
    return dur


def measure_segments(parts, root, *, settings=None):
    """Synthesize (with full narration_cache reuse) and measure exact natural speaking durations
    for `parts` using the active cloned Qwen3-TTS voice.

    Returns `(seg_durs_ms, total_ms)` matching `build(..., fit_duration=True)` to the millisecond,
    or `None` if local Qwen3-TTS is unavailable or fails.
    """
    if not parts:
        return None
    root = Path(root)
    qwen = settings or local_settings(root)
    py_path = Path(qwen.get('python') or '')
    model_dir = Path(qwen.get('model_dir') or '')
    if not py_path.is_file() or not model_dir.exists():
        return None

    norm_parts = [str(p or '') for p in parts]
    cache_key = ('measure-v1', tuple(voice_cache_identity(qwen)), tuple(norm_parts))
    with _MEASURE_CACHE_LOCK:
        hit = _MEASURE_CACHE.get(cache_key)
    if hit is not None:
        return list(hit[0]), int(hit[1])

    non_empty = [(i, p.strip()) for i, p in enumerate(norm_parts) if p.strip()]
    if not non_empty:
        return None

    cache_dir = root / 'narration_cache'
    cache_dir.mkdir(parents=True, exist_ok=True)
    raw_items = [dict(n=idx, text=txt) for idx, txt in non_empty]
    groups = _group_sentences(raw_items)
    sentence_texts = [''.join(item['text'] for item in group) for group in groups]
    try:
        local = local_clips(cache_dir, list(dict.fromkeys(sentence_texts)), qwen)
    except Exception:
        return None

    raw_durs = []
    for sentence_text in sentence_texts:
        src_clip = local.get(sentence_text)
        if not src_clip or not Path(src_clip).is_file():
            return None
        raw_durs.append(_trimmed_duration_ms(src_clip, cache_dir))

    # Match build(..., fit_duration=True) pacing constants exactly.
    n_groups = len(groups)
    est_raw_total = sum(raw_durs) + SENTENCE_PAUSE_MS * max(0, n_groups - 1)
    is_real_video = est_raw_total >= 5000
    lead_ms = INTRO_LEAD_MS if is_real_video else 0
    pause_ms = SENTENCE_PAUSE_MS if is_real_video else min(160, SENTENCE_PAUSE_MS)

    group_durs = []
    for sentence_text, nat_ms in zip(sentence_texts, raw_durs):
        if is_real_video:
            ch = _spoken_chars(sentence_text)
            raw_cps = ch / max(0.25, nat_ms / 1000.0)
            tempo = max(MIN_TEMPO, TARGET_MAX_CPS / raw_cps) if (ch >= 4 and raw_cps > TARGET_MAX_CPS) else 1.0
        else:
            tempo = 1.0
        group_durs.append(max(200, round(nat_ms / tempo)))

    outro_ms = OUTRO_TAIL_MS if is_real_video else 0
    total_ms = lead_ms + sum(group_durs) + pause_ms * max(0, n_groups - 1) + outro_ms

    # Distribute each group's exact time span across its constituent parts so sum(seg_durs) == total_ms.
    seg_durs = [0] * len(norm_parts)
    for gi, (group, g_dur) in enumerate(zip(groups, group_durs)):
        extra_before = lead_ms if gi == 0 else 0
        extra_after = outro_ms if gi == n_groups - 1 else pause_ms
        slot_total = extra_before + g_dur + extra_after
        if len(group) == 1:
            seg_durs[group[0]['n']] = slot_total
        else:
            weights = [_clause_weight(item['text']) for item in group]
            w_sum = sum(weights) or 1.0
            assigned = 0
            for k, (item, w) in enumerate(zip(group, weights)):
                if k == len(group) - 1:
                    d = max(100, slot_total - assigned)
                else:
                    d = max(100, round(g_dur * (w / w_sum)) + (extra_before if k == 0 else 0))
                seg_durs[item['n']] = d
                assigned += d

    # Ensure any blank part gets minimal 1ms and exact total matches total_ms.
    for idx in range(len(seg_durs)):
        if seg_durs[idx] <= 0:
            seg_durs[idx] = 100
    diff = total_ms - sum(seg_durs)
    if diff != 0:
        last_idx = non_empty[-1][0]
        if seg_durs[last_idx] + diff >= 100:
            seg_durs[last_idx] += diff
        else:
            total_ms = sum(seg_durs)

    with _MEASURE_CACHE_LOCK:
        if len(_MEASURE_CACHE) > 256:
            _MEASURE_CACHE.clear()
        _MEASURE_CACHE[cache_key] = (tuple(seg_durs), int(total_ms))
    return seg_durs, int(total_ms)


def _align_cache_path(cache, src_clip, text):
    key = hashlib.sha256(json.dumps(['align-v1', Path(src_clip).name, SILENCE_TRIM_FILTER, text], ensure_ascii=False).encode()).hexdigest()[:32]
    return Path(cache) / f'align-{key}.json'


def _align_prepared_clips(prepared, cache, total_ms):
    """Obtain millisecond-exact character units for each trimmed TTS clip via local Qwen3-ForcedAligner (cached)."""
    if total_ms < 6000 or not prepared:
        return {}
    out = {}
    missing = []
    for p in prepared:
        cpath = _align_cache_path(cache, p['src_clip'], p['text'])
        if cpath.is_file():
            try:
                data = json.loads(cpath.read_text(encoding='utf-8'))
                if isinstance(data, list) and data:
                    out[p['gi']] = data
                    continue
            except Exception:
                pass
        missing.append((p, cpath))
    if not missing:
        return out
    try:
        from app.media.qwen_asr_client import client_for
        client = client_for(PROJECT_ROOT)
        if not client.available():
            return out
        batch_req = [{'audio': str(p['clip']), 'text': p['text']} for p, _ in missing]
        res = client.align_batch(batch_req, language='Chinese')
        for (p, cpath), entry in zip(missing, res.get('results') or []):
            units = [
                dict(
                    text=str(u.get('text') or ''),
                    start_ms=int(round(float(u.get('start') or 0) * 1000)),
                    end_ms=int(round(float(u.get('end') or 0) * 1000)),
                )
                for u in (entry.get('units') or [])
                if str(u.get('text') or '').strip()
            ]
            if units:
                out[p['gi']] = units
                tmp = _unique_part(cpath)
                try:
                    tmp.write_text(json.dumps(units, ensure_ascii=False), encoding='utf-8')
                    tmp.replace(cpath)
                finally:
                    if tmp.exists():
                        tmp.unlink(missing_ok=True)
    except Exception:
        pass
    return out


def aligned_cues(report):
    """Build millisecond-synced <=14-char editorial cues from a narration report (using ForcedAligner units when present)."""
    from app.video import video_captions as captions
    synced = [
        dict(
            id=r.get('segment_id'),
            text=r['text'],
            start_ms=int(r['spoken_start_ms']),
            end_ms=int(r['spoken_end_ms']),
            units=r.get('units') or [],
        )
        for r in (report or [])
        if r.get('text') and int(r.get('spoken_end_ms') or 0) > int(r.get('spoken_start_ms') or 0)
    ]
    return captions.build_aligned(synced) if synced else []


def build(segments, cache, work, voice=VOICE, engine=ENGINE, *, settings=None, fit_duration=False):
    """Write narration.wav covering the timeline with continuous speech flow (no 1-2s gaps).

    When fit_duration=True (export / Jianying draft on real projects >= 6s), if natural
    continuous speech finishes earlier than the nominal timeline, the audio is written to
    its exact natural continuous duration (+ OUTRO_TAIL_MS) so the caller can tighten the
    video to match with zero inter-sentence pauses and zero silent tail.
    """
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True); work = Path(work)
    inputs, filters, report = [], [], []
    total = max((s['end_ms'] for s in segments), default=0)
    lines = [(n, s, (s.get('text') or '').strip()) for n, s in enumerate(segments)]
    lines = [x for x in lines if x[2]]
    if not lines:
        raise ValueError('文案为空，无法生成配音')

    raw_items = [dict(n=n, seg=seg, text=text, slot=seg['end_ms'] - seg['start_ms'], rate=0) for n, seg, text in lines]
    groups = _group_sentences(raw_items)

    effective_total = total

    if engine == 'qwen3':
        sentence_texts = [''.join(item['text'] for item in group) for group in groups]
        local = local_clips(cache, list(dict.fromkeys(sentence_texts)), settings or local_settings(cache.parent))

        prepared = []
        for gi, (group, sentence_text) in enumerate(zip(groups, sentence_texts)):
            src_clip = local[sentence_text]
            clip = trim_silence(src_clip, work / f'trim-g{gi:04d}.wav')
            natural = duration_ms(clip)
            g_start = group[0]['seg']['start_ms']
            g_end = group[-1]['seg']['end_ms']
            prepared.append(dict(gi=gi, group=group, text=sentence_text, src_clip=src_clip, clip=clip, natural=natural,
                                 g_start=g_start, g_end=g_end, g_win=max(1, g_end - g_start)))

        aligned_map = _align_prepared_clips(prepared, cache, total)

        n_groups = len(prepared)
        lead_ms = INTRO_LEAD_MS if total >= 6000 else 0
        pause_ms = SENTENCE_PAUSE_MS if total >= 6000 else min(160, SENTENCE_PAUSE_MS)
        sum_natural = sum(p['natural'] for p in prepared)

        # Compute natural conversational base tempo per sentence:
        # For real videos (>= 6s), if a sentence came out faster than normal human pace (TARGET_MAX_CPS),
        # gently ease it down within MIN_TEMPO so speech sounds calm, clear, and conversational.
        base_tempos = []
        for p in prepared:
            if total >= 6000:
                chars = _spoken_chars(p['text'])
                raw_cps = chars / max(0.25, p['natural'] / 1000.0)
                if chars >= 4 and raw_cps > TARGET_MAX_CPS:
                    base_tempos.append(max(MIN_TEMPO, TARGET_MAX_CPS / raw_cps))
                else:
                    base_tempos.append(1.0)
            else:
                base_tempos.append(1.0)

        sum_paced = sum(round(p['natural'] / t) for p, t in zip(prepared, base_tempos))
        flow_paced = lead_ms + sum_paced + pause_ms * max(0, n_groups - 1)
        flow_natural = lead_ms + sum_natural + pause_ms * max(0, n_groups - 1)

        # Decide continuous pacing across the whole script: calm human speed, natural breaths, zero silent tail.
        if fit_duration and total >= 6000 and (flow_paced + OUTRO_TAIL_MS) > total:
            # Natural speech genuinely runs longer than the timeline: expand audio+video so narration is never cut off.
            effective_total = flow_paced + OUTRO_TAIL_MS
            tempos = base_tempos
            gap_ms = pause_ms
        elif flow_paced <= total:
            # Timeline is equal to or longer than natural speech: NEVER leave dead silent tail at the end!
            # 1) Distribute spare cleanly across natural inter-sentence breaths (up to 560ms).
            # 2) If meaningful spare remains on real videos (>= 6s), gently ease tempo within [0.88, 1.0]
            #    so the final sentence lands naturally right before OUTRO_TAIL_MS without shortening any shots.
            target_end = total - (OUTRO_TAIL_MS if total >= 6000 else 0)
            spare = max(0, target_end - lead_ms - sum_paced)
            if n_groups > 1:
                gap_ms = max(240, min(560, spare // (n_groups - 1)))
            else:
                gap_ms = 0
            speech_budget = max(500, target_end - lead_ms - gap_ms * max(0, n_groups - 1))
            if total >= 6000 and speech_budget > sum_paced + 350:
                slow_factor = max(0.88, sum_paced / speech_budget)
                tempos = [max(0.88, t * slow_factor) for t in base_tempos]
                sum_slowed = sum(round(p['natural'] / t) for p, t in zip(prepared, tempos))
                if n_groups > 1:
                    rem_spare = max(0, target_end - lead_ms - sum_slowed)
                    gap_ms = max(pause_ms, min(720, rem_spare // (n_groups - 1)))
            else:
                tempos = base_tempos
            effective_total = total
        elif total >= 6000 and flow_natural <= total:
            # 1.0x fits inside total, while full base_tempos slightly exceeds total:
            # blend gently so we slow down as much as the timeline budget allows without truncating!
            gap_ms = max(220, min(pause_ms, 300))
            avail_speech = max(500, total - lead_ms - gap_ms * max(0, n_groups - 1) - 200)
            scale = sum_paced / avail_speech
            tempos = [min(1.0, t * scale) for t in base_tempos]
        else:
            # Total natural speech exceeds total timeline:
            # Keep sentences that comfortably fit their own slot at 1.0x, and gently speed up
            # overflowing sentences within MAX_STRETCH (preserves short-sentence clarity & test invariants).
            gap_ms = max(80, min(200, pause_ms))
            tempos = []
            for p in prepared:
                if p['natural'] > p['g_win'] * FILL:
                    tempos.append(min(MAX_STRETCH, p['natural'] / (p['g_win'] * FILL)))
                else:
                    tempos.append(1.0)
            est_total = lead_ms + sum(round(p['natural'] / t) for p, t in zip(prepared, tempos)) + gap_ms * max(0, n_groups - 1)
            if est_total > total and total >= 6000:
                avail_speech = max(500, total - lead_ms - gap_ms * max(0, n_groups - 1))
                ratio = sum_natural / avail_speech
                if ratio > 1.0:
                    uniform_t = min(MAX_STRETCH, ratio)
                    tempos = [max(t, uniform_t) for t in tempos]

        cursor = lead_ms
        for gi, (p, tempo) in enumerate(zip(prepared, tempos)):
            dur_ms = round(p['natural'] / tempo)
            spoken_start = cursor
            remaining_budget = max(100, effective_total - spoken_start)
            actual_dur = min(dur_ms, remaining_budget)
            spoken_end = min(effective_total, spoken_start + actual_dur)

            idx = len(inputs) // 2
            inputs += ['-i', str(p['clip'])]
            stretch = f'atempo={tempo:.4f},' if abs(tempo - 1.0) > 1e-4 else ''
            trim_s = actual_dur / 1000
            fade_out = max(0.0, trim_s - 0.025)
            filters.append(
                f'[{idx}:a]aresample={SAMPLE_RATE},aformat=channel_layouts=mono,{stretch}'
                f'atrim=0:{trim_s:.3f},afade=t=in:d=0.012,afade=t=out:st={fade_out:.3f}:d=0.025,'
                f'adelay={spoken_start}:all=1[a{idx}]'
            )

            # Map exact ForcedAligner character timestamps onto the timeline (scaled by tempo + shifted by spoken_start).
            raw_units = aligned_map.get(p['gi']) or []
            tl_units = []
            for u in raw_units:
                us = spoken_start + round(int(u['start_ms']) / tempo)
                ue = spoken_start + round(int(u['end_ms']) / tempo)
                us = max(spoken_start, min(spoken_end, us))
                ue = max(us, min(spoken_end, ue))
                tl_units.append(dict(text=u['text'], start_ms=us, end_ms=ue))

            group = p['group']
            if tl_units and len(group) == 1:
                item = group[0]
                report.append(dict(
                    segment=item['n'],
                    segment_id=item['seg'].get('id'),
                    text=item['text'],
                    engine=engine,
                    rate=0,
                    tempo=round(tempo, 3),
                    slot_ms=item['slot'],
                    speech_ms=max(0, spoken_end - spoken_start),
                    spoken_start_ms=spoken_start,
                    spoken_end_ms=spoken_end,
                    units=tl_units,
                ))
            elif tl_units and len(group) > 1:
                # Partition character-aligned units across comma-linked sub-segments by spoken char count.
                seg_char_counts = [max(1, _spoken_chars(item['text'])) for item in group]
                tot_sc = sum(seg_char_counts) or 1
                tot_u = len(tl_units)
                acc_sc = 0
                cur_ms = spoken_start
                for idx_in_g, (item, sc) in enumerate(zip(group, seg_char_counts)):
                    lo_u = 0 if idx_in_g == 0 else min(tot_u - 1, round(acc_sc * tot_u / tot_sc))
                    acc_sc += sc
                    hi_u = tot_u if idx_in_g == len(group) - 1 else max(lo_u + 1, min(tot_u, round(acc_sc * tot_u / tot_sc)))
                    sub_u = tl_units[lo_u:hi_u]
                    seg_start = cur_ms if idx_in_g > 0 else spoken_start
                    seg_end = spoken_end if idx_in_g == len(group) - 1 else max(seg_start + 80, min(spoken_end, sub_u[-1]['end_ms'] if sub_u else seg_start + 100))
                    report.append(dict(
                        segment=item['n'],
                        segment_id=item['seg'].get('id'),
                        text=item['text'],
                        engine=engine,
                        rate=0,
                        tempo=round(tempo, 3),
                        slot_ms=item['slot'],
                        speech_ms=max(0, seg_end - seg_start),
                        spoken_start_ms=seg_start,
                        spoken_end_ms=seg_end,
                        units=sub_u,
                    ))
                    cur_ms = seg_end
            else:
                weights = [_clause_weight(item['text']) for item in group]
                total_w = sum(weights) or 1.0
                cur_ms = spoken_start
                for idx_in_g, (item, w) in enumerate(zip(group, weights)):
                    if idx_in_g == len(group) - 1:
                        seg_end = spoken_end
                    else:
                        seg_end = min(spoken_end, cur_ms + max(100, round(actual_dur * (w / total_w))))
                    report.append(dict(
                        segment=item['n'],
                        segment_id=item['seg'].get('id'),
                        text=item['text'],
                        engine=engine,
                        rate=0,
                        tempo=round(tempo, 3),
                        slot_ms=item['slot'],
                        speech_ms=max(0, seg_end - cur_ms),
                        spoken_start_ms=cur_ms,
                        spoken_end_ms=seg_end,
                    ))
                    cur_ms = seg_end

            cursor = spoken_end + (gap_ms if gi < n_groups - 1 else 0)
    else:
        cursor = INTRO_LEAD_MS if total >= 6000 else 0
        for gi, group in enumerate(groups):
            prepared = []
            for item in group:
                clip = spoken(cache, item['text'], voice, 0)
                natural = duration_ms(clip)
                rate = fit_rate(natural, item['slot'])
                if rate:
                    clip = spoken(cache, item['text'], voice, rate)
                    natural = duration_ms(clip)
                prepared.append(dict(item, rate=rate, clip=clip, natural=natural))
            for idx_in_g, item in enumerate(prepared):
                max_dur = max(100, total - cursor)
                actual_dur = min(item['natural'], max_dur)
                spoken_start = cursor
                spoken_end = min(total, spoken_start + actual_dur)
                report.append(dict(
                    segment=item['n'],
                    segment_id=item['seg'].get('id'),
                    text=item['text'],
                    engine=engine,
                    rate=item['rate'],
                    tempo=1,
                    slot_ms=item['slot'],
                    speech_ms=actual_dur,
                    spoken_start_ms=spoken_start,
                    spoken_end_ms=spoken_end,
                ))
                idx = len(inputs) // 2
                inputs += ['-i', str(item['clip'])]
                trim_s = actual_dur / 1000
                fade_out = max(0.0, trim_s - 0.015)
                filters.append(
                    f'[{idx}:a]aresample={SAMPLE_RATE},aformat=channel_layouts=mono,'
                    f'atrim=0:{trim_s:.3f},afade=t=in:d=0.012,afade=t=out:st={fade_out:.3f}:d=0.015,'
                    f'adelay={spoken_start}:all=1[a{idx}]'
                )
                cursor = spoken_end + (COMMA_PAUSE_MS if idx_in_g < len(prepared) - 1 else SENTENCE_PAUSE_MS)

    n_clips = len(inputs) // 2
    bed = f'anullsrc=r={SAMPLE_RATE}:cl=mono:d={effective_total / 1000:.3f}[bed]'
    mix = '[bed]' + ''.join(f'[a{i}]' for i in range(n_clips))
    graph = ';'.join([bed, *filters]) + f';{mix}amix=inputs={n_clips + 1}:duration=first:normalize=0,atrim=0:{effective_total / 1000:.3f}[out]'
    out = work / 'narration.wav'
    run([binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', *inputs, '-filter_complex', graph, '-map', '[out]', '-ar', str(SAMPLE_RATE), '-ac', '1', str(out)], 600)
    (work / 'narration.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf8')
    return out, report


AUDIO_EXT = ('.mp3', '.m4a', '.aac', '.wav', '.flac', '.ogg')


def background_track(folder):
    """Single audio file in folder, or None when absent or ambiguous."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    tracks = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT)
    return tracks[0] if len(tracks) == 1 else None


def music_bed(track, total_ms, first_input):
    """FFmpeg inputs and filter chain producing a smooth stereo bed [m] for total_ms."""
    seconds = total_ms / 1000
    length = max(1.0, duration_ms(track) / 1000)
    step = max(1.0, length - CROSSFADE)
    copies = 1 if length >= seconds else math.ceil((seconds - CROSSFADE) / step)
    inputs = [x for _ in range(copies) for x in ('-i', str(track))]
    parts = [f'[{first_input + i}:a]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo[m{i}]' for i in range(copies)]
    chain = '[m0]'
    for i in range(1, copies):
        nxt = f'[mx{i}]'
        parts.append(f'{chain}[m{i}]acrossfade=d={CROSSFADE}:c1=tri:c2=tri{nxt}')
        chain = nxt
    parts.append(f'{chain}atrim=0:{seconds:.3f},aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,'
                 f'loudnorm=I={MUSIC_LUFS}:TP=-2.5:LRA=11,aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,asetpts=N/SR/TB,'
                 f'afade=t=in:d=1,afade=t=out:st={max(0, seconds - 2.5):.3f}:d=2.5[m]')
    return inputs, ';'.join(parts)


def mix_args(video, narration, music, total_ms):
    """FFmpeg args muxing narration (+ a soft music bed gently ducked under voice) into video."""
    seconds = f'{total_ms / 1000:.3f}'
    args = [binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(video), '-i', str(narration)]
    voice = (
        f'[1:a]loudnorm=I={VOICE_LUFS}:TP=-1.5:LRA=11,aresample={SAMPLE_RATE},'
        f'aformat=channel_layouts=stereo,apad=whole_dur={seconds},atrim=0:{seconds},asetpts=N/SR/TB'
    )
    if music:
        music_inputs, bed = music_bed(music, total_ms, 2)
        args += music_inputs
        graph = (f'{bed};{voice},asplit=2[v][key];[m][key]{MUSIC_DUCK}[duck];'
                 f'[v][duck]amix=inputs=2:normalize=0,alimiter=limit=0.95,atrim=0:{seconds},asetpts=N/SR/TB[a]')
    else:
        graph = f'{voice}[a]'
    return args + ['-filter_complex', graph, '-map', '0:v:0', '-map', '[a]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                   '-ar', str(SAMPLE_RATE), '-ac', '2', '-t', seconds, '-movflags', '+faststart']


def _preview_cache_paths(root, segments, total_ms, engine=ENGINE, voice=VOICE):
    root = Path(root)
    music = background_track(root / 'bgm')
    qwen = local_settings(root)
    settings = ['flow-v10-no-tail', engine, voice, *voice_cache_identity(qwen), INTRO_LEAD_MS, VOICE_LUFS, MUSIC_LUFS, MUSIC_DUCK, total_ms,
                [(s['start_ms'], s['end_ms'], (s.get('text') or '').strip()) for s in segments],
                [music.name, music.stat().st_size] if music else None]
    key = hashlib.sha256(json.dumps(settings, ensure_ascii=False).encode()).hexdigest()[:32]
    audio_out = root / 'preview_audio' / f'{key}.m4a'
    cues_out = root / 'preview_audio' / f'{key}.cues.json'
    return audio_out, cues_out, music, qwen


def preview_track(root, segments, total_ms, engine=ENGINE, voice=VOICE):
    """The export's narration + music mix as an audio file for the editor preview (cached with exact synced cues)."""
    import tempfile
    root = Path(root)
    out, cues_out, music, qwen = _preview_cache_paths(root, segments, total_ms, engine, voice)
    if out.is_file() and cues_out.is_file():
        return out
    with _preview_key_lock(out.stem):
        if out.is_file() and cues_out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            speech, report = build(segments, root / 'narration_cache', tmp, voice, engine, settings=qwen)
            cues = aligned_cues(report)
            meta = dict(
                cues=cues,
                speech_end_ms=speech_end_ms(report),
                total_ms=total_ms,
                cover_intro_ms=INTRO_LEAD_MS if total_ms >= 6000 else 0,
                segments=[
                    dict(
                        segment=r.get('segment'),
                        segment_id=r.get('segment_id'),
                        spoken_start_ms=r.get('spoken_start_ms'),
                        spoken_end_ms=r.get('spoken_end_ms'),
                        text=r.get('text'),
                    )
                    for r in report
                ],
            )
            seconds = f'{total_ms / 1000:.3f}'
            args = [binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-i', str(speech)]
            voice_chain = f'[0:a]loudnorm=I={VOICE_LUFS}:TP=-1.5:LRA=11,aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,asetpts=N/SR/TB'
            if music:
                music_inputs, bed = music_bed(music, total_ms, 1)
                args += music_inputs
                graph = (f'{bed};{voice_chain},asplit=2[v][key];[m][key]{MUSIC_DUCK}[duck];'
                         f'[v][duck]amix=inputs=2:normalize=0,alimiter=limit=0.95,atrim=0:{seconds},asetpts=N/SR/TB[a]')
            else:
                graph = f'{voice_chain},atrim=0:{seconds},asetpts=N/SR/TB[a]'
            part = _unique_part(out)
            cues_part = _unique_part(cues_out)
            try:
                run(args + ['-filter_complex', graph, '-map', '[a]', '-c:a', 'aac', '-b:a', '160k', '-ar', str(SAMPLE_RATE), '-t', seconds, str(part)], 600)
                cues_part.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
                part.replace(out)
                cues_part.replace(cues_out)
            finally:
                if part.exists():
                    part.unlink(missing_ok=True)
                if cues_part.exists():
                    cues_part.unlink(missing_ok=True)
    return out


def preview_captions(root, segments, total_ms, engine=ENGINE, voice=VOICE):
    """Exact audio-aligned cues matching preview_track() for millisecond-synced editor preview."""
    out, cues_out, _, _ = _preview_cache_paths(root, segments, total_ms, engine, voice)
    if not (out.is_file() and cues_out.is_file()):
        preview_track(root, segments, total_ms, engine, voice)
    return json.loads(cues_out.read_text(encoding='utf-8'))
