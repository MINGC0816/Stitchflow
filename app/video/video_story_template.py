"""One store, a story introduction, continuous clothes work, and a closing."""
import copy
import re

TEMPLATE_ID='customer_story'
TEMPLATE=dict(id=TEMPLATE_ID,name='顾客到店故事',description='围绕顾客故事与文案表达，用同店画面形成引入、展开和收束，参考连续展示与搭配的拍摄节奏',reference_video_id='wechat-15056732510488894710')
CREATIVE_TEMPLATE=dict(id='career_outfits',name='职业穿搭 · 生产素材库',description='按职业与文案选择同店拍摄批次，逐套展示、熨烫、打包，最后统一付款离店')
PHASES={
 'opening':dict(label='开头引入',requirement='用顾客接待、试穿交流、店内人物或走近陈列的画面引入到店故事',queries=['顾客到店选衣、试穿交流的现场','走近店内衣架和陈列']),
 'main':dict(label='展示与整理',requirement='以同店、相近拍摄风格的衣物展示、成套搭配、整理叠放过程持续承接整段故事，保留动作推进和完成状态',queries=['逐件展示衣服、成套搭配与整理叠放','展示服装后折叠、打包、完成交付准备']),
 'closing':dict(label='结尾收束',requirement='以顾客离店、提袋交付、打包完成、整套展示或店内人物画面收住故事',queries=['衣物打包完成、提袋交付或顾客离店','整套衣物整理完成的展示'])}


def enabled(project):return project.get('template_id')==TEMPLATE_ID


def validate(value,optional=False):
    if optional and value in (None,''):return None
    if value not in (TEMPLATE_ID,CREATIVE_TEMPLATE['id']):raise ValueError('请选择有效的视频模板')
    return value


def stages(project,understood):
    """Keep original text anchors; three visual phases may span many sentences."""
    segments=project['segments'];duration=project['duration_ms']
    if len(understood)==3 and understood[0]['estimated_end_ms']<=duration*.30 and understood[-1]['estimated_end_ms']-understood[-1]['estimated_start_ms']<=duration*.25:
        result=copy.deepcopy(understood)
    else:
        if len(segments)>=3:
            first=min(range(1,len(segments)-1),key=lambda i:abs(segments[i-1]['end_ms']-duration*.15))
            last=min(range(first+1,len(segments)),key=lambda i:abs(segments[i]['start_ms']-duration*.90))
            boundaries=[0,segments[first]['start_ms'],segments[last]['start_ms'],duration]
        else:
            boundaries=[0,max(1,round(duration*.15)),min(duration-1,round(duration*.90)),duration]
        result=[]
        for n,(a,b) in enumerate(zip(boundaries,boundaries[1:])):
            if b<=a:continue
            covered=[s for s in segments if s['start_ms']<b and a<s['end_ms']]
            result.append(dict(unit_id='U'+str(n+1),id='U'+str(n+1),segment_ids=[s['id'] for s in covered],first_segment_id=covered[0]['id'],last_segment_id=covered[-1]['id'],original_text=''.join(s['text'] for s in covered),estimated_start_ms=a,estimated_end_ms=b,expression_intent=''.join(s['text'] for s in covered).strip(),intent=''.join(s['text'] for s in covered).strip()))
    names=['opening','main','closing'] if len(result)==3 else ['main']*len(result)
    for unit,phase in zip(result,names):
        config=PHASES[phase];unit.update(phase=phase,phase_label=config['label'],visual_requirement=config['requirement'],usage_queries=config['queries'],visual_queries=config['queries'][:1])
    return result


def description(clip):
    return clip.get('visual_content','')+' '+' '.join(u.get('content','') for u in clip.get('suitable_contents',[]))


def role_score(clip,phase):
    explicit=clip.get('template_roles',[])
    value=clip.get('visual_content','')
    if phase=='opening':
        view=opening_view(clip)
        return {'space':5,'people':5,'outfit':4,'display':2}.get(view,0)
    if phase=='main':
        return max(4 if phase in explicit else 0,{'outfit':7,'detail':5,'service':4,'context':1}.get(display_kind(clip),0))
    patterns={
      'opening':[(4,'顾客|试穿|接待|交流|交谈|多名|几名|沙发'),(2,'走近|走入|店内|门店|通道|浏览|陈列|衣架')],
      'main':[(5,'折叠|叠放|折入|抚平|熨烫|封口|装袋|包装|铺整|打包'),(4,'双手|手持|取出|提起|展开|搭配|整套|铺开'),(2,'人台|陈列|衣物|服装')],
      'closing':[(5,'接袋|提袋|离店|出门|送别|离开|打包完成|装袋完成|整理完成'),(4,'(顾客|女子|女士).{0,18}(微笑|点头|交谈|交流|招手)'),(3,'成套|整套|包装|打包|购物袋|叠放|陈列'),(1,'人物|女子|门店|店内')]}
    # Roles supplement visual descriptions across offline metadata versions.
    return max(4 if phase in explicit else 0,max((score for score,pattern in patterns[phase] if re.search(pattern,value)),default=0))


def family(clip):
    if clip.get('visual_family'):return clip['visual_family']
    text=clip.get('visual_content','')
    for name,pattern in [('table','桌|台面|俯拍|折叠|叠放|包装'),('rack','双手|手持|衣架|取出|提起'),('mannequin','人台|模特'),('people','女子|顾客|多人')]:
        if re.search(pattern,text):return name
    return 'interior'


def hook_candidates(rows):
    """Opening views include space, people, worn outfits and clothing B-roll."""
    from app.video.video_matching_policy import first_person
    return [c for c in rows if not first_person(c) and opening_view(c)]


