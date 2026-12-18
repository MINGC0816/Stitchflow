"""成片原生字幕：按镜头时间轴，用本地 Qwen3-ASR 转写每段素材的原声。

The narration of this module is the shop's own voice: nothing is written or
synthesised. Each shot is transcribed in its own audio window, the cues are
then shifted onto the final timeline, and the result is burned in like the
project export does. Transcription results are cached per asset fingerprint so
re-rendering the same clip costs nothing.
"""
import json
import hashlib
import subprocess
import tempfile
from pathlib import Path

from app.media.qwen_asr_client import QwenASRError, client_for
from app.production.production_media import binary, run, probe
from app.production.production_store import uid, now, dumps

VERSION = 'material.captions.1'
SAMPLE_RATE = 16000


class Captions:
    """Per-asset transcription cache plus timeline assembly."""

    def __init__(self, service, root):
        self.service, self.root = service, Path(root)
        self.cache = self.root / 'material_captions'
        self.cache.mkdir(parents=True, exist_ok=True)
        with service.store.connect(True) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS material_transcripts(
                  asset_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, language TEXT,
                  body TEXT NOT NULL, created_at TEXT NOT NULL);''')

    def _row(self, asset_id):
        with self.service.store.connect() as db:
            row = db.execute('SELECT * FROM material_transcripts WHERE asset_id=?', (asset_id,)).fetchone()
        return dict(row) if row else None

    def cached_transcript(self, asset_id):
        """Return cached transcript JSON without invoking ASR; None on cache miss."""
        cached = self._row(asset_id)
        if not cached:
            return None
        try:
            return json.loads(cached['body'])
        except Exception:
            return None

    def transcript(self, asset_id, stage=None):
        """Whole-file transcript for one asset, cached by fingerprint + size."""
        asset = self.service.asset(asset_id)
        meta = asset['metadata']
        cached = self._row(asset_id)
        if cached and cached['fingerprint'] == asset['fingerprint']:
            return json.loads(cached['body'])
        source = self.service.path(asset['path'])
        with tempfile.TemporaryDirectory(prefix='asr-') as tmp:
            wav = Path(tmp) / 'a.wav'
            from app.video.video_material_integration import _decodable_audio_map
            amap = _decodable_audio_map(source)
            if not amap:
                raise QwenASRError('素材没有可解码的音频轨')
            run([binary('ffmpeg'), '-v', 'error', '-y', '-i', str(source),
                 '-map', amap, '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), '-c:a', 'pcm_s16le', str(wav)], 900)
            if wav.stat().st_size <= 44:
                raise QwenASRError('素材没有可识别的声音')
            client = client_for(self.root.parent.parent)
            if not client.available():
                raise QwenASRError('本地 Qwen3-ASR 环境或模型未安装完整')
            result = client.transcribe(wav, stage)
        segments = []
        for row in result.get('segments') or []:
            text = str(row.get('text') or '').strip()
            if not text:
                continue
            start = int(round(float(row.get('start') or 0) * 1000))
            end = int(round(float(row.get('end') or 0) * 1000))
            if end <= start:
                continue
            segments.append(dict(start_ms=start, end_ms=end, text=text))
        units = []
        for u in result.get('units') or []:
            utext = str(u.get('text') or '').strip()
            if not utext:
                continue
            us = int(round(float(u.get('start') or 0) * 1000))
            ue = int(round(float(u.get('end') or 0) * 1000))
            units.append(dict(start_ms=us, end_ms=max(us, ue), text=utext))
        body = dict(language=result.get('language'), text=result.get('text') or '',
                    segments=segments, units=units)
        with self.service.store.connect(True) as db:
            db.execute('INSERT INTO material_transcripts VALUES(?,?,?,?,?) '
                       'ON CONFLICT(asset_id) DO UPDATE SET fingerprint=excluded.fingerprint,'
                       'language=excluded.language,body=excluded.body,created_at=excluded.created_at',
                       (asset_id, asset['fingerprint'], body['language'], dumps(body), now()))
        return body

    def cues(self, shots, stage=None, *, include_transitions=True):
        """Shift each shot's source cues onto the final timeline."""
        cues, failures = [], []
        for shot in shots:
            try:
                data = self.transcript(shot['asset_id'], stage)
            except Exception as exc:
                failures.append(dict(asset_id=shot['asset_id'], name=shot.get('asset_name'),
                                     error=str(exc)[:200]))
                continue
            rate = shot.get('playback_rate', 1)
            lower, upper = shot['source_start_ms'], shot['source_end_ms']
            raw_units = data.get('units') or []
            for row in data['segments']:
                # 只取这一段素材区间内的口播，避免把其它镜头的话带进来。
                start, end = max(row['start_ms'], lower), min(row['end_ms'], upper)
                if end - start < 200:
                    continue
                s_tl = shot.get('start_ms', shot.get('timeline_start_ms', 0))
                e_tl = shot.get('end_ms', shot.get('timeline_end_ms', s_tl + shot.get('duration_ms', 0)))
                tl_start = s_tl + round((start - lower) / rate)
                tl_end = min(e_tl, s_tl + round((end - lower) / rate))
                seg_units = []
                if raw_units:
                    for u in raw_units:
                        if u['end_ms'] <= start or u['start_ms'] >= end:
                            continue
                        us = max(start, u['start_ms'])
                        ue = min(end, u['end_ms'])
                        tus = max(tl_start, min(tl_end, s_tl + round((us - lower) / rate)))
                        tue = max(tus, min(tl_end, s_tl + round((ue - lower) / rate)))
                        seg_units.append(dict(text=u['text'], start_ms=tus, end_ms=tue))
                cues.append(dict(start_ms=tl_start, end_ms=tl_end, text=row['text'], units=seg_units))
        cues.sort(key=lambda c: c['start_ms'])
        merged = []
        for cue in cues:
            if merged and cue['start_ms'] < merged[-1]['end_ms']:
                cue = dict(cue, start_ms=merged[-1]['end_ms'])
            if cue['end_ms'] - cue['start_ms'] >= 200:
                merged.append(cue)
        # 与视频创作保持完全一致的短句断句规则（每句 <= 14 字、基于 ForcedAligner 精准字级对齐）。
        from app.video.video_captions import build_aligned as split_editorial_cues
        editorial = split_editorial_cues(merged) if merged else []
        if include_transitions:
            editorial.extend(self.transitions(shots, editorial))
        editorial.sort(key=lambda c: (c['start_ms'], c['end_ms']))
        end_ms = (shots[-1].get('end_ms', shots[-1].get('timeline_end_ms', 0))) if shots else 0
        # 严格 20ms 非重叠保底，防止 libass 发生上下两行叠压跳位
        clean = []
        for cue in editorial:
            cs = int(cue['start_ms'])
            ce = min(int(cue['end_ms']), end_ms)
            if cs >= end_ms or ce - cs < 120:
                continue
            if clean and cs < clean[-1]['end_ms'] + 20:
                prev_end = min(clean[-1]['end_ms'], cs - 20)
                if prev_end - clean[-1]['start_ms'] >= 160:
                    clean[-1] = dict(clean[-1], end_ms=prev_end)
                else:
                    cs = clean[-1]['end_ms'] + 20
            if ce - cs >= 120:
                clean.append(dict(cue, start_ms=cs, end_ms=ce))
        return clean, failures

    TRANSITIONS = {
        'fold': '来看看桌面整理细节',
        'pack': '这几套今天就发走',
    }

    def transitions(self, shots, cues, hold_ms=2200):
        """Short bridge captions when the footage jumps to another station.

        The monologues are continuous inside a recording but the cut between 配货
        and 桌面整理 has no spoken link. A brief on-screen line carries the viewer
        across the cut without inventing any speech.
        """
        out = []
        previous = None
        for shot in shots:
            stage = shot.get('stage')
            if previous and stage != previous and stage in self.TRANSITIONS:
                start = shot['start_ms']
                # 切点前后找一段静音放提示；都没有就贴着切点前后各占一半。
                slot = self._gap_near(start, cues, hold_ms)
                if slot is not None:
                    out.append(dict(start_ms=slot, end_ms=slot + hold_ms,
                                    text=self.TRANSITIONS[stage], bridge=True))
            previous = stage
        return out

    @staticmethod
    def _gap_near(start, cues, need_ms, window_ms=6000):
        """A quiet window around the cut, preferring just before it."""
        covered = sorted((c['start_ms'], c['end_ms']) for c in cues
                         if c['end_ms'] > start - window_ms and c['start_ms'] < start + window_ms)
        # 先往前找：刚好在切点前收尾的空档最适合承接。
        before = [x for x in covered if x[1] <= start]
        cursor = start
        for lo, hi in reversed(before):
            if cursor - hi >= need_ms:
                return max(hi + 100, cursor - need_ms)
            cursor = min(cursor, lo)
        # 再往后找。
        cursor = start
        for lo, hi in covered:
            if lo < start:
                cursor = max(cursor, hi)
                continue
            if lo - cursor >= need_ms:
                return cursor + 100
            cursor = max(cursor, hi)
        return None
