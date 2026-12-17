"""Shared strategy and creative services; analysis templates stay independent."""
from pathlib import Path
from app.legacy.content_catalog import ContentCatalog
from app.legacy.content_strategy import StrategyLibrary
from app.legacy.common_creative import CommonCreative
from app.creation.creative_store import CreativeStore
from app.creation.creative_runs import CreativeRuns
from app.creation.creative_api import CreativeAPI


class LegacyContentWorkbench:
    def __init__(self,registry,llm,filename):
        filename=Path(filename)
        self.catalog=ContentCatalog(registry)
        # DEPRECATED / 已废弃：策略库保留供兼容，原文召回替代前仍需初始化。
        self.library=StrategyLibrary(filename,self.catalog,llm)
        self.store=CreativeStore(filename)
        self.creative=CommonCreative(self.store,self.library,self.catalog,llm)
        self.runs=CreativeRuns(self.store,self.creative,llm)
        self.creative.llm=self.runs
        self.api=CreativeAPI(self.store,self.creative,self.runs)
        registry.shared_workbench=self
        for context in registry.contexts.values():context.analysis.set_strategy_service(None)

    def get(self,path,query):
        get=lambda key,default='':query.get(key,[default])[0]
        if path=='/api/manage/strategies':
            return 200,self.library.list(page=get('page','1'),size=get('page_size','4'),kind=get('content_type'),
                mechanism=get('primary_strategy'),status=get('status'),keyword=get('keyword'))
        if path=='/api/manage/strategy-taxonomy':return 200,self.catalog.snapshot()
        if path=='/api/manage/strategy-knowledge':
            rows=self.catalog.knowledge()
            return 200,{'items':rows,'total':len(rows)}
        if path=='/api/manage/strategy-tasks':return 200,self.library.tasks()
        if path.startswith('/api/manage/strategies/'):
            return 200,self.library.get(path.rsplit('/',1)[-1])
        return None


    def write(self,method,path,body):
        if path=='/api/manage/strategies/initialize' and method=='POST':return 202,self.library.queue(body.get('source_ids'))
        if path=='/api/manage/strategies' and method=='POST':return 201,self.library.save(body,manual=True)
        parts=path.strip('/').split('/')
        if parts[:3]==['api','manage','strategies'] and len(parts)>=4:
            identifier=parts[3]
            if len(parts)==4 and method=='PUT':return 200,self.library.save(body,strategy_id=identifier,manual=True)
            if len(parts)==5 and parts[4]=='status' and method=='POST':return 200,self.library.set_status(identifier,body.get('status'))
            if len(parts)==5 and parts[4]=='reinduce' and method=='POST':
                card=self.library.get(identifier)
                return 202,self.library.queue([source['source_id'] for source in card['sources']])
        return None

class ContentWorkbench:
    """Single-schema case workflow. Legacy strategies are intentionally not initialized."""
    def __init__(self,registry,llm,filename):
        from app.creation.audience_catalog import AudienceCatalog
        from app.creation.audience_creative import AudienceCreative
        if not getattr(registry,'single_template_id',None):registry.enable_single_template()
        if not getattr(registry,'legacy_audience_schema',False):
            context=registry.context(registry.single_template_id)
            from app.analysis.material_schema import ensure_material
            ensure_material(context.analysis_store,context.analysis.prompt_file)
        self.catalog=AudienceCatalog(registry)
        self.store=CreativeStore(Path(filename))
        self.creative=AudienceCreative(self.store,self.catalog,llm)
        self.runs=CreativeRuns(self.store,self.creative,llm)
        self.creative.llm=self.runs
        self.api=CreativeAPI(self.store,self.creative,self.runs)
        registry.shared_workbench=self
        registry.context(registry.single_template_id).analysis.set_strategy_service(None)
        from app.creation.knowledge_learning_service import KnowledgeLearning
        self.knowledge_learning=KnowledgeLearning(self.store,self.catalog,llm)
        registry.context(registry.single_template_id).analysis.knowledge_changed=self.knowledge_learning.signal

    def get(self,path,query):
        from app.creation.knowledge_learning_service import PREFIX
        if path==PREFIX:return 200,self.knowledge_learning.status()
        if path.startswith(PREFIX+'/versions/'):
            return 200,self.knowledge_learning.version(path.rsplit('/',1)[-1])
        if path.startswith(PREFIX+'/sources/'):
            return 200,self.knowledge_learning.source(path.rsplit('/',1)[-1],query.get('version',[''])[0])
        if path=='/api/manage/cases':
            rows=self.catalog.knowledge()
            video_id=query.get('video_id',[''])[0]
            if video_id:rows=[row for row in rows if row['video_id']==video_id]
            source_id=query.get('source_id',[''])[0]
            if source_id:rows=[row for row in rows if row['source_id']==source_id]
            analysis_id=query.get('analysis_id',[''])[0]
            if analysis_id:rows=[row for row in rows if row['analysis_id']==analysis_id]
            return 200,{'items':rows,'total':len(rows)}
        if path.startswith(('/api/manage/strateg','/api/manage/video-strateg')):
            return 410,{'error':'策略库已废弃，创作直接使用原文案例。'}
        return None

    def write(self,method,path,body):
        from app.creation.knowledge_learning_service import PREFIX
        if path==PREFIX+'/settings' and method=='PUT':
            return 200,self.knowledge_learning.set_auto(body.get('auto_update'))
        if path==PREFIX+'/tasks' and method=='POST':
            return 202,self.knowledge_learning.submit(body.get('mode'))
        if path.startswith(PREFIX+'/tasks/') and path.endswith('/retry') and method=='POST':
            return 202,self.knowledge_learning.retry(path.split('/')[-2])
        if path==PREFIX+'/restore' and method=='POST':
            return 200,self.knowledge_learning.restore(body.get('version_id'))
        if path.startswith(('/api/manage/strateg','/api/manage/video-strateg')):
            return 410,{'error':'策略库已废弃，保留旧代码供未来参考。'}
        return None
