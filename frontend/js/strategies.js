/* [DEPRECATED / 已废弃] 旧版策略卡管理脚本，保留供兼容和未来参考。 */
const S={page:1,size:4,primary:'',keyword:'',total:0,pages:1,loading:false,seq:0,categoryCounts:{},categories:[]};
const $=id=>document.getElementById(id);
UI.setNav('/strategies','文案创作策略卡');
const taxonomy={l1:[],categories:[],audiences:[],needs:[]};
async function loadTaxonomy(){
  const data=await UI.request('/api/manage/strategy-taxonomy');
  Object.assign(taxonomy,data);
  for(const [id,key] of [['strategy-category','categories'],['strategy-audience','audiences'],['strategy-need','needs']]){
    data[key].forEach(value=>$(id).add(new Option(value,value)));
  }
  S.categories=[...taxonomy.l1];
  renderStrategyCategories();
}

const statusLabel=value=>({active:'已启用',disabled:'已禁用',review:'待审核',archived:'已归档'}[value]||value);
const statusTone=value=>value==='active'?'good':value==='review'?'warn':value==='archived'?'bad':'';
const tags=(values)=>{const root=UI.el('div');(values||[]).forEach(value=>root.append(UI.el('span',value,'tag')));return root};

function section(root,title,content){const block=UI.el('section',null,'strategy-section');block.append(UI.el('h3',title));block.append(content instanceof Node?content:UI.el('div',content||'—','strategy-copy'));root.append(block)}

async function openDetail(id){
  try{
    const data=await UI.request('/api/manage/strategies/'+encodeURIComponent(id)),root=UI.el('div',null,'strategy-detail');
    const summary=UI.el('div',null,'strategy-summary');
    for(const [label,value] of [['策略 ID',data.strategy_id],['主要策略',data.primary_strategy],['状态',statusLabel(data.status)],['当前版本','V'+data.version],['有效来源',data.support_count+' 篇'],['创建方式',data.origin==='llm'?'AI 归纳':'人工创建']]){const item=UI.el('div',null,'analysis-summary-item');item.append(UI.el('span',label),UI.el('strong',value));summary.append(item)}
    root.append(summary);section(root,'创作逻辑',data.creative_logic);const templates=UI.el('div');for(const t of data.templates||[]){const box=UI.el('div',null,'strategy-section');box.append(UI.el('strong',t.template_name),ordered(t.structure),tags(t.hook_patterns),ordered(t.writing_guidelines));templates.append(box)}if(!data.templates?.length)templates.append(UI.el('span','暂无模板','muted'));section(root,'L3 创作模板',templates);section(root,'适用品类',tags(data.applicable_categories));section(root,'适用人群',tags(data.applicable_audiences));section(root,'适用诉求',tags(data.applicable_needs));
    const sourceWrap=UI.el('div',null,'strategy-sources');
    if(data.sources.length)data.sources.forEach(item=>{const row=UI.el('div',null,'strategy-source');const text=UI.el('div');text.append(UI.el('strong',item.title),UI.el('span',item.source_type==='transcript'?'视频口播 · '+item.source_ref:'测试样本 · '+item.source_ref));const actions=UI.el('div',null,'actions');actions.append(UI.pill(item.linked_by==='match'?'自动匹配':'归纳来源','blue'),UI.action('查看文案',()=>openSource(item)));row.append(text,actions);sourceWrap.append(row)});else sourceWrap.append(UI.el('div','暂无有效来源','muted'));
    section(root,'关联原始文案',sourceWrap);
    const history=UI.el('div',null,'strategy-versions');data.versions.forEach(item=>{const row=UI.el('div',null,'strategy-version-row');row.append(UI.el('span','V'+item.version+' · '+item.change_reason+' · '+UI.formatDate(item.created_at)),UI.action('查看',()=>openVersion(item)));history.append(row)});section(root,'版本记录',history);
    UI.openDrawer(data.strategy_name,root,[{label:'重新归纳',onclick:()=>reinduce(id)},{label:'编辑',onclick:()=>openEdit(data)},{label:'关闭',onclick:UI.closeDrawer}]);
  }catch(error){UI.toast(error.message,true)}
}

function openSource(item){const root=UI.el('div',null,'source-copy-view');root.append(UI.el('div',(item.source_type==='transcript'?'视频口播':'测试样本')+' · '+item.source_ref,'muted'),UI.el('pre',item.content||'没有原始文案'));UI.openDrawer(item.title,root,[{label:'查看结构化分析',onclick:()=>openSourceAnalysis(item)},{label:'关闭',onclick:UI.closeDrawer}])}
async function openSourceAnalysis(item){try{const data=await UI.request('/api/analyses/'+encodeURIComponent(item.analysis_id)),root=UI.el('div',null,'analysis-json');root.append(UI.el('pre',JSON.stringify(data.result,null,2)));UI.openDrawer(item.title+' · 结构化分析',root,[{label:'关闭',onclick:UI.closeDrawer}])}catch(error){UI.toast(error.message,true)}}
function openVersion(item){const root=UI.el('div',null,'analysis-json');root.append(UI.el('pre',JSON.stringify(item.card,null,2)));UI.openDrawer('策略版本 V'+item.version,root,[{label:'关闭',onclick:UI.closeDrawer}])}

