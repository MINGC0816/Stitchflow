"""Export one saved video project into an editable 剪映 (Jianying Pro) draft.

The draft is written straight into Jianying's own draft store and registered in
its index, so it shows up in the home page list as the newest project; Jianying
is then launched (or brought to the front). Every shot becomes its own editable
video segment with the real source in/out points and speed, narration and the
music bed become separate audio tracks, and the script becomes editable text
segments — so the whole thing can be re-cut inside 剪映 instead of being a
flattened MP4.

Nothing is written outside the target draft folder, and an existing folder with
the same name is never overwritten: a numbered suffix is used instead.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

FPS = 30
US = 1_000_000

MATERIAL_KEYS = (
    'ai_translates', 'audio_balances', 'audio_effects', 'audio_fades', 'audio_track_indexes',
    'audios', 'beats', 'canvases', 'chromas', 'color_curves', 'digital_humans', 'drafts',
    'effects', 'flowers', 'green_screens', 'handwrites', 'hsl', 'images', 'log_color_wheels',
    'loudnesses', 'manual_deformations', 'masks', 'material_animations', 'material_colors',
    'multi_language_refs', 'placeholders', 'plugin_effects', 'primary_color_wheels',
    'realtime_denoises', 'shapes', 'smart_crops', 'smart_relights', 'sound_channel_mappings',
    'speeds', 'stickers', 'tail_leaders', 'text_templates', 'texts', 'time_marks',
    'transitions', 'video_effects', 'video_trackings', 'videos', 'vocal_beautifys',
    'vocal_separations',
)

FONT_FILES = {'yahei': '微软雅黑', 'heiti': '黑体', 'songti': '宋体',
              'kaiti': '楷体', 'fangsong': '仿宋', 'system': '微软雅黑'}


def uid() -> str:
    return uuid.uuid4().hex


def draft_root() -> Path:
    """Where Jianying Pro keeps its draft folders on this machine."""
    configured = os.environ.get('JIANYING_DRAFT_ROOT')
    if configured:
        return Path(configured).expanduser()
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(base) / 'JianyingPro' / 'User Data' / 'Projects' / 'com.lveditor.draft'


def launcher() -> Path | None:
    """The Jianying launcher executable, if Jianying is installed."""
    configured = os.environ.get('JIANYING_EXE')
    if configured and Path(configured).is_file():
        return Path(configured)
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    apps = Path(base) / 'JianyingPro' / 'Apps'
    exe = apps / 'JianyingPro.exe'
    if exe.is_file():
        return exe
    found = sorted(p for p in apps.glob('*/JianyingPro.exe') if p.is_file())
    return found[-1] if found else None


def _rgb(value: str) -> list[float]:
    text = (value or '#FFFFFF').lstrip('#')
    if len(text) != 6:
        return [1.0, 1.0, 1.0]
    return [round(int(text[i:i + 2], 16) / 255, 5) for i in (0, 2, 4)]


def _speed_material(materials: dict, speed: float) -> str:
    sid = uid()
    materials['speeds'].append(dict(id=sid, type='speed', mode=0, speed=round(speed, 6), curve_speed=None))
    return sid


def _video_track(materials: dict, plan: dict, paths: dict, media_dir: Path) -> dict:
    segments, cursor = [], 0
    copied_by_aid: dict[str, Path] = {}
    default_vol = 0.0 if plan.get('video_mute') else 1.0
    for index, shot in enumerate(plan['shots']):
        aid = shot['asset_id']
        source = Path(paths[aid])
        local = copied_by_aid.get(aid)
        if local is None:
            local = media_dir / f"{len(copied_by_aid):03d}-{source.name}"
            if not local.exists():
                shutil.copy2(source, local)
            copied_by_aid[aid] = local
        mid = uid()
        duration_us = round(shot['frames'] * US / FPS)
        source_us = round((shot['source_end_ms'] - shot['source_start_ms']) * 1000)
        width, height = plan['_sizes'].get(aid) or (plan['width'], plan['height'])
        materials['videos'].append(dict(
            type='video', id=mid, material_id=mid, local_material_id=mid,
            material_name=local.name, path=str(local).replace('\\', '/'),
            duration=round(shot.get('source_duration_ms') or 0) * 1000,
            width=width, height=height, category_name='local', check_flag=63487,
            crop=dict(upper_left_x=0.0, upper_left_y=0.0, upper_right_x=1.0, upper_right_y=0.0,
                      lower_left_x=0.0, lower_left_y=1.0, lower_right_x=1.0, lower_right_y=1.0),
            crop_ratio='free', crop_scale=1.0, media_path='', audio_fade=None,
        ))
        speed = float(shot.get('playback_rate') or 1)
        vol = round(float(shot.get('volume', default_vol)), 3)
        segments.append(dict(
            id=uid(), material_id=mid,
            target_timerange=dict(start=cursor, duration=duration_us),
            source_timerange=dict(start=shot['source_start_ms'] * 1000, duration=source_us),
            speed=speed, volume=vol, is_tone_modify=False,
            extra_material_refs=[_speed_material(materials, speed)],
            clip=dict(alpha=1.0, flip=dict(horizontal=False, vertical=False), rotation=0.0,
                      scale=dict(x=1.0, y=1.0), transform=dict(x=0.0, y=0.0)),
            uniform_scale=dict(on=True, value=1.0), visible=True, reverse=False,
            common_keyframes=[], keyframe_refs=[],
            enable_adjust=True, enable_lut=True, enable_color_wheels=True, enable_color_curves=True,
            track_attribute=0, track_render_index=0, render_index=0,
        ))
        cursor += duration_us
    return dict(id=uid(), type='video', attribute=0, flag=0, is_default_name=True, name='',
                segments=segments), cursor


def _audio_track(materials: dict, path: Path, name: str, volume: float, total_us: int,
                 fade: bool) -> dict:
    mid = uid()
    materials['audios'].append(dict(
        id=mid, type='extract_music', name=name, path=str(path).replace('\\', '/'),
        duration=total_us, local_material_id=mid, music_id=mid,
        category_name='local', check_flag=3, source_platform=0,
        copyright_limit_type='none', effect_id='', formula_id='', app_id=0, wave_points=[],
    ))
    refs = []
    if fade:
        fid = uid()
        materials['audio_fades'].append(dict(
            id=fid, type='audio_fade', fade_in_duration=800_000,
            fade_out_duration=1_500_000, fade_type=0))
        refs.append(fid)
    return dict(id=uid(), type='audio', attribute=0, flag=0, is_default_name=True, name=name,
                segments=[dict(
                    id=uid(), material_id=mid, volume=round(volume, 3),
                    target_timerange=dict(start=0, duration=total_us),
                    source_timerange=dict(start=0, duration=total_us),
                    speed=1.0, is_tone_modify=False, extra_material_refs=refs,
                    common_keyframes=[], keyframe_refs=[], visible=True, reverse=False,
                    track_attribute=0, track_render_index=0, render_index=0,
                )])


def _text_track(materials: dict, cues: list, style: dict) -> dict | None:
    if not cues:
        return None
    color = _rgb(style.get('color') or '#FFFFFF')
    # Jianying text size is canvas relative: the burn-in size is authored for 1080 wide.
    size = round(float(style.get('size') or 72) / 1080 * 540, 2)
    font = FONT_FILES.get(style.get('font'), '微软雅黑')
    segments = []
    for cue in cues:
        tid = uid()
        payload = {
            'text': cue['text'],
            'styles': [{
                'fill': {'alpha': 1.0, 'content': {'render_type': 'solid',
                                                   'solid': {'alpha': 1.0, 'color': color}}},
                'range': [0, len(cue['text'])],
                'size': size, 'bold': True, 'italic': False, 'underline': False,
                'font': {'path': '', 'id': ''},
                'strokes': [{'content': {'solid': {'alpha': 1.0, 'color': [0.0, 0.0, 0.0]}},
                             'width': 0.08}],
            }],
        }
        materials['texts'].append(dict(
            id=tid, type='subtitle', content=json.dumps(payload, ensure_ascii=False),
            typesetting=0, alignment=1, letter_spacing=0.0, line_spacing=0.02,
            line_feed=1, line_max_width=0.82, force_apply_line_max_width=False,
            check_flag=15, global_alpha=1.0, font_name=font,
        ))
        start = round(cue['start_ms'] * 1000)
        duration = max(1000, round((cue['end_ms'] - cue['start_ms']) * 1000))
        segments.append(dict(
            id=uid(), material_id=tid,
            target_timerange=dict(start=start, duration=duration),
            clip=dict(alpha=1.0, flip=dict(horizontal=False, vertical=False), rotation=0.0,
                      scale=dict(x=1.0, y=1.0), transform=dict(x=0.0, y=-0.8)),
            uniform_scale=dict(on=True, value=1.0),
            visible=True, common_keyframes=[], keyframe_refs=[],
            track_attribute=0, track_render_index=0, render_index=0,
        ))
    return dict(id=uid(), type='text', attribute=0, flag=0, is_default_name=True, name='字幕',
                segments=segments)


def content(plan: dict, paths: dict, sizes: dict, media_dir: Path,
            narration: Path | None, music: Path | None) -> dict:
    plan = dict(plan, _sizes=sizes)
    materials = {key: [] for key in MATERIAL_KEYS}
    video_track, total_us = _video_track(materials, plan, paths, media_dir)
    tracks = [video_track]
    if narration:
        tracks.append(_audio_track(materials, narration, '配音', 1.0, total_us, False))
    if music:
        tracks.append(_audio_track(materials, music, 'BGM', 0.50, total_us, True))
    text = _text_track(materials, plan.get('captions') or [], plan.get('subtitle_style') or {})
    if text:
        tracks.append(text)
    for order, track in enumerate(tracks):
        for segment in track['segments']:
            segment['render_index'] = order
    platform = dict(app_id=3704, app_source='lv', app_version='11.9.3', os='windows')
    return dict(
        id=str(uuid.uuid4()).upper(), version=360000, new_version='110.0.0',
        canvas_config=dict(width=plan['width'], height=plan['height'], ratio='original'),
        color_space=0, fps=FPS, duration=total_us,
        create_time=0, update_time=0,
        config=dict(
            adjust_max_index=1, attachment_info=[], combination_max_index=1,
            export_range=None, extract_audio_last_index=1, lyrics_recognition_id='',
            lyrics_sync=True, lyrics_taskinfo=[], maintrack_adsorb=True,
            material_save_mode=0, multi_language_current='none', multi_language_list=[],
            multi_language_main='none', multi_language_mode='none',
            original_sound_last_index=1, record_audio_last_index=1, sticker_max_index=1,
            subtitle_keywords_config=None, subtitle_recognition_id='', subtitle_sync=True,
            subtitle_taskinfo=[], system_font_list=[], video_mute=False, zoom_info_params=None,
        ),
        cover=None, extra_info=None, free_render_index_mode_on=False, group_container=None,
        keyframe_graph_list=[],
        keyframes=dict(adjusts=[], audios=[], effects=[], filters=[], handwrites=[],
                       stickers=[], texts=[], videos=[]),
        platform=platform, last_modified_platform=platform,
        materials=materials, tracks=tracks, relationships=[], mutable_config=None,
        name='', render_index_track_mode_on=False, retouch_cover=None, source='default',
        static_cover_image_path='', time_marks=None,
    )


def _free_name(root: Path, base: str) -> str:
    name, n = base, 2
    while (root / name).exists():
        name = f'{base}-{n}'
        n += 1
    return name


def _register(root: Path, folder: Path, draft_id: str, name: str, duration_us: int) -> None:
    """Add the draft to Jianying's index so the home page lists it."""
    index = root / 'root_meta_info.json'
    data = {}
    if index.is_file():
        try:
            data = json.loads(index.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            data = {}
    entries = [e for e in data.get('all_draft_store', [])
               if isinstance(e, dict) and str(e.get('draft_name')) != name]
    now_us = int(time.time() * 1_000_000)
    entries.append({
        'cloud_draft_cover': False, 'cloud_draft_sync': False,
        'draft_cloud_last_action_download': False, 'draft_cloud_purchase_info': '',
        'draft_cloud_template_id': '', 'draft_cloud_tutorial_info': '',
        'draft_cloud_videocut_purchase_info': '',
        'draft_cover': (folder / 'draft_cover.jpg').as_posix()
        if (folder / 'draft_cover.jpg').is_file() else '',
        'draft_fold_path': folder.as_posix(), 'draft_id': draft_id,
        'draft_is_ai_shorts': False, 'draft_is_cloud_temp_draft': False,
        'draft_is_infinite_canvas_draft': False, 'draft_is_invisible': False,
        'draft_is_pippit_draft': False, 'draft_is_web_article_video': False,
        'draft_json_file': (folder / 'draft_content.json').as_posix(),
        'draft_name': name, 'draft_new_version': '110.0.0',
        'draft_root_path': str(root), 'draft_timeline_materials_size': 0,
        'draft_type': '', 'draft_web_article_video_enter_from': '',
        'pippit_avatar_url': '', 'pippit_extra_info': '', 'pippit_id': '',
        'pippit_user_name': '', 'streaming_edit_draft_ready': True,
        'tm_draft_cloud_completed': '', 'tm_draft_cloud_entry_id': -1,
        'tm_draft_cloud_modified': 0, 'tm_draft_cloud_parent_entry_id': -1,
        'tm_draft_cloud_space_id': -1, 'tm_draft_cloud_user_id': -1,
        'tm_draft_create': int(time.time()), 'tm_draft_modified': now_us,
        'tm_draft_removed': 0, 'tm_duration': duration_us,
    })
    data['all_draft_store'] = entries
    data['draft_ids'] = len(entries)
    data['root_path'] = root.as_posix()
    index.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')),
                     encoding='utf-8')


