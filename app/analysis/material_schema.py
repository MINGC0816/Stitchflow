"""Versioned material field configuration; source records are never migrated."""
import copy,json
from pathlib import Path

VERSION='material_fields_v4'
# 18 个职业人群（业务方给定口径）。它们是对上面 7 个粗分类的细分，
# OCCUPATION_PARENT 记录细分到粗分类的归属，供召回扩写与旧案例兼容使用。
OCCUPATION_PARENT = {
    '中学老师': '老师', '小学老师': '老师', '高中老师': '老师',
    '大学老师': '老师', '大学教授': '老师',
    '体制内中层': '体制内/国企', '国企': '体制内/国企', '税务管理': '体制内/国企',
    '二胎宝妈': '宝妈',
    '国美老板': '个体户/小老板', '连锁饭店老板': '个体户/小老板',
    '自媒体创业': '自媒体', '行业导师': '自媒体',
    '上班族': '其他白领', '律师': '其他白领', '空间规划师': '其他白领',
    '空间灯光师': '其他白领', 'gap的职业经理人': '其他白领',
}
OCCUPATIONS = list(OCCUPATION_PARENT)


def expand_identity(values):
    """选细分职业时补齐所属粗分类，使召回仍能命中只标了粗分类的旧案例。"""
    out = []
    for value in values or []:
        for item in (value, OCCUPATION_PARENT.get(value)):
            if item and item not in out:
                out.append(item)
    return out


DEFINITIONS=[
 ('audience_identity','人群身份','multi','content','audience',['体制内/国企','老师','宝妈','个体户/小老板','自媒体','其他白领','其他/未明确',*OCCUPATIONS],True),
 ('wearing_scene','穿衣场景','multi','content','wearing',['日常通勤','日常教学','婚礼/宴会','旅游/拍照','日常休闲/聚会','未明确'],True),
 ('core_problem','核心困扰','multi','content','wearing',['穿太正式显老气，太休闲又不合适','衣服不合身还显胖','衣服不少却总搭不好','逛了很多店也挑不到喜欢的','网购衣服实物不如预期','价格不便宜又怕买得不值','平时太忙没时间逛街','导购跟得紧试衣不自在','未明确'],True),
 ('desired_effect','期望效果','multi','content','wearing',['穿着得体又不显老','简单耐看有质感','穿着舒服不紧绷','遮肉显瘦更合身','衣服好搭配不用费心','穿上显精神更精致','款式有特点但不花哨','穿着好看拍照出片','价格合适质量也好','未明确'],True),
 ('content_type','内容类型','single','expression','expression',['顾客到店故事','商品上新/讲款','顾客走单分享','门店理念/经营','门店体验/探店','活动/路线介绍','无效素材'],False),
 ('narrative_structure','叙事结构','single','expression','expression',['人物需求→选衣→反馈','原有顾虑→到店体验→认可','偶然到店→意外惊喜','老客复购→信任口碑','逐件展示→特点讲述','提出观点→解释→感悟','其他'],False),
 ('opening','开头方式','single','expression','expression',['人物身份开场','具体事情开场','困扰/矛盾开场','反差结果开场','观点感悟开场','直接讲款开场','其他'],False),
 ('tone','语言口吻','single','expression','expression',['自然聊天型','现场讲解型','平实分享型','细腻叙述型','热情推荐型'],False),
 ('visit_trigger','到店契机','multi','optional','story',['视频种草','朋友同事推荐','老客复购','路过或顺路','为特定事情准备','线上购买后到店','换季/降温添衣','未明确'],False),
 ('body_traits','身材特征','multi','clothing','wearing',['小个子','高个子','微胖','梨形','苹果形','大骨架','其他','未明确'],True),
 ('clothing_style','服装风格','multi','clothing','wearing',['简约风','老钱风','休闲风','轻熟风','知性风','小香风','其他','未明确'],False),
 ('category','服装品类','multi','clothing','wearing',['毛衣/针织','皮草','外套/大衣','棉服/羽绒服','马甲/坎肩','衬衫/衬衣','T恤/打底','裤装','裙装','套装','其他','未明确'],False)]

