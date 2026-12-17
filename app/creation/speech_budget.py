"""One duration policy for generation, review and revisions."""
import math

# Calibrated against reviewed shop-story recordings, 2026-11-24.
# 20 calibration recordings; 75 held-out stories, MAE 8.15s -> 3.58s.
CHARS_PER_SECOND=4.5


def duration_budget(seconds):
    tolerance=3 if seconds<=30 else 5 if seconds<=60 else 8 if seconds<=120 else seconds*.08
    low=max(0,seconds-tolerance);high=seconds+tolerance
    aim=min(2,tolerance)
    return {'target_seconds':seconds,'tolerance_seconds':round(tolerance,2),'shortfall_tolerance_seconds':round(tolerance,2),
        'min_seconds':round(low,2),'max_seconds':round(high,2),
        'aim_min_seconds':max(0,seconds-aim),'aim_max_seconds':seconds+aim,
        'target_chars':round(seconds*CHARS_PER_SECOND),'min_chars':math.ceil(low*CHARS_PER_SECOND),
        'max_chars':math.floor(high*CHARS_PER_SECOND),'aim_min_chars':math.ceil(max(0,seconds-aim)*CHARS_PER_SECOND),
        'aim_max_chars':math.floor((seconds+aim)*CHARS_PER_SECOND),
        'chars_per_second':CHARS_PER_SECOND,'calibration_version':'reviewed_shop_stories_20261124',
        'counting_rule':f'仅计汉字、英文字母和数字，标点、空格、换行不计；每秒约{CHARS_PER_SECOND}字符（含自然停顿的默认估算）'}
