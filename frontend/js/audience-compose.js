/* Audience-first form. Reuses the existing controlled enum picker and session lifecycle. */
(() => {
  const el=UI.el;
  const previous=UI.commonFields;
  let options;
  const refCache=new Map();
  const learningAccounts=new Set();
  let lastPresetKey=null;
  UI.commonFields={
    prepare(data){
      previous.prepare(data);options=data;
      document.getElementById('config-form').classList.add('audience-first');
      document.getElementById('brief-direction-title').textContent='创作条件';
      document.getElementById('brief-product-title').textContent='创作需求';
      document.getElementById('brief-output-title').textContent='输出设置';
      document.querySelector('label[for="product-description"]').textContent='创作需求';
      document.getElementById('product-description').placeholder='写下这次想表达的内容…';
      document.getElementById('product-description').removeAttribute('maxlength');
      document.querySelector('label[for="extra-requirements"]').hidden=true;
      document.getElementById('infer-product').textContent='预览参考原文';
      const fields=document.getElementById('config-fields');
      fields.insertBefore(document.getElementById('brief-product'),document.getElementById('brief-direction'));
      let focus=document.getElementById('brief-focus');
      if(!focus){focus=el('section',null,'brief-panel');focus.id='brief-focus';focus.append(el('h2','表达重点'),el('div'));focus.lastElementChild.id='audience-focus-fields';}
      fields.insertBefore(focus,document.getElementById('brief-output'));
      if(!document.getElementById('reference-source-card')){const refBox=el('div',null,'reference-source-card');refBox.id='reference-source-card';refBox.hidden=true;document.getElementById('brief-product').insertBefore(refBox,document.querySelector('#brief-product .brief-materials'));}
      if(!document.getElementById('audience-story-fields')){const root=el('div');root.id='audience-story-fields';document.getElementById('brief-product').insertBefore(root,document.querySelector('#brief-product .brief-materials'));}
      if(!document.getElementById('brief-story-row')){
        const row=el('div',null,'brief-story-row');row.id='brief-story-row';
        const story=document.getElementById('audience-story-fields');story.before(row);
        row.append(story,document.querySelector('label[for="duration"]'));
      }
      let advPanel=document.getElementById('store-advantages-panel');
      if(!advPanel){
        advPanel=el('div',null,'store-advantages-panel');advPanel.id='store-advantages-panel';
        const head=el('div',null,'store-advantages-head');
        const titleWrap=el('div',null,'store-advantages-title-wrap');
        const lbl=el('label','门店硬核卖点 / 对比参数');lbl.htmlFor='store-advantages-input';
        const tag=el('span','自动注入创作','store-advantages-badge');
        titleWrap.append(lbl,tag);
        const resetBtn=el('button','恢复默认','text-button');resetBtn.type='button';resetBtn.id='store-advantages-reset';
        head.append(titleWrap,resetBtn);
        const area=document.createElement('textarea');
        area.id='store-advantages-input';area.className='store-advantages-input';
        area.rows=4;
        area.placeholder='填写门店单件价位、对比商场/网购优势、省时效率与口碑量化指标，文案工厂时将自动融入（留空则不注入）…';
        const hint=el('p','生成与二创时自动按这里的真实价位与对比指标落笔，避免空泛套话或照搬高价；可随时按活动或门店调整。','store-advantages-hint');
        advPanel.append(head,area,hint);
        document.getElementById('brief-product').append(advPanel);
      }
      let supplements=document.getElementById('brief-supplements');
      if(!supplements){supplements=el('details',null,'studio-brief-supplements');supplements.id='brief-supplements';supplements.append(el('summary','更多条件'));document.getElementById('brief-product').append(supplements);}
      supplements.append(document.getElementById('brief-story-row'));


    },
    render(config,data,change){
      options=data;config.directions||={};
      const root=document.getElementById('common-directions'),format=document.getElementById('common-format');
      const extraRoot=document.getElementById('audience-story-fields'),focusRoot=document.getElementById('audience-focus-fields');
      const duration=document.querySelector('label[for="duration"]');
      // Keep the original input alive when rebuilding the optional field cards.
      document.getElementById('brief-story-row').append(duration);
      const opened=Object.fromEntries([...extraRoot.querySelectorAll('details[data-section]')].map(d=>[d.dataset.section,d.open]));
      const advancedOpen=format.querySelector('details')?.open;
      const selectable=data.fields.filter(f=>f.uses.includes('creation')&&['single','multi'].includes(f.type));
      const map=new Map(selectable.map(f=>[f.key,f]));
      if(data.compact_schema||data.material_schema){
        if(config.primary_audience){const p=config.primary_audience;config.directions[p.field]=[...new Set([...(config.directions[p.field]||[]),p.value])];config.primary_audience=null;}
        const migrated={},retained=[];
        for(const [key,values] of Object.entries(config.directions))for(const value of values){
          const matches=map.get(key)?.values.includes(value)?[{field:key,value}]:data.legacy_choices?.[key]?.[value];
          if(matches?.length){for(const m of matches){migrated[m.field]||=[];if(!migrated[m.field].includes(m.value))migrated[m.field].push(m.value);}}
          else if(Array.isArray(matches)){retained.push((data.legacy_fields?.[key]?.name||map.get(key)?.name||key)+'：'+value);}
          else if(data.legacy_fields?.[key])retained.push(data.legacy_fields[key].name+'：'+value);
          else{migrated[key]||=[];migrated[key].push(map.get(key)?.aliases?.[value]||value);}
        }
        config.directions=migrated;
        if(retained.length){config.extra_requirements=[config.extra_requirements,'历史会话保留要求：'+retained.join('；')].filter(Boolean).join('\n');document.getElementById('extra-requirements').value=config.extra_requirements;}
      }
      for(const [key,values] of Object.entries(config.directions)){
        const field=map.get(key);if(field)config.directions[key]=[...new Set(values.map(v=>field.values.includes(v)?v:field.aliases?.[v]||v).filter(v=>!field.empty_values?.includes(v)&&!['未明确','其他/未明确'].includes(v)))];
      }
      // Migrate the former one-tag anchor into the composite profile once.
      if(config.primary_audience){
        const {field:key,value:oldValue}=config.primary_audience,field=map.get(key);
        const value=field?.aliases?.[oldValue]||oldValue;
        if(!config.directions[key]?.length)config.directions[key]=[value];
        else if(field?.type==='multi')config.directions[key]=[...new Set([value,...config.directions[key]])];
        config.primary_audience=null;
      }
      const type=map.get('content_type');
      if(type)config.content_type=type.aliases?.[config.content_type]||config.content_type||config.directions.content_type?.[0]||null;
      root.replaceChildren();format.replaceChildren();extraRoot.replaceChildren();focusRoot.replaceChildren();
      function changed(){UI.commonFields.render(config,data,change);change();}
      function fieldButton(field,parent,label){
        if(!field)return;
        const title=label||field.name.replace(/（创作选填）$/,'');
        const values=field.key==='content_type'?(config.content_type?[config.content_type]:[]):config.directions[field.key]||[];
        const b=el('button',null,'common-field-button');b.type='button';b.dataset.fieldKey=field.key;
        b.title=field.name;
        b.append(el('strong',title),el('span',values.length?values.join('、'):''));
        const available=field.choices.filter(c=>(!field.deprecated_enum_ids?.includes(c.id)||values.includes(c.value))&&(field.key!=='content_type'||c.value!=='无效素材')&&!field.empty_values?.includes(c.value)&&!['未明确','其他/未明确'].includes(c.value));
        b.onclick=()=>UI.commonPicker(title,available,values,next=>{
          if(field.key==='content_type'){
            config.content_type=next[0]||null;delete config.directions.content_type;
          }else if(next.length)config.directions[field.key]=next;else delete config.directions[field.key];
          changed();
        },{one:field.type==='single',primaryValues:field.default_values??null});
        parent.append(b);
      }
      const advInput=document.getElementById('store-advantages-input');
      const advReset=document.getElementById('store-advantages-reset');
      if(advInput){
        const fallbackAdv=data.default_store_advantages||'';
        if(config.store_advantages===undefined||config.store_advantages===null)config.store_advantages=fallbackAdv;
        if(document.activeElement!==advInput&&advInput.value!==config.store_advantages)advInput.value=config.store_advantages;
        advInput.oninput=()=>{
          config.store_advantages=advInput.value;
          change();
        };
        if(advReset){
          advReset.onclick=()=>{
            config.store_advantages=fallbackAdv;
            advInput.value=fallbackAdv;
            change();
          };
        }
      }
      function renderReferenceCard(){
        const box=document.getElementById('reference-source-card');
        if(!box)return;
        const sid=config.reference_source_id;
        if(!sid){box.hidden=true;box.replaceChildren();box.dataset.sourceId='';return;}
        box.hidden=false;
        box.dataset.sourceId=sid;
        const draw=(item,errorMsg)=>{
          if(box.dataset.sourceId!==sid)return;
          box.replaceChildren();
          const head=el('div',null,'reference-source-head');
          const meta=el('div',null,'reference-source-meta');
          meta.append(el('span','指定参考原文','reference-source-badge'));
          if(item?.author)meta.append(el('span',item.author,'reference-source-author'));
          const actions=el('div',null,'reference-source-actions');
          if(item){
            const view=el('button','查看全文','text-button');view.type='button';
            view.onclick=()=>UI.commonFields.showWritingReferences({style_reference:item,creative_angle:'按本次选择的人群与门店卖点二创'});
            actions.append(view);
          }
          const clear=el('button','取消指定','text-button');clear.type='button';
          clear.onclick=()=>{config.reference_source_id=null;changed();};
          actions.append(clear);
          head.append(meta,actions);
          box.append(head);
          if(item){
            const cleanTitle=(item.title||'').split('#')[0].trim();
            if(cleanTitle)box.append(el('div',cleanTitle,'reference-source-title'));
            if(item.content)box.append(el('div',item.content,'reference-source-content'));
          }else if(errorMsg){
            box.append(el('p',errorMsg,'reference-source-empty'));
          }else{
            box.append(el('p','正在加载参考原文内容…','reference-source-empty'));
          }
        };
        if(refCache.has(sid)){draw(refCache.get(sid));return;}
        draw(null);
        UI.request('/api/manage/cases?source_id='+encodeURIComponent(sid)).then(res=>{
          const item=res?.items?.[0]||null;
          if(item)refCache.set(sid,item);
          draw(item,item?null:'未找到该参考原文，可能已被移除，可点击“取消指定”。');
        }).catch(()=>{draw(null,'参考原文加载失败，可稍后刷新重试。');});
      }
      renderReferenceCard();
      function renderStylePreset(parent){
        const presets=data.style_presets||[];
        const accounts=data.benchmark_style_accounts||[];
        if(!presets.length&&!accounts.length)return;
        const defaultPreset=data.default_style_preset||(presets[0]?.key||'canshan_t12_fusion');
        const current=config.style_preset||defaultPreset;
        if(!config.style_preset)config.style_preset=current;
        if(current!=='account_custom')lastPresetKey=current;
        const isAccountMode=current==='account_custom';
        const selectedIds=Array.isArray(config.style_account_ids)?config.style_account_ids.filter(Boolean):[];

        const box=el('div',null,'style-preset-box');
        const head=el('div',null,'style-preset-head');
        const label=el('label','对标文案风格');
        if(!isAccountMode)label.htmlFor='style-preset-select';

        const modeTabs=el('div',null,'style-mode-tabs');
        const btnPreset=el('button','推荐预设','style-mode-btn'+(isAccountMode?'':' active'));
        btnPreset.type='button';
        const btnAccounts=el('button','自选对标账号','style-mode-btn'+(isAccountMode?' active':''));
        btnAccounts.type='button';
        btnPreset.onclick=()=>{
          if(!isAccountMode)return;
          config.style_preset=lastPresetKey||defaultPreset;
          config.style_account_ids=[];
          changed();
        };
        btnAccounts.onclick=()=>{
          if(isAccountMode)return;
          config.style_preset='account_custom';
          if(!Array.isArray(config.style_account_ids)||!config.style_account_ids.length){
            const first=accounts.find(a=>a.can_learn);
            config.style_account_ids=first?[first.account_id]:[];
          }
          changed();
        };
        modeTabs.append(btnPreset,btnAccounts);
        head.append(label,modeTabs);
        box.append(head);

        if(!isAccountMode){
          const select=el('select',null,'style-preset-select style-preset-select-full');
          select.id='style-preset-select';
          for(const item of presets){
            const opt=document.createElement('option');
            opt.value=item.key;opt.textContent=item.label;
            if(item.key===current)opt.selected=true;
            select.append(opt);
          }
          const active=presets.find(item=>item.key===current)||presets[0];
          const desc=el('p',active?.description||'','style-preset-desc');
          select.onchange=()=>{
            config.style_preset=select.value;
            config.style_account_ids=[];
            lastPresetKey=select.value;
            changed();
          };
          box.append(select,desc);
          parent.append(box);
          return;
        }

        // Custom benchmark account selection + style learning panel
        const selectedAccounts=selectedIds.map(id=>accounts.find(a=>a.account_id===id)).filter(Boolean);
        const toolbar=el('div',null,'style-acct-toolbar');
        const summaryText=!selectedAccounts.length
          ?'请选择 1 个账号学习其风格，或勾选 2～4 个账号融合'
          :selectedAccounts.length===1
            ?`当前学习单账号风格：${selectedAccounts[0].display_name}`
            :`已选 ${selectedAccounts.length} 个账号融合：${selectedAccounts.map(a=>a.display_name).join(' × ')}`;
        const summaryEl=el('span',summaryText,'style-acct-summary');
        const refreshBtn=el('button','刷新账号','text-button style-acct-refresh');
        refreshBtn.type='button';
        refreshBtn.onclick=async()=>{
          refreshBtn.disabled=true;
          refreshBtn.textContent='刷新中…';
          try{
            const res=await UI.request('/api/creative/style-accounts',{cache:'no-store'});
            if(Array.isArray(res?.items)){
              data.benchmark_style_accounts=res.items;
              if(options)options.benchmark_style_accounts=res.items;
            }
          }catch(err){
            UI.toast(err?.message||'刷新对标账号失败',true);
          }finally{
            UI.commonFields.render(config,data,change);
          }
        };
        toolbar.append(summaryEl,refreshBtn);
        box.append(toolbar);

        if(!accounts.length){
          box.append(el('p','暂无对标账号，请先在左侧「对标账号」添加并转写口播文案。','style-preset-desc'));
          parent.append(box);
          return;
        }

        const list=el('div',null,'style-acct-list');
        for(const acc of accounts){
          const checked=selectedIds.includes(acc.account_id);
          const busy=learningAccounts.has(acc.account_id);
          const row=el('div',null,'style-acct-item'+(checked?' selected':'')+(acc.can_learn?'':' disabled'));

          const left=el('label',null,'style-acct-main');
          const chk=document.createElement('input');
          chk.type='checkbox';
          chk.checked=checked;
          chk.disabled=!acc.can_learn;
          chk.onchange=()=>{
            const next=selectedIds.filter(id=>id!==acc.account_id);
            if(chk.checked){
              if(next.length>=4){
                chk.checked=false;
                UI.toast('最多同时融合 4 个对标账号风格');
                return;
              }
              next.push(acc.account_id);
            }
            config.style_preset='account_custom';
            config.style_account_ids=next;
            changed();
          };

          const info=el('div',null,'style-acct-info');
          const titleRow=el('div',null,'style-acct-title-row');
          titleRow.append(el('span',acc.display_name,'style-acct-name'));
          if(acc.platform_label)titleRow.append(el('span',acc.platform_label,'style-acct-chip'));
          titleRow.append(el('span',acc.transcript_count>0?`${acc.transcript_count}条口播`:'暂无口播','style-acct-count'));
          if(acc.learned&&acc.stale){
            titleRow.append(el('span','有新文案','style-acct-status stale'));
          }else if(acc.learned){
            titleRow.append(el('span','已学习','style-acct-status ready'));
          }else if(acc.can_learn){
            titleRow.append(el('span','待学习','style-acct-status pending'));
          }
          info.append(titleRow);
          if(acc.profile?.tagline){
            info.append(el('div',acc.profile.tagline,'style-acct-tagline'));
          }else if(acc.group_name){
            info.append(el('div',`分组：${acc.group_name} · ${acc.can_learn?'可点击右侧学习或生成时自动学习':'请先在口播文案中转写'}`,'style-acct-tagline muted'));
          }
          left.append(chk,info);
          row.append(left);

          if(acc.can_learn){
            const learnBtn=el('button',busy?'学习中…':(acc.learned?(acc.stale?'更新':'重学'):'学习'),'style-acct-learn-btn'+(acc.learned?' learned':''));
            learnBtn.type='button';
            learnBtn.disabled=busy;
            learnBtn.onclick=async(ev)=>{
              ev.preventDefault();ev.stopPropagation();
              if(learningAccounts.has(acc.account_id))return;
              learningAccounts.add(acc.account_id);
              UI.commonFields.render(config,data,change);
              try{
                const res=await UI.request('/api/creative/style-accounts/'+encodeURIComponent(acc.account_id)+'/learn',{method:'POST',body:{force:Boolean(acc.learned)}});
                if(res?.item){
                  const idx=(data.benchmark_style_accounts||[]).findIndex(x=>x.account_id===acc.account_id);
                  if(idx>=0)data.benchmark_style_accounts[idx]=res.item;
                  if(options&&Array.isArray(options.benchmark_style_accounts)){
                    const oi=options.benchmark_style_accounts.findIndex(x=>x.account_id===acc.account_id);
                    if(oi>=0)options.benchmark_style_accounts[oi]=res.item;
                  }
                  UI.toast(`已完成「${acc.display_name}」文案风格学习`);
                }
              }catch(err){
                UI.toast(err?.message||'风格学习失败，请稍后重试',true);
              }finally{
                learningAccounts.delete(acc.account_id);
                UI.commonFields.render(config,data,change);
              }
            };
            row.append(learnBtn);
          }
          list.append(row);
        }
        box.append(list);

        const learnedSelected=selectedAccounts.filter(a=>a.learned&&a.profile);
        const unlearnedSelected=selectedAccounts.filter(a=>!a.learned&&a.can_learn);
        if(unlearnedSelected.length){
          box.append(el('p',`提示：「${unlearnedSelected.map(a=>a.display_name).join('、')}」尚未提前学习，点击「生成文案」时系统会自动学习其口播风格；也可点击右侧「学习」提前查看风格特征。`,'style-preset-desc'));
        }
        if(learnedSelected.length){
          const det=document.createElement('details');
          det.className='style-learned-preview';
          det.append(el('summary',`查看已学风格特征（${learnedSelected.map(a=>a.display_name).join(' × ')}）`));
          const body=el('div',null,'style-learned-body');
          for(const acc of learnedSelected){
            const p=acc.profile;
            const block=el('div',null,'style-learned-card');
            block.append(el('div',`${acc.display_name} · ${p.tagline||''}`,'style-learned-title'));
            const items=[
              ['人设口吻',p.persona],
              ['开头钩子',(p.opening_hooks||[]).join('；')],
              ['叙事骨架',(p.structure_steps||[]).join(' → ')],
              ['句式节奏',p.rhythm_traits],
              ['收口方式',p.closing_style],
            ];
            for(const [k,v] of items){
              if(!v)continue;
              const line=el('div',null,'style-learned-row');
              line.append(el('b',k+'：'),document.createTextNode(v));
              block.append(line);
            }
            body.append(block);
          }
          det.append(body);
          box.append(det);
        }
        box.append(el('p','所有自选账号风格均自动保留门店通用红线（不写具体金额数字、分店名、账号原名、水洗词及具体款式画面）。','style-preset-desc style-preset-footnote'));
        parent.append(box);
      }
      if(data.material_schema){
        document.querySelector('#brief-focus h2').textContent='对标文案风格';
        renderStylePreset(focusRoot);
        const groups=data.field_groups||[...new Map(selectable.map(f=>[f.group_key,{key:f.group_key,name:f.group}])).values()];
        let extraSelectedCount=0;
        for(const group of groups){
          const fields=selectable.filter(f=>f.group_key===group.key);
          if(!fields.length)continue;
          const isContent=fields.some(f=>f.uses.includes('recall')&&(f.policy?.match_group||f.match_group)!=='expression');
          const isExpression=fields.every(f=>(f.policy?.match_group||f.match_group)==='expression');
          const parent=isContent?root:extraRoot;
          const section=el('section',null,'audience-condition-group');
          if(!isContent){
            const title=isExpression?(group.name||'文案表达细项'):group.name;
            if(title)section.append(el('h3',title,'audience-condition-title'));
            for(const field of fields){
              if(field.key==='content_type'){
                if(config.content_type)extraSelectedCount+=1;
              }else if((config.directions[field.key]||[]).length){
                extraSelectedCount+=config.directions[field.key].length;
              }
            }
          }
          const grid=el('div',null,'audience-profile-fields');
          for(const field of fields)fieldButton(field,grid);
          section.append(grid);parent.append(section);
        }
        const supSummary=document.querySelector('#brief-supplements > summary');
        if(supSummary){
          supSummary.textContent=extraSelectedCount>0?`更多条件 · 已选 ${extraSelectedCount} 项`:'更多条件（故事补充 / 服饰相关 / 文案表达）';
        }
        document.querySelector('#brief-product .brief-materials-head').prepend(duration);
        /* reference_source_id is now rendered visibly in #reference-source-card */
        return;
      }
      const people=selectable.filter(f=>data.person_fields.includes(f.key));
      const profile=el('div',null,'audience-profile-fields');
      for(const field of people)fieldButton(field,profile);
      if(data.compact_schema)for(const key of ['shopping_context','wearing_expectations'])fieldButton(map.get(key),profile);
      root.append(profile);
      const summary=people.flatMap(f=>config.directions[f.key]||[]);
      if(summary.length)root.append(el('p','本次人群：'+summary.join(' · '),'audience-profile-summary'));
      if(!people.length)root.append(el('p','当前没有启用的人群字段，AI 将按其他条件构思。'));
      const retired=Object.entries(config.directions).filter(([key,values])=>!map.has(key)||values.some(v=>!map.get(key).values.includes(v)));
      if(retired.length){
        const message=el('div',null,'brief-warning');message.append(el('p','此会话包含已停用的条件，请清理后重新选择。'));
        const clear=el('button','清理已停用条件','text-button');clear.type='button';clear.onclick=()=>{
          for(const [key,values] of retired){const f=map.get(key),kept=f?values.filter(v=>f.values.includes(v)):[];if(kept.length)config.directions[key]=kept;else delete config.directions[key];}changed();
        };message.append(clear);root.append(message);
      }
      renderStylePreset(focusRoot);
      fieldButton(map.get('focus'),focusRoot);
      if(data.compact_schema){document.querySelector('#brief-focus h2').textContent='文案表达';fieldButton(type,focusRoot);fieldButton(map.get('tone'),focusRoot);}
      const matchingGroup=f=>f.policy?.match_group||f.match_group;
      const remaining=selectable.filter(f=>!data.person_fields.includes(f.key)&&f.key!=='focus'&&matchingGroup(f)!=='expression'&&(!data.compact_schema||!['shopping_context','wearing_expectations','content_type'].includes(f.key)));
      for(const [section,title,fields] of [
        ['wearing','穿衣需求与场景',remaining.filter(f=>matchingGroup(f)==='wearing')],
        ['story','故事条件',remaining.filter(f=>matchingGroup(f)!=='wearing')]
      ]){
        if(!fields.length)continue;
        const details=el('details',null,'audience-condition-group');details.dataset.section=section;
        details.open=opened[section]??fields.some(f=>f.key!=='content_type'&&config.directions[f.key]?.length);
        details.append(el('summary',title+'（选填）'));const grid=el('div',null,'audience-profile-fields');
        for(const field of fields)fieldButton(field,grid);details.append(grid);extraRoot.append(details);
      }
      if(config.reference_source_id){
        const selected=el('div',null,'brief-materials-head'),view=el('button','已指定参考原文 · 查看','text-button'),clear=el('button','取消指定','text-button');view.type=clear.type='button';
        view.onclick=async()=>{try{const result=await UI.request('/api/manage/cases?source_id='+encodeURIComponent(config.reference_source_id));
          if(result.items.length)UI.commonFields.showWritingReferences({style_reference:result.items[0],creative_angle:'按本次选择的人群重新构思'});
          else UI.toast('该原文已不可用，请取消指定后重新生成。',true);
        }catch(error){UI.toast(error.message,true);}};
        clear.onclick=()=>{config.reference_source_id=null;changed();};selected.append(view,clear);extraRoot.append(selected);
      }
      if(!data.compact_schema)fieldButton(map.get('tone'),format,map.get('tone')?.name==='语言基调'?'口吻（选填）':undefined);
      const expressions=selectable.filter(f=>matchingGroup(f)==='expression'&&!['tone','focus',...(data.compact_schema?['content_type']:[])].includes(f.key));
      if(expressions.length){
        const details=el('details',null,'audience-expression-settings');details.open=advancedOpen??expressions.some(f=>config.directions[f.key]?.length);
        details.append(el('summary','高级表达设置（选填）'));const grid=el('div',null,'audience-profile-fields');
        for(const field of expressions)fieldButton(field,grid);
        details.append(grid);format.append(details);
      }
    },
    async preview(config){
      const data=await UI.request('/api/creative/config/preview',{method:'POST',body:{config}});
      if(data.normalized.conflicts.length){UI.toast(data.normalized.conflicts.map(c=>c.message).join('；'),true);return;}
      UI.commonFields.showRetrieval(data.retrieval);
    },
    showWritingReferences(plan){
      const root=el('div',null,'compose-dialog');
      const fit=plan.reference_fit;
      const onlyStyle=fit?.reference_scope==='expression_only'||plan.style_reference?.reference_scope==='expression_only';
      const oldUnrelated=fit&&fit.matched_audience_dimensions===0&&Object.keys(plan.normalized?.audience_conditions||{}).length&&!fit.matches?.some(m=>['shopping_context','wearing_expectations','wearing_need','wearing_scene','story_context'].includes(m.field));
      if(onlyStyle)root.append(el('p','这篇主要参考原文只用于表达学习；本篇人物、需求和经历按用户条件自主构思。'));
      else if(oldUnrelated&&!fit.semantic_evidence)root.append(el('p','这是旧规则生成的历史参考：未匹配所选人群，不能视为相关人群案例。'));
      for(const row of plan.reference_sources||(plan.style_reference?[plan.style_reference]:[])){
        root.append(el('h3',row.title),el('p',row.author||'','muted'));
        if(row.reference_fit)root.append(el('p',row.reference_fit.reason),el('p',row.reference_fit.reference_scope==='expression_only'?'仅借表达，人物情节按用户要求构思':'内容可部分借鉴，未命中条件需在创作时补充'));
        root.append(el('blockquote',row.content,'common-evidence'));
      }
      root.append(el('p','本篇切入：'+plan.creative_angle));
      if(plan.story_core)root.append(el('p','这篇想分享：'+plan.story_core));
      UI.openDrawer(plan.reference_sources?'本篇综合参考原文':onlyStyle?'仅供口吻参考':oldUnrelated?'历史参考记录':'本篇主要参考原文',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    },
    showRetrieval(data){
      const root=el('div',null,'compose-dialog');root.append(el('p',data.explanation));
      for(const item of data.audience_coverage||[])root.append(el('p',item.field_name+' · '+item.value+'：'+item.case_count+'篇明确覆盖','muted'));
      root.append(el('h3','相关案例 · '+(data.cases?.length||0)+'篇'));
      for(const row of data.cases||[]){
        const trace=data.trace.find(t=>t.source_id===row.source_id);const card=el('details',null,'common-trace');
        card.append(el('summary',row.title.split('#')[0]),el('p',row.author||'','muted'));
        if(trace?.match_level)card.append(el('p','参考关系：'+trace.match_level));
        for(const match of trace?.matches||[])card.append(el('p',(options.fields.find(f=>f.key===match.field)?.name||match.field)+'：'+match.values.join('、')));
        if(trace?.reference_scope==='expression_only')card.append(el('p','这篇只借鉴表达方式，正文按本次内容形式重新构思。'));
        if(trace?.required_changes?.length){
          const grouped=new Map();for(const condition of trace.required_changes){
            if(!grouped.has(condition.field_name))grouped.set(condition.field_name,[]);
            grouped.get(condition.field_name).push(condition.value);
          }
          for(const [name,values] of grouped)card.append(el('p','创作时补充或调整：'+name+' · '+values.join('、')));
        }else if(trace?.adaptation_required)card.append(el('p','人物和情节按本次条件调整，成稿要求不随素材放宽。'));
        for(const [key,values] of Object.entries(trace?.excluded_reference_values||{}))card.append(el('p','不沿用原文中的'+(options.fields.find(f=>f.key===key)?.name||key)+'：'+values.join('、')));
        if(trace?.reason)card.append(el('p',trace.reason));
        card.append(el('blockquote',row.content,'common-evidence'));root.append(card);
      }
      if(!data.cases?.length)root.append(el('p','当前没有匹配原文，将按创作要求自主构思。'));
      if(data.style_cases?.length){
        root.append(el('h3','补充表达参考'),el('p','仅供表达参考。','muted'));
        for(const row of data.style_cases){const card=el('details',null,'common-trace');card.append(el('summary',row.title.split('#')[0]),el('blockquote',row.content,'common-evidence'));root.append(card);}
      }
      UI.openDrawer('原文匹配与参考依据',root,[{label:'关闭',onclick:UI.closeDrawer}]);
    }
  };
})();
