"""[DEPRECATED / 已废弃] 共享策略库业务，保留代码及历史数据供未来复用。

后续创作以原文案例为主，不再扩展策略归纳与策略卡匹配。
当前 ContentWorkbench / CommonCreative 仍调用本模块；本次仅标注废弃，
未停用接口、删除数据或解除运行依赖。
"""
from app.paths import PROMPTS_DIR
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from app.analysis.analysis_store import utc_now, stable_hash
from app.legacy.content_catalog import MECHANISMS, NODES, MATERIALS, model_dictionary
from app.legacy.content_retrieval import NODE_MATERIALS, TYPE_MATERIALS
from app.creation.creative_engine import parse_json


class StrategyLibrary:
    def __init__(self, filename, catalog, llm):
        self.filename,self.catalog,self.llm = filename,catalog,llm
        self.changed = threading.Condition()
        self.executor = ThreadPoolExecutor(max_workers=1)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS common_strategies(
                strategy_id TEXT PRIMARY KEY,signature TEXT NOT NULL UNIQUE,name TEXT NOT NULL,
                status TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS common_strategy_versions(
                strategy_id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL,
                PRIMARY KEY(strategy_id,version));
                CREATE TABLE IF NOT EXISTS common_strategy_tasks(
                task_id TEXT PRIMARY KEY,status TEXT NOT NULL,input_json TEXT NOT NULL,result_json TEXT,error TEXT,
                created_at TEXT NOT NULL,finished_at TEXT);''')
            db.execute("UPDATE common_strategy_tasks SET status='interrupted',error='服务中断，未自动重复请求' WHERE status IN ('queued','running')")

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.filename,timeout=30);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def validate(self,body,knowledge,catalog):
        fields={field['key']:field for field in catalog['fields']}
        def text(value,label,limit=1000):
            if not isinstance(value,str) or not value.strip() or len(value)>limit:raise ValueError(label+'须为非空文本')
            return value.strip()
        def choices(values,allowed,label):
            if not isinstance(values,list) or any(not isinstance(value,str) or value not in allowed for value in values) or len(set(values))!=len(values):
                raise ValueError(label+'包含无效或重复枚举')
            return values.copy()
        if not isinstance(body,dict):raise ValueError('策略卡须为对象')
        card={'name':text(body.get('name'),'策略名称',80),'principle':text(body.get('principle'),'策略原理'),
              'strategy_type':body.get('strategy_type')}
        if card['strategy_type'] not in catalog['mechanisms']:raise ValueError('策略类型不在标准词表')
        card['content_types']=choices(body.get('content_types'),fields['content_type']['values'],'适用内容类型')
        if not card['content_types']:raise ValueError('请至少选择一种适用内容类型')
        card['goals']=choices(body.get('goals'),fields['goal']['values'],'内容目标')
        card['necessary_materials']=choices(body.get('necessary_materials',[]),MATERIALS,'必要素材')
        if type(body.get('general',False)) is not bool:raise ValueError('通用标记须为布尔值')
        card['general']=body.get('general',False)
        for key in ('conditions','required_conditions'):
            value=body.get(key,{})
            if not isinstance(value,dict):raise ValueError(key+'须为对象')
            card[key]={}
            for field,values in value.items():
                if field not in fields or 'recall' not in fields[field]['uses']:raise ValueError('策略条件字段不存在：'+field)
                card[key][field]=choices(values,fields[field]['values'],fields[field]['name'])
        for key in ('opening','ending','contrast'):
            value=body.get(key)
            if value is not None and value not in fields.get(key,{}).get('values',[]):raise ValueError(key+'须引用标准枚举')
            card[key]=value
        known={row['source_id']:row for row in knowledge}
        sources=body.get('source_ids') or [row['source_id'] for row in body.get('sources',[])]
        if not isinstance(sources,list) or not sources or any(key not in known for key in sources):raise ValueError('策略须引用有效的来源知识卡')
        sources=list(dict.fromkeys(sources))
        card['sources']=[{key:known[source][key] for key in ('source_id','revision','template_id','analysis_id','document_id','title')} for source in sources]
        steps=body.get('steps')
        if not isinstance(steps,list) or not steps or len(steps)>20:raise ValueError('请提供1～20个有序步骤')
        card['steps']=[]
        nodes=catalog.get('nodes',NODES)
        for step in steps:
            if not isinstance(step,dict) or step.get('node') not in nodes:raise ValueError('步骤须使用标准节点')
            references=step.get('evidence')
            if not isinstance(references,list) or not references:raise ValueError('每一步须有来源片段证据')
            proof=[]
            for ref in references:
                if not isinstance(ref,dict) or ref.get('source_id') not in sources:raise ValueError('步骤引用了策略来源之外的知识卡')
                row=known[ref['source_id']];quote=ref.get('quote')
                if not isinstance(quote,str) or not quote or quote not in row['content']:raise ValueError('步骤依据须逐字引用来源原文')
                proof.append({'source_id':ref['source_id'],'quote':quote})
            card['steps'].append({'node':step['node'],'function':text(step.get('function'),'表达功能',80),
                'goal':text(step.get('goal'),'步骤目标',200),'instruction':text(step.get('instruction'),'具体写法',500),'evidence':proof})
        needs=set(card['necessary_materials'])
        if card['strategy_type'] in TYPE_MATERIALS:needs.add(TYPE_MATERIALS[card['strategy_type']])
        needs.update(NODE_MATERIALS[step['node']] for step in card['steps'] if step['node'] in NODE_MATERIALS)
        card['necessary_materials']=sorted(needs)
        return card

    def save(self,body,*,strategy_id=None,manual=False):
        knowledge=self.catalog.knowledge();config=self.catalog.snapshot()
        card=self.validate(body,knowledge,config)
        signature=stable_hash([card['strategy_type'],card['contrast'],sorted(card['content_types']),card['opening'],card['ending'],
            [(step['node'],step['function'],step['goal'],step['instruction']) for step in card['steps']],
            card['required_conditions'],card['conditions'],card['necessary_materials']])
        now=utc_now()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM common_strategies WHERE '+('strategy_id=?' if strategy_id else 'signature=?'),(strategy_id or signature,)).fetchone()
            if strategy_id and not old:raise LookupError('策略不存在')
            if old and not manual:
                previous=json.loads(old['body'])
                if old['status']!='active':return self.get(old['strategy_id'])
                union={row['source_id']:row for row in [*previous['sources'],*card['sources']]}
                previous['sources']=list(union.values())
                for index,step in enumerate(previous['steps']):
                    proof={stable_hash(ref):ref for ref in [*step['evidence'],*card['steps'][index]['evidence']]}
                    step['evidence']=list(proof.values())
                card=previous
            identifier=old['strategy_id'] if old else 'S'+uuid.uuid4().hex
            version=old['version']+1 if old else 1
            raw=json.dumps(card,ensure_ascii=False,sort_keys=True)
            if old and json.loads(old['body'])==card:return {**card,'strategy_id':identifier,'version':old['version'],'status':old['status']}
            status=old['status'] if old else 'active'
            db.execute('INSERT INTO common_strategies VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(strategy_id) DO UPDATE SET signature=excluded.signature,name=excluded.name,version=excluded.version,body=excluded.body,updated_at=excluded.updated_at',
                (identifier,signature,card['name'],status,version,raw,old['created_at'] if old else now,now))
            db.execute('INSERT INTO common_strategy_versions VALUES (?,?,?,?)',(identifier,version,raw,now))
        return self.get(identifier)

    def get(self,identifier):
        with self.connect() as db:
            row=db.execute('SELECT * FROM common_strategies WHERE strategy_id=?',(identifier,)).fetchone()
            if not row:raise LookupError('策略不存在')
            versions=[{'version':item['version'],'created_at':item['created_at'],'card':json.loads(item['body'])} for item in db.execute('SELECT * FROM common_strategy_versions WHERE strategy_id=? ORDER BY version DESC',(identifier,))]
        return {**json.loads(row['body']),**{key:row[key] for key in ('strategy_id','status','version','created_at','updated_at')},'versions':versions}

    def list(self,*,page=1,size=10,kind='',mechanism='',status='',keyword=''):
        page,size=int(page),int(size)
        if page<1 or size not in (4,10,20,50):raise ValueError('分页参数无效')
        with self.connect() as db:rows=[{**json.loads(row['body']),**{key:row[key] for key in ('strategy_id','status','version','created_at','updated_at')}} for row in db.execute('SELECT * FROM common_strategies ORDER BY updated_at DESC,strategy_id')]
        rows=[row for row in rows if (not kind or kind in row['content_types'] or row['general']) and (not mechanism or row['strategy_type']==mechanism) and (not status or row['status']==status) and (not keyword or keyword.casefold() in (row['name']+row['principle']).casefold())]
        count=len(rows);pages=max(1,(count+size-1)//size);page=min(page,pages)
        return {'items':rows[(page-1)*size:page*size],'total':count,'page':page,'page_size':size,'total_pages':pages}

    def set_status(self,identifier,status):
        if status not in ('active','disabled','review','archived'):raise ValueError('策略状态无效')
        self.get(identifier)
        with self.connect() as db:db.execute('UPDATE common_strategies SET status=?,updated_at=? WHERE strategy_id=?',(status,utc_now(),identifier))
        return self.get(identifier)

    def queue(self,source_ids=None):
        knowledge=self.catalog.knowledge()
        if source_ids is not None:
            if not isinstance(source_ids,list) or not source_ids or any(not isinstance(value,str) for value in source_ids):raise ValueError('请选择有效知识卡')
            selected=set(source_ids);knowledge=[row for row in knowledge if row['source_id'] in selected]
            if {row['source_id'] for row in knowledge}!=selected:raise ValueError('来源知识卡不存在或已失效')
        if not knowledge:raise ValueError('请先完成文案分析，当前没有有效知识卡')
        self.llm.validate({},require_key=True)
        identifier=uuid.uuid4().hex
        with self.connect() as db:db.execute('INSERT INTO common_strategy_tasks VALUES (?,\'queued\',?,NULL,NULL,?,NULL)',(identifier,json.dumps([{'source_id':row['source_id'],'revision':row['revision']} for row in knowledge]),utc_now()))
        self.executor.submit(self.run,identifier)
        return {'queued':True,'task_id':identifier}

    def tasks(self):
        with self.connect() as db:rows=[dict(row) for row in db.execute('SELECT * FROM common_strategy_tasks ORDER BY created_at DESC LIMIT 50')]
        for row in rows:
            row['result']=json.loads(row.pop('result_json')) if row['result_json'] else None
            row.pop('input_json',None)
        return {'items':rows}

    def run(self,identifier):
        try:
            with self.connect() as db:
                task=db.execute('SELECT * FROM common_strategy_tasks WHERE task_id=?',(identifier,)).fetchone()
                if not task or task['status']!='queued':return
                expected={item['source_id']:item['revision'] for item in json.loads(task['input_json'])}
                db.execute("UPDATE common_strategy_tasks SET status='running' WHERE task_id=?",(identifier,))
            knowledge=[row for row in self.catalog.knowledge() if row['source_id'] in expected]
            if {row['source_id']:row['revision'] for row in knowledge}!=expected:raise ValueError('知识卡排队期间已变更，请重新提交')
            config=self.catalog.snapshot();cards=[]
            prompt=PROMPTS_DIR.joinpath('common_strategy_v1.md').read_text(encoding='utf-8')
            for offset in range(0,len(knowledge),12):
                batch=knowledge[offset:offset+12]
                raw=self.llm.chat([{'role':'system','content':prompt},{'role':'user','content':json.dumps({'dictionary':model_dictionary(config),'knowledge_cards':batch},ensure_ascii=False)}],stream=True)
                value=parse_json(raw)
                if not isinstance(value,dict) or set(value)!={'strategies'} or not isinstance(value['strategies'],list):raise ValueError('策略输出格式不正确')
                for card in value['strategies']:
                    if card.get('general'):raise ValueError('跨类型通用策略须人工确认启用，AI不能自动扩大适用范围')
                    self.validate(card,batch,config)
                    cards.append(card)
            current={row['source_id']:row['revision'] for row in self.catalog.knowledge() if row['source_id'] in expected}
            if current!=expected:raise ValueError('生成期间来源知识卡已变更，请重新提交')
            saved=[self.save(card)['strategy_id'] for card in cards]
            with self.connect() as db:db.execute("UPDATE common_strategy_tasks SET status='done',result_json=?,finished_at=? WHERE task_id=?",(json.dumps({'strategy_ids':list(dict.fromkeys(saved))}),utc_now(),identifier))
        except Exception as error:
            with self.connect() as db:db.execute("UPDATE common_strategy_tasks SET status='failed',error=?,finished_at=? WHERE task_id=?",(str(error)[:1000],utc_now(),identifier))
        finally:
            with self.changed:self.changed.notify_all()
