/* Single analysis schema. Historical multi-template UI remains in analysis-templates.js. */
(() => {
  UI.templateId='a0d1e2f30415263748596a7b8c9d0e1f';
  const originalNav=UI.setNav;
  UI.setNav=function(active,title){
    originalNav(active,title);
    for(const id of ['analysis-relations','analysis-content-functions']){
      const node=document.getElementById(id);if(node)node.hidden=true;
    }
  };
  const originalCard=UI.openAnalysisResult;
  UI.openAnalysisResult=function(data,title,options={}){
    if(data?.analysis_mode!=='audience')return originalCard(data,title,options);
    const result=data.result,root=UI.el('div',null,'compose-dialog');
    for(const person of result.audience_profiles||[]){
      const card=UI.el('article',null,'common-trace');
      card.append(UI.el('h3',person.roles.join('、')));
      const names=Object.fromEntries((data.field_groups||[]).flatMap(g=>g.dimensions.map(d=>[d.semantic_key||d.id,d.name])));
      for(const [key,value] of Object.entries(person.fields)){
        if(value==null||Array.isArray(value)&&!value.length)continue;
        card.append(UI.el('p',(names[key]||key)+'：'+(Array.isArray(value)?value.join('、'):value)));
      }
      card.append(UI.el('blockquote',person.evidence,'common-evidence'));root.append(card);
    }
    for(const group of data.field_groups||[]){
      const block=UI.el('details',null,'common-trace');block.append(UI.el('summary',group.name));
      for(const dim of group.dimensions){
        const value=result.managed_fields[group.key]?.[dim.name];
        block.append(UI.el('strong',dim.name),UI.el('p',Array.isArray(value)?value.join('、')||'未提及':value??'未提及',dim.source==='content'?'common-evidence':''));
      }root.append(block);
    }
    const sequence=UI.el('details',null,'common-trace');sequence.append(UI.el('summary','原文行文顺序'));
    for(const part of result.content_sequence||[])sequence.append(UI.el('h3',part.order+' · '+part.function),UI.el('blockquote',part.original_text,'common-evidence'));
    root.append(sequence);
    if(result.classification_gaps?.length){
      const gaps=UI.el('details',null,'common-trace');gaps.append(UI.el('summary','待归类信息 · 不参与枚举匹配'));
      for(const gap of result.classification_gaps)gaps.append(UI.el('blockquote',gap.quote),UI.el('p',gap.note));root.append(gaps);
    }
    return UI.openDrawer(title||data.title||'原文案例',root,[...(options.back?[{label:'返回',onclick:options.back}]:[]),{label:'关闭',onclick:UI.closeDrawer},
      ...(data.video_id?[{label:'参考这篇创作',primary:true,onclick:()=>location.href='/write?video='+encodeURIComponent(data.video_id)}]:[])]);
  };
  const showHistorical=UI.openAnalysisResult;
  UI.openAnalysisResult=async function(data,title,settings={}){
    if(data?.analysis_mode!=='audience')return showHistorical(data,title,settings);
    try{
      const [dictionary,found]=await Promise.all([UI.request('/api/creative/options'),UI.request('/api/manage/cases?analysis_id='+encodeURIComponent(data.analysis_id))]);
      if(!(dictionary.compact_schema||dictionary.material_schema)||!found.items.length)return showHistorical(data,title,settings);
      const row=found.items[0],root=UI.el('div',null,'compose-dialog');
      if(row.import_metadata){
        const imported=row.import_metadata,block=UI.el('section',null,'common-trace');
        block.append(UI.el('h3','审核表导入 · '+imported.card_id),UI.el('p','来源文件：'+imported.source_file),
          UI.el('strong','原表人物需求归属'),UI.el('p',imported.ownership));
        if(imported.person_need_quote)block.append(UI.el('strong','人物与需求原句'),UI.el('blockquote',imported.person_need_quote,'common-evidence'));
        if(imported.notes)block.append(UI.el('p','备注：'+imported.notes));
        if(imported.similarity_group)block.append(UI.el('p','相似素材组：'+imported.similarity_group));
        root.append(block);
      }
      const groups=dictionary.field_groups||[...new Map(dictionary.fields.map(f=>[f.group_key,{key:f.group_key,name:f.group}])).values()];
      for(const group of groups){
        const fields=dictionary.fields.filter(f=>f.group_key===group.key&&f.uses.includes('analysis'));
        if(!fields.length)continue;
        const block=UI.el('section',null,'common-trace');block.append(UI.el('h3',group.name));
        for(const field of fields){
          block.append(UI.el('strong',field.name),UI.el('p',row.signals[field.key]?.join('、')||'原文未明确'));
          const prefix='managed_fields.'+group.key+'.'+field.name;
          for(const evidence of row.field_evidence||[]){
            if(!evidence.field_path?.startsWith(prefix+'.'))continue;
            block.append(UI.el('p',evidence.field_path.slice(prefix.length+1)),UI.el('blockquote',evidence.evidence,'common-evidence'));
          }
        }
        root.append(block);
      }
      for(const person of row.audience_profiles){
        const block=UI.el('details',null,'common-trace');block.open=true;block.append(UI.el('summary','人物需求归属 · '+person.person_id+' · '+person.roles.join('、')));
        for(const [key,value] of Object.entries(person.fields))if(value?.length)block.append(UI.el('p',(dictionary.fields.find(f=>f.key===key)?.name||key)+'：'+(Array.isArray(value)?value.join('、'):value)));
        block.append(UI.el('strong','人物与需求原句'),UI.el('blockquote',person.evidence,'common-evidence'));root.append(block);
      }
      if(row.expression_spans?.length){
        const spans=UI.el('section',null,'common-trace');spans.append(UI.el('h3','可借鉴表达片段'));
        for(const quote of row.expression_spans)spans.append(UI.el('blockquote',quote,'common-evidence'));
        root.append(spans);
      }
      const original=UI.el('details',null,'common-trace');original.append(UI.el('summary','完整原文'),UI.el('blockquote',row.content,'common-evidence'));root.append(original);
      for(const person of row.recommended_audience||[])root.append(UI.el('p','原文明确推荐对象（不等于实际顾客）：'+Object.values(person.fields).flat().join('、')),UI.el('blockquote',person.evidence,'common-evidence'));
      if(row.projection_evidence?.length){const block=UI.el('details',null,'common-trace');block.append(UI.el('summary','选衣处境的原句依据'));for(const e of row.projection_evidence)block.append(UI.el('strong',e.value),UI.el('blockquote',e.quote));root.append(block);}
      const sequence=UI.el('details',null,'common-trace');sequence.append(UI.el('summary','原文行文顺序'));for(const part of row.sequence)sequence.append(UI.el('h3',part.order+' · '+part.function),UI.el('blockquote',part.original_text,'common-evidence'));root.append(sequence);
      return UI.openDrawer(title||data.title||'原文案例',root,[{label:'原始分析记录',onclick:()=>showHistorical(data,title,settings)},{label:'关闭',onclick:UI.closeDrawer},...(data.video_id?[{label:'参考这篇创作',primary:true,onclick:()=>location.href='/write?video='+encodeURIComponent(data.video_id)}]:[])]);
    }catch(error){UI.toast('当前字段展示加载失败，展示原始分析。',true);return showHistorical(data,title,settings);}
  };
})();