function ordered(values){const list=UI.el('ol',null,'strategy-steps');(values||[]).forEach(value=>list.append(UI.el('li',value)));return list}

function openEdit(data){
  const form=UI.el('div'),name=UI.field('策略名称',data.strategy_name),primary=UI.select('一级策略',taxonomy.l1.map(x=>[x,x]),data.primary_strategy),logic=UI.field('创作逻辑',data.creative_logic,'textarea'),categories=UI.field('适用品类（每行一个）',(data.applicable_categories||[]).join('\n'),'textarea'),audiences=UI.field('适用人群（每行一个）',(data.applicable_audiences||[]).join('\n'),'textarea'),needs=UI.field('适用诉求（每行一个）',(data.applicable_needs||[]).join('\n'),'textarea'),structure=UI.field('创作步骤（每行一步）',(data.structure||[]).join('\n'),'textarea'),hooks=UI.field('开头句式（每行一个）',(data.hook_patterns||[]).join('\n'),'textarea'),guides=UI.field('写作要求（每行一条）',(data.writing_guidelines||[]).join('\n'),'textarea');
  form.append(name.wrap,primary.wrap,logic.wrap,categories.wrap,audiences.wrap,needs.wrap,structure.wrap,hooks.wrap,guides.wrap);
  const save=async()=>{try{const lines=x=>x.value.split('\n').map(v=>v.trim()).filter(Boolean);await UI.request('/api/manage/strategies/'+encodeURIComponent(data.strategy_id),{method:'PUT',body:{strategy_name:name.input.value.trim(),primary_strategy:primary.input.value.trim(),creative_logic:logic.input.value.trim(),applicable_categories:lines(categories.input),applicable_audiences:lines(audiences.input),applicable_needs:lines(needs.input),structure:lines(structure.input),hook_patterns:lines(hooks.input),writing_guidelines:lines(guides.input)}});UI.closeDrawer();UI.toast('策略卡已保存');loadStrategies()}catch(error){UI.toast(error.message,true)}};
  UI.openDrawer('编辑 '+data.strategy_id,form,[{label:'取消',onclick:UI.closeDrawer},{label:'保存',primary:true,onclick:save}]);
}

async function changeStatus(id,status){try{await UI.request('/api/manage/strategies/'+encodeURIComponent(id)+'/status',{method:'POST',body:{status}});UI.toast('策略状态已更新');loadStrategies()}catch(error){UI.toast(error.message,true)}}
async function reinduce(id){try{await UI.request('/api/manage/strategies/'+encodeURIComponent(id)+'/reinduce',{method:'POST',body:{}});UI.closeDrawer();UI.toast('重新归纳任务已提交')}catch(error){UI.toast(error.message,true)}}
async function initialize(force){
  const body={force};
  if(force){
    if(!window.confirm('确定重建策略库？\n系统将调用大模型重新归纳现有文案分析，可能更新已有策略卡。'))return;
    body.confirm_rebuild=true;
  }
  try{
    const result=await UI.request('/api/manage/strategies/initialize',{method:'POST',body});
    UI.toast(result.queued===false?'相同数据已经处理过':'策略归纳任务已提交');
  }catch(error){UI.toast(error.message,true)}
}

