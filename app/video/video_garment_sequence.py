"""Offline-backed outfit pairing and action cadence; local, bounded work."""
import re


def action(clip):
    explicit=clip.get('presentation',{}).get('action')
    if explicit in ('display','arrange','fold','display_fold'):return explicit
    text=clip.get('visual_content','')
    if re.search('包装纸|封口|装袋|快递|包裹|扫码|扫描|条码|结账|收款',text):return 'other'
    active=re.sub('折叠衣物|折叠衣服|叠放在|叠放着|叠放的','',text)
    fold=bool(re.search('折叠|对折|收袖|叠齐|折入|翻叠|翻折|折起|叠放|折好|叠好|折齐|折成',active))
    display=bool(re.search('展示|展开|铺开|铺直|提近|试穿|人台|整套|成套',text))
    if fold:return 'display_fold' if display else 'fold'
    if re.search('拖拽|拖动|拉平|抚平|铺开|铺直|拉齐.{0,6}(衣|边缘)|缓慢.{0,8}(上移|下移|移动)|握住.{0,15}(衣架|挂钩).{0,15}(移动|上移)|扶住.{0,15}(衣架|挂钩)',text):return 'arrange'
    return 'display' if display else 'other'


COLORS=('黑','白','灰','棕','褐','米','蓝','绿','红','粉','紫','黄','驼','咖')
KINDS=('上衣','外套','开衫','马甲','裤','裙','衬衫','毛衣','针织衫')
DETAILS=('绞花','人字纹','条纹','格纹','卷曲纹','罗纹','翻领','圆领','毛领','拉链','纽扣','绒毛','拼接','破洞','腰带','抽绳','牛仔','无袖')


def features(clip):
    text=clip.get('garment',{}).get('description') or clip.get('visual_content','')
    # Only garment-centred phrases contribute; furniture, skin and sleeves
    # worn by the operator do not establish an outfit identity.
    parts=re.findall(r'[^，。；]{0,35}(?:上衣|外套|开衫|马甲|裤|裙|衬衫|毛衣|针织衫)[^，。；]{0,30}',text)
    text=' '.join(parts)
    colors={c for c in COLORS if re.search(c+r'(?:色|白|褐|棕|绿|蓝|粉|紫)',text)}
    kinds={k for k in KINDS if k in text}
    details={d for d in DETAILS if d in text}
    return colors,kinds,details


def presentation(clip):
    result=dict(clip.get('presentation',{}),action=action(clip))
    result.setdefault('pace','slow' if re.search('缓慢|慢慢|反复移动',clip.get('visual_content','')) else 'normal')
    return result


def pair_score(display,follow,known=None):
    if display['clip_id']==follow['clip_id'] or display.get('store_id')!=follow.get('store_id'):return 0
    if action(follow) not in ('fold','arrange','display_fold'):return 0
    if display.get('asset_id')==follow.get('asset_id'):
        if display['end_ms']>follow['start_ms']:return 0
        a=display.get('garment',{}).get('local_id');b=follow.get('garment',{}).get('local_id')
        if a and a==b and display['end_ms']<=follow['start_ms']:return 100
        if a and b and a!=b:return 0
    a,b=(known[display['clip_id']],known[follow['clip_id']]) if known else (features(display),features(follow))
    if not a[0]&b[0] or not a[1]&b[1]:return 0
    if display.get('asset_id')!=follow.get('asset_id') and a[0]!=b[0]:return 0
    if a[0].isdisjoint(b[0]) or a[1].isdisjoint(b[1]):return 0
    same=len(a[0]&b[0])+len(a[1]&b[1])+2*len(a[2]&b[2])
    total=len(a[0]|b[0])+len(a[1]|b[1])+2*len(a[2]|b[2])
    if same<4 or same/max(1,total)<.6:return 0
    # Independent shots need distinctive garment details in addition to colour.
    if not a[2]&b[2] and len(a[1]&b[1])<2:return 0
    distinctive={'绞花','人字纹','条纹','格纹','卷曲纹','破洞','拼接','毛领','抽绳','无袖','腰带'}
    if display.get('asset_id')!=follow.get('asset_id') and not a[2]&b[2]&distinctive:
        if len(a[2]&b[2])<2 or len(a[1]&b[1])<2:return 0
    if display.get('asset_id')==follow.get('asset_id') and display['end_ms']<=follow['start_ms']<=display['end_ms']+2000:return 90
    return 60+round(20*same/total)


def pairing(catalog):
    rows=[dict(c,presentation=dict(c.get('presentation',{}),action=action(c))) for c in catalog]
    known={c['clip_id']:features(c) for c in rows}
    follows=[c for c in rows if action(c) in ('fold','arrange','display_fold')]
    return {c['clip_id']:[dict(clip_id=p['clip_id'],score=s) for s,p in sorted(
        ((pair_score(c,p,known),p) for p in follows),key=lambda row:(-row[0],row[1]['clip_id'])) if s>0][:3]
        for c in rows if action(c) in ('display','display_fold')}


def adaptive(clip,lo,hi,target):
    """Keep a complete useful action when a long hand process needs compression."""
    if target<1500 or action(clip) not in ('arrange','fold','display_fold'):return target,lo+target,1
    length=hi-lo
    slow=clip.get('presentation',{}).get('pace')=='slow' or bool(re.search('缓慢|慢慢|反复移动',clip.get('visual_content',''))) or length>=8000
    if not slow or length<=target*1.15:return target,lo+target,1
    # A modest constant rate per action keeps hand movement smooth. A long
    # action gets enough screen time to retain its actual completed result.
    screen=max(target,(length+1)//2)
    if screen>target:return target,lo+target,1
    speed=min(1.8,length/target)
    if length/target<=2:speed=length/target
    end=min(hi,lo+round(target*speed))
    return target,end,(end-lo)/target


def prepare_motion(prepared,duration):
    """Reconcile an old 1x crop with the complete, already analysed action."""
    if action(prepared) not in ('arrange','fold','display_fold'):return prepared
    from app.video.video_fast_matching import source_ranges
    base=dict(prepared);base.pop('source_start_ms',None);base.pop('source_end_ms',None)
    spans=source_ranges(base,{})
    at=prepared.get('source_start_ms',prepared['start_ms'])
    span=next(((lo,hi) for lo,hi in spans if lo<=at<hi and 6500<=hi-lo<=16000),None)
    if span:
        length=span[1]-span[0];screen=min(duration,max(4000,min(6000,prepared.get('planned_duration_ms',6000)),(length+1)//2))
        if screen>=1500 and length<=screen*2:
            prepared.update(source_start_ms=span[0],source_end_ms=span[1],planned_duration_ms=screen)
    return prepared
