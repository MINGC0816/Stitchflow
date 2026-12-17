"""HTTP acceptance against imported originals, including one SSE generation task."""
import json
import re
import time
from pathlib import Path
from urllib.request import Request,urlopen

BASE='http://127.0.0.1:8788'
REPORT=Path('data/imported-material-live-test.json')


def request(path,body=None,method=None):
    req=Request(BASE+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,
        headers={'Content-Type':'application/json'},method=method)
    with urlopen(req,timeout=600) as response:return json.load(response)


def verify_batch(batch):
    assert len(batch['drafts'])==3
    for draft in batch['drafts']:
        version=draft['current_version'];plan=draft['plan'];content=version['content']
        assert 3<=len(plan['reference_sources'])<=5
        assert version['quality']['visual_dependency']['level']=='低'
        assert version['quality']['duration_within_range']
        # The business contract is semantic: an independently commissioned
        # translator is a freelancer even without the literal category label.
        assert '自由职业' in content or ('自由译者' in content and '自己接单' in content)
        assert not re.search('教师|医生|体制内',content)


def main():
    report={};started=time.monotonic()
    try:
        rows=request('/api/manage/cases')['items'];report['case_count']=len(rows)
        assert len(rows)==130,len(rows)
        assert all(r['import_metadata']['participation']=='active' for r in rows)
        by_id={r['import_metadata']['card_id']:r for r in rows}
        assert 'WOMEN-005' not in by_id and 'WOMEN-107' not in by_id
        sister=by_id['WOMEN-042']['audience_profiles']
        assert sister[0]['fields']['audience_identity']==['教育科研'] and sister[0]['fields']['core_problem']==[]
        assert sister[1]['fields']['audience_identity']==[] and sister[1]['fields']['core_problem']==['身材版型不合']
        for card_id in ('WOMEN-075','WOMEN-134'):
            p=by_id[card_id]['audience_profiles']
            assert p[0]['fields']['audience_identity']==['教育科研'] and not p[0]['fields']['core_problem']
            assert p[1]['fields']['audience_identity']==['体制内/国企']
        report['retrieval_tests']=[]
        for directions in [
            {'audience_identity':['教育科研']},
            {'audience_identity':['设计艺术']},
            {'audience_identity':['医疗卫生'],'core_problem':['逛街时间不足']},
            {'audience_identity':['其他职场'],'wearing_scene':['日常通勤']},
            {'wearing_scene':['婚礼/宴会'],'desired_effect':['得体不老气']},
            {'desired_effect':['显瘦修饰']},
            {'visit_trigger':['换季/降温添衣']},{}]:
            preview=request('/api/creative/config/preview',{'config':{'directions':directions}})
            recall=preview['retrieval'];ids={r['source_id'] for r in rows}
            assert all(r['source_id'] in ids for r in recall['cases']+recall['style_cases'])
            assert 3<=len({r['source_id'] for r in recall['cases']+recall['style_cases']})
            report['retrieval_tests'].append({'directions':directions,'content_count':len(recall['cases']),
                'expression_count':len(recall['style_cases']),'matches':[t for t in recall['trace'] if t['selected'] or t['style_selected']]})
        effect=request('/api/creative/config/preview',{'config':{'directions':{'desired_effect':['显瘦修饰']}}})['retrieval']
        report['product_learning_verified']=any('商品上新/讲款' in r['content_types'] for r in effect['cases']+effect['style_cases'])
        assert report['product_learning_verified']
        print('130篇导入与8组召回、人物归属、商品表达学习检查通过',flush=True)
        session=request('/api/creative/sessions',{});sid=session['session_id'];report['session_id']=sid
        config={'duration_seconds':40,'directions':{'audience_identity':['其他职场'],'wearing_scene':['日常通勤'],'focus':['审美','搭配']},
            'extra_requirements':'主角是一位自由职业者，不能写成教师、医生或体制内员工。讲她平日工作和生活中的穿衣选择，保留生活细节，不涉及具体服饰。'}
        saved=request(f'/api/creative/sessions/{sid}/config',{'revision':session['config']['revision'],'values':config},'PUT')
        task=request(f'/api/creative/sessions/{sid}/tasks',{'kind':'generate','config_revision':saved['config']['revision'],'request_key':'import-live-'+str(time.time_ns())})
        report['task_id']=task['task_id'];print('开始真实模型生成3篇，使用一个SSE连接等待结果',flush=True)
        current=task;event=None
        with urlopen(BASE+f'/api/creative/sessions/{sid}/tasks/{task["task_id"]}/stream',timeout=600) as response:
            for raw in response:
                line=raw.decode().strip()
                if line.startswith('event:'):event=line[6:].strip()
                elif line.startswith('data:'):
                    payload=json.loads(line[5:].strip())
                    if event=='complete':current=payload;break
                    if event=='progress':print('进度：'+str(payload.get('stage',''))+' '+str(payload.get('status','')),flush=True)
        report['task']=current
        assert current['status']=='done',current
        batch=request(f'/api/creative/sessions/{sid}/batches/{current["result"]["batch_id"]}')
        report['batch']=batch
        verify_batch(batch)
        report['passed']=True;print('真实模型3篇生成、成稿要求和结果保存通过',flush=True)
    except Exception as error:
        report.update(passed=False,error=str(error));raise
    finally:
        report['elapsed_seconds']=round(time.monotonic()-started,1)
        REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