async function openTasks(){
  let page=1,size=10;const root=UI.el('div',null,'task-dialog'),filters=UI.el('div',null,'filters'),status=UI.el('select'),refresh=UI.el('button','刷新');
  for(const [v,l] of [['','全部状态'],['queued','排队中'],['running','处理中'],['done','已完成'],['failed','失败'],['interrupted','已中断'],['cancelled','已取消']])status.add(new Option(l,v));filters.append(status,refresh);
  const wrap=UI.el('div',null,'table-wrap'),table=UI.el('table'),head=UI.el('thead'),hr=UI.el('tr');for(const label of ['任务类型','策略卡','状态','当前阶段','创建时间','完成时间'])hr.append(UI.el('th',label));head.append(hr);const body=UI.el('tbody');table.append(head,body);wrap.append(table);const pages=UI.el('div',null,'pagination');root.append(filters,wrap,pages);
  const load=async()=>{try{const data=await UI.request('/api/manage/strategy-tasks?'+UI.qs({page,page_size:size,status:status.value}));body.replaceChildren();if(!data.items.length){const row=UI.el('tr'),cell=UI.td(row,'暂无策略任务');cell.colSpan=6;cell.className='empty';body.append(row)}for(const item of data.items){const row=UI.el('tr');UI.td(row,{initialize:'初始化策略库',rebuild:'重建策略库',match:'增量匹配',reinduction:'重新归纳'}[item.task_type]||item.task_type);UI.td(row,item.strategy_id||'—');UI.td(row,UI.pill(UI.statusLabel(item.status),UI.statusTone(item.status)));UI.td(row,item.error||item.stage);UI.td(row,UI.formatDate(item.created_at));UI.td(row,UI.formatDate(item.finished_at));body.append(row)}UI.pagination(pages,data,p=>{page=p;load()},n=>{size=n;page=1;load()})}catch(error){UI.toast(error.message,true)}};
  status.onchange=()=>{page=1;load()};refresh.onclick=load;UI.openDrawer('策略任务',root,[{label:'关闭',onclick:UI.closeDrawer}]);load();
}

