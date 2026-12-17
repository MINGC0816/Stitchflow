"""Field edits must propagate without rewriting existing original-case analyses."""
import copy
import json
from app.analysis.audience_fields import fields_from_groups
from app.creation.audience_retrieval import retrieve
from app.analysis.audience_schema import validate_result
from app.analysis.analysis_fields import AnalysisFieldsConflict
from tests import test_audience_workflow as workflow
extraction=workflow.extraction


class AudienceFieldTests(workflow.AudienceTests):
    # Inherit realistic isolated storage/fixtures, not the parent test cases.
    def config(self):return self.context.analysis_store.managed_fields()

    def save(self,config):return self.context.analysis.save_fields(config)

    def dim(self,config,key):
        return next(d for g in config['groups'] for d in g['dimensions'] if d['id']==key)

    def add_custom(self,uses=None):
        config=self.config()
        config['groups'][0]['dimensions'].append({'name':'消费偏好','type':'single','values':['看重审美','看重性价比'],
            'subcategories':[],'description':'顾客在选衣时优先考虑的方向','match_group':'audience',
            'uses':uses or ['analysis','recall','creation']})
        saved=self.save(config)
        field=next(f for f in fields_from_groups(saved['groups']).values() if f['name']=='消费偏好')
        return field

    def test_configuration_survives_registry_restart(self):
        self.seed();config=self.config();dim=self.dim(config,'occupation')
        dim['name']='职业类别';dim['values'].append('科研人员');dim['description']='只识别文案给出的职业'
        saved=self.save(config)
        self.registry.enable_single_template();self.context=self.registry.context()
        field=next(f for f in self.hub.catalog.snapshot()['fields'] if f['key']=='occupation')
        self.assertEqual('职业类别',field['name']);self.assertIn('科研人员',field['values'])
        self.assertEqual('只识别文案给出的职业',field['description'])
        self.assertEqual(saved['revision'],self.config()['revision']);self.assertEqual(1,len(self.hub.catalog.knowledge()))

    def test_rename_keeps_enum_identity_and_projects_existing_case(self):
        self.seed();config=self.config();dim=self.dim(config,'occupation')
        original=dim['enum_ids']['教师'];dim['name']='职业类别'
        dim['values'][dim['values'].index('教师')]='教育工作者'
        dim['enum_ids']['教育工作者']=dim['enum_ids'].pop('教师');self.save(config)
        field=next(f for f in self.hub.catalog.snapshot()['fields'] if f['key']=='occupation')
        self.assertEqual(original,next(c['id'] for c in field['choices'] if c['value']=='教育工作者'))
        case=self.hub.catalog.knowledge()[0]
        self.assertEqual(['教育工作者'],case['signals']['occupation'])
        self.assertEqual('教育工作者',case['audience_profiles'][0]['fields']['occupation'])
        normalized=self.normalized() # Saved briefs using the old label still resolve.
        self.assertEqual('教育工作者',normalized['request']['primary_audience']['value'])
        self.assertTrue(retrieve(normalized,[case])['trace'][0]['primary_match'])
        self.assertEqual('教师',self.context.analysis_store.latest('doc')['result']['managed_fields']['audience']['职业身份'])

    def test_merge_redirects_historical_values(self):
        self.seed();config=self.config();self.dim(config,'occupation')['values'].append('教育从业者');self.save(config)
        config=self.config();dim=self.dim(config,'occupation');target=dim['enum_ids']['教育从业者']
        dim['enum_redirects'][dim['enum_ids']['教师']]=target;dim['values'].remove('教师');self.save(config)
        self.assertEqual(['教育从业者'],self.hub.catalog.knowledge()[0]['signals']['occupation'])
        self.assertEqual('教育从业者',self.normalized()['request']['primary_audience']['value'])
        # A later rename of the merge target also keeps the redirect.
        config=self.config();dim=self.dim(config,'occupation');dim['values'][dim['values'].index('教育从业者')]='教育行业'
        dim['enum_ids']['教育行业']=dim['enum_ids'].pop('教育从业者');self.save(config)
        self.assertEqual(['教育行业'],self.hub.catalog.knowledge()[0]['signals']['occupation'])

    def test_retired_enum_does_not_break_existing_cases(self):
        self.seed();config=self.config();self.dim(config,'occupation')['values'].remove('教师');self.save(config)
        self.assertEqual([],self.hub.catalog.knowledge()[0]['signals']['occupation'])
        with self.assertRaisesRegex(ValueError,'主要人群枚举已停用'):self.normalized()

    def test_readding_retired_enum_restores_historical_identity(self):
        self.seed();config=self.config();identifier=self.dim(config,'occupation')['enum_ids']['教师']
        self.dim(config,'occupation')['values'].remove('教师');self.save(config)
        config=self.config();self.dim(config,'occupation')['values'].append('教师');saved=self.save(config)
        self.assertEqual(identifier,self.dim(saved,'occupation')['enum_ids']['教师'])
        self.assertEqual(['教师'],self.hub.catalog.knowledge()[0]['signals']['occupation'])

    def test_numeric_analysis_field_is_not_an_enum_form_control(self):
        config=self.config();config['groups'][0]['dimensions'].append({'name':'身高','type':'number','nullable':True,'values':[],'subcategories':[]})
        saved=self.save(config);field=next(f for f in fields_from_groups(saved['groups']).values() if f['name']=='身高')
        self.assertEqual(['analysis'],field['uses']);self.assertNotIn(field['key'],self.hub.creative.options()['person_fields'])

    def test_retired_field_is_removed_from_new_options_but_history_survives(self):
        self.seed();config=self.config();config['groups'][0]['dimensions']=[d for d in config['groups'][0]['dimensions'] if d['id']!='occupation'];self.save(config)
        self.assertNotIn('occupation',self.hub.catalog.snapshot()['person_fields'])
        self.assertNotIn('occupation',self.hub.catalog.knowledge()[0]['signals'])
        self.assertIsNotNone(self.context.analysis_store.latest('doc'))

    def test_new_person_field_participates_in_analysis_form_and_recall(self):
        self.seed();field=self.add_custom();key=field['key'];store=self.context.analysis_store
        self.assertIn(key,self.hub.creative.options()['person_fields'])
        result=extraction(store.document('doc')['content']);result['audience_profiles'][0]['fields'][key]='看重审美'
        result['managed_fields']['audience']['消费偏好']='看重审美'
        prompt=store.active_prompt();doc=store.document('doc')
        self.assertEqual([],validate_result(result,doc,prompt))
        task=store.queue('doc',self.model.get(),force=True)
        store.complete(task['task_id'],{'parsed':result,'model':'fixture','parameters':{},'raw_response':json.dumps(result),'validation':{'valid':True},'latency_ms':1})
        normalized=self.normalized({'field':key,'value':'看重审美'})
        self.assertTrue(retrieve(normalized,self.hub.catalog.knowledge())['trace'][0]['primary_match'])

    def test_usage_controls_are_respected(self):
        self.seed()
        field=self.add_custom(['analysis','recall']);self.assertNotIn(field['key'],self.hub.catalog.snapshot()['person_fields'])
        with self.assertRaises(ValueError):self.normalized({'field':field['key'],'value':'看重审美'})
        config=self.config();self.dim(config,field['id'])['uses']=['analysis','creation'];self.save(config)
        n=self.normalized({'field':field['key'],'value':'看重审美'})
        self.assertIn(field['key'],self.hub.catalog.snapshot()['person_fields'])
        result=retrieve(n,self.hub.catalog.knowledge());self.assertIsNone(result['primary_audience'])

    def test_queued_analysis_uses_its_original_field_snapshot(self):
        self.seed();store=self.context.analysis_store;task=store.queue('doc',self.model.get(),force=True)
        self.add_custom()
        # Fixture returns the original five person fields; the queued task must
        # not suddenly require the field added after it was submitted.
        self.assertEqual('done',self.context.analysis.run_task(task['task_id'])['status'])

    def test_creation_catalog_can_be_pinned_across_configuration_edits(self):
        self.seed();snapshot=self.hub.catalog.snapshot();config=self.config()
        self.dim(config,'occupation')['values'].remove('教师');self.save(config)
        with self.hub.creative.use_catalog(snapshot):
            n=self.normalized();self.assertEqual(snapshot['revision'],n['catalog_revision'])
            self.assertEqual(['教师'],self.hub.catalog.knowledge(snapshot)[0]['signals']['occupation'])
        with self.assertRaises(ValueError):self.normalized()

    def test_revision_conflicts_and_protected_source_fields(self):
        a=self.config();b=copy.deepcopy(a);self.dim(a,'occupation')['values'].append('科研人员');self.save(a)
        with self.assertRaises(AnalysisFieldsConflict):self.save(b)
        config=self.config();self.dim(config,'source_copy')['name']='改掉源文案'
        with self.assertRaises(ValueError):self.save(config)
        config=self.config();self.dim(config,'content_type')['values']=[]
        with self.assertRaises(ValueError):self.save(config)

    def test_grouped_enum_choices_are_flattened_for_matching(self):
        self.seed();config=self.config();dim=self.dim(config,'life_state');dim['subcategories']=[{'name':'工作','values':dim['values']}];dim['values']=[];self.save(config)
        snapshot=self.hub.catalog.snapshot();field=next(f for f in snapshot['fields'] if f['key']=='life_state')
        self.assertIn('工作忙碌',field['values']);self.assertEqual('工作',field['choices'][0]['category'])


# Do not duplicate inherited workflow tests in this module.
for name in list(vars(workflow.AudienceTests)):
    if name.startswith('test_') and name not in AudienceFieldTests.__dict__:
        setattr(AudienceFieldTests,name,None)