def meta(name: str, draft_id: str, folder: Path, duration_us: int) -> dict:
    return dict(
        cloud_package_completed_time='', draft_cloud_capcut_purchase_info='',
        draft_cloud_last_action_download=False, draft_cloud_materials=[],
        draft_cloud_purchase_info='', draft_cloud_template_id='', draft_cloud_tutorial_info='',
        draft_cloud_videocut_purchase_info='',
        draft_cover='draft_cover.jpg' if (folder / 'draft_cover.jpg').is_file() else '',
        draft_deeplink_url='',
        draft_enterprise_info=dict(draft_enterprise_extra='', draft_enterprise_id='',
                                   draft_enterprise_name='', enterprise_material=[]),
        draft_fold_path=folder.as_posix(), draft_id=draft_id,
        draft_is_ai_packaging_used=False, draft_is_ai_shorts=False, draft_is_ai_translate=False,
        draft_is_article_video_draft=False, draft_is_from_deeplink='false',
        draft_is_invisible=False,
        draft_materials=[dict(type=t, value=[]) for t in (0, 1, 2, 3, 6, 7, 8)],
        draft_materials_copied_info=[], draft_name=name, draft_new_version='',
        draft_removable_storage_device='', draft_root_path=str(folder.parent),
        draft_segment_extra_info=[], draft_type='', tm_draft_cloud_completed='',
        tm_draft_cloud_modified=0, tm_draft_removed=0, tm_duration=duration_us,
    )


