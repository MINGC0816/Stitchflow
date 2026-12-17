"""One controlled vocabulary for audience analysis, creation and case retrieval."""
import copy
import re

SCHEMA_VERSION = 'audience_v1'
TEMPLATE_ID = 'a0d1e2f30415263748596a7b8c9d0e1f'
PERSON_FIELDS = ('occupation', 'age_band', 'life_role', 'life_state', 'body_traits')
# Enum identifiers are immutable. Chinese labels are presentation, not new categories.
DEFINITIONS = [
 ('occupation','职业身份','single','人群', [('teacher','教师'),('healthcare','医护人员'),('public_sector','公务员及事业单位人员'),('finance','金融从业者'),('employee','企业职员'),('business_owner','企业经营者'),('manager','企业管理者'),('merchant','个体经营者'),('designer','设计及创意从业者'),('freelancer','自由职业者'),('student','学生'),('retired','退休人员')]),
 ('age_band','年龄段','single','人群', [('under18','18岁以下'),('18_29','18—29岁'),('30_39','30—39岁'),('40_49','40—49岁'),('50_59','50—59岁'),('60_plus','60岁及以上')]),
 ('life_role','生活身份','multi','人群', [('mother','宝妈'),('overseas_student','留学生'),('career_starter','职场新人'),('homemaker','全职照顾家庭者')]),
 ('life_state','生活状态','multi','人群', [('busy_work','工作忙碌'),('business_travel','经常出差'),('busy_parenting','忙于育儿'),('living_abroad','长期海外生活'),('job_seeking','正在求职')]),
 ('body_traits','身材特点','multi','人群', [('petite','小个子'),('tall','高个子'),('slim','偏瘦'),('slightly_full','微胖'),('full','丰满')]),
 ('clothing_style','穿衣风格偏好','multi','穿衣需求', [('simple','简约大方'),('minimal','极简克制'),('gentle','温柔知性'),('relaxed','休闲松弛'),('elegant','优雅气质'),('designed','精致设计'),('fashionable','时髦个性')]),
 ('wearing_need','穿衣诉求','multi','穿衣需求', [('appropriate','得体不刻板'),('comfortable','舒适自在'),('elegant','显气质'),('flattering','显瘦修饰'),('youthful','减龄洋气'),('easy_pairing','好搭省心'),('versatile','一衣多场景'),('lasting','耐穿不过时')]),
 ('wearing_scene','穿着场景','multi','穿衣需求', [('commute','日常通勤'),('office','商务办公'),('conference','会议交流'),('interview','求职面试'),('banquet','婚礼宴请'),('gathering','朋友聚会'),('casual','日常休闲'),('travel','旅行出游')]),
 ('content_type','内容形式','single','内容', [('customer_story','顾客接待分享'),('product_outfits','商品穿搭介绍'),('store_philosophy','门店理念分享'),('store_daily','门店日常记录')]),
 ('customer_relation','顾客关系','single','内容', [('new','新客'),('returning','老客')]),
 ('visit_source','到店来源','multi','内容', [('video','短视频'),('live','直播'),('xiaohongshu','小红书'),('social','朋友圈及社群'),('referral','亲友推荐'),('passing','路过发现'),('search','主动搜索')]),
 ('story_context','故事情境','multi','内容', [('first_offline','首次线下到店'),('repurchase','老客复购'),('online_to_offline','线上购买后到店'),('dedicated_trip','远道专程到店'),('tourist_visit','旅行顺路到店'),('companions','亲友同行'),('buy_for_others','代亲友选购'),('seasonal','换季添衣'),('occasion','重要场合置装')]),
 ('past_channel','过往购物渠道','multi','内容', [('mall','商场专柜'),('brand','品牌门店'),('ordinary_store','普通服装店'),('ecommerce','线上电商'),('live','直播间')]),
 ('focus','表达重点','multi','内容', [('quality','品质'),('aesthetics','审美'),('value','性价比'),('comfort','舒适'),('styling','搭配'),('convenience','省心'),('service','服务'),('atmosphere','门店氛围'),('trust','顾客信任')]),
 ('approval','认可表现','multi','内容', [('praise','口头好评'),('try_on','试穿满意'),('purchase','购买带走'),('multiple','多件购买'),('sets','整套购买'),('repurchase','再次购买'),('referral','推荐亲友'),('return_intent','约定再来')]),
 ('category','涉及品类','multi','内容', [('outerwear','外套'),('suit','西装'),('shirt','衬衫'),('knit','针织衫'),('tshirt','T恤'),('trousers','裤装'),('skirt','半身裙'),('dress','连衣裙'),('set','套装'),('accessory','配饰')]),
 ('opening','开头内容','single','表达', [('person','人物身份'),('visit','到店缘由'),('purchase','购买结果'),('feedback','顾客反馈'),('new_product','商品上新'),('store','门店场景'),('reflection','经营感想')]),
 ('tone','语言基调','multi','表达', [('friendly','亲切聊天'),('plain','平实记录'),('emotional','情绪感慨'),('restrained','克制表达'),('enthusiastic','热情推荐')]),
 ('evaluation','评价表达方式','multi','表达', [('owner','店主直接评价'),('indirect','转述顾客评价'),('direct','顾客直接引语'),('behavior','行为及结果体现')]),
 ('ending','结尾内容','multi','表达', [('result','顾客选择结果'),('feedback','顾客满意反馈'),('return_intent','后续到店意愿'),('thanks','感谢顾客'),('philosophy','经营理念'),('summary','品质审美总结'),('invitation','到店邀请'),('natural','自然结束')]),
]
FIELDS = {key: {'key':key,'name':name,'type':kind,'group':group,
               'values':[label for _,label in choices],
               'choices':[{'id':key+'.'+identifier,'value':label,'label':label,'category':group} for identifier,label in choices]}
          for key,name,kind,group,choices in DEFINITIONS}
