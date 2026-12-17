"""Import the user's 198-row, 12-field workbook without a model or polling.

This importer is specific to the workbook supplied on 2026-11-24. It never
modifies the workbook, transcripts, source documents, or creative sessions.
"""
from __future__ import annotations
from app.paths import PROJECT_ROOT

import argparse
import hashlib
import json
import posixpath
import re
import sqlite3
import sys
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from app.analysis.analysis_store import stable_hash, utc_now
from app.analysis.audience_fields import fields_from_groups, meaningful_values, person_fields
from app.analysis.audience_schema import TEMPLATE_ID, validate_result

ROOT = PROJECT_ROOT
VERSION = 'annotated_198_12fields_20261124'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def read_workbook(path):
    sheets = {}
    with zipfile.ZipFile(path) as archive:
        strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            strings = [''.join(t.text or '' for t in item.findall('.//s:t', NS))
                       for item in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
        links = {r.get('Id'): r.get('Target') for r in
                 ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))}
        for sheet in ET.fromstring(archive.read('xl/workbook.xml')).find('s:sheets', NS):
            target = links[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
            target = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
            rows = []
            for row in ET.fromstring(archive.read(target)).findall('s:sheetData/s:row', NS):
                cells = {}
                for cell in row.findall('s:c', NS):
                    if cell.find('s:f', NS) is not None:
                        raise ValueError('导入数据不接受公式：' + sheet.get('name') + '/' + cell.get('r'))
                    value = cell.find('s:v', NS)
                    kind = cell.get('t')
                    cells[re.sub(r'\d', '', cell.get('r'))] = (
                        ''.join(t.text or '' for t in cell.findall('s:is//s:t', NS))
                        if kind == 'inlineStr' else strings[int(value.text)]
                        if kind == 's' and value is not None else value.text if value is not None else '')
                rows.append(cells)
            headers = rows[0]
            sheets[sheet.get('name')] = [
                {name: row.get(col, '') for col, name in headers.items() if name}
                for row in rows[1:] if row.get('A')]
    return sheets


def title_key(value):
    return re.sub(r'\s+', '', value.removesuffix('.md').splitlines()[0]).replace('＃', '#')


def match_documents(originals, documents):
    matched = {}
    used = set()
    for original in originals:
        text = original['原始正文（保留换行）']
        title = original['原始标题（含标签）']
        by_body = [d for d in documents if d['content'] == text]
        by_title = [d for d in documents if title_key(d['title']) == title_key(title)]
        matches = [d for d in by_body if d in by_title] or (by_body if len(by_body) == 1 else [])
        method = 'exact_body'
        if not matches:
            matches = by_title
            method = 'exact_title'
        if len(matches) != 1 or matches[0]['document_id'] in used:
            raise ValueError('素材无法唯一对应：' + original['素材编号'])
        document = matches[0]
        used.add(document['document_id'])
        matched[original['素材编号']] = (document, method)
    return matched


def split_labels(value):
    return list(dict.fromkeys(v.strip() for v in re.split(r'[；;、\n]', value) if v.strip()))


def category_labels(raw):
    parts = {}
    for part in re.split('[｜|]', raw):
        match = re.fullmatch(r'(主要|顺带)[：:](.*)', part.strip())
        if match:
            parts['主要讲述' if match[1] == '主要' else '顺带提及'] = split_labels(match[2])
        else:
            parts.setdefault('主要讲述', []).extend(split_labels(part))
    return list(dict.fromkeys(v for labels in parts.values() for v in labels)), parts


def convert(annotation, document, prompt):
    fields = fields_from_groups(prompt['fields'])
    people = person_fields(fields)
    text = document['content']
    values = {}
    category_roles = {}
    for key, field in fields.items():
        if field['name'] not in annotation:
            raise ValueError('表格缺少当前字段：' + field['name'])
        raw = annotation[field['name']]
        labels, roles = category_labels(raw) if key == 'category' else (split_labels(raw), {})
        if any(v not in field['values'] for v in labels):
            raise ValueError(annotation['素材编号'] + ' 枚举不兼容：' + field['name'] + '/' + raw)
        labels = meaningful_values(field, labels)
        if field['type'] == 'single' and len(labels) > 1:
            raise ValueError(annotation['素材编号'] + ' 单选字段存在多个值：' + field['name'])
        values[key] = (labels[0] if labels else None) if field['type'] == 'single' else labels
        if roles:
            category_roles = {name: meaningful_values(field, labels) for name, labels in roles.items()}

    empty = {key: None if fields[key]['type'] == 'single' else [] for key in people}
    base = {key: values[key] for key in people}
    profiles, recommendations = [], []

    def person(assigned, roles=None):
        profiles.append({'person_id': 'P' + str(len(profiles) + 1),
                         'roles': roles or ['主要穿衣人', '购买人'],
                         'fields': {**empty, **assigned}, 'evidence': text})

    def recommend(assigned):
        if any(assigned.values()):
            recommendations.append({'fields': {**empty, **assigned}, 'evidence': text})

    card = annotation['素材编号']
    kind = values['content_type']
    # These assignments refer to this workbook's IDs and source text, never to
    # the former 142-row workbook. Keep reviewed labels intact; only separate
    # the people to whom the workbook's notes explicitly attribute those labels.
    if kind == '无效素材':
        recommend(base)
    elif card == 'V097':
        person({'audience_identity': base['audience_identity'], 'wearing_scene': base['wearing_scene'],
                'desired_effect': [v for v in base['desired_effect'] if v == '简单耐看有质感']})
        person({'body_traits': base['body_traits'],
                'desired_effect': [v for v in base['desired_effect'] if v != '简单耐看有质感']})
    elif card in ('V131', 'V190'):
        person({'audience_identity': [v for v in base['audience_identity'] if v == '老师']})
        person({**base, 'audience_identity': [v for v in base['audience_identity'] if v != '老师']})
    elif card == 'V150':
        person(base, ['主要穿衣人'])
        person({}, ['购买人'])
    elif card in ('V121', 'V152'):
        person(base)
        person({}, ['同行人', '购买人'])
    elif card == 'V082':
        person(base)
        person({'desired_effect': base['desired_effect']})
    elif kind in ('顾客到店故事', '顾客走单分享'):
        actual = dict(base)
        if card in ('V162', 'V174', 'V180'):
            # "微胖可穿" and the explicit upper weight limit describe who a
            # garment suits, rather than the actual customer's body.
            recommend({'body_traits': actual.pop('body_traits')})
        if kind == '顾客走单分享':
            person({})
            recommend(actual)
        else:
            person(actual)
    else:
        # Store/product copy addresses a target reader; it is not proof that a
        # fictional actual customer came to the store.
        recommend(base)

    managed = {group['key']: {dim['name']: document.get(dim['source']) if dim.get('source')
               else values[dim.get('semantic_key', dim['id'])] for dim in group['dimensions']}
               for group in prompt['fields']}
    records = []
    for index, item in enumerate(profiles):
        role = '主要穿衣人' if '主要穿衣人' in item['roles'] else item['roles'][0]
        for key, labels in item['fields'].items():
            for label in labels if isinstance(labels, list) else [labels] if labels else []:
                records.append({'field': key, 'value': label, 'subject_type': role,
                                'subject_id': item['person_id'], 'quote': text})
    for index, item in enumerate(recommendations, 1):
        for key, labels in item['fields'].items():
            for label in labels if isinstance(labels, list) else [labels] if labels else []:
                records.append({'field': key, 'value': label, 'subject_type': '明确推荐对象',
                                'subject_id': 'R' + str(index), 'quote': text})
    for key, field in fields.items():
        if key in people:
            continue
        labels = values[key]
        for label in labels if isinstance(labels, list) else [labels] if labels else []:
            records.append({'field': key, 'value': label, 'subject_type': '整篇表达',
                            'subject_id': 'document', 'quote': text})
    evidence = []
    if 'category' in fields:
        field = fields['category']
        for role, labels in category_roles.items():
            if labels:
                evidence.append({'field_path': 'managed_fields.' + field['group_key'] + '.' + field['name'] + '.' + role,
                                 'evidence': text})
    result = {'sample': {'sample_id': document['document_id'], 'schema_version': '2.5',
                        'source_platform': '微信视频号' if str(document.get('video_id', '')).startswith('wechat-') else '抖音' if document.get('video_id') else None},
              'audience_schema_version': 'audience_v1', 'managed_fields': managed,
              'audience_profiles': profiles, 'recommended_audience': recommendations,
              'classification_gaps': [], 'knowledge_relations': [],
              'content_sequence': [{'order': 1, 'function': '商品介绍' if kind == '商品上新/讲款' else '过往经历' if kind == '顾客到店故事' else '价值评价', 'original_text': text}],
              'enum_evidence': records, 'expression_spans': [],
              'extraction_meta': {'evidence_records': evidence}}
    errors = validate_result(result, document, {**prompt, 'analysis_mode': 'audience'})
    if errors:
        raise ValueError(card + '：' + '；'.join(errors))
    return result, category_roles


def snapshot(db, table):
    rows = [tuple(row) for row in db.execute('SELECT * FROM [' + table + '] ORDER BY rowid')]
    return {'count': len(rows), 'sha256': stable_hash(rows)}


def import_annotations(workbook, data, apply=False):
    sheets = read_workbook(workbook)
    annotations = sheets['12字段标注']
    originals = sheets['原始文案']
    if len(annotations) != 198 or len(originals) != 198:
        raise ValueError('本次专用导入要求两张表各198条记录。')
    originals = {r['素材编号']: r for r in originals}
    if len(originals) != 198 or len({r['素材编号'] for r in annotations}) != 198:
        raise ValueError('素材编号重复。')
    if set(originals) != {r['素材编号'] for r in annotations}:
        raise ValueError('标注表与原文表的素材编号不一致。')
    workbook_hash = hashlib.sha256(workbook.read_bytes()).hexdigest()
    database = data / 'analysis_templates' / (TEMPLATE_ID + '.db')
    report = {'version': VERSION, 'workbook': str(workbook.resolve()), 'sha256': workbook_hash,
              'applied': apply, 'rows': 198, 'inserted': 0, 'unchanged': 0,
              'new_source_documents': 0, 'cards': [], 'model_calls': 0, 'polling': False}
    # Read the registry only; importing the server would start application workers.
    with sqlite3.connect('file:' + (data / 'collections.db').as_posix() + '?mode=ro', uri=True) as registry:
        template_version = registry.execute('SELECT current_version FROM analysis_templates WHERE template_id=?', (TEMPLATE_ID,)).fetchone()[0]
    with sqlite3.connect(database, timeout=30) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        if db.execute("SELECT count(*) FROM analysis_tasks WHERE status IN ('queued','running')").fetchone()[0]:
            raise ValueError('分析任务运行中，本次不修改数据库。')
        prompt = dict(db.execute('SELECT * FROM analysis_prompt_versions WHERE is_active=1 ORDER BY rowid DESC LIMIT 1').fetchone())
        prompt['fields'] = json.loads(prompt['fields_json'])
        prompt['analysis_mode'] = 'audience'
        documents = [dict(r) for r in db.execute("SELECT * FROM analysis_documents WHERE deleted_at IS NULL AND source_type='transcript' AND source_ref=video_id")]
        matches = match_documents(list(originals.values()), documents)
        existing_documents = [tuple(r) for r in db.execute('SELECT * FROM analysis_documents ORDER BY rowid')]
        protected = {r[0]: snapshot(db, r[0]) for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                     if r[0] not in ('analysis_documents', 'analysis_tasks', 'document_analyses', 'annotated_material_imports_198') and not r[0].startswith('sqlite_')}
        prepared = []
        for annotation in annotations:
            number = annotation['素材编号']
            original = originals[number]
            source, match_method = matches[number]
            text = original['原始正文（保留换行）']
            document = dict(source)
            new_source = text != source['content']
            if new_source:
                # Keep the existing ASR document intact. A distinct reference
                # retains the complete caption + speech supplied in the workbook.
                document.update(document_id='transcript_workbook_' + stable_hash([VERSION, workbook_hash, number])[:32],
                                source_ref=VERSION + ':' + workbook_hash + ':' + number,
                                title=original['原始标题（含标签）'], content=text,
                                content_hash=stable_hash(original['原始标题（含标签）'] + '\0' + text))
            result, category_roles = convert(annotation, document, prompt)
            metadata = {'card_id': number, 'source_file': original['原始文件名'],
                        'workbook_hash': workbook_hash,
                        'participation': 'invalid' if annotation['内容类型'] == '无效素材' else 'active',
                        'ownership': annotation['逐篇标注依据（辅助）'],
                        'person_need_quote': text if any(p['fields'] for p in result['audience_profiles']) else '',
                        'notes': annotation['逐篇标注依据（辅助）'],
                        'material_status': annotation['素材状态（辅助）'],
                        'similarity_group': annotation['相似表达组（辅助）'],
                        'category_roles': category_roles,
                        'source_document_id': source['document_id'],
                        'evidence_origin': '原表逐篇标注直接导入；人物标签以完整原文保留上下文。原表未提供逐枚举短引句和表达摘录，不冒充重新模型分析。'}
            for role, labels in category_roles.items():
                if labels:
                    metadata['notes'] += '\n服装品类' + role + '：' + '、'.join(labels)
            prepared.append((annotation, original, document, new_source, result, metadata))
            report['cards'].append({'card_id': number, 'source_document_id': source['document_id'],
                                    'document_id': document['document_id'], 'match_method': match_method,
                                    'new_source_document': new_source, 'participation': metadata['participation']})
        report['valid'] = sum(item[5]['participation'] == 'active' for item in prepared)
        report['invalid_retained'] = len(prepared) - report['valid']
        if not apply:
            return report
        db.execute('''CREATE TABLE IF NOT EXISTS annotated_material_imports_198 (
            import_id TEXT PRIMARY KEY,workbook_hash TEXT NOT NULL,card_id TEXT NOT NULL,
            document_id TEXT NOT NULL,analysis_id TEXT NOT NULL,annotation_json TEXT NOT NULL,
            original_json TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(workbook_hash,card_id))''')
        for annotation, original, document, new_source, result, metadata in prepared:
            number = annotation['素材编号']
            import_id = stable_hash([VERSION, workbook_hash, number])
            previous = db.execute('SELECT analysis_id FROM annotated_material_imports_198 WHERE import_id=?', (import_id,)).fetchone()
            if previous:
                if not db.execute('SELECT 1 FROM document_analyses WHERE analysis_id=?', (previous['analysis_id'],)).fetchone():
                    raise ValueError('已有导入记录的分析被删除，请明确恢复范围：' + number)
                report['unchanged'] += 1
                continue
            now = utc_now()
            if new_source:
                db.execute('''INSERT INTO analysis_documents
                    (document_id,source_type,source_ref,video_id,title,content,content_hash,metadata_json,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)''',
                    (document['document_id'], 'transcript', document['source_ref'], document['video_id'],
                     document['title'], document['content'], document['content_hash'],
                     json.dumps({'workbook_import': VERSION, 'source_document_id': metadata['source_document_id'],
                                 'source_file': metadata['source_file']}, ensure_ascii=False), now, now))
                report['new_source_documents'] += 1
            tid, aid = uuid.uuid4().hex, uuid.uuid4().hex
            raw = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
            config_hash = stable_hash([VERSION, workbook_hash])
            db.execute('''INSERT INTO analysis_tasks
                (task_id,document_id,content_hash,prompt_hash,config_hash,config_json,status,stage,
                 analysis_id,created_at,started_at,finished_at,template_id,template_version)
                VALUES (?,?,?,?,?,?,'done','已从198篇12字段标注表导入',?,?,?,?,?,?)''',
                (tid, document['document_id'], document['content_hash'], prompt['prompt_hash'], config_hash,
                 json.dumps({'import_id': import_id}), aid, now, now, now, TEMPLATE_ID, template_version))
            db.execute('''INSERT INTO document_analyses
                (analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,config_hash,
                 model,parameters_json,raw_response,result_json,validation_json,latency_ms,
                 created_at,template_id,template_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?)''',
                (aid, tid, document['document_id'], document['content_hash'], prompt['prompt_hash'], prompt['version'],
                 config_hash, VERSION, json.dumps({'workbook_import': metadata}, ensure_ascii=False), raw, raw,
                 json.dumps({'valid': True, 'origin': VERSION}), now, TEMPLATE_ID, template_version))
            db.execute('INSERT INTO annotated_material_imports_198 VALUES (?,?,?,?,?,?,?,?)',
                       (import_id, workbook_hash, number, document['document_id'], aid,
                        json.dumps(annotation, ensure_ascii=False), json.dumps(original, ensure_ascii=False), now))
            report['inserted'] += 1
        after_documents = [tuple(r) for r in db.execute('SELECT * FROM analysis_documents ORDER BY rowid')]
        if after_documents[:len(existing_documents)] != existing_documents:
            raise RuntimeError('已有原始文档发生变化，全部回滚。')
        if any(snapshot(db, name) != before for name, before in protected.items()):
            raise RuntimeError('非导入数据发生变化，全部回滚。')
        if db.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('导入引用不完整，全部回滚。')
        if hashlib.sha256(workbook.read_bytes()).hexdigest() != workbook_hash:
            raise RuntimeError('导入期间源表发生变化，全部回滚。')
        report['existing_documents_unchanged'] = True
        report['other_tables_unchanged'] = True
        db.commit()
    return report


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    report = import_annotations(args.workbook.resolve(), args.data_dir.resolve(), args.apply)
    target = args.data_dir / ('import_198_12fields_20261124_report.json' if args.apply else 'import_198_12fields_20261124_preview.json')
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'cards'}, ensure_ascii=False, indent=2))