# Jianying resolves every material with an absolute path; relative paths and the
# ##_draftpath_placeholder_## macro both render as "媒体丢失" on this 11.9 build.
# A package therefore carries these placeholders and the installer on the target
# machine replaces them with that machine's own absolute paths.
FOLDER_TOKEN = '__DRAFT_FOLDER__'
ROOT_TOKEN = '__DRAFT_ROOT__'
NAME_TOKEN = '__DRAFT_NAME__'
DRAFT_ID_TOKEN = '__DRAFT_ID__'
CONTENT_ID_TOKEN = '__CONTENT_ID__'


def _tokenise(folder: Path) -> None:
    """Replace this machine's absolute paths with install-time placeholders."""
    folder = folder.resolve()
    parent = folder.parent
    for name in ('draft_content.json', 'draft_meta_info.json'):
        path = folder / name
        if not path.is_file():
            continue
        text = path.read_text(encoding='utf-8')
        # Folder first: its path extends the root path.
        text = text.replace(folder.as_posix(), FOLDER_TOKEN)
        text = text.replace(str(folder).replace('/', '\\'), FOLDER_TOKEN)
        text = text.replace(str(folder), FOLDER_TOKEN)
        text = text.replace(parent.as_posix(), ROOT_TOKEN)
        text = text.replace(str(parent).replace('/', '\\'), ROOT_TOKEN)
        text = text.replace(str(parent), ROOT_TOKEN)
        path.write_text(text, encoding='utf-8')


