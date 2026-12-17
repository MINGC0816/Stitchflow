"""Source material direction for automatic project matching."""
from app.production.production_stores import owns


def first_person(asset):
    """The temporary exclusion follows directory/category components, not prose."""
    metadata=asset.get('metadata') or {}
    perspective = metadata.get('perspective')
    if perspective in ('first_person', 'third_person'):
        return perspective == 'first_person'
    paths=(metadata.get('source_directory',''),asset.get('source_directory',''),asset.get('category',''))
    return any('第一视角' in [p.strip() for p in str(path or '').replace('\\','/').split('/')] for path in paths)


def require_video_material(asset):
    if (asset.get('metadata') or {}).get('perspective') == 'pending':
        raise ValueError('请先在生产素材库确认视频视角')
    if first_person(asset):raise ValueError('第一视角素材已暂停用于视频制作，请选择其它类别素材')


def source_orientation(project):
    return 'portrait' if project.get('aspect_ratio','16:9')=='9:16' else 'landscape'


def matching_asset_ids(production,project,asset_ids):
    """Constrain retrieval and all later coverage choices to the project direction."""
    orientation=source_orientation(project)
    ids=[];blocked=0
    for aid in asset_ids:
        asset=production.asset(aid)
        if asset['metadata'].get('orientation')!=orientation or not owns(asset,project.get('store_id')):continue
        if asset['metadata'].get('perspective')=='pending':continue
        if first_person(asset):blocked+=1;continue
        ids.append(aid)
    if not ids:
        label='竖屏' if orientation=='portrait' else '横屏'
        if blocked:raise ValueError(f'当前店铺已屏蔽第一视角素材，请补充其它类别的{label}素材')
        raise ValueError(f'请在所选店铺和范围添加可用{label}素材，再开始匹配')
    return ids