def opening_view(clip):
    """Read the visible viewing subject, retaining background scene details."""
    text=clip.get('visual_content','');role=action_role(clip)
    if role in ('handover','checkout','packing','parcel'):return None
    if re.search('顾客出门|送别|离店',clip.get('source_directory','')):return None
    if re.search('购物袋|手提袋|提袋|双袋',text) and re.search('门|街边|携|肩背|手提|拉门|跨过',text):return None
    if re.search('蒸汽|喷头|熨烫|挂烫|扫码|封口|封装|撑开.{0,12}袋口|推入.{0,12}(衣物|叠件)|收进袋|套入.{0,8}袋',text):return None
    if re.search('(工作人员|操作者|展示者|双手|一手).{0,80}(折叠|对折|收折|收袖|折入|翻折|折成|装袋)',text):return None
    if re.search('顾客|女子|女士|多人|多名|几名|小姐姐|两人|试穿|试衣',text) and re.search('身穿|下穿|站|坐|转身|走|迈|交流|交谈|微笑|点头|招手|多名|多人|两人|试穿|试衣',text):return 'people'
    if re.search('柜台|标志墙|沙发|店门|门店外观|店铺空间|店内空间|接待区|通道|纸灯|吊灯',text) and re.search('镜头|全景|空间|横移|巡视|缓慢|陈列区',text):return 'space'
    if re.search('人台|模特|整套|成套|上下装|整身|(上衣|针织衫|外套|马甲|毛衣|衬衫).{0,12}搭配.{0,18}(裤|裙|上衣|外套)',text):return 'outfit'
    if re.search('(花瓶|花束|干花|绿植).{0,12}(主体|特写|位于中央|占据画面)',text):return None
    if re.search('衣物|衣服|服装|外套|夹克|大衣|上衣|长裤|裙|衣架|挂衣|毛衣|针织',text):return 'display'
    return None


def action_role(clip):
    """Visible work, rather than background nouns or a garment's style."""
    text=clip.get('visual_content','')+' '+' '.join(u.get('visual_basis','') for u in clip.get('suitable_contents',[]))
    for role,pattern in [
        ('handover','接袋|送别|送客|挥手相送|接过.{0,12}(购物袋|手提袋)|接住.{0,12}(提手|购物袋)|顾客.{0,12}(离店|出门)'),
        ('checkout','扫码|扫.{0,6}条形码|扫描.{0,8}(条码|吊牌|商品)|结账|结算|收款'),
        ('packing','(衣物|衣服|外套|裤装).{0,18}(装入|装进|套袋|包装|封装)|整理.{0,10}(袋内衣物|提带)|购物袋.{0,12}(装有|放入)|扶.{0,8}(袋身|购物袋)|理好提带'),
        ('care','折叠|对折|收袖|叠齐|熨烫|挂烫|向腰头.{0,12}翻折|裤腿.{0,12}(掀回|折齐)'),
        ('interaction','(女子|顾客|女士).{0,18}(微笑|点头|交谈|交流|招手)|她(微笑|点头|招手)|微笑.{0,10}(举手|招手|点头)|试穿|试衣'),
        ('parcel','包裹|气泡膜|记号笔|快递袋')]:
        if re.search(pattern,text):return role
    return 'display'


def story_footage(project,catalog):
    """Retail copy uses retail work; parcels remain available for parcel stories."""
    if re.search('快递|发货|寄出|寄送|拆包|拆箱|开箱|到货|物流',project['script']):return catalog
    retail=[c for c in catalog if action_role(c)!='parcel']
    return retail or catalog


def customer_candidates(rows):
    eligible=hook_candidates(rows)
    people=[c for c in eligible if opening_view(c)=='people']
    return people or eligible


def display_kind(clip):
    directory=clip.get('source_directory','') or '';text=clip.get('visual_content','')
    role=action_role(clip)
    from app.video.video_garment_sequence import action
    process=action(clip)
    if re.search('顾客出门|送别|离店',directory) or re.search('购物袋|手提袋|提袋|双袋',text) and re.search('拉门|跨过|走出|街边|离店',text):return 'service'
    if re.search('穿搭|叠穿|主理人',directory) or opening_view(clip)=='outfit':return 'outfit'
    if re.search('空镜',directory):return 'context'
    if process=='display_fold':return 'outfit'
    if process in ('fold','arrange'):return 'detail'
    if role in ('care','packing','checkout','handover','parcel'):return 'service'
    if opening_view(clip) in ('space','people'):return 'context'
    if re.search('衣物|衣服|服装|外套|夹克|大衣|上衣|长裤|裙|毛衣|针织',text):return 'detail'
    return 'context'


def visual_targets(project):
    duration=project['duration_ms'];intro=min(2000,duration)
    end=max(intro,round(duration*.70))
    return dict(intro_ms=intro,intro_limit_ms=min(6000,max(3000,round(duration*.08))),display_end_ms=end,display_target_ms=end-intro,ending_target_ms=min(5000,max(1000,round(duration*.10))))


def candidates(unit,rows,limit=30):
    if unit['phase']=='opening':rows=hook_candidates(rows)
    scores=[role_score(c,unit['phase']) for c in rows]
    threshold={'opening':2,'main':4,'closing':3}[unit['phase']]
    selected=[(i,c,score) for i,(c,score) in enumerate(zip(rows,scores)) if score>=threshold]
    if not selected:selected=[(i,c,score) for i,(c,score) in enumerate(zip(rows,scores)) if score>0]
    ordered=sorted(selected,key=lambda row:(-row[2],row[0]))
    return [dict(c,template_phase=unit['phase'],visual_family=family(c),continuous_process=True) for i,c,score in (ordered if limit is None else ordered[:limit])]
