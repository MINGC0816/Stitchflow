"""Refine the six-field configuration once; business records are never rewritten."""
import copy,json
from pathlib import Path

VERSION='six_fields_refined_v1'
DEFAULTS={
 'audience_tags':['教师','公务员及事业单位人员','医护人员','经营者','金融从业者','宝妈'],
 'shopping_context':['时间少、难逛店','网购退换折腾','难买到合身衣服','难遇合审美的衣服','选衣搭配没方向','担心实物落差','试穿不买有压力'],
 'wearing_expectations':['简约大方','得体不刻板','舒适自在','合身适配','显瘦修饰','注重质感','好搭省心','尝试新风格']}

def refined_groups(current):
    groups=copy.deepcopy(current)
    fields={d.get('semantic_key') or d['id']:d for g in groups for d in g['dimensions'] if not d.get('source')}
    context=fields['shopping_context']
    if '衣服多但不会搭' in context['enum_ids']:
        context['enum_ids']['选衣搭配没方向']=context['enum_ids'].pop('衣服多但不会搭')
        context['values']=['选衣搭配没方向' if v=='衣服多但不会搭' else v for v in context['values']]
        for cat in context['subcategories']:cat['values']=['选衣搭配没方向' if v=='衣服多但不会搭' else v for v in cat['values']]
    context['description']='明确的选衣经历或顾虑。没时间、退换折腾、合身困难、审美不符、搭配没方向、实物顾虑、试穿压力分别记录；价格高不等于负担不起。未表达就留空。'
    price=context['enum_ids'].get('专柜价格负担高')
    context['deprecated_enum_ids']=[price] if price else []
    expectations=fields['wearing_expectations']
    for identifier,label in [('fit','合身适配'),('texture','注重质感')]:
        if label not in expectations['enum_ids']:
            expectations['enum_ids'][label]='wearing_expectations.'+identifier
            expectations['subcategories'][0]['values'].append(label)
    expectations['description']='明确的穿衣风格、效果或场合。合身不等于显瘦；质感不等于显气质；穿着舒适不等于购物环境自在。顾客需要与文案明确展示的效果均须有原句，不能反推未说过的顾虑。'
    audience=fields['audience_tags']
    audience['identity_enum_ids']=[identifier for label,identifier in audience['enum_ids'].items()
                                  if not identifier.startswith(('age_band.','body_traits.')) and label!='梨形身材']
    for key,labels in DEFAULTS.items():
        f=fields[key];f['default_enum_ids']=[f['enum_ids'][v] for v in labels if v in f['enum_ids']]
    return groups


def ensure_refined(store,prompt_file):
    from app.analysis.analysis_store import stable_hash, utc_now
    from app.analysis.analysis_fields import render_field_instructions, MANAGED_RESULT_VERSION
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM audience_schema_migrations WHERE version=?',(VERSION,)).fetchone():return
        active=store.active_prompt(db)
        groups=refined_groups(active['fields'])
        text=Path(prompt_file).read_text(encoding='utf-8-sig').strip()+'\n\n'+render_field_instructions(groups)
        digest=stable_hash({'version':MANAGED_RESULT_VERSION,'prompt_text':text,'fields':groups})
        db.execute('UPDATE analysis_prompt_versions SET is_active=0 WHERE is_active=1')
        db.execute('INSERT OR IGNORE INTO analysis_prompt_versions(prompt_hash,version,prompt_text,is_active,created_at,fields_json) VALUES(?,?,?,1,?,?)',(digest,MANAGED_RESULT_VERSION,text,utc_now(),json.dumps(groups,ensure_ascii=False)))
        db.execute('UPDATE analysis_prompt_versions SET is_active=1 WHERE prompt_hash=?',(digest,))
        db.execute('INSERT INTO audience_schema_migrations VALUES(?,?,?,?)',(VERSION,json.dumps(active['fields'],ensure_ascii=False),json.dumps(groups,ensure_ascii=False),utc_now()))
