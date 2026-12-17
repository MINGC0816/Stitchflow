"""Editable functions for segmenting the original copy into a content sequence."""

from __future__ import annotations

import json
import uuid


CONTENT_FUNCTIONS_PATH = '/api/manage/analysis-content-functions'
DEFAULT_FUNCTIONS = (
    ('吸引注意', '痛点唤起', '指出观众的困扰或问题'),
    ('吸引注意', '悬念制造', '制造信息缺口，引起好奇'),
    ('吸引注意', '效果先行', '先展示穿着效果或结论'),
    ('吸引注意', '场景代入', '让观众代入具体生活场景'),
    ('建立认知', '商品介绍', '说明介绍的是什么服饰'),
    ('建立认知', '设计解释', '解释版型、剪裁或设计特点'),
    ('建立认知', '卖点强调', '突出商品带来的价值'),
    ('说服证明', '效果证明', '用穿着效果支撑卖点'),
    ('说服证明', '细节证明', '通过局部设计或细节支撑观点'),
    ('说服证明', '对比证明', '通过差异对照支撑观点'),
    ('说服证明', '搭配教学', '讲解如何搭配、如何穿'),
    ('促成行动', '总结推荐', '总结优势并表达推荐'),
)


def render_content_functions(items):
    def quote(value):
        return json.dumps(value, ensure_ascii=False)

    lines = ['## 当前内容功能']
    for item in items:
        lines.append(f'- {quote(item["category"])} / {quote(item["name"])}，判断标准 {quote(item["criteria"])}。')
    return '\n'.join(lines)


def validate_content_sequence(parts, functions, original):
    if not isinstance(parts, list):
        return ['content_sequence 必须为数组']
    names = {item['name'] for item in functions}
    errors = []
    offset = 0
    for index, part in enumerate(parts, start=1):
        path = f'content_sequence[{index - 1}]'
        if not isinstance(part, dict) or set(part) != {'order', 'function', 'original_text', 'technique'}:
            errors.append(f'{path} 必须含有 order、function、original_text 和 technique')
            continue
        if type(part['order']) is not int or part['order'] != index:
            errors.append(f'{path}.order 必须为 {index}')
        function = part['function']
        if not isinstance(function, str) or function not in names:
            errors.append(f'{path}.function 必须选择一个当前配置的内容功能')
        text = part['original_text']
        if not isinstance(text, str) or not text.strip():
            errors.append(f'{path}.original_text 必须是非空原文')
        elif original.startswith(text, offset):
            offset += len(text)
        else:
            errors.append(f'{path}.original_text 必须与原文当前位置逐字一致')
        technique = part['technique']
        if not isinstance(technique, str) or not technique.strip():
            errors.append(f'{path}.technique 必须是非空文本')
        elif not technique.strip().isprintable() or (isinstance(text, str) and technique.strip() == text.strip()):
            errors.append(f'{path}.technique 须用一句话提炼创作手法')
    if offset != len(original):
        errors.append('所有 original_text 按序拼接须完整还原原文，包括标点和空白')
    return errors


class ContentFunctionStore:
    def __init__(self, analysis_store):
        self.analysis_store = analysis_store
        with self.analysis_store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_content_functions'").fetchone():
                return
            db.execute('''CREATE TABLE analysis_content_functions (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                name TEXT NOT NULL UNIQUE,
                criteria TEXT NOT NULL
            )''')
            db.executemany('INSERT INTO analysis_content_functions VALUES (?,?,?,?)',
                           ((f'default_{i:02d}', *item) for i, item in enumerate(DEFAULT_FUNCTIONS, start=1)))

    @staticmethod
    def items(db):
        return [dict(row) for row in db.execute('SELECT * FROM analysis_content_functions ORDER BY rowid')]

    def list(self):
        with self.analysis_store.connect() as db:
            return {'items': self.items(db)}

    def list_page(self, page, size, *, category='', keyword=''):
        where, args = [], []
        if category:
            where.append('category=?')
            args.append(category)
        keyword = keyword.strip()
        if keyword:
            where.append('(instr(lower(name), lower(?)) OR instr(lower(criteria), lower(?)))')
            args.extend((keyword, keyword))
        condition = ' WHERE ' + ' AND '.join(where) if where else ''
        with self.analysis_store.connect() as db:
            db.execute('BEGIN')
            groups = [
                {'key': row['category'], 'name': row['category'], 'count': row['count']}
                for row in db.execute('''SELECT category, COUNT(*) AS count FROM analysis_content_functions
                    GROUP BY category ORDER BY MIN(rowid)''')
            ]
            total = db.execute('SELECT COUNT(*) FROM analysis_content_functions' + condition, args).fetchone()[0]
            pages = max(1, (total + size - 1) // size)
            page = min(page, pages)
            items = [dict(row) for row in db.execute('SELECT id,category,name,criteria FROM analysis_content_functions'
                + condition + ' ORDER BY rowid LIMIT ? OFFSET ?', (*args, size, (page - 1) * size))]
        return {'items': items, 'groups': groups, 'total_all': sum(group['count'] for group in groups),
                'total': total, 'page': page, 'page_size': size, 'total_pages': pages}

    def save(self, payload, item_id=None):
        if not isinstance(payload, dict):
            raise ValueError('内容功能格式不正确。')
        item = {}
        for key, label, limit in (('category', '分类', 40), ('name', '内容功能名称', 40),
                                  ('criteria', '判断标准', 300)):
            value = payload.get(key)
            value = value.strip() if isinstance(value, str) else ''
            if not value or len(value) > limit or (key != 'criteria' and not value.isprintable()):
                raise ValueError(f'{label}须填写 1～{limit} 字。')
            item[key] = value
        values = (item['category'], item['name'], item['criteria'])
        with self.analysis_store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if item_id and not db.execute('SELECT 1 FROM analysis_content_functions WHERE id=?', (item_id,)).fetchone():
                raise LookupError('内容功能不存在。')
            if db.execute('SELECT 1 FROM analysis_content_functions WHERE name=? AND id!=?',
                          (item['name'], item_id or '')).fetchone():
                raise ValueError(f'内容功能「{item["name"]}」已存在。')
            if item_id:
                db.execute('UPDATE analysis_content_functions SET category=?,name=?,criteria=? WHERE id=?',
                           (*values, item_id))
            else:
                item_id = uuid.uuid4().hex
                db.execute('INSERT INTO analysis_content_functions VALUES (?,?,?,?)', (item_id, *values))
        return {'id': item_id, **item}

    def delete(self, item_id):
        with self.analysis_store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('DELETE FROM analysis_content_functions WHERE id=?', (item_id,)).rowcount:
                raise LookupError('内容功能不存在。')
            if not db.execute('SELECT 1 FROM analysis_content_functions LIMIT 1').fetchone():
                raise ValueError('请至少保留一个内容功能供文案分析使用。')
        return {'deleted': True}