# These are read-only compatibility projections, not a reanalysis of old copy.
MAPS={
 'audience_identity':{'老师':['教师'],'体制内/国企':['公务员及事业单位人员'],'宝妈':['育儿妈妈']},
 'wearing_scene':{'日常通勤':['上班通勤'],'婚礼/宴会':['婚礼宴请'],'旅游/拍照':['旅行出游'],'日常休闲/聚会':['日常休闲','朋友聚会']},
 'core_problem':{'穿太正式显老气，太休闲又不合适':['正式休闲难平衡'],'衣服不少却总搭不好':['不会搭配','衣服多但不会搭'],
                 '平时太忙没时间逛街':['逛街时间不足','时间少、难逛店'],'导购跟得紧试衣不自在':['导购试衣压力']},
 'desired_effect':{'穿着得体又不显老':['得体不老气'],'衣服好搭配不用费心':['省心好搭','好搭省心'],
                   '款式有特点但不花哨':['适度设计感'],'穿着好看拍照出片':['上镜出彩']},
 'content_type':{'顾客到店故事':['顾客接待分享'],'商品上新/讲款':['商品穿搭介绍'],'门店理念/经营':['门店理念分享'],'门店体验/探店':['门店日常记录']},
 'opening':{'人物身份开场':['人物身份'],'具体事情开场':['到店缘由','门店场景'],'反差结果开场':['购买结果'],'观点感悟开场':['经营感想'],'直接讲款开场':['商品上新']},
 'tone':{'自然聊天型':['店员自然聊天','直白亲切','亲切聊天'],'现场讲解型':['导购现场讲解'],
         '平实分享型':['平实记录'],'热情推荐型':['热情推荐','热情口语']},
 'visit_trigger':{'换季/降温添衣':['换季添衣'],'视频种草':['短视频'],'朋友同事推荐':['亲友推荐'],'老客复购':['再次购买'],
                  '路过或顺路':['路过发现','旅行顺路到店'],'为特定事情准备':['重要场合置装']},
 'body_traits':{'微胖':['微胖女性'],'梨形':['梨形身材'],'苹果形':['苹果形身材']},
 'clothing_style':{'简约风':['简约','简约大方'],'休闲风':['休闲'],'轻熟风':['轻熟'],'知性风':['知性']},
 'category':{'毛衣/针织':['毛衣','针织衫'],'外套/大衣':['外套','大衣'],'棉服/羽绒服':['棉服','羽绒服'],
             '马甲/坎肩':['马甲','坎肩'],'衬衫/衬衣':['衬衫'],'T恤/打底':['T恤','打底衫'],'裙装':['半身裙','连衣裙']}}
SOURCES={
 'audience_identity':['occupation','life_role','audience_tags'],
 'wearing_scene':['wearing_scene','wearing_expectations'], 'core_problem':['shopping_context'],
 'desired_effect':['wearing_need','wearing_expectations'], 'content_type':['content_type'],'opening':['opening'],'tone':['tone'],
 'visit_trigger':['visit_source','story_context','approval'], 'body_traits':['body_traits','audience_tags'],
 'clothing_style':['clothing_style'], 'category':['category']}