def _build_draft(projects, project_id: str, folder: Path, name: str,
                 use_preview: bool = False) -> dict:
    """Write one complete draft folder from a saved project revision.

    ``use_preview`` swaps each source for the 540x960 preview transcode: a
    portable package then travels at ~1/20 the size, at the cost of resolution.
    """
    from app.production.production_media import probe
    from app.video.video_export import build_plan

    project = projects.get(project_id)
    plan = build_plan(project)
    if plan['issues']:
        raise ValueError('无法导出到剪映：' + '；'.join(
            x['label'] + ' ' + x['error'] for x in plan['issues'][:5]))

    paths, sizes = {}, {}
    for shot in plan['shots']:
        if shot['asset_id'] in paths:
            continue
        source = projects.asset_path(shot['path'])
        if use_preview:
            preview = shot.get('preview_path')
            if preview:
                try:
                    source = projects.asset_path(preview)
                except Exception:
                    pass
        paths[shot['asset_id']] = str(source)
        # Write the encoded size, not the rotated one: Jianying applies the rotation itself.
        info = probe(source)
        sizes[shot['asset_id']] = (int(info['width']), int(info['height']))

    folder.mkdir(parents=True, exist_ok=True)
    media_dir = folder / 'media'
    media_dir.mkdir(parents=True, exist_ok=True)
    draft_name = name

    narration, music = None, None
    try:
        from app.video import video_narration as voice
        segments = plan['narration']['segments'] if plan.get('narration') else []
        if segments:
            work = folder / '_voice'
            work.mkdir(parents=True, exist_ok=True)
            narration, narration_report = voice.build(segments, projects.asset_root / 'narration_cache', work, fit_duration=True)
            spoken_end = voice.speech_end_ms(narration_report)
            # Never shrink edited shots when natural speech finishes earlier than the timeline; only expand if speech exceeds timeline.
            if spoken_end > 0 and plan.get('duration_ms', 0) >= 6000 and (spoken_end + voice.OUTRO_TAIL_MS) - plan['duration_ms'] >= 500:
                from app.video.video_export import fit_plan_to_duration
                plan = fit_plan_to_duration(plan, spoken_end + voice.OUTRO_TAIL_MS)
            aligned = voice.aligned_cues(narration_report)
            if aligned:
                plan = dict(plan, captions=aligned)
            shutil.copy2(narration, media_dir / 'narration.wav')
            narration = media_dir / 'narration.wav'
            shutil.rmtree(work, ignore_errors=True)
        track = voice.background_track(projects.asset_root / 'bgm')
        if track:
            music = media_dir / ('bgm' + track.suffix)
            shutil.copy2(track, music)
    except Exception:
        # A voice/music problem must not lose the edit: the video and text stay editable.
        narration, music = None, None

    return write_draft(plan, paths, sizes, folder, draft_name, narration, music)


