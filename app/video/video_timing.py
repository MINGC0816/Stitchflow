"""One source-to-timeline mapping for planning, editing and rendering."""
import math


def rate(selection, duration):
    value=selection.get('playback_rate',1)
    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or not 1<=value<=2:
        raise ValueError('画面速度须在1至2倍之间')
    length=selection['source_end_ms']-selection['source_start_ms']
    if duration<=0 or length<=0 or abs(length-duration*value)>2:
        raise ValueError('素材区间、播放速度与镜头时长不一致')
    return length/duration


def valid(selection,duration):
    try:rate(selection,duration);return True
    except (ValueError,TypeError,KeyError):return False


def source_at(selection,start,end,at):
    return selection['source_start_ms']+round((selection['source_end_ms']-selection['source_start_ms'])*(at-start)/(end-start))


def slice_selection(selection,start,end,lo,hi):
    result=dict(selection,source_start_ms=source_at(selection,start,end,lo),source_end_ms=source_at(selection,start,end,hi))
    if selection.get('playback_rate',1)!=1:result['playback_rate']=(result['source_end_ms']-result['source_start_ms'])/(hi-lo)
    return result