DESCRIPTIONS={
 'audience_identity':'面向未来目标消费者，允许多标签。其他白领指未归入前面类别、有正式工作的女性；不从职业推测身材年龄，具体身份保留原句和人物归属。',
 'wearing_scene':'按原文明确的穿衣用途标注，多选。不再单列商务会议、面试，相关原文仍可学习其他内容；旅游到店不等于购买旅游服装。',
 'core_problem':'标注实际遇到的穿衣或购物问题，不强行绑定职业、身份和场景，不反推原文没有的困扰。',
 'desired_effect':'标注顾客想达到的实际穿衣效果，不使用空泛营销概念。穿着舒服不等于购物环境自在，价格合适不等于经济困难。',
 'content_type':'按原文主要内容判断。走单分享以顾客选走的商品为主，上新讲款以货品为主，顾客到店故事以经历反馈为主；涉及商品不算无效。',
 'narrative_structure':'按原文主要讲述逻辑单选，混合结构选主要特征或其他，仅描述原文，不作为写作模板。',
 'opening':'根据原文实际开头判断，不根据标题推断。',
 'tone':'按整体语言表达方式判断，不以讲述者身份分类。',
 'visit_trigger':'根据原文明确提到的来店原因标注，允许多选，不自行推断。',
 'body_traits':'同时包含顾客实际身材和讲款中明确提到的适合人群，不自行推断。分别记录实际人物与明确推荐对象，不混为一人。',
 'clothing_style':'只标注原文有依据的风格，暂不加入韩系，不从人物身份或商品品类推断。',
 'category':'允许多选。区分主要讲述品类和顺带提及品类：使用现有extraction_meta.evidence_records记录，field_path在本字段路径后分别加.主要讲述或.顺带提及，evidence摘录对应原句；不新增业务字段。'}


def material_groups(current):
    from app.analysis.audience_fields import fields_from_groups
    old=fields_from_groups(current)
    groups=[{'key':key,'name':name,'dimensions':[]} for key,name in [('content','内容召回'),('expression','文案表达'),('optional','故事补充'),('clothing','服饰相关')]]
    by_group={g['key']:g for g in groups}
    for key,name,kind,group,match,labels,bound in DEFINITIONS:
        previous=old.get(key,{})
        old_ids={c['value']:c['id'] for c in previous.get('choices',[])}
        enum_ids={}
        for i,label in enumerate(labels):
            equivalents=[label,*MAPS.get(key,{}).get(label,[])]
            enum_ids[label]=next((old_ids[v] for v in equivalents if v in old_ids),key+'.v3.'+str(i+1))
        if key=='content_type':enum_ids['顾客到店故事']='content_type.customer_story'
        imports={}
        for source in dict.fromkeys([key,*SOURCES.get(key,[])]):
            if source not in old:continue
            previous=old[source];mapping={}
            for choice in previous['choices']:
                target=next((label for label in labels if choice['value']==label or choice['value'] in MAPS.get(key,{}).get(label,[])),None)
                if target:mapping[choice['id']]=enum_ids[target]
            if mapping:imports[source]=mapping
            for ancestor,ancestor_map in previous.get('imports',{}).items():
                for origin,intermediate in ancestor_map.items():
                    from app.analysis.audience_fields import resolve_id
                    target=mapping.get(resolve_id(intermediate,previous.get('enum_redirects',{})))
                    if target:imports.setdefault(ancestor,{})[origin]=target
        by_group[group]['dimensions'].append({'id':key,'semantic_key':key,'name':name,'type':kind,'values':labels,'subcategories':[],
            'business_role':'direction','uses':['analysis','recall','creation'] if group in ('content','expression') else ['analysis','creation'],'match_group':match,'description':DESCRIPTIONS[key],
            'enum_ids':enum_ids,'enum_redirects':{origin:target for origin,target in imports.get(key,{}).items() if origin!=target},
            'empty_enum_ids':[enum_ids[v] for v in labels if v in ('未明确','其他/未明确')],
            'imports':imports,'person_bound':bound,'material_version':VERSION})
    from app.analysis.audience_schema import FIELDS
    known={row[0] for row in DEFINITIONS}|set(FIELDS)|{'audience_tags','shopping_context','wearing_expectations'}
    for group in current:
        extra=[copy.deepcopy(d) for d in group['dimensions'] if not d.get('source') and d.get('semantic_key',d['id']) not in known]
        if extra:
            if group['key'] not in by_group:
                by_group[group['key']]={'key':group['key'],'name':group['name'],'dimensions':[]};groups.append(by_group[group['key']])
            by_group[group['key']]['dimensions'].extend(extra)
    groups.extend(copy.deepcopy(g) for g in current if any(d.get('source') for d in g['dimensions']))
    return groups