def write_draft(plan, paths, sizes, folder, draft_name, narration=None, music=None):
    media_dir = folder / 'media'
    media_dir.mkdir(parents=True, exist_ok=True)
    payload = content(plan, paths, sizes, media_dir, narration, music)
    _write_cover(plan, paths, folder, payload)
    draft_id = str(uuid.uuid4()).upper()
    (folder / 'draft_content.json').write_text(
        json.dumps(payload, ensure_ascii=False, indent=4), encoding='utf-8')
    (folder / 'draft_meta_info.json').write_text(
        json.dumps(meta(draft_name, draft_id, folder, payload['duration']),
                   ensure_ascii=False, indent=4), encoding='utf-8')
    (folder / 'draft_virtual_store.json').write_text(
        json.dumps({'draft_materials': [], 'draft_virtual_store': []}, ensure_ascii=False),
        encoding='utf-8')
    return dict(plan=plan, payload=payload, draft_id=draft_id, folder=folder,
                narration=narration, music=music)


def export(projects, project_id: str, name: str | None = None, open_app: bool = True) -> dict:
    """Write one project into this machine's Jianying draft store and open Jianying."""
    root = draft_root()
    if not root.is_dir():
        raise ValueError(f'未找到剪映草稿目录：{root}')
    project = projects.get(project_id)
    base = name or f"{project['name']}-{project_id[:8]}"
    draft_name = _free_name(root, _safe_name(base))
    built = _build_draft(projects, project_id, root / draft_name, draft_name)
    payload = built['payload']
    _register(root, built['folder'], built['draft_id'], draft_name, payload['duration'])

    plan = built['plan']
    result = dict(draft_name=draft_name, folder=str(built['folder']), draft_id=built['draft_id'],
                  shots=len(plan['shots']), duration_ms=plan['duration_ms'],
                  subtitles=len(plan.get('captions') or []), narration=bool(built['narration']),
                  music=bool(built['music']))
    if open_app:
        result.update(launch())
    return result


