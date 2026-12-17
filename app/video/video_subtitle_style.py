"""Project subtitle appearance, independent of footage and matching revisions."""
import re

FONTS=[
    dict(id='yahei',name='思源黑体 / 微软雅黑',family='"PingFang SC","Noto Sans SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif'),
    dict(id='heiti',name='现代黑体',family='"Noto Sans SC","Noto Sans CJK SC",SimHei,"Microsoft YaHei",sans-serif'),
    dict(id='songti',name='优雅宋体',family='"Noto Serif SC","Noto Serif CJK SC",SimSun,serif'),
    dict(id='kaiti',name='楷体',family='KaiTi,STKaiti,"Noto Serif CJK SC",serif'),
    dict(id='fangsong',name='仿宋',family='FangSong,STFangsong,"Noto Serif CJK SC",serif'),
    dict(id='system',name='系统默认',family='"PingFang SC","Noto Sans SC",system-ui,sans-serif'),
]
DEFAULT=dict(font='yahei',size=72,color='#FFFFFF')


def validate(value):
    if not isinstance(value,dict) or set(value)-{'font','size','color'}:raise ValueError('字幕样式格式无效')
    result=dict(DEFAULT,**value)
    if result['font'] not in {f['id'] for f in FONTS}:raise ValueError('请选择提供的字体')
    if type(result['size']) is not int or not 24<=result['size']<=120:raise ValueError('字幕字号请选择24至120')
    if not isinstance(result['color'],str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}',result['color']):raise ValueError('请选择有效字幕颜色')
    result['color']=result['color'].upper();return result