def ensure_material(store,prompt_file):
    from app.analysis.analysis_store import stable_hash, utc_now
    from app.analysis.analysis_fields import render_field_instructions, MANAGED_RESULT_VERSION
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS audience_schema_migrations (version TEXT PRIMARY KEY,previous_json TEXT NOT NULL,current_json TEXT NOT NULL,created_at TEXT NOT NULL)')
        if db.execute('SELECT 1 FROM audience_schema_migrations WHERE version=?',(VERSION,)).fetchone():return
        active=store.active_prompt(db)
        groups=material_groups(active['fields'])
        text=Path(prompt_file).read_text(encoding='utf-8-sig').strip()+'\n\n'+render_field_instructions(groups)
        digest=stable_hash({'version':MANAGED_RESULT_VERSION,'prompt_text':text,'fields':groups})
        db.execute('UPDATE analysis_prompt_versions SET is_active=0 WHERE is_active=1')
        db.execute('INSERT OR IGNORE INTO analysis_prompt_versions(prompt_hash,version,prompt_text,is_active,created_at,fields_json) VALUES(?,?,?,1,?,?)',(digest,MANAGED_RESULT_VERSION,text,utc_now(),json.dumps(groups,ensure_ascii=False)))
        db.execute('UPDATE analysis_prompt_versions SET is_active=1 WHERE prompt_hash=?',(digest,))
        db.execute('INSERT INTO audience_schema_migrations VALUES(?,?,?,?)',(VERSION,json.dumps(active['fields'],ensure_ascii=False),json.dumps(groups,ensure_ascii=False),utc_now()))


def creation_focus():
    labels=['品质','审美','性价比','搭配','服务','门店氛围','顾客信任']
    return {'key':'focus','id':'focus','name':'表达重点（创作选填）','type':'multi','group':'创作要求','group_key':'expression',
            'values':labels,'choices':[{'id':'focus.'+str(i),'value':v,'label':v,'category':'创作要求'} for i,v in enumerate(labels)],
            'description':'只控制新文案重心，不作为素材分析字段或内容相关性条件。','match_group':'expression','uses':['creation'],'role':'direction','imports':{},'enum_redirects':{},'aliases':{}}


def translate_brief(value,catalog):
    """Read compatibility only; never updates saved configs or source analyses."""
    from app.analysis.audience_compact import project_field
    result=copy.deepcopy(value);directions=result.get('directions',{})
    if not isinstance(directions,dict):return result
    old=catalog.get('legacy_fields',{});fields={f['key']:f for f in catalog['fields']};clean={};notes=[]
    primary=result.get('primary_audience')
    if isinstance(primary,dict):directions.setdefault(primary['field'],[]).append(primary['value']);result['primary_audience']=None
    for key,values in directions.items():
        if not isinstance(values,list):clean[key]=values;continue
        for v in values:
            if key in fields and v in fields[key]['values']:clean.setdefault(key,[]).append(v);continue
            alias=fields.get(key,{}).get('aliases',{}).get(v)
            if alias:clean.setdefault(key,[]).append(alias);continue
            matches=[(f['key'],label) for f in fields.values() for label in project_field({key:[v]},old,f)]
            if matches:
                for target,label in matches:clean.setdefault(target,[]).append(label)
                if key not in fields or fields.get(key,{}).get('match_group')=='audience':notes.append(old.get(key,{}).get('name',key)+'：'+v)
            elif key in old:notes.append(old[key]['name']+'：'+v)
            else:clean.setdefault(key,[]).append(v)
    for key in clean:clean[key]=list(dict.fromkeys(clean[key]))
    result['directions']=clean
    if notes:
        previous=result.get('extra_requirements','')
        unseen=[note for note in notes if note not in previous]
        if unseen:result['extra_requirements']='\n'.join(filter(None,[previous,'具体原始条件：'+'；'.join(unseen)]))
    types=fields.get('content_type',{})
    label=result.get('content_type')
    if label and label not in types.get('values',[]):
        mapped=project_field({'content_type':[label]},old,types)
        if mapped:result['content_type']=mapped[0]
    return result