FUNCTIONS = ['人物介绍','需求背景','过往经历','到店经过','搭配体验','商品介绍','价值评价','选择结果','经营感想','到店邀请']
ROLES = ['主要穿衣人','购买人','同行人']


def field_groups():
    groups=[]
    for group_key,name in [('audience','人群'),('wearing','穿衣需求'),('content','内容'),('expression','表达')]:
        groups.append({'key':group_key,'name':name,'dimensions':[
            {'id':key,'name':field['name'],'type':field['type'],'values':field['values'].copy(),
             'subcategories':[],'semantic_key':key,'business_role':'direction','uses':['analysis','recall','creation']}
            for key,field in FIELDS.items() if field['group']==name]})
    groups.append({'key':'source_data','name':'原始资料','dimensions':[
        {'id':'source_video_id','name':'视频ID','type':'text','source':'video_id','nullable':True,'values':[],'subcategories':[]},
        {'id':'source_copy','name':'原始文案','type':'text','source':'content','values':[],'subcategories':[]} ]})
    return copy.deepcopy(groups)


def empty_person():
    return {key:None if FIELDS[key]['type']=='single' else [] for key in PERSON_FIELDS}


def as_list(value):
    if isinstance(value,dict):return [item for child in value.values() for item in as_list(child)]
    return value if isinstance(value,list) else [value] if value is not None else []


def validate_choices(key,value,fields=None):
    field=(fields or FIELDS)[key]
    if field['type']=='single':
        return value is None or isinstance(value,str) and value in field['values']
    return isinstance(value,list) and all(isinstance(v,str) and v in field['values'] for v in value) and len(set(value))==len(value)


