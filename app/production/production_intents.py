"""Versioned reverse intents and local prose cleanup for production footage."""
import re

VERSION = 'raw.intent.1'
DETAIL_FIELDS = ('visual_basis', 'matching_reason', 'editing_method')
COMMENTARY = re.compile(
    r'不(?!同|断|时|少|停|凡|懈|变|约而同|亦|透明|规则|对称)|未(?!来)|'
    r'没(?:有|能|法|见)|无法|无从|无须|无需|并非|而非|尚无|缺乏|'
    r'仅限|只能|人工(?:复核|核实|确认)|(?:需|待|建议).{0,6}(?:复核|核实|确认)|'
    r'局限|风险|谨慎|适用条件|成立条件')


def clean_prose(value):
    """Remove complete sentences, preserving useful affirmative garment terms."""
    kept=[];removed=0
    for sentence in re.split(r'(?<=[。！？!?；;\n])',value):
        if COMMENTARY.search(sentence):removed+=1
        else:kept.append(sentence)
    return ''.join(kept).strip(),removed


def experience_input(experience):
    """Send the AV relationship and method; source frame IDs stay in provenance."""
    fields=('global_id','experience_name','original_text','expression_intent','visual_content',
            'matching_reason','target_expression','visual_method','reusable_experience',
            'editing_method','visual_usage')
    return {key:experience[key] for key in fields if key in experience}


def ranking_use(use):
    """Pass the meaning and method to ranking; keep vector traces in stored hits."""
    return {key:use[key] for key in ('use_id','content',*DETAIL_FIELDS,'experience_ids') if key in use}
