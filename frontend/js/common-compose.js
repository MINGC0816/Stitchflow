/* [DEPRECATED / 已废弃] 旧共享表单，保留通用枚举选择器和准备方法。
 * 当前表单由 audience-compose.js 覆盖，不再显示策略预览或旧商品字段。
 */
(() => {
  const el=UI.el, single=new Set(['content_type','actual_customer','opening','ending']);
  UI.commonPicker=function(title,choices,selected,done,{one=false,back,primaryValues=null}={}){
    const root=el('div',null,'common-picker');let category='',page=1,query='',expanded=false;const picked=new Set(selected);
    function render(){
      const nav=el('nav'),content=el('section',null,'common-picker-content'),search=el('input');
      search.type='search';search.placeholder='搜索选项';search.setAttribute('aria-label','搜索选项');search.value=query;
      search.onchange=()=>{query=search.value;page=1;render();};content.append(search);
      const pool=primaryValues&&!expanded&&!query?choices.filter(c=>primaryValues.includes(c.value)||picked.has(c.value)):choices;
      const categories=['',...new Set(pool.map(choice=>choice.category||'其他'))];
      categories.forEach(name=>{const b=el('button',name||'全部分类',category===name?'selected':'');b.onclick=()=>{category=name;page=1;render();};nav.append(b);});
      if(primaryValues){const more=el('button',expanded?'收起补充条件':'更多条件（'+choices.filter(c=>!primaryValues.includes(c.value)).length+'项）');more.type='button';more.onclick=()=>{expanded=!expanded;category='';page=1;render();};nav.append(more);}
      const filtered=pool.filter(choice=>(!category||(choice.category||'其他')===category)&&(!query||(choice.label||choice.value).includes(query)));
      const pages=Math.max(1,Math.ceil(filtered.length/10));page=Math.min(page,pages);
      const options=el('div',null,'common-picker-options');
      filtered.slice((page-1)*10,page*10).forEach(choice=>{const label=el('label',null,'common-option'),input=el('input');input.type=one?'radio':'checkbox';input.name='common-choice';input.checked=picked.has(choice.value);
        input.onchange=()=>{if(one)picked.clear();if(input.checked)picked.add(choice.value);else picked.delete(choice.value);render();};label.append(input,el('span',choice.label||choice.value));if(Number.isInteger(choice.indexed_case_count))label.append(el('small','当前索引 '+choice.indexed_case_count+' 篇'));options.append(label);});
      content.append(options);
      const pager=el('div',null,'template-version-pager'),previous=el('button','上一页'),next=el('button','下一页');previous.disabled=page===1;next.disabled=page===pages;
      previous.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};pager.append(previous,el('span',page+' / '+pages+' 页 · '+filtered.length+' 项'),next);content.append(pager);
      root.replaceChildren(nav,content);
    }
    render();UI.openDrawer(title,root,[{label:back?'返回':'取消',onclick:back||UI.closeDrawer},{label:'清空',onclick:()=>{picked.clear();render();}},
      {label:'确定',primary:true,onclick:()=>{UI.closeDrawer();done([...picked]);}}]);
  };
  let options=null;
  UI.commonFields={
    prepare(data){
      options=data;
      const hide=['product-category','category-suggestions','product-facts','fact-suggestions','selling-points','selling-suggestions','target-audience','wearing-scene','clothing-style','styling-experience','styling-suggestions','focus-summary','language-expression','video-form','opening-hook'];
      hide.forEach(id=>{const node=document.getElementById(id);if(node)node.style.display='none';});
      document.getElementById('stage-brief').classList.remove('narrative-brief');
      document.getElementById('brief-product-title').textContent='创作想法';
      document.querySelector('label[for="product-description"]').textContent='想法或参考资料（选填）';
      document.getElementById('product-description').placeholder='可填写想法、参考内容或要求；也可以只选创作方向，故事、人物和细节由 AI 构思。';
      document.getElementById('infer-product').textContent='解析需求与策略预览';
      const direction=document.getElementById('brief-direction'),output=document.getElementById('brief-output');
      if(!document.getElementById('common-directions')){const root=el('div',null,'common-fields');root.id='common-directions';direction.append(root);}
      if(!document.getElementById('common-format')){const root=el('div',null,'common-fields');root.id='common-format';output.insertBefore(root,output.querySelector('label[for="extra-requirements"]'));}
    },
    render(config,data,change){
      options=data;config.directions ||= {};
      const direction=document.getElementById('common-directions'),format=document.getElementById('common-format');direction.replaceChildren();format.replaceChildren();
      const available=data.fields.filter(field=>field.uses.includes('creation'));
      const visible=available.filter(field=>data.pinned.includes(field.key)||config.directions[field.key]?.length);
      function pick(field){UI.commonPicker(field.name,field.choices,config.directions[field.key]||[],values=>{
        if(values.length)config.directions[field.key]=values;else delete config.directions[field.key];
        config.content_type=config.directions.content_type?.[0]||null;
        UI.commonFields.render(config,data,change);change();},{one:single.has(field.key)});}
      for(const field of visible){const wrap=el('div'),b=el('button',null,'common-field-button');b.type='button';b.setAttribute('aria-label',field.name);
        b.dataset.fieldKey=field.key;
        const values=config.directions[field.key]||[];b.append(el('strong',field.name),el('span',values.length?values.join('、'):'未指定'));b.onclick=()=>pick(field);wrap.append(b);
        (field.role==='format'?format:direction).append(wrap);}
      const more=el('button','选择其他创作条件','text-button');more.type='button';more.onclick=()=>{
        UI.commonPicker('选择创作字段',available.map(field=>({value:field.key,label:field.name,category:field.role==='format'?'成稿要求':field.role==='fact'?'素材相关方向':'表达方向'})),[],names=>{
          const field=available.find(field=>field.key===names[0]);if(field)pick(field);
        },{one:true});};direction.append(more);
    },
    async preview(config){
      const data=await UI.request('/api/creative/config/preview',{method:'POST',body:{config}});
      const root=el('div'),normalized=data.normalized;
      for(const old of document.querySelectorAll('.common-field-conflict'))old.remove();
      for(const button of document.querySelectorAll('[data-field-key]'))button.removeAttribute('aria-invalid');
      for(const id of ['product-description','extra-requirements'])document.getElementById(id)?.removeAttribute('aria-invalid');
      for(const conflict of normalized.conflicts){
        const button=[...document.querySelectorAll('[data-field-key]')].find(node=>node.dataset.fieldKey===conflict.field)
          ||document.getElementById({product_description:'product-description',extra_requirements:'extra-requirements'}[conflict.field]);
        if(button){button.setAttribute('aria-invalid','true');const note=el('p',conflict.message+(conflict.suggestion?'。'+conflict.suggestion:''),'brief-warning common-field-conflict');note.setAttribute('role','alert');button.after(note);}
      }
      root.append(el('h3','已提供的参考信息'));
      for(const fact of normalized.facts){const block=el('article',null,'common-trace');block.append(el('strong',fact.text),el('blockquote',fact.evidence,'common-evidence'));root.append(block);}
      if (!normalized.facts.length) {
        const message = data.retrieval.writing_references?.length
          ? '本次未填写故事素材，创作会借鉴素材库中的写法。'
          : '本次未填写素材，AI 将按创作方向构思完整内容。';
        root.append(el('p', message));
      }
      root.append(el('h3','创作方向'));
      if (!normalized.request.content_type && !normalized.signals.content_type?.length && data.retrieval.content_type) {
        root.append(el('p', '内容类型 · ' + data.retrieval.content_type + '（自动选择）'));
      }
      const fields=new Map((options?.fields||[]).map(field=>[field.key,field.name]));
      for(const [key,values] of Object.entries({...normalized.signals,...normalized.request.directions}))root.append(el('p',(fields.get(key)||key)+'：'+values.join('、')));
      for(const conflict of normalized.conflicts)root.append(el('p',conflict.message,'brief-warning'));
      root.append(el('h3','策略推荐'),el('p',data.retrieval.explanation));
      const b=el('button','查看候选、排除原因和案例');b.onclick=()=>UI.commonFields.showRetrieval(data.retrieval);root.append(b);
      UI.openDrawer('需求解析与召回预览',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    },
    showWritingReferences(plan) {
      const root = el('div', null, 'compose-dialog');
      const checks = new Map((plan.reference_checks || []).map(item => [item.reference_id, item.draft_quote]));
      for (const reference of plan.writing_references) {
        const block = el('article', null, 'common-trace');
        block.append(el('strong', reference.title), el('blockquote', reference.quote, 'common-evidence'),
          el('h3', '原文写法'), el('p', reference.technique),
          el('h3', '本篇用法'), el('p', reference.application));
        if (checks.has(reference.reference_id)) {
          block.append(el('h3', '初始成稿片段'), el('blockquote', checks.get(reference.reference_id), 'common-evidence'));
        }
        root.append(block);
      }
      if (plan.style_reference) {
        const original = el('details', null, 'common-trace');
        original.append(el('summary', '查看整篇口吻参考'),
          el('p', plan.style_reference.title),
          el('blockquote', plan.style_reference.content, 'common-evidence'));
        root.append(original);
      }
      UI.openDrawer('本篇参考原文', root, [{label:'关闭', onclick:UI.closeDrawer}]);
    },
    showRetrieval(data){
      const root=el('div',null,'common-picker');let selected=true,page=1;
      function render(){
        const nav=el('nav'),content=el('section',null,'common-picker-content');
        for(const [value,label] of [[true,'可执行候选'],[false,'已排除候选']]){const b=el('button',label,selected===value?'selected':'');b.onclick=()=>{selected=value;page=1;render();};nav.append(b);}
        content.append(el('p',data.explanation));const rows=(data.trace||[]).filter(row=>row.eligible===selected),pages=Math.max(1,Math.ceil(rows.length/4));
        for(const row of rows.slice((page-1)*4,page*4)){const block=el('article',null,'common-trace');block.append(el('strong',row.name+(row.selected?' · 已推荐':'')));
          for(const reason of row.reasons)block.append(el('p',reason));
          for(const match of row.matches)block.append(el('p','匹配 '+match.values.join('、')+'（'+match.source+'）'));
          if(!row.reasons.length&&!row.matches.length)block.append(el('p','适用范围符合；没有额外偏好命中'));content.append(block);}
        if(!rows.length)content.append(el('p','暂无候选'));
        const pager=el('div',null,'template-version-pager'),prev=el('button','上一页'),next=el('button','下一页');prev.disabled=page===1;next.disabled=page===pages;prev.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};pager.append(prev,el('span',page+' / '+pages+' 页'),next);content.append(pager);
        if(data.cases?.length){content.append(el('h3','支撑案例'));for(const row of data.cases){const block=el('article',null,'common-trace');block.append(el('strong',row.title),el('p',row.template_name),el('p',row.content,'common-evidence'));content.append(block);}}
        root.replaceChildren(nav,content);
      }
      render();UI.openDrawer('策略匹配与参考依据',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    }
  };
})();