def source_quality(text):
    compact=re.sub(r'\s+','',text)
    if not compact:return '空转写'
    if len(compact)<8:return '转写过短，缺少可用文案'
    if '女装穿搭、服装介绍、商品讲解、直播口播相关词汇' in compact and len(compact)<70:return '转写含识别提示词'
    units=[part.strip() for part in re.split(r'[，。！？,!?\n]+',text) if part.strip()]
    if len(units)>=4 and len(set(units))<=max(2,len(units)//2):return '重复歌词或重复转写'
    return None


def signals_from_result(result):
    return {dim['id']:as_list(result.get('managed_fields',{}).get(group['key'],{}).get(dim['name']))
            for group in field_groups() for dim in group['dimensions'] if dim['id'] in FIELDS}


def validate_result(parsed,document,prompt):
    from app.analysis.audience_fields import fields_from_groups, person_fields, meaningful_values
    from app.analysis.analysis_fields import validate_group_fields
    from app.analysis.analysis_engine import _source_platform
    expected={'sample','managed_fields','knowledge_relations','content_sequence','extraction_meta',
              'audience_profiles','classification_gaps','audience_schema_version'}
    if not isinstance(parsed,dict) or set(parsed)-{'recommended_audience','enum_evidence','expression_spans'}!=expected:return ['人群案例分析结构不正确']
    errors=[]
    if parsed['audience_schema_version']!=SCHEMA_VERSION:errors.append('人群词表版本不正确')
    if parsed['sample']!={'sample_id':document['document_id'],'schema_version':'2.5','source_platform':_source_platform(document)}:errors.append('样本标识不正确')
    managed=parsed['managed_fields']
    groups=prompt.get('fields') or field_groups()
    fields=fields_from_groups(groups)
    people_keys=person_fields(fields)
    recommended=parsed.get('recommended_audience',[])
    if not isinstance(recommended,list):return ['明确推荐人群须为数组']
    for item in recommended:
        if not isinstance(item,dict) or set(item)!={'fields','evidence'} or not isinstance(item['fields'],dict) or set(item['fields'])!=set(people_keys):return ['明确推荐人群字段无效']
        if any(not validate_choices(k,v,fields) for k,v in item['fields'].items()):return ['明确推荐人群枚举无效']
        if not isinstance(item['evidence'],str) or not item['evidence'] or item['evidence'] not in document['content']:return ['明确推荐人群须有原句依据']
    if not isinstance(managed,dict) or set(managed)!={g['key'] for g in groups}:return ['分析字段分类不正确']
    for group in groups:
        if not isinstance(managed[group['key']],dict):return ['分析分类必须是对象']
        for dim in group['dimensions']:
            if dim.get('source'):managed[group['key']][dim['name']]=document.get(dim['source'])
        if set(managed[group['key']])!={d['name'] for d in group['dimensions']}:errors.append(group['name']+'字段不完整')
        errors.extend(validate_group_fields(managed[group['key']],group))
    for field in fields.values():
        deprecated={c['value'] for c in field['choices'] if c['id'] in field.get('deprecated_enum_ids',[])}
        if deprecated.intersection(as_list(managed[field['group_key']].get(field['name']))):errors.append('新分析不能选择历史停用枚举：'+field['name'])
    profiles=parsed['audience_profiles']
    if not isinstance(profiles,list) or len(profiles)>12:return errors+['人物信息须为数组，最多12人']
    seen=set()
    for person in profiles:
        if not isinstance(person,dict) or set(person)!={'person_id','roles','fields','evidence'}:return errors+['人物结构不正确']
        identifier=person['person_id']
        if not isinstance(identifier,str) or not identifier or identifier in seen:errors.append('人物ID重复或为空')
        else:seen.add(identifier)
        if not isinstance(person['roles'],list) or not person['roles'] or any(r not in ROLES for r in person['roles']):errors.append('人物角色无效')
        if not isinstance(person['fields'],dict) or set(person['fields'])!=set(people_keys):return errors+['人物维度不完整']
        for key,value in person['fields'].items():
            if not validate_choices(key,value,fields):errors.append('人物枚举无效：'+key)
        if not isinstance(person['evidence'],str) or not person['evidence'] or person['evidence'] not in document['content']:errors.append('人物依据须摘录原文')
    # The flat card describes clothing recipients only, never a buyer/companion's occupation.
    primary=[p for p in profiles if '主要穿衣人' in p['roles']]
    for key in people_keys:
        field=fields[key]
        actual=set(meaningful_values(field,managed[field['group_key']].get(field['name'])))
        supported={v for p in primary for v in meaningful_values(field,p['fields'][key])}
        supported.update(v for p in recommended for v in meaningful_values(field,p['fields'][key]))
        if not actual.issubset(supported):errors.append('人群字段混入非主要穿衣人信息：'+key)
    parts=parsed['content_sequence']
    if not isinstance(parts,list):return errors+['内容序列必须是数组']
    for index,part in enumerate(parts,1):
        if not isinstance(part,dict) or set(part)!={'order','function','original_text'}:return errors+['段落只保留顺序、功能、原文']
        if type(part['order']) is not int or part['order']!=index or part['function'] not in FUNCTIONS or not isinstance(part['original_text'],str) or not part['original_text'].strip():errors.append('段落字段无效')
    if ''.join(p['original_text'] for p in parts)!=document['content']:errors.append('段落须按顺序完整还原原文')
    if parsed['knowledge_relations']!=[]:errors.append('统一模板不生成知识关联')
    gaps=parsed['classification_gaps']
    if not isinstance(gaps,list):return errors+['待归类记录须为数组']
    for gap in gaps:
        if not isinstance(gap,dict) or set(gap)!={'field','quote','note'} or gap['field'] not in fields or not isinstance(gap['quote'],str) or not gap['quote'] or gap['quote'] not in document['content'] or not isinstance(gap['note'],str):errors.append('待归类记录无效')
    meta=parsed['extraction_meta']
    if not isinstance(meta,dict) or set(meta)!={'evidence_records'} or not isinstance(meta['evidence_records'],list):errors.append('字段依据格式不正确')
    else:
        for record in meta['evidence_records']:
            if not isinstance(record,dict) or set(record)!={'field_path','evidence'} or not isinstance(record['field_path'],str) or not isinstance(record['evidence'],str) or not record['evidence'] or record['evidence'] not in document['content']:errors.append('字段依据须摘录原文')
    material='audience_identity' in fields or any(f.get('material_version') for f in fields.values())
    if material:
        spans=parsed.get('expression_spans')
        if not isinstance(spans,list) or len(spans)>12 or any(not isinstance(s,str) or not s.strip() or s not in document['content'] for s in spans):errors.append('可借鉴表达片段须为不超过12项的连续原句数组')
    if material or any('default_enum_ids' in d for g in groups for d in g['dimensions']):
        from app.analysis.audience_evidence import validate_enum_evidence
        errors.extend(validate_enum_evidence(parsed,fields,document['content']))
    return errors