def package(projects, project_id: str, work: Path, name: str | None = None,
            use_preview: bool = False) -> tuple[Path, dict]:
    """Build a portable .zip a colleague can install into their own Jianying.

    The archive holds draft/, draft_name.txt, install.cmd and install.ps1. Media
    paths stay tokenised until the installer rewrites them, because Jianying only
    resolves absolute paths and the target machine's folder is unknown here.
    """
    project = projects.get(project_id)
    base = name or f"{project['name']}-{project_id[:8]}"
    return package_draft(work, base, lambda folder, name: _build_draft(
        projects, project_id, folder, name, use_preview), use_preview)


def package_draft(work, base, build, use_preview=False):
    import zipfile

    draft_name = _safe_name(base)
    stage = work / 'stage'
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    built = build(stage / 'draft', draft_name)
    payload = built['payload']
    # Drafts are built in place above; tokenise those same files for transport.
    _tokenise(built['folder'])
    (stage / 'draft_name.txt').write_text(draft_name, encoding='utf-8')

    installer = Path(__file__).with_name('jianying_install.ps1')
    shutil.copy2(installer, stage / 'install.ps1')
    (stage / 'install.cmd').write_text(
        '@echo off\r\nchcp 65001 >nul\r\n'
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"\r\n',
        encoding='utf-8')
    agent = Path(__file__).with_name('jianying_agent.ps1')
    shutil.copy2(agent, stage / 'jianying_agent.ps1')
    # 批处理必须是纯 ASCII + CRLF，否则 cmd.exe 会按 OEM 码页把中文读坏。
    (stage / '剪映助手-启动.cmd').write_text(
        '@echo off\r\nchcp 65001 >nul\r\ntitle Jianying Agent\r\ncd /d "%~dp0"\r\n'
        'echo.\r\necho Starting Jianying Agent. Keep this window OPEN.\r\n'
        'echo Closing this window stops the agent.\r\necho.\r\n'
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jianying_agent.ps1"\r\n'
        'echo.\r\necho Agent stopped.\r\npause\r\n',
        encoding='ascii')
    manual = Path(__file__).with_name('剪映助手-使用说明.md')
    if manual.is_file():
        shutil.copy2(manual, stage / '剪映助手-使用说明.txt')

    archive = work / (draft_name + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(stage.rglob('*')):
            if item.is_file():
                zf.write(item, item.relative_to(stage).as_posix())
    shutil.rmtree(stage, ignore_errors=True)
    plan = built['plan']
    return archive, dict(draft_name=draft_name, quality='preview' if use_preview else 'original',
                         shots=len(plan['shots']),
                         duration_ms=plan['duration_ms'],
                         subtitles=len(plan.get('captions') or []),
                         narration=bool(built['narration']), music=bool(built['music']))


def _write_cover(plan: dict, paths: dict, folder: Path, payload: dict) -> None:
    """Grab the first frame so the draft card is not a black tile in the list."""
    from app.production.production_media import binary, run
    shots = plan.get('shots') or []
    if not shots:
        return
    shot = shots[0]
    source = paths.get(shot['asset_id'])
    if not source:
        return
    target = folder / 'draft_cover.jpg'
    at = max(0.0, shot['source_start_ms'] / 1000 + 0.2)
    args = [binary('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-ss', f'{at:.3f}', '-i', str(source),
            '-frames:v', '1', '-vf',
            f'scale={payload["canvas_config"]["width"]}:{payload["canvas_config"]["height"]}:force_original_aspect_ratio=increase,'
            f'crop={payload["canvas_config"]["width"]}:{payload["canvas_config"]["height"]},format=yuvj420p',
            '-q:v', '3', str(target)]
    try:
        run(args, 120)
    except Exception:
        target.unlink(missing_ok=True)


def _safe_name(text: str) -> str:
    cleaned = ''.join('-' if c in '\\/:*?"<>|' else c for c in str(text)).strip(' .')
    return (cleaned or '成片工程')[:60]


def _bring_to_front() -> bool:
    """Focus the Jianying window once it has one; best effort, never fatal."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return False
    user32 = ctypes.windll.user32
    hwnds = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _param):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if '剪映' in buffer.value:
                hwnds.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    if not hwnds:
        return False
    user32.ShowWindow(hwnds[0], 9)
    # Restoring the window is the part we control; SetForegroundWindow is refused
    # whenever Windows does not consider this process foreground, so its result
    # must not decide whether Jianying is up.
    user32.SetForegroundWindow(hwnds[0])
    return True


def launch(timeout: float = 25.0) -> dict:
    """Start Jianying (or focus the running copy) and wait for its window."""
    exe = launcher()
    if exe is None:
        return dict(launched=False, reason='未找到剪映安装：请先安装剪映专业版')
    try:
        os.startfile(str(exe))          # detached: the web service must not own it
    except OSError as error:
        return dict(launched=False, reason=f'无法启动剪映：{error}')
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _bring_to_front():
            return dict(launched=True, exe=str(exe))
        time.sleep(1.0)
    return dict(launched=True, exe=str(exe), reason='剪映已启动，窗口未在前台出现')


class JianyingDrafts:
    """One background job at a time: voice synthesis makes a draft take a while."""

    def __init__(self, projects):
        import threading
        self.projects = projects
        self.jobs = {}
        self.order = []
        self._lock = threading.Lock()
        self._worker = None

    def start(self, pid, body):
        body = body if isinstance(body, dict) else {}
        name = body.get('name') or None
        mode = body.get('mode') or 'local'
        if mode not in ('local', 'package'):
            raise ValueError('导出方式无效')
        quality = body.get('quality') or 'original'
        if quality not in ('original', 'preview'):
            raise ValueError('工程包画质无效')
        open_app = bool(body.get('open', True))
        with self._lock:
            for job in self.jobs.values():
                if job['project_id'] == pid and job['status'] in ('queued', 'running'):
                    return self._public(job)
            jid = uid()
            job = dict(id=jid, project_id=pid, status='queued', stage='等待写入剪映草稿',
                       created_at=time.time(), result=None, error=None,
                       name=name, open_app=open_app, mode=mode, quality=quality)
            self.jobs[jid] = job
            self.order.append(jid)
            for stale in self.order[:-20]:
                self.jobs.pop(stale, None)
            self.order = self.order[-20:]
            if self._worker is None or not self._worker.is_alive():
                import threading
                self._worker = threading.Thread(target=self._work, daemon=True,
                                                name='jianying-draft')
                self._worker.start()
            return self._public(job)

    def _work(self):
        while True:
            with self._lock:
                job = next((j for j in self.jobs.values() if j['status'] == 'queued'), None)
                if job is None:
                    self._worker = None
                    return
                job['status'] = 'running'
                job['stage'] = '正在生成可编辑草稿'
            try:
                if job['mode'] == 'package':
                    result = self._package(job)
                    job.update(result=result, status='done', stage='工程包已生成')
                else:
                    result = export(self.projects, job['project_id'], job['name'], job['open_app'])
                    job.update(result=result, status='done', stage='已写入剪映草稿')
            except Exception as error:
                job.update(status='failed', stage='写入失败', error=str(error)[-800:])

    def _package(self, job):
        """Build the portable archive a colleague installs on their own machine."""
        from app.video.video_jianying import package
        work = self.projects.asset_root / 'jianying_packages'
        work.mkdir(parents=True, exist_ok=True)
        archive, info = package(self.projects, job['project_id'], work, job['name'],
                                job.get('quality') == 'preview')
        job['archive'] = str(archive)
        return dict(info, mode='package', size=archive.stat().st_size,
                    download=f"/api/video-projects/{job['project_id']}/jianying-drafts/{job['id']}/download")

    def download(self, pid, jid):
        job = self.jobs.get(jid)
        if job is None or job['project_id'] != pid:
            raise LookupError('导出到剪映记录不存在')
        if job['status'] != 'done' or not job.get('archive'):
            raise ValueError('工程包尚未生成')
        return Path(job['archive'])

    def get(self, pid, jid):
        job = self.jobs.get(jid)
        if job is None or job['project_id'] != pid:
            raise LookupError('导出到剪映记录不存在')
        return self._public(job)

    def list(self, pid):
        items = [self._public(j) for j in self.jobs.values() if j['project_id'] == pid]
        items.sort(key=lambda x: x['created_at'], reverse=True)
        return dict(items=items)

    @staticmethod
    def _public(job):
        result = dict(job.get('result') or {})
        folder = result.pop('folder', None)
        return dict(id=job['id'], project_id=job['project_id'], status=job['status'],
                    stage=job['stage'], error=job['error'],
                    created_at=time.strftime('%Y-%m-%d %H:%M:%S',
                                             time.localtime(job['created_at'])),
                    folder=folder, **result)


class AsyncJianyingJobs:
    """Reusable background Jianying draft packager for all Stitchflow video modes."""

    def __init__(self, work_dir: Path, package_fn, download_url_fn, *, thread_name: str = 'jianying-pack', keep_archives: int = 12):
        import threading
        self.work_dir = Path(work_dir)
        self.package_fn = package_fn
        self.download_url_fn = download_url_fn
        self.thread_name = thread_name
        self.keep_archives = keep_archives
        self.jobs: dict[str, dict] = {}
        self.order: list[str] = []
        self._lock = threading.Lock()
        self._worker = None

    def start(self, pid: str, body: dict | None = None) -> dict:
        import threading
        body = body if isinstance(body, dict) else {}
        name = (str(body.get('name') or '').strip() or None)
        quality = str(body.get('quality') or 'original').strip()
        if quality not in ('original', 'preview'):
            raise ValueError('工程包画质无效')
        with self._lock:
            for job in self.jobs.values():
                if job['project_id'] == pid and job['status'] in ('queued', 'running'):
                    return self._public(job)
            jid = uid()
            job = dict(
                id=jid, project_id=pid, status='queued', stage='等待打包剪映草稿',
                created_at=time.time(), result=None, error=None,
                name=name, mode='package', quality=quality, archive=None,
            )
            self.jobs[jid] = job
            self.order.append(jid)
            for stale in self.order[:-20]:
                old = self.jobs.pop(stale, None)
                if old and old.get('archive'):
                    try:
                        Path(old['archive']).unlink(missing_ok=True)
                    except OSError:
                        pass
            self.order = self.order[-20:]
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, daemon=True, name=self.thread_name)
                self._worker.start()
            return self._public(job)

    def _work(self):
        while True:
            with self._lock:
                job = next((j for j in self.jobs.values() if j['status'] == 'queued'), None)
                if job is None:
                    self._worker = None
                    return
                job['status'] = 'running'
                job['stage'] = '正在生成多轨可编辑剪映草稿…'
            try:
                self.work_dir.mkdir(parents=True, exist_ok=True)
                run_dir = self.work_dir / job['id'][:12]
                run_dir.mkdir(parents=True, exist_ok=True)
                archive, info = self.package_fn(
                    job['project_id'], run_dir, job['name'], job.get('quality') == 'preview'
                )
                job['archive'] = str(archive)
                result = dict(
                    info,
                    mode='package',
                    size=archive.stat().st_size,
                    download=self.download_url_fn(job['project_id'], job['id']),
                )
                job.update(result=result, status='done', stage='剪映工程包已生成')
                self._prune_archives()
            except Exception as error:
                job.update(status='failed', stage='打包失败', error=str(error)[-800:])

    def _prune_archives(self):
        try:
            active_dirs = {Path(j['archive']).parent for j in self.jobs.values() if j.get('archive')}
            dirs = sorted(
                [p for p in self.work_dir.iterdir() if p.is_dir()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old_dir in dirs[self.keep_archives:]:
                if old_dir not in active_dirs:
                    shutil.rmtree(old_dir, ignore_errors=True)
        except Exception:
            pass

    def download(self, pid: str, jid: str) -> Path:
        job = self.jobs.get(jid)
        if job is None or job['project_id'] != pid:
            raise LookupError('导出到剪映记录不存在')
        if job['status'] != 'done' or not job.get('archive'):
            raise ValueError('剪映工程包尚未生成')
        p = Path(job['archive'])
        if not p.is_file():
            raise LookupError('工程包已过期，请重新生成')
        return p

    def get(self, pid: str, jid: str) -> dict:
        job = self.jobs.get(jid)
        if job is None or job['project_id'] != pid:
            raise LookupError('导出到剪映记录不存在')
        return self._public(job)

    def list(self, pid: str) -> dict:
        items = [self._public(j) for j in self.jobs.values() if j['project_id'] == pid]
        items.sort(key=lambda x: x['created_at'], reverse=True)
        return dict(items=items)

    @staticmethod
    def _public(job: dict) -> dict:
        result = dict(job.get('result') or {})
        folder = result.pop('folder', None)
        return dict(
            id=job['id'], project_id=job['project_id'], status=job['status'],
            stage=job['stage'], error=job['error'],
            created_at=time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(job['created_at'])),
            folder=folder, **result,
        )