// The API accepts page sizes of 10 / 20 / 50. Fetch groups of 20, then
// paginate locally at four cards per page without changing the backend.
const STRATEGY_BATCH_SIZE=20;
function strategyFilters(){return {
  keyword:S.keyword,primary_strategy:S.primary,status:$('strategy-status').value,
  category:$('strategy-category').value,audience:$('strategy-audience').value,
  need:$('strategy-need').value
}}
function renderStrategyCategories(){
  const nav=$('strategy-category-nav');nav.replaceChildren();
  const options=['',...S.categories];
  options.forEach(category=>{
    const active=category===S.primary;
    const button=UI.el('button',null,'strategy-category-button'+(active?' selected':''));
    button.type='button';button.setAttribute('aria-pressed',String(active));
    button.append(UI.el('span',category||'全部策略','strategy-category-name'));
    const count=S.categoryCounts[category];
    if(count!==undefined)button.append(UI.el('span',String(count),'strategy-category-count'));
    button.onclick=()=>{
      if(S.primary===category)return;
      S.primary=category;S.page=1;renderStrategyCategories();loadStrategies();
    };
    nav.append(button);
  });
}
async function loadStrategyCategoryCounts(){
  const categoryList=[...S.categories];
  const version=S.countSeq=(S.countSeq||0)+1;
  try{
    const counts=await Promise.all(categoryList.map(async category=>{
      const query=UI.qs({page:1,page_size:10,primary_strategy:category});
      try{const data=await UI.request('/api/manage/strategies?'+query);return [category,data.total]}
      catch{return [category,undefined]}
    }));
    if(version!==S.countSeq)return;
    for(const [key,count] of counts){if(Number.isInteger(count))S.categoryCounts[key]=count}
    const vals=categoryList.map(key=>S.categoryCounts[key]);
    if(vals.every(Number.isInteger))S.categoryCounts['']=vals.reduce((a,b)=>a+b,0);
    renderStrategyCategories();
  }catch(error){console.warn('无法读取分类数量',error)}
}
function strategyCard(item){
  const card=UI.el('article',null,'strategy-card');
  const header=UI.el('div',null,'strategy-card-header');
  const identity=UI.el('div',null,'strategy-card-heading');
  identity.append(UI.el('h3',item.strategy_name||'未命名策略'));
  if(!S.primary)identity.append(UI.el('span',item.primary_strategy||'未分类','strategy-card-primary'));
  header.append(identity,UI.pill(statusLabel(item.status),statusTone(item.status)));
  const logic=UI.el('div',null,'strategy-card-logic');
  logic.append(UI.el('span','创作逻辑','strategy-card-label'),UI.el('p',item.creative_logic||'暂无创作逻辑'));
  const categories=UI.el('div',null,'strategy-card-tags');
  if((item.applicable_categories||[]).length){
    item.applicable_categories.slice(0,4).forEach(value=>categories.append(UI.el('span',value,'tag')));
    if(item.applicable_categories.length>4)categories.append(UI.el('span','+'+(item.applicable_categories.length-4),'tag'));
  }else categories.append(UI.el('span','未设置适用品类','strategy-empty-tag'));
  const footer=UI.el('div',null,'strategy-card-bottom');
  footer.append(UI.el('span',`${item.support_count||0} 篇来源 · V${item.version||1} · ${UI.formatDate(item.updated_at)}`,'strategy-card-meta'));
  const actions=UI.el('div',null,'strategy-card-actions');
  actions.append(UI.action('查看',()=>openDetail(item.strategy_id)));
  actions.append(UI.action('编辑',async()=>{
    try{openEdit(await UI.request('/api/manage/strategies/'+encodeURIComponent(item.strategy_id)))}
    catch(error){UI.toast(error.message,true)}
  }));
  if(item.status==='active')actions.append(UI.action('禁用',()=>changeStatus(item.strategy_id,'disabled')));
  else if(item.status!=='archived')actions.append(UI.action('启用',()=>changeStatus(item.strategy_id,'active')));
  if(item.status!=='archived')actions.append(UI.action('归档',()=>changeStatus(item.strategy_id,'archived'),true));
  footer.append(actions);card.append(header,logic,categories,footer);
  return card;
}
function renderStrategyPager(){
  const footer=$('strategy-pagination');footer.replaceChildren();
  footer.append(UI.el('span',`第 ${S.page} / ${S.pages} 页 · 共 ${S.total} 张`));
  const actions=UI.el('div',null,'strategy-page-buttons');
  const add=(label,page,selected=false)=>{
    const btn=UI.el('button',label,'strategy-page-button'+(selected?' selected':''));
    btn.type='button';btn.disabled=S.loading||page<1||page>S.pages;
    if(selected)btn.setAttribute('aria-current','page');
    btn.onclick=()=>{if(S.page===page)return;S.page=page;loadStrategies()};
    actions.append(btn);
  };
  add('上一页',S.page-1);
  const first=Math.max(1,Math.min(S.page-2,S.pages-4));
  for(let n=first;n<=Math.min(S.pages,first+4);n++)add(String(n),n,n===S.page);
  add('下一页',S.page+1);
  footer.append(actions);
}
function renderStrategyMessage(title,description){
  const box=UI.el('div',null,'strategy-card-message');
  box.append(UI.el('strong',title),UI.el('span',description));
  return box;
}
async function loadStrategies(){
  const seq=++S.seq;S.loading=true;
  const cards=$('strategy-card-list');
  cards.replaceChildren(renderStrategyMessage('正在加载策略卡','正在读取当前分类…'));
  $('strategy-current-title').textContent=S.primary||'全部策略';
  $('strategy-current-count').textContent='正在加载…';
  $('strategy-pagination').replaceChildren();
  try{
    const offset=(S.page-1)*S.size;
    const apiPage=Math.floor(offset/STRATEGY_BATCH_SIZE)+1;
    const start=offset%STRATEGY_BATCH_SIZE;
    const data=await UI.request('/api/manage/strategies?'+UI.qs({
      page:apiPage,page_size:STRATEGY_BATCH_SIZE,...strategyFilters()
    }));
    if(seq!==S.seq)return;
    const extras=(data.primary_strategies||[]).filter(name=>!S.categories.includes(name));
    if(extras.length){S.categories.push(...extras);renderStrategyCategories();}
    S.total=data.total;S.pages=Math.max(1,Math.ceil(data.total/S.size));
    if(S.page>S.pages){S.page=S.pages;return loadStrategies()}
    cards.replaceChildren();
    const items=data.items.slice(start,start+S.size);
    if(!items.length)cards.append(renderStrategyMessage('当前暂无策略卡',S.keyword?'尝试更换查询关键词或重置筛选条件。':'当前分类尚无策略卡，可先初始化策略库。'));
    else items.forEach(item=>cards.append(strategyCard(item)));
    $('strategy-current-count').textContent=`当前分类 · ${data.total} 张策略卡`;
    S.loading=false;renderStrategyPager();
  }catch(error){
    if(seq!==S.seq)return;
    cards.replaceChildren(renderStrategyMessage('加载失败',error.message));
    $('strategy-current-count').textContent='暂时无法读取数据';
    $('strategy-pagination').replaceChildren();S.loading=false;
  }
}
$('strategy-refresh').onclick=()=>{loadStrategies();loadStrategyCategoryCounts()};
$('strategy-query').onclick=()=>{S.keyword=$('strategy-keyword').value.trim();S.page=1;loadStrategies()};
$('strategy-reset').onclick=()=>{
  for(const id of ['strategy-keyword','strategy-status','strategy-category','strategy-audience','strategy-need'])$(id).value='';
  S.primary='';S.keyword='';S.page=1;renderStrategyCategories();loadStrategies();
};
$('strategy-keyword').onkeydown=e=>{if(e.key==='Enter')$('strategy-query').click()};
for(const id of ['strategy-status','strategy-category','strategy-audience','strategy-need']){
  $(id).onchange=()=>{S.page=1;loadStrategies()};
}
$('strategy-initialize').onclick=()=>initialize(false);
$('strategy-rebuild').onclick=()=>initialize(true);
$('strategy-tasks').onclick=openTasks;
loadTaxonomy().then(()=>{loadStrategies();loadStrategyCategoryCounts()}).catch(error=>UI.toast(error.message,true));
