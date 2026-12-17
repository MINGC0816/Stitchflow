/* [DEPRECATED / 已废弃] 共享策略库管理界面，保留供未来复用。
 * 本次仅标注废弃，不改变加载、接口行为或历史策略。
 */
(() => {
  const el=UI.el,$=id=>document.getElementById(id),endpoint='/api/manage/strategies';
  const state={page:1,mechanism:'',catalog:null,request:0};
  const statuses={active:'已启用',disabled:'已禁用',review:'待审核',archived:'已归档'};
  UI.setNav('/strategies','共用文案策略库');
  $('strategy-audience').hidden=true;$('strategy-need').hidden=true;
  $('strategy-category').setAttribute('aria-label','适用内容类型');
  async function load(){
    const seq=++state.request;
    try{
      const data=await UI.request(endpoint+'?'+UI.qs({page:state.page,page_size:4,primary_strategy:state.mechanism,
        content_type:$('strategy-category').value,status:$('strategy-status').value,keyword:$('strategy-keyword').value.trim()}));
      if(seq!==state.request)return;
      state.page=data.page;$('strategy-current-title').textContent=state.mechanism||'全部策略';
      $('strategy-current-count').textContent=data.total+' 张策略 · 不随分析模板复制';
      const list=$('strategy-card-list');list.replaceChildren();
      for(const card of data.items){const box=el('article',null,'strategy-card'),head=el('div',null,'strategy-card-header');
        head.append(el('h3',card.name),UI.pill(card.strategy_type,'blue'),UI.pill(statuses[card.status]||card.status));
        box.append(head,el('p',card.principle),el('p',card.content_types.join('、')+(card.general?' · 已允许跨类型复用':''),'muted'),
          el('p',card.steps.map(step=>step.node).join(' → ')),el('small',card.sources.length+' 篇来源 · V'+card.version));
        const actions=el('div',null,'strategy-card-actions');actions.append(UI.action('查看',()=>detail(card.strategy_id)),
          UI.action('编辑',async()=>edit(await UI.request(endpoint+'/'+card.strategy_id))),
          UI.action(card.status==='active'?'禁用':'启用',()=>changeStatus(card.strategy_id,card.status==='active'?'disabled':'active')));
        box.append(actions);list.append(box);
      }
      if(!data.items.length)list.append(el('div','当前没有策略。可选择已分析的知识卡归纳方法。','empty'));
      const pager=$('strategy-pagination');pager.replaceChildren();const prev=el('button','上一页'),next=el('button','下一页');prev.disabled=data.page===1;next.disabled=data.page===data.total_pages;
      prev.onclick=()=>{state.page--;load();};next.onclick=()=>{state.page++;load();};pager.append(prev,el('span',data.page+' / '+data.total_pages+' 页 · 共 '+data.total+' 张'),next);
    }catch(error){UI.toast(error.message,true);}
  }
  async function changeStatus(id,status){try{await UI.request(endpoint+'/'+id+'/status',{method:'POST',body:{status}});load();}catch(error){UI.toast(error.message,true);}}
  function fieldName(key){return state.catalog.fields.find(field=>field.key===key)?.name||key;}
  async function detail(id){try{showCard(await UI.request(endpoint+'/'+id));}catch(error){UI.toast(error.message,true);}}
  function showCard(card){
    const root=el('div',null,'common-picker');let category=0,page=1;
    const sections=[['方法与目标',()=>[
      ['策略类型',card.strategy_type],['内容目标',card.goals.join('、')],['适用内容类型',card.content_types.join('、')],
      ['策略原理',card.principle],['开头策略',card.opening||'不限'],['结尾策略',card.ending||'不限'],['反差手法',card.contrast||'无指定'],
      ['通用范围',card.general?'允许跨类型复用':'仅用于标记的内容类型']]],
      ['适用条件',()=>[
        ...Object.entries(card.conditions).map(([key,value])=>['优先 · '+fieldName(key),value.join('、')]),
        ...Object.entries(card.required_conditions).map(([key,value])=>['必须 · '+fieldName(key),value.join('、')]),
        ['必要素材',card.necessary_materials.map(key=>state.catalog.materials[key]||key).join('、')||'无额外条件']]],
      ['有序步骤',()=>card.steps.map((step,index)=>[(index+1)+'. '+step.node+' · '+step.function,step.goal+'\n'+step.instruction,step.evidence])],
      ['来源依据',()=>card.sources.map(source=>[source.title,source.template_id,source])],
      ['版本记录',()=>card.versions?.map(version=>['V'+version.version,UI.formatDate(version.created_at),version])||[]]];
    function render(){
      const nav=el('nav'),content=el('section',null,'common-picker-content');sections.forEach(([name],index)=>{const b=el('button',name,index===category?'selected':'');b.onclick=()=>{category=index;page=1;render();};nav.append(b);});
      const rows=sections[category][1](),pages=Math.max(1,Math.ceil(rows.length/4));
      for(const [title,text,extra] of rows.slice((page-1)*4,page*4)){const box=el('article',null,'common-trace');box.append(el('h3',title),el('p',category===3?'可查看原文与结构化分析':text,'template-source-text'));
        if(category===2)for(const proof of extra)box.append(el('blockquote',proof.quote,'common-evidence'));
        if(category===3)box.append(UI.action('查看分析',async()=>{
          try{const response=await fetch('/api/analyses/'+extra.analysis_id+'?include_history=1',{headers:{'X-Analysis-Template':extra.template_id}});const data=await response.json();if(!response.ok)throw new Error(data.error);UI.openAnalysisResult(data,extra.title,{back:()=>showCard(card)});}catch(error){UI.toast(error.message,true);}
        }));
        if(category===4)box.append(UI.action('查看该版本',()=>showCard({...extra.card,name:card.name+' · V'+extra.version,strategy_id:card.strategy_id,versions:[]})));
        content.append(box);
      }
      if(!rows.length)content.append(el('p','暂无内容'));
      const pager=el('div',null,'template-version-pager'),prev=el('button','上一页'),next=el('button','下一页');prev.disabled=page===1;next.disabled=page===pages;prev.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};pager.append(prev,el('span',page+' / '+pages+' 页'),next);content.append(pager);root.replaceChildren(nav,content);
    }
    render();UI.openDrawer(card.name,root,[{label:'编辑',onclick:()=>edit(card)},{label:'关闭',onclick:UI.closeDrawer}]);
  }
  function edit(original){
    const card=structuredClone(original);let tab=0;
    function choose(title,values,selected,apply,one=false){UI.commonPicker(title,values.map(value=>({value,category:'可选值'})),selected,result=>{apply(result);render();},{one,back:render});}
    function render(){
      const root=el('div',null,'common-picker'),nav=el('nav'),body=el('section',null,'common-picker-content');
      ['基本信息','匹配条件','有序步骤'].forEach((label,index)=>{const b=el('button',label,tab===index?'selected':'');b.onclick=()=>{tab=index;render();};nav.append(b);});
      const input=(label,value,set,type='text')=>{const field=UI.field(label,value,type);field.input.oninput=()=>set(field.input.value);body.append(field.wrap);};
      const pick=(label,values,selected,apply,one=false)=>{const b=el('button',label+'：'+(selected.join('、')||'未指定'),'common-field-button');b.onclick=()=>choose(label,values,selected,apply,one);body.append(b);};
      if(tab===0){
        input('策略名称',card.name,value=>card.name=value);pick('策略类型',state.catalog.mechanisms,[card.strategy_type],values=>card.strategy_type=values[0],true);
        pick('内容目标',state.catalog.fields.find(field=>field.key==='goal').values,card.goals,values=>card.goals=values);
        pick('适用内容类型',state.catalog.fields.find(field=>field.key==='content_type').values,card.content_types,values=>card.content_types=values);
        for(const [key,label] of [['opening','开头策略'],['ending','结尾策略'],['contrast','反差手法']]){
          const field=state.catalog.fields.find(field=>field.key===key);if(field)pick(label,field.values,card[key]?[card[key]]:[],values=>card[key]=values[0]||null,true);
        }
        input('策略原理',card.principle,value=>card.principle=value,'textarea');
        const general=el('label'),checkbox=el('input');checkbox.type='checkbox';checkbox.checked=card.general;checkbox.onchange=()=>card.general=checkbox.checked;
        general.append(checkbox,el('span','允许跨内容类型复用（仍检查必要素材和明确条件）'));body.append(general);
      }else if(tab===1){
        const materialButton=el('button','必要素材：'+(card.necessary_materials.map(key=>state.catalog.materials[key]).join('、')||'无额外条件'),'common-field-button');
        materialButton.onclick=()=>UI.commonPicker('必要素材',Object.entries(state.catalog.materials).map(([value,label])=>({value,label,category:'事实素材'})),card.necessary_materials,values=>{card.necessary_materials=values;render();},{back:render});body.append(materialButton);
        for(const [kind,label] of [['conditions','优先适用'],['required_conditions','必须满足']]){
          body.append(el('h3',label));
          for(const [key,values] of Object.entries(card[kind])){const field=state.catalog.fields.find(field=>field.key===key);if(field)pick(field.name,field.values,values,result=>{if(result.length)card[kind][key]=result;else delete card[kind][key];});}
          const add=el('button','添加'+label+'条件');add.onclick=()=>{
            const fields=state.catalog.fields.filter(field=>field.uses.includes('recall'));
            choose('选择条件字段',fields.map(field=>field.name),[],names=>{const field=fields.find(field=>field.name===names[0]);if(field)choose(field.name,field.values,card[kind][field.key]||[],values=>{card[kind][field.key]=values;});},true);
          };body.append(add);
        }
      }else{
        card.steps.forEach((step,index)=>{const box=el('article',null,'common-trace'),node=UI.select('第 '+(index+1)+' 步',state.catalog.nodes.map(value=>[value,value]),step.node);node.input.onchange=()=>step.node=node.input.value;box.append(node.wrap);
          for(const [key,label] of [['function','表达功能'],['goal','步骤目标'],['instruction','具体怎么写']]){const field=UI.field(label,step[key],key==='instruction'?'textarea':'text');field.input.oninput=()=>step[key]=field.input.value;box.append(field.wrap);}
          for(const proof of step.evidence)box.append(el('blockquote',proof.quote,'common-evidence'));
          const actions=el('div'),up=el('button','上移'),down=el('button','下移');up.disabled=index===0;down.disabled=index===card.steps.length-1;
          up.onclick=()=>{[card.steps[index-1],card.steps[index]]=[card.steps[index],card.steps[index-1]];render();};down.onclick=()=>{[card.steps[index],card.steps[index+1]]=[card.steps[index+1],card.steps[index]];render();};actions.append(up,down);box.append(actions);body.append(box);
        });
      }
      root.append(nav,body);UI.openDrawer('编辑策略 · '+card.name,root,[{label:'取消',onclick:()=>showCard(original)},{label:'保存',primary:true,onclick:async()=>{
        try{await UI.request(endpoint+'/'+card.strategy_id,{method:'PUT',body:card});UI.closeDrawer();await load();UI.toast('策略已保存');}catch(error){UI.toast(error.message,true);}
      }}]);
    }
    render();
  }
  async function initialize(){
    try{const data=await UI.request('/api/manage/strategy-knowledge');if(!data.items.length){UI.toast('请先完成文案分析。',true);return;}
      UI.commonPicker('选择归纳来源',data.items.map(row=>({value:row.source_id,label:row.title,category:row.content_types.join('、')})),data.items.map(row=>row.source_id),async ids=>{
        try{await UI.request(endpoint+'/initialize',{method:'POST',body:{source_ids:ids}});UI.toast('策略归纳已提交，可在策略任务查看结果。');openTasks();}catch(error){UI.toast(error.message,true);}
      });
    }catch(error){UI.toast(error.message,true);}
  }
  async function openTasks(){
    try{const data=await UI.request('/api/manage/strategy-tasks'),body=el('div');for(const task of data.items){const row=el('article',null,'common-trace');row.append(UI.pill(UI.statusLabel(task.status),UI.statusTone(task.status)),el('p',UI.formatDate(task.created_at)),el('p',task.error|| (task.result?'已保存 '+task.result.strategy_ids.length+' 张策略':'正在归纳来源与执行步骤')));body.append(row);}if(!data.items.length)body.append(el('p','暂无任务'));
      UI.openDrawer('共用策略任务',body,[{label:'刷新',onclick:()=>{openTasks();load();}},{label:'关闭',onclick:()=>{UI.closeDrawer();load();}}]);
    }catch(error){UI.toast(error.message,true);}
  }
  async function init(){
    state.catalog=await UI.request('/api/manage/strategy-taxonomy');
    const nav=$('strategy-category-nav');
    for(const mechanism of ['',...state.catalog.mechanisms]){const b=el('button',mechanism||'全部策略','strategy-category-button');b.onclick=()=>{state.mechanism=mechanism;state.page=1;nav.querySelectorAll('button').forEach(node=>node.classList.toggle('selected',node===b));load();};nav.append(b);}
    $('strategy-category').replaceChildren(new Option('全部内容类型',''),...state.catalog.fields.find(field=>field.key==='content_type').values.map(value=>new Option(value,value)));
    for(const id of ['strategy-status','strategy-category'])$(id).onchange=()=>{state.page=1;load();};
    $('strategy-query').onclick=()=>{state.page=1;load();};$('strategy-refresh').onclick=load;
    $('strategy-reset').onclick=()=>{state.page=1;state.mechanism='';$('strategy-status').value='';$('strategy-category').value='';$('strategy-keyword').value='';load();};
    $('strategy-initialize').onclick=initialize;$('strategy-tasks').onclick=openTasks;
    $('strategy-rebuild').onclick=()=>location.href='/analyses';
    await load();
  }
  init().catch(error=>UI.toast(error.message,true));
})();
