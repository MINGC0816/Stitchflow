"""Import reviewed material cards without calling a model or replacing transcripts.

All rows are retained in an import ledger; only approved rows become active analyses.
Person overrides translate this reviewed workbook's prose ownership into separate
subjects. They never create new enum labels or change the source workbook.
"""
from app.paths import PROJECT_ROOT
import argparse
import copy
import hashlib
import json
import posixpath
import re
import uuid
import zipfile
from collections import Counter,defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET
from app.analysis.analysis_store import stable_hash, utc_now
from app.analysis.audience_fields import fields_from_groups, person_fields, aliases_for, meaningful_values
from app.analysis.audience_schema import validate_result, as_list

SHEET='知识卡索引142篇'
VERSION='reviewed_workbook_v1'


def source_platform_label(video_id):
    """Single mapping from a stored video id to the analysis sample platform label."""
    if not video_id:
        return None
    value = str(video_id)
    if value.startswith('wechat-'):
        return '微信视频号'
    return '小红书' if value.startswith('xhs-') else '抖音'


def read_cards(path):
    ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    with zipfile.ZipFile(path) as z:
        strings=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            strings=[''.join(t.text or '' for t in item.findall('.//s:t',ns)) for item in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('s:si',ns)]
        relations={r.get('Id'):r.get('Target') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        sheet=next(s for s in ET.fromstring(z.read('xl/workbook.xml')).findall('s:sheets/s:sheet',ns) if s.get('name')==SHEET)
        target=relations[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
        target=target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
        rows=[]
        for row in ET.fromstring(z.read(target)).findall('s:sheetData/s:row',ns):
            values={}
            for cell in row.findall('s:c',ns):
                col=re.sub(r'\d','',cell.get('r'));v=cell.find('s:v',ns);kind=cell.get('t')
                if cell.find('s:f',ns) is not None:raise ValueError('知识卡数据不能使用公式：'+cell.get('r'))
                value=''.join(t.text or '' for t in cell.findall('s:is//s:t',ns)) if kind=='inlineStr' else strings[int(v.text)] if kind=='s' and v is not None else v.text if v is not None else ''
                values[col]=value
            rows.append(values)
    headers=rows[0]
    cards=[{name:r.get(col,'') for col,name in headers.items()} for r in rows[1:] if r.get('A')]
    if len({r['知识卡ID'] for r in cards})!=len(cards):raise ValueError('知识卡ID重复')
    return cards


def restore_quote(text,quote):
    if not quote:return None
    if quote in text:return quote
    positions=[i for i,c in enumerate(text) if not c.isspace()]
    compact=''.join(text[i] for i in positions);needle=re.sub(r'\s+','',quote)
    index=compact.find(needle)
    if not needle or index<0:raise ValueError('摘录不能对应原文：'+quote[:60])
    return text[positions[index]:positions[index+len(needle)-1]+1]


def convert_card(card,document,prompt):
    fields=fields_from_groups(prompt['fields']);people_keys=person_fields(fields)
    missing=[f['name'] for f in fields.values() if f['name'] not in card]
    if missing:raise ValueError('审核表缺少当前字段列：'+'、'.join(missing)+'。请补充审核，不自动推断缺失标签。')
    aliases=prompt.get('field_aliases',{})
    def current_labels(key,labels):
        translated=[v if v in fields[key]['values'] else aliases.get(key,{}).get(v,v) for v in labels]
        if any(v not in fields[key]['values'] for v in translated):
            raise ValueError(card['知识卡ID']+' '+fields[key]['name']+'包含无法安全映射的旧标签，请按当前词表重新审核。')
        return meaningful_values(fields[key],translated)
    text=document['content'];values={}
    for key,field in fields.items():
        raw=card[field['name']].strip()
        labels=current_labels(key,[] if raw in ('','未明确') else raw.split('、'))
        if any(v not in field['values'] for v in labels) or field['type']=='single' and len(labels)>1:
            raise ValueError(card['知识卡ID']+' 枚举不兼容：'+field['name'])
        values[key]=(labels[0] if labels else None) if field['type']=='single' else labels
    base={k:copy.deepcopy(values[k]) for k in people_keys}
    empty={k:None if fields[k]['type']=='single' else [] for k in people_keys}
    profiles=[];recommended=[]
    def person(name,assigned=None,roles=None,evidence=None):
        if assigned is not None:
            assigned={key:current_labels(key,as_list(value)) for key,value in assigned.items()}
            assigned={key:(labels[0] if labels else None) if fields[key]['type']=='single' else labels for key,labels in assigned.items()}
        profile={'person_id':'P'+str(len(profiles)+1),'roles':roles or ['主要穿衣人','购买人'],
                 'fields':{**copy.deepcopy(empty),**copy.deepcopy(base if assigned is None else assigned)},
                 'evidence':restore_quote(text,evidence) if evidence else text}
        profiles.append(profile)
    def recommend(assigned):
        if any(as_list(v) for v in assigned.values()):recommended.append({'fields':{**copy.deepcopy(empty),**copy.deepcopy(assigned)},'evidence':text})
    number=int(card['知识卡ID'].split('-')[-1]);kind=values['content_type']
    if number==42:
        person('姐姐',{'audience_identity':base['audience_identity'],'wearing_scene':base['wearing_scene']},evidence='姐姐是老师，想买几身简约耐看的衣服，日常上班都能穿。')
        person('妹妹',{'core_problem':base['core_problem'],'desired_effect':base['desired_effect']},evidence='妹妹是梨形身材，需求是上身显瘦，舒服感的舒适款。')
    elif number in (75,134):
        person('母亲',{'audience_identity':['教育科研']},evidence='今天到店的这位老顾客是天津师范大学的老师，' if number==75 else '今天一位大学教授姐姐带着女儿一起带走了十件，')
        person('女儿',{**base,'audience_identity':['体制内/国企']},evidence='女儿大学毕业不久，也是在体制内工作，以前的衣服都太休闲了，想要换换风格，要求简单大气一点，最好有一点小设计，但不要太浮夸，面料要高级有质感的。' if number==75 else '女儿刚进体制内工作，要选一些简约舒适、日常穿的。')
    elif number==27:
        person('母亲',{'desired_effect':['舒适松弛','合理预算']})
        person('女儿',{'desired_effect':['舒适松弛','合理预算']},evidence='女儿喜欢健身，穿上咱们的裸感T说这感觉太对味了，一看价格才一百多，三个色各入了一件，')
    elif number==94:
        person('母亲',base,roles=['主要穿衣人'])
        person('女儿',{},roles=['购买人'],evidence='来电里的妹妹是专门来为在省师大工作的妈妈挑衣服的，')
    elif number in (65,96):
        person('女儿',base)
        person('母亲',{},roles=['同行人','购买人'])
    elif number==81:
        person('母亲',base);person('女儿',{})
    elif number in (100,112):
        person('妻子' if number==100 else '母亲',base)
        person('丈夫' if number==100 else '女儿',{},roles=['同行人'])
    elif kind in ('商品上新/讲款','门店理念/经营') or number==46:
        # No fictional actual customer for product demonstrations or store philosophy.
        recommend(base)
    elif kind=='顾客走单分享':
        person('购买顾客',{})
        if number in (55,80,118):person('另一位购买顾客',{})
        recommend(base)  # Product benefits are not proof of that buyer's requirements.
    elif number in (11,21):
        person('顾客',{'audience_identity':base['audience_identity']})
        if number==21:person('同事',{},roles=['同行人','购买人'])
        recommend({k:v for k,v in base.items() if k!='audience_identity'})
    elif number in (66,68,131):
        person('顾客一',base);person('顾客二',base)
    else:
        person('主要顾客',base)
        if number in (17,45,123,141):person('同事',{},roles=['同行人','购买人'])
    managed={g['key']:{d['name']:document.get(d['source']) if d.get('source') else values[d.get('semantic_key',d['id'])] for d in g['dimensions']} for g in prompt['fields']}
    records=[]
    for index,p in enumerate([*profiles,*recommended]):
        is_profile=index<len(profiles);sid=p['person_id'] if is_profile else 'R'+str(index-len(profiles)+1)
        role=('主要穿衣人' if '主要穿衣人' in p['roles'] else p['roles'][0]) if is_profile else '明确推荐对象'
        for key,labels in p['fields'].items():
            for label in as_list(labels):records.append({'field':key,'value':label,'subject_type':role,'subject_id':sid,'quote':p['evidence']})
    for key,f in fields.items():
        if key in people_keys:continue
        for label in as_list(values[key]):records.append({'field':key,'value':label,'subject_type':'整篇表达','subject_id':'document','quote':text})
    result={'sample':{'sample_id':document['document_id'],'schema_version':'2.5','source_platform':source_platform_label(document.get('video_id'))},
        'audience_schema_version':'audience_v1','managed_fields':managed,'audience_profiles':profiles,
        'recommended_audience':recommended,'enum_evidence':records,'classification_gaps':[],
        'knowledge_relations':[],'content_sequence':[{'order':1,'function':'人物介绍' if profiles else '商品介绍' if kind=='商品上新/讲款' else '经营感想','original_text':text}],
        'expression_spans':[restore_quote(text,card['可借鉴表达片段'])] if card['可借鉴表达片段'] else [],
        'extraction_meta':{'evidence_records':[]}}
    errors=validate_result(result,document,prompt)
    if errors:raise ValueError(card['知识卡ID']+'：'+'；'.join(errors))
    return result


def import_workbook(store,path,*,apply=False):
    path=Path(path);digest=hashlib.sha256(path.read_bytes()).hexdigest();cards=read_cards(path)
    prompt=store.current_task_prompt();prepared=[];used=set()
    prompt['field_aliases']=aliases_for(fields_from_groups(prompt['fields']),store.managed_field_history())
    with store.connect() as db:
        documents=defaultdict(list)
        for d in db.execute("SELECT * FROM analysis_documents WHERE deleted_at IS NULL ORDER BY document_id"):
            documents[d['content']].append(dict(d))
        if db.execute("SELECT count(*) FROM analysis_tasks WHERE status IN ('queued','running')").fetchone()[0]:raise ValueError('有分析任务正在运行，不能导入')
    for card in cards:
        candidates=[d for d in documents[card['原始完整文案']] if d['document_id'] not in used]
        if not candidates:raise ValueError('原文没有唯一对应的未占用文档：'+card['知识卡ID'])
        doc=candidates[0];used.add(doc['document_id'])
        eligible=card['建议直接入库']=='是' and card['内容类型']!='无效素材'
        result=convert_card(card,doc,prompt) if eligible else None
        prepared.append((card,doc,result))
    report={'workbook':str(path.resolve()),'sha256':digest,'rows':len(cards),'eligible':sum(p[2] is not None for p in prepared),
            'archive_only':sum(p[0]['内容类型']=='无效素材' for p in prepared),'pending_review':sum(p[0]['内容类型']!='无效素材' and p[2] is None for p in prepared),
            'applied':apply,'inserted':0,'unchanged':0,'cards':[]}
    if not apply:return report
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS material_workbook_imports (
            import_id TEXT PRIMARY KEY, workbook_hash TEXT NOT NULL,card_id TEXT NOT NULL,document_id TEXT NOT NULL,
            analysis_id TEXT,participation TEXT NOT NULL,row_json TEXT NOT NULL,created_at TEXT NOT NULL,
            UNIQUE(workbook_hash,card_id))''')
        # Prevent a field edit between conversion and the atomic write.
        if store.current_task_prompt(connection=db)['prompt_hash']!=prompt['prompt_hash']:raise ValueError('字段配置已变化，请重试导入')
        if db.execute("SELECT count(*) FROM analysis_tasks WHERE status IN ('queued','running')").fetchone()[0]:raise ValueError('有分析任务正在运行，不能导入')
        template_version=getattr(store,'import_template_version',1)
        before=[tuple(r) for r in db.execute('SELECT document_id,content,content_hash FROM analysis_documents ORDER BY document_id')]
        for card,doc,result in prepared:
            card_id=card['知识卡ID'];import_id=stable_hash([VERSION,digest,card_id]);now=utc_now()
            existing=db.execute('SELECT analysis_id FROM material_workbook_imports WHERE import_id=?',(import_id,)).fetchone()
            if existing and (not result or existing['analysis_id'] and db.execute('SELECT 1 FROM document_analyses WHERE analysis_id=?',(existing['analysis_id'],)).fetchone()):
                report['unchanged']+=1;continue
            aid=uuid.uuid4().hex if result else None
            participation='active' if result else 'invalid' if card['内容类型']=='无效素材' else 'pending_review'
            metadata={'card_id':card_id,'source_file':card['来源文件'],'workbook_hash':digest,'participation':participation,
                'ownership':card['人物需求归属'],'person_need_quote':restore_quote(doc['content'],card['人物与需求原句']),
                'notes':card['审核备注'],'material_status':card['素材状态'],'similarity_group':card['相似模板组'],'store_place':card['门店地名原词'],
                'evidence_origin':'原表标签及人物归属转换；原表未提供逐枚举独立摘录，保留人物上下文原句，不冒充重新模型分析'}
            if result:
                tid=uuid.uuid4().hex;config_hash=stable_hash([VERSION,digest]);raw=json.dumps(result,ensure_ascii=False)
                db.execute('''INSERT INTO analysis_tasks(task_id,document_id,content_hash,prompt_hash,config_hash,config_json,status,stage,analysis_id,created_at,started_at,finished_at,template_id,template_version)
                    VALUES (?,?,?,?,?,?,'done','已从审核表导入',?,?,?,?,?,?)''',
                    (tid,doc['document_id'],doc['content_hash'],prompt['prompt_hash'],config_hash,json.dumps({'import_id':import_id}),aid,now,now,now,store.template_id,template_version))
                db.execute('''INSERT INTO document_analyses(analysis_id,task_id,document_id,content_hash,prompt_hash,prompt_version,config_hash,model,parameters_json,raw_response,result_json,validation_json,latency_ms,created_at,template_id,template_version)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?)''',
                    (aid,tid,doc['document_id'],doc['content_hash'],prompt['prompt_hash'],prompt['version'],config_hash,'reviewed-workbook-import',
                     json.dumps({'workbook_import':metadata},ensure_ascii=False),raw,raw,json.dumps({'valid':True,'origin':'reviewed_workbook'}),now,store.template_id,template_version))
                report['inserted']+=1
            db.execute('''INSERT INTO material_workbook_imports VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(import_id) DO UPDATE SET analysis_id=excluded.analysis_id,participation=excluded.participation''',
                (import_id,digest,card_id,doc['document_id'],aid,participation,json.dumps(card,ensure_ascii=False),now))
            report['cards'].append({'card_id':card_id,'document_id':doc['document_id'],'analysis_id':aid,'participation':participation})
        after=[tuple(r) for r in db.execute('SELECT document_id,content,content_hash FROM analysis_documents ORDER BY document_id')]
        if before!=after:raise RuntimeError('原文发生变更，导入已回滚')
        if db.execute('PRAGMA foreign_key_check').fetchall():raise RuntimeError('引用检查失败，导入已回滚')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('workbook',type=Path);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    import os,sqlite3
    from app.analysis.analysis_store import AnalysisStore
    from app.analysis.audience_schema import TEMPLATE_ID
    data=Path(os.environ.get('FASHION_DATA_DIR',PROJECT_ROOT/'data'))
    store=AnalysisStore(data/'analysis_templates'/(TEMPLATE_ID+'.db'))
    store.analysis_mode='audience';store.template_id=TEMPLATE_ID
    with sqlite3.connect(data/'collections.db') as db:
        store.import_template_version=db.execute('SELECT current_version FROM analysis_templates WHERE template_id=?',(TEMPLATE_ID,)).fetchone()[0]
    report=import_workbook(store,args.workbook,apply=args.apply)
    target=Path('data/material-workbook-import-report.json' if args.apply else 'data/material-workbook-import-preview.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='cards'},ensure_ascii=False,indent=2))
