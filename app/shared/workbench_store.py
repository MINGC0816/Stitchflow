"""V0.4.8: account registry and paginated video operations (no external requests).

Uses the existing collections.db in-place. All destructive actions are *soft* deletes:
original MP4, transcripts, source evidence and historical task/metrics remain intact.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from app.collection.tikhub_client import profile_id
from app.collection.wechat_channels import WECHAT_CHANNELS, require_username
from app.collection.xiaohongshu import XIAOHONGSHU, xhs_profile_link

PLATFORMS = ('douyin', WECHAT_CHANNELS, XIAOHONGSHU)
PLATFORM_LABELS = {'douyin': '抖音', WECHAT_CHANNELS: '微信视频号', XIAOHONGSHU: '小红书'}
# One id shape per platform: bare Douyin aweme id, prefixed WeChat/note ids.
VIDEO_ID = re.compile(r'^(?:\d{15,24}|wechat-[0-9]{1,20}|xhs-[0-9a-f]{24})$')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def pagination(page=1, size=10):
    try:
        p, n = int(page), int(size)
    except (ValueError, TypeError):
        raise ValueError('分页参数必须是整数。')
    if p < 1 or n not in (10, 20, 50):
        raise ValueError('页码必须 ≥1，每页仅支持 10/20/50 条。')
    return p, n


def paged(items, total, page, size):
    return {'items': items, 'total': total, 'page': page, 'page_size': size,
            'total_pages': max(1, (total + size - 1) // size)}


def text_field(value, label, maximum, required=False):
    if not isinstance(value, str):
        raise ValueError(f'{label}必须是文字。')
    value = value.strip()
    if len(value) > maximum or (required and not value):
        raise ValueError(f'{label}长度不符合要求（最多 {maximum} 字）。')
    return value


def tags_field(value):
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError('标签必须是列表，最多 12 个。')
    tags = [text_field(str(v), '标签', 20, True) for v in value]
    return list(dict.fromkeys(tags))


def profile_link(source):
    if not isinstance(source, str):
        raise ValueError('请输入完整抖音博主主页链接。')
    parsed = urlsplit(source.strip())
    sec_uid = profile_id(source.strip())
    if parsed.scheme not in ('https', 'http') or parsed.hostname not in ('douyin.com', 'www.douyin.com') or not sec_uid:
        raise ValueError('仅支持完整的抖音博主主页链接（https://www.douyin.com/user/MS4...）。')
    return sec_uid, f'https://www.douyin.com/user/{sec_uid}'


def account_identity(platform, source):
    """Resolve one profile source to (platform uid, canonical profile URL).

    Douyin needs the full creator homepage; WeChat Channels needs a username
    picked from nickname search; Xiaohongshu accepts the profile URL or the bare
    24-hex user id copied from a shared note.
    """
    if platform == 'douyin':
        return profile_link(source)
    if platform == WECHAT_CHANNELS:
        return require_username(source), ''
    if platform == XIAOHONGSHU:
        return xhs_profile_link(source)
    raise ValueError('账号平台不支持。')


class WorkbenchStore:
    def __init__(self, collection_store):
        self.store = collection_store
        self.initialize()

    def initialize(self):
        with self.store.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS benchmark_accounts (
                    account_id TEXT PRIMARY KEY,
                    sec_uid TEXT NOT NULL UNIQUE,
                    profile_url TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'douyin',
                    display_name TEXT NOT NULL,
                    name_source TEXT NOT NULL DEFAULT 'manual',
                    group_name TEXT NOT NULL DEFAULT '未分组',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    tracking_enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT,
                    last_collected_at TEXT
                );
                CREATE TABLE IF NOT EXISTS video_annotations (
                    video_id TEXT PRIMARY KEY,
                    manual_title TEXT,
                    content_type TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    account_id TEXT,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_accounts_group ON benchmark_accounts(deleted_at,group_name,status);
                CREATE INDEX IF NOT EXISTS idx_accounts_name ON benchmark_accounts(display_name);
                CREATE INDEX IF NOT EXISTS idx_videos_author_uid ON videos(author_sec_uid);
                CREATE INDEX IF NOT EXISTS idx_annotations_deleted ON video_annotations(deleted_at);
                CREATE INDEX IF NOT EXISTS idx_annotations_account ON video_annotations(account_id);
            ''')
            # Upgrade existing V0.4.8 databases in place; never overwrite names.
            columns = {r[1] for r in db.execute('PRAGMA table_info(benchmark_accounts)')}
            if 'name_source' not in columns:
                db.execute("ALTER TABLE benchmark_accounts ADD COLUMN name_source TEXT NOT NULL DEFAULT 'manual'")
            if 'platform' not in columns:
                db.execute("ALTER TABLE benchmark_accounts ADD COLUMN platform TEXT NOT NULL DEFAULT 'douyin'")
            if 'analysis_template_id' not in columns:
                db.execute("ALTER TABLE benchmark_accounts ADD COLUMN analysis_template_id TEXT NOT NULL DEFAULT 'default'")

    @staticmethod
    def _account_dict(row):
        if row is None:
            return None
        entry = dict(row)
        entry['tags'] = json.loads(entry.pop('tags_json', '[]') or '[]')
        entry['tracking_enabled'] = bool(entry['tracking_enabled'])
        return entry

    def account(self, account_id):
        with self.store.connection() as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM benchmark_accounts WHERE account_id=? AND deleted_at IS NULL', (account_id,)).fetchone()
            return self._account_dict(row)

    def list_accounts(self, *, page=1, page_size=10, keyword='', name='', sec_uid='',
                      group='', status='', sort='updated', platform=''):
        page, page_size = pagination(page, page_size)
        filters, args = ['a.deleted_at IS NULL'], []
        if keyword:
            filters.append('(a.display_name LIKE ? OR a.sec_uid LIKE ? OR a.note LIKE ?)')
            args += [f'%{keyword}%' for _ in range(3)]
        if name:
            filters.append('a.display_name LIKE ?'); args.append(f'%{name}%')
        if sec_uid:
            filters.append('a.sec_uid LIKE ?'); args.append(f'%{sec_uid}%')
        if platform:
            if platform not in PLATFORMS:
                raise ValueError('账号平台不支持。')
            filters.append('a.platform=?'); args.append(platform)
        if group:
            filters.append('a.group_name=?'); args.append(group)
        if status:
            if status not in ('active', 'paused'):
                raise ValueError('账号状态参数不正确。')
            filters.append('a.status=?'); args.append(status)
        order = {'updated': 'a.updated_at DESC,a.account_id DESC',
                 'name': 'a.display_name COLLATE NOCASE ASC',
                 'videos': 'video_count DESC,a.updated_at DESC',
                 'last_collect': 'a.last_collected_at DESC,a.updated_at DESC'}.get(sort)
        if not order:
            raise ValueError('账号排序字段不支持。')
        where = ' AND '.join(filters)
        with self.store.connection() as db:
            db.row_factory = sqlite3.Row
            total = db.execute(f'SELECT COUNT(*) FROM benchmark_accounts a WHERE {where}', args).fetchone()[0]
            rows = db.execute(f'''
                SELECT a.*, (SELECT COUNT(*) FROM videos v
                  LEFT JOIN video_annotations n ON n.video_id=v.video_id
                  WHERE n.deleted_at IS NULL AND (n.account_id=a.account_id OR
                    (n.account_id IS NULL AND v.platform=a.platform AND v.author_sec_uid=a.sec_uid)))
                    AS video_count
                FROM benchmark_accounts a WHERE {where}
                ORDER BY {order} LIMIT ? OFFSET ?
            ''', (*args, page_size, (page - 1) * page_size)).fetchall()
        return paged([self._account_dict(r) for r in rows], total, page, page_size)

    def account_stats(self):
        with self.store.connection() as db:
            data = db.execute('''SELECT COUNT(*), COALESCE(SUM(status='active'),0),
                COALESCE(SUM(status='paused'),0),
                COALESCE(SUM(last_collected_at IS NULL),0)
                FROM benchmark_accounts WHERE deleted_at IS NULL''').fetchone()
        return dict(total=data[0], active=data[1], paused=data[2], never_collected=data[3])

    def account_groups(self):
        with self.store.connection() as db:
            return [r[0] for r in db.execute('''SELECT DISTINCT group_name FROM benchmark_accounts
                WHERE deleted_at IS NULL ORDER BY group_name''')]

    @staticmethod
    def _usable_name(value):
        return isinstance(value, str) and 0 < len(value.strip()) <= 80 and value.strip() not in ('未知作者', '未知账号', '抖音用户')

    def known_account_name(self, sec_uid):
        '''Local metadata first: registering an account never spends API credits.'''
        with self.store.connection() as db:
            row = db.execute('''SELECT author FROM videos
                WHERE author_sec_uid=? AND author IS NOT NULL AND trim(author)<>''
                ORDER BY last_seen_at DESC LIMIT 1''', (sec_uid,)).fetchone()
        return row[0].strip() if row and self._usable_name(row[0]) else None

    def recognize_account_name(self, account_id, videos):
        '''Learn the nickname from a confirmed homepage scan, preserving manual edits.'''
        current = self.account(account_id)
        if not current or current['name_source'] == 'manual':
            return False
        candidates = [str(row.get('author')).strip() for row in videos
                      if isinstance(row, dict) and self._usable_name(row.get('author'))
                      and row.get('author_sec_uid') in (None, '', current['sec_uid'])]
        if not candidates:
            return False
        # Prefer the most frequent publisher nickname in this creator's feed.
        from collections import Counter
        name = Counter(candidates).most_common(1)[0][0]
        with self.store.connection() as db:
            db.execute('''UPDATE benchmark_accounts SET display_name=?,name_source='auto',updated_at=?
                WHERE account_id=? AND deleted_at IS NULL AND name_source IN ('pending','auto')''',
                (name,now(),account_id))
        return True

    def create_account(self, payload):
        if not isinstance(payload, dict):
            raise ValueError('账号内容必须是 JSON 对象。')
        template_id = self._analysis_template(payload.get('analysis_template_id', 'default'))
        platform = payload.get('platform', 'douyin')
        source = payload.get('source', payload.get('profile_url'))
        if platform == WECHAT_CHANNELS:
            uid, url = require_username(source), ''
            nickname = text_field(payload.get('nickname', ''), '视频号昵称', 80)
        else:
            uid, url = account_identity(platform, source)
            # Xiaohongshu search already knows the nickname; Douyin learns it later.
            nickname = (text_field(payload.get('nickname', ''), '博主昵称', 80)
                        if platform == XIAOHONGSHU else '')
        requested = text_field(payload.get('display_name', ''), '账号名称', 80)
        known = (nickname or self.known_account_name(uid)) if not requested else None
        name = requested or known or ('待识别 · ' + uid[:12] + '…')
        name_source = 'manual' if requested else ('auto' if known else 'pending')
        group = text_field(payload.get('group_name', '未分组'), '账号分组', 40) or '未分组'
        note = text_field(payload.get('note', ''), '备注', 1000)
        tags = tags_field(payload.get('tags', []))
        status = payload.get('status', 'active')
        if status not in ('active', 'paused'):
            raise ValueError('账号状态只支持 active/paused。')
        track = payload.get('tracking_enabled', True)
        if not isinstance(track, bool):
            raise ValueError('跟踪开关必须是布尔值。')
        identifier, timestamp = uuid.uuid4().hex, now()
        with self.store.connection() as db:
            existing = db.execute('SELECT account_id,deleted_at FROM benchmark_accounts WHERE platform=? AND sec_uid=?',
                                  (platform, uid)).fetchone()
            if existing:
                if not existing[1]:
                    raise ValueError('该博主已添加，请直接编辑已有账号。')
                identifier = existing[0]
                db.execute('''UPDATE benchmark_accounts SET profile_url=?,display_name=?,group_name=?,
                    tags_json=?,note=?,status=?,tracking_enabled=?,deleted_at=NULL,updated_at=?,
                    name_source=? WHERE account_id=?''',
                    (url,name,group,json.dumps(tags,ensure_ascii=False),note,status,int(track),timestamp,name_source,identifier))
            else:
                db.execute('''INSERT INTO benchmark_accounts
                    (account_id,sec_uid,profile_url,platform,display_name,group_name,tags_json,note,status,
                     tracking_enabled,created_at,updated_at,name_source,analysis_template_id)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (identifier,uid,url,platform,name,group,json.dumps(tags,ensure_ascii=False),note,
                     status,int(track),timestamp,timestamp,name_source,template_id))
            db.execute('UPDATE benchmark_accounts SET analysis_template_id=? WHERE account_id=?',
                       (template_id, identifier))
        return self.account(identifier)

    def _analysis_template(self, template_id):
        if not isinstance(template_id, str):
            raise ValueError('文案分析模板无效。')
        with self.store.connection() as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_templates'").fetchone()
            if exists:
                if not db.execute('SELECT 1 FROM analysis_templates WHERE template_id=?', (template_id,)).fetchone():
                    raise ValueError('文案分析模板不存在。')
            elif template_id != 'default':
                raise ValueError('文案分析模板不存在。')
        return template_id

    def update_account(self, account_id, payload):
        if not isinstance(payload, dict):
            raise ValueError('账号内容必须是 JSON 对象。')
        current = self.account(account_id)
        if not current:
            raise LookupError('对标账号不存在。')
        template_id = self._analysis_template(payload.get('analysis_template_id', current['analysis_template_id']))
        if payload.get('platform', current['platform']) != current['platform']:
            raise ValueError('已有对标账号的平台不可更改。')
        if 'source' in payload or 'profile_url' in payload:
            source = payload.get('source', payload.get('profile_url'))
            uid = account_identity(current['platform'], source)[0]
            if uid != current['sec_uid']:
                raise ValueError('博主主页身份不可直接更改，请新增另一个账号。')
        data = {
            'display_name': text_field(payload.get('display_name', current['display_name']), '账号名称', 80),
            'group_name': text_field(payload.get('group_name', current['group_name']), '账号分组', 40) or '未分组',
            'note': text_field(payload.get('note', current['note']), '备注', 1000),
            'tags': tags_field(payload.get('tags', current['tags'])),
            'status': payload.get('status', current['status']),
            'tracking_enabled': payload.get('tracking_enabled', current['tracking_enabled'])
        }
        if data['status'] not in ('active', 'paused') or not isinstance(data['tracking_enabled'], bool):
            raise ValueError('状态或跟踪开关不正确。')
        if 'display_name' in payload:
            if data['display_name']:
                source = 'manual'
            else:
                cached = self.known_account_name(current['sec_uid'])
                data['display_name'] = cached or ('待识别 · ' + current['sec_uid'][:12] + '…')
                source = 'auto' if cached else 'pending'
        else:
            source = current['name_source']
        with self.store.connection() as db:
            db.execute('''UPDATE benchmark_accounts SET display_name=?,group_name=?,note=?,tags_json=?,
                status=?,tracking_enabled=?,updated_at=?,name_source=? WHERE account_id=? AND deleted_at IS NULL''',
                (data['display_name'],data['group_name'],data['note'],json.dumps(data['tags'],ensure_ascii=False),
                 data['status'],int(data['tracking_enabled']),now(),source,account_id))
            db.execute('UPDATE benchmark_accounts SET analysis_template_id=? WHERE account_id=?',
                       (template_id, account_id))
        return self.account(account_id)

    def delete_account(self, account_id):
        if not self.account(account_id):
            raise LookupError('对标账号不存在。')
        with self.store.connection() as db:
            db.execute('UPDATE benchmark_accounts SET deleted_at=?,updated_at=? WHERE account_id=?',
                       (now(),now(),account_id))
        return {'deleted': True, 'videos_preserved': True}

    def mark_collected(self, account_id):
        with self.store.connection() as db:
            db.execute('UPDATE benchmark_accounts SET last_collected_at=? WHERE account_id=? AND deleted_at IS NULL',
                       (now(),account_id))

    def link_collected_videos(self, task_id, account_id):
        """Assign discovered videos to the account, including rows with missing author_sec_uid."""
        with self.store.connection() as db:
            rows = db.execute('SELECT video_id FROM collection_candidates WHERE task_id=?', (task_id,)).fetchall()
            timestamp = now()
            for (video_id,) in rows:
                db.execute('''INSERT INTO video_annotations (video_id,account_id,updated_at)
                    VALUES (?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                    account_id=excluded.account_id,updated_at=excluded.updated_at''',
                    (video_id, account_id, timestamp))

    # Keep all persisted rows, resolve metrics by latest snapshot and annotations by video id.
    _video_from = '''FROM videos v
        LEFT JOIN video_annotations n ON n.video_id=v.video_id
        LEFT JOIN video_metrics m ON m.rowid=(SELECT m2.rowid FROM video_metrics m2
          WHERE m2.video_id=v.video_id ORDER BY m2.captured_at DESC,m2.rowid DESC LIMIT 1)
        LEFT JOIN media_assets asset ON asset.video_id=v.video_id
        LEFT JOIN transcripts tr ON tr.video_id=v.video_id
        LEFT JOIN collection_tasks job ON job.rowid=(SELECT j2.rowid FROM collection_tasks j2
          WHERE j2.video_id=v.video_id AND j2.source_type='video_process'
          ORDER BY j2.created_at DESC,j2.rowid DESC LIMIT 1)
        LEFT JOIN benchmark_accounts a ON (a.account_id=n.account_id OR
            (n.account_id IS NULL AND a.platform=v.platform AND a.sec_uid=v.author_sec_uid))
          AND a.deleted_at IS NULL'''

    def _video_where(self, keyword='', title='', video_id='', account='', group='', days=0,
                     download='', transcript='', content_type='', tag=''):
        clauses, args = ['n.deleted_at IS NULL'], []
        if keyword:
            clauses.append('(COALESCE(n.manual_title,v.title,\'\') LIKE ? OR COALESCE(v.author,\'\') LIKE ? OR v.video_id LIKE ?)')
            args.extend([f'%{keyword}%']*3)
        if title:
            clauses.append("COALESCE(n.manual_title,v.title,'') LIKE ?"); args.append(f'%{title}%')
        if video_id:
            clauses.append('v.video_id LIKE ?'); args.append(f'%{video_id}%')
        if account:
            clauses.append('(a.account_id=? OR a.sec_uid=?)'); args.extend([account,account])
        if group:
            clauses.append('a.group_name=?'); args.append(group)
        if days and int(days)!=0:
            days=int(days)
            if days not in (1,7,30,90,180):
                raise ValueError('发布时间范围不支持。')
            cutoff = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat(timespec='seconds')
            clauses.append('julianday(v.published_at)>=julianday(?)'); args.append(cutoff)
        if download:
            if download not in ('downloaded','pending'):
                raise ValueError('下载状态不正确。')
            clauses.append('asset.file_path IS NOT NULL' if download=='downloaded' else 'asset.file_path IS NULL')
        if transcript:
            if transcript not in ('done','pending','no_speech'):
                raise ValueError('转写状态不正确。')
            clauses.append({'done': "tr.video_id IS NOT NULL AND tr.status='done'",
                            'pending': 'tr.video_id IS NULL',
                            'no_speech': "tr.status='no_speech'"}[transcript])
        if content_type:
            clauses.append('n.content_type=?'); args.append(content_type)
        if tag:
            clauses.append("EXISTS (SELECT 1 FROM json_each(COALESCE(n.tags_json,'[]')) WHERE value=?)")
            args.append(tag)
        return ' AND '.join(clauses), args

    @staticmethod
    def _video_entry(row):
        item = dict(row)
        item['tags'] = json.loads(item.pop('tags_json', '[]') or '[]')
        item['title'] = item.get('manual_title') or item.get('source_title') or ''
        item['download_status'] = 'downloaded' if item.get('file_path') else 'pending'
        item['transcription_status'] = item.get('transcript_status') or 'pending'
        return item

    def list_videos(self, *, page=1, page_size=10, keyword='', title='', video_id='',
                    account='', group='', days=0, download='', transcript='', content_type='', tag='',
                    sort='published_desc', grouping='none'):
        page, page_size = pagination(page, page_size)
        where, args = self._video_where(keyword,title,video_id,account,group,days,download,
                                        transcript,content_type,tag)
        order = {'published_desc':'v.published_at DESC,v.video_id DESC',
                 'published_asc':'v.published_at ASC,v.video_id ASC',
                 'likes_desc':'m.likes DESC,v.video_id DESC',
                 'heat_desc':'m.heat DESC,v.video_id DESC',
                 'collected_desc':'v.last_seen_at DESC,v.video_id DESC',
                 'downloaded_desc':'CASE WHEN asset.downloaded_at IS NULL THEN 1 ELSE 0 END ASC,asset.downloaded_at DESC,v.video_id DESC'}.get(sort)
        if not order:
            raise ValueError('排序字段不支持。')
        groups = {'none':'', 'account':"COALESCE(a.display_name,v.author,'未知账号')",
                  'date':"COALESCE(substr(v.published_at,1,10),'日期未知')",
                  'download':"CASE WHEN asset.file_path IS NULL THEN '未下载' ELSE '已下载' END",
                  'transcript':"COALESCE(tr.status,'待转写')"}
        if grouping not in groups:
            raise ValueError('分组方式不支持。')
        # Grouping changes display grouping, not pagination units.
        group_order = (groups[grouping]+' ASC,') if grouping!='none' else ''
        with self.store.connection() as db:
            db.row_factory = sqlite3.Row
            total = db.execute(f'SELECT COUNT(*) {self._video_from} WHERE {where}',args).fetchone()[0]
            rows = db.execute(f'''
                SELECT v.video_id, v.source_url,v.platform,v.title AS source_title,v.author,v.author_sec_uid,
                    v.published_at,v.cover_url,v.duration_ms,v.first_seen_at,v.last_seen_at,
                    n.manual_title,n.content_type,n.tags_json,n.note,n.updated_at AS edited_at,
                    COALESCE(a.account_id,n.account_id) AS account_id,a.display_name AS account_name,
                    a.group_name AS account_group,
                    m.likes,m.comments,m.favorites,m.shares,m.heat,m.captured_at,
                    asset.file_path,asset.byte_size,asset.downloaded_at,tr.status AS transcript_status,
                    job.status AS processing_status,job.stage AS processing_stage,
                    {groups[grouping] or "''"} AS group_label
                {self._video_from} WHERE {where}
                ORDER BY {group_order} {order} LIMIT ? OFFSET ?
            ''',(*args,page_size,(page-1)*page_size)).fetchall()
        return paged([self._video_entry(row) for row in rows],total,page,page_size)

    def video(self, video_id):
        found = self.list_videos(page=1,page_size=10,keyword=video_id)
        return next((r for r in found['items'] if r['video_id']==video_id),None)

    def video_stats(self):
        with self.store.connection() as db:
            r=db.execute('''SELECT COUNT(*),
               COALESCE(SUM(a.file_path IS NOT NULL),0),
               COALESCE(SUM(tr.video_id IS NOT NULL),0)
               FROM videos v LEFT JOIN video_annotations n ON n.video_id=v.video_id
               LEFT JOIN media_assets a ON a.video_id=v.video_id
               LEFT JOIN transcripts tr ON tr.video_id=v.video_id
               WHERE n.deleted_at IS NULL''').fetchone()
        return dict(total=r[0], downloaded=r[1], transcribed=r[2])

    def update_video(self, video_id, payload):
        if not self.video(video_id):
            raise LookupError('视频记录不存在。')
        if not isinstance(payload,dict):
            raise ValueError('视频修改内容必须是 JSON 对象。')
        values={
            'manual_title': text_field(payload.get('manual_title',self.video(video_id).get('manual_title') or ''),'自定义标题',200),
            'content_type': text_field(payload.get('content_type',self.video(video_id).get('content_type') or ''),'内容类型',40),
            'tags': tags_field(payload.get('tags',self.video(video_id).get('tags') or [])),
            'note':text_field(payload.get('note',self.video(video_id).get('note') or ''),'备注',2000),
        }
        account_id=payload.get('account_id')
        if account_id and not self.account(account_id):
            raise ValueError('指定的对标账号不存在。')
        # Keep current account association unless explicitly changed.
        previous=self.video(video_id)
        if account_id is None:
            account_id = previous.get('account_id')
        with self.store.connection() as db:
            db.execute('''INSERT INTO video_annotations
                  (video_id,manual_title,content_type,tags_json,note,account_id,updated_at)
                  VALUES (?,?,?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET
                  manual_title=excluded.manual_title,content_type=excluded.content_type,
                  tags_json=excluded.tags_json,note=excluded.note,
                  account_id=excluded.account_id,updated_at=excluded.updated_at''',
                (video_id,values['manual_title'] or None,values['content_type'],
                 json.dumps(values['tags'],ensure_ascii=False),values['note'],account_id,now()))
        return self.video(video_id)

    def delete_videos(self, ids):
        if not isinstance(ids,list) or not 1<=len(ids)<=50 or len(ids)!=len(set(ids)):
            raise ValueError('每次删除 1～50 条不同的视频记录。')
        if any(not isinstance(i,str) or not VIDEO_ID.fullmatch(i) for i in ids):
            raise ValueError('视频 ID 格式不正确。')
        timestamp=now()
        with self.store.connection() as db:
            valid={r[0] for r in db.execute('SELECT video_id FROM videos WHERE video_id IN ('+','.join('?'*len(ids))+')',ids)}
            if valid!=set(ids):
                raise LookupError('部分视频不存在，未执行删除。')
            db.executemany('''INSERT INTO video_annotations (video_id,updated_at,deleted_at)
                VALUES (?,?,?) ON CONFLICT(video_id) DO UPDATE SET deleted_at=excluded.deleted_at,updated_at=excluded.updated_at''',
                [(i,timestamp,timestamp) for i in ids])
        return {'deleted':len(ids),'files_preserved':True}

    def list_tasks(self, *,page=1,page_size=10,kind='collection',scope='',status='',object_id=''):
        """Page durable tasks by the business screen that owns them."""
        page,page_size=pagination(page,page_size)
        if not scope:
            scope='transcriptions' if kind=='transcription' else 'accounts'
        if scope not in ('accounts','videos','transcriptions'):
            raise ValueError('任务范围不支持。')
        if status and status not in ('queued','running','done','partial','failed','interrupted'):
            raise ValueError('任务状态不支持。')
        clauses=[]
        args=[]
        if status:
            clauses.append('t.status=?');args.append(status)
        if scope=='accounts':
            clauses.append("t.source_type='profile'")
            if object_id:
                clauses.append('t.account_id=?');args.append(object_id)
            source='''collection_tasks t
                LEFT JOIN benchmark_accounts a ON a.account_id=t.account_id'''
            fields="t.*,a.display_name AS account_name,NULL AS video_title,NULL AS cover_url"
        elif scope=='videos':
            clauses.append("t.source_type='video_process'")
            if object_id:
                clauses.append('t.video_id=?');args.append(object_id)
            source='''collection_tasks t
                LEFT JOIN videos v ON v.video_id=t.video_id
                LEFT JOIN video_annotations n ON n.video_id=v.video_id
                LEFT JOIN benchmark_accounts a ON a.account_id=n.account_id'''
            fields="t.*,a.display_name AS account_name,COALESCE(n.manual_title,v.title) AS video_title,v.cover_url"
        else:
            if object_id:
                clauses.append('t.video_id=?');args.append(object_id)
            source='''transcription_tasks t
                LEFT JOIN videos v ON v.video_id=t.video_id
                LEFT JOIN video_annotations n ON n.video_id=v.video_id
                LEFT JOIN benchmark_accounts a ON a.account_id=n.account_id'''
            fields="t.*,a.display_name AS account_name,COALESCE(n.manual_title,v.title) AS video_title,v.cover_url"
        where=(' WHERE '+' AND '.join(clauses)) if clauses else ''
        with self.store.connection() as db:
            db.row_factory=sqlite3.Row
            total=db.execute(f'SELECT COUNT(*) FROM {source}{where}',args).fetchone()[0]
            active=db.execute(f'''SELECT COUNT(*) FROM {source}{where}
                {'AND' if where else 'WHERE'} t.status IN ('queued','running')''',args).fetchone()[0]
            rows=[dict(r) for r in db.execute(f'''SELECT {fields} FROM {source}{where}
                ORDER BY t.created_at DESC,t.rowid DESC LIMIT ? OFFSET ?''',
                (*args,page_size,(page-1)*page_size))]
        for item in rows:
            item.pop('filters_json',None)
            item.pop('source_input',None)
            item['scope']=scope
            item['task_type']={'accounts':'作品采集','videos':'下载并转写',
                               'transcriptions':'口播转写'}[scope]
            item['object_name']=(item.get('account_name') if scope=='accounts' else
                                 item.get('video_title')) or item.get('video_id') or '未知对象'
        result=paged(rows,total,page,page_size)
        result['active_count']=active
        return result

    def list_transcripts(self, *,page=1,page_size=10,keyword='',title='',video_id='',account='',status=''):
        page,page_size=pagination(page,page_size)
        clauses=[]
        args=[]
        if keyword:  # compatibility for old callers
            clauses.append('tr.video_id LIKE ?');args.append(f'%{keyword}%')
        if title:
            clauses.append("COALESCE(n.manual_title,v.title,'') LIKE ?");args.append(f'%{title}%')
        if video_id:
            clauses.append('tr.video_id LIKE ?');args.append(f'%{video_id}%')
        if account:
            clauses.append('a.account_id=?');args.append(account)
        if status:
            if status not in ('done','no_speech'):
                raise ValueError('口播状态不支持。')
            clauses.append('tr.status=?');args.append(status)
        where=(' WHERE '+' AND '.join(clauses)) if clauses else ''
        source='''transcripts tr
            LEFT JOIN videos v ON v.video_id=tr.video_id
            LEFT JOIN video_annotations n ON n.video_id=tr.video_id
            LEFT JOIN benchmark_accounts a ON a.account_id=n.account_id'''
        with self.store.connection() as db:
            db.row_factory=sqlite3.Row
            total=db.execute(f'SELECT COUNT(*) FROM {source}{where}',args).fetchone()[0]
            rows=[dict(r) for r in db.execute(f'''SELECT tr.video_id,tr.model,tr.language,tr.duration,
                tr.status,tr.segment_count,tr.updated_at,tr.media_path,
                length(COALESCE(NULLIF(tr.corrected_text,''),tr.raw_text)) AS char_count,
                substr(COALESCE(NULLIF(tr.corrected_text,''),tr.raw_text),1,180) AS excerpt,
                COALESCE(n.manual_title,v.title) AS title,v.cover_url,v.platform,v.author,
                a.account_id,a.display_name AS account_name
                FROM {source}{where} ORDER BY tr.updated_at DESC,tr.video_id DESC LIMIT ? OFFSET ?''',
                (*args,page_size,(page-1)*page_size))]
        return paged(rows,total,page,page_size)
