(function () {
  const GROUPS = [['shooting', '拍摄'], ['fashion', '服装知识']];
  const endpoint = '/api/manage/analysis-fields';

  function el(tag, text, className) {
    return UI.el(tag, text == null ? '' : text, className || '');
  }

  function button(label, className = '') {
    const node = el('button', label, className);
    node.type = 'button';
    return node;
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function prepareConfig(data) {
    const config = clone(data || {});
    const groups = Array.isArray(config.groups) ? config.groups : [];
    if (config.analysis_mode && config.analysis_mode !== 'product') {
      config.groups = groups;
      return config;
    }
    for (const [key, name] of GROUPS) {
      let group = groups.find(item => item.key === key);
      if (!group) {
        group = { key, name, dimensions: [] };
        groups.push(group);
      }
      group.name = group.name || name;
      group.dimensions = Array.isArray(group.dimensions) ? group.dimensions : [];
      for (const dimension of group.dimensions) {
        dimension.values = Array.isArray(dimension.values) ? dimension.values : [];
        dimension.subcategories = Array.isArray(dimension.subcategories) ? dimension.subcategories : [];
      }
    }
    config.groups = [
      ...GROUPS.map(([key]) => groups.find(item => item.key === key)),
      ...groups.filter(item => !GROUPS.some(([key]) => item.key === key))
    ];
    config.revision = data?.revision ?? '';
    return config;
  }

  function itemCount(dimension) {
    const categories = Array.isArray(dimension.subcategories) ? dimension.subcategories : [];
    if (categories.length) return categories.reduce((total, category) => total + (category.values || []).length, 0);
    return (dimension.values || []).length;
  }

  function dimensionMeta(dimension) {
    const categories = dimension.subcategories || [];
    const total = itemCount(dimension);
    const kind = {single:'单选',multi:'多选',number:'数字 · 可空',text:'文本'}[dimension.type];
    if (dimension.type === 'text' || dimension.type === 'number') return kind + (dimension.source ? ' · 源记录' : '');
    return (kind ? kind + ' · ' : '') + (categories.length ? `${categories.length} 个子类 · ${total} 个枚举` : `${total} 个枚举`);
  }

  function uniqueName(dimensions, base) {
    const names = new Set(dimensions.map(item => item.name));
    if (!names.has(base)) return base;
    let number = 2;
    while (names.has(`${base} ${number}`)) number += 1;
    return `${base} ${number}`;
  }

  function validate(config) {
    const payload = clone(config);
    const fail = (message, groupKey, dimensionId, selector) => {
      const error = new Error(message);
      error.groupKey = groupKey;
      error.dimensionId = dimensionId;
      error.selector = selector;
      throw error;
    };
    const cleanName = (value, label, context) => {
      const text = String(value ?? '').trim();
      if (!text) fail(`${label}不能为空。`, context.groupKey, context.dimensionId, context.selector);
      if (text.length > 80 || /[\p{C}\p{Zl}\p{Zp}]/u.test(text)) {
        fail(`${label}须为 1～80 字的单行文本。`, context.groupKey, context.dimensionId, context.selector);
      }
      return text;
    };
    for (const group of payload.groups) {
      const dimensionNames = new Set();
      for (const dimension of group.dimensions) {
        const context = { groupKey: group.key, dimensionId: dimension.id, selector: '.afm-dimension-name' };
        dimension.name = cleanName(dimension.name, '维度名称', context);
        if (dimensionNames.has(dimension.name)) {
          fail(`「${group.name}」中的维度名称不能重复：${dimension.name}`, group.key, dimension.id, '.afm-dimension-name');
        }
        dimensionNames.add(dimension.name);
        dimension.values = Array.isArray(dimension.values) ? dimension.values : [];
        dimension.subcategories = Array.isArray(dimension.subcategories) ? dimension.subcategories : [];
        const isGrouped = dimension.subcategories.length > 0;
        if (isGrouped) {
          dimension.values = [];
          const names = new Set();
          for (const [categoryIndex, category] of dimension.subcategories.entries()) {
            category.name = cleanName(category.name, '子类名称', {
              groupKey: group.key, dimensionId: dimension.id, selector: '.afm-category-name'
            });
            if (names.has(category.name)) {
              fail(`「${dimension.name}」下的子类名称不能重复：${category.name}`, group.key, dimension.id, '.afm-category-name');
            }
            names.add(category.name);
            cleanValues(category, `${dimension.name} / ${category.name}`, group.key, dimension.id, fail, cleanName, categoryIndex);
          }
        } else {
          cleanValues(dimension, dimension.name, group.key, dimension.id, fail, cleanName, null);
          dimension.subcategories = [];
        }
      }
    }
    return payload;
  }

  function cleanValues(target, label, groupKey, dimensionId, fail, cleanName, categoryIndex) {
    target.values = Array.isArray(target.values) ? target.values : [];
    const values = new Set();
    target.values = target.values.map((value, index) => {
      const text = cleanName(value, '枚举值', {
        groupKey, dimensionId, selector: categoryIndex == null
          ? `.afm-value-input[data-value-index="${index}"]`
          : `.afm-category-card:nth-child(${categoryIndex + 1}) .afm-value-input[data-value-index="${index}"]`
      });
      if (['未知', '未识别', '不适用'].includes(text)) {
        fail(`「${label}」中的“${text}”应留空。`, groupKey, dimensionId,
          categoryIndex == null ? `.afm-value-input[data-value-index="${index}"]`
            : `.afm-category-card:nth-child(${categoryIndex + 1}) .afm-value-input[data-value-index="${index}"]`);
      }
      if (values.has(text)) fail(`「${label}」中有重复枚举值：${text}`, groupKey, dimensionId,
        categoryIndex == null ? `.afm-value-input[data-value-index="${index}"]`
          : `.afm-category-card:nth-child(${categoryIndex + 1}) .afm-value-input[data-value-index="${index}"]`);
      values.add(text);
      return text;
    });
  }

  async function openFieldManager() {
    try {
      let config = prepareConfig(await UI.request(endpoint));
      let baseline = JSON.stringify(config.groups);
      let activeGroup = config.groups[0];
      let selectedDimension = activeGroup.dimensions[0] || null;
      let message = '';
      let messageTone = '';
      let busy = false;
      let drawer;

      const root = el('div', null, 'analysis-field-manager afm');
      if(config.analysis_mode==='audience')root.classList.add('afm-configurable');
      const dirtyPill = el('span', '未保存更改', 'afm-dirty');
      dirtyPill.hidden = true;
      const status = el('div', null, 'afm-status');
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');

      const tabs = el('div', null, 'afm-tabs');
      const tabButtons = new Map();
      let submittedQuery = '';
      const searchWrap = el('div', null, 'afm-search');
      const search = el('input');
      search.type = 'search';
      search.placeholder = '搜索维度或枚举';
      search.setAttribute('aria-label', '搜索维度、子类或枚举');
      const searchButton = button('查询', 'afm-search-button');
      searchWrap.append(search, searchButton);
      const resultCount = el('span', null, 'afm-result-count');
      const addDimension = button('＋ 添加维度', 'afm-add-dimension');

      const workspace = el('div', null, 'afm-workspace');
      const listPanel = el('aside', null, 'afm-list-panel');
      listPanel.setAttribute('aria-label', '维度列表');
      const listHeading = el('div', null, 'afm-list-heading');
      const listTitle = el('strong', '拍摄维度');
      listHeading.append(listTitle, addDimension);
      const searchArea = el('div', null, 'afm-search-area');
      searchArea.append(searchWrap, resultCount);
      const dimensionList = el('div', null, 'afm-dimension-list');
      listPanel.append(listHeading, searchArea, dimensionList);
      const detail = el('section', null, 'afm-detail');
      detail.setAttribute('aria-label', '维度编辑器');
      workspace.append(listPanel, detail);
      root.append(tabs, status, workspace);
      if(config.analysis_mode==='audience'){
        const tools=el('div',null,'afm-search');
        const addGroup=button('＋ 添加分类'),renameGroup=button('重命名分类'),removeGroup=button('删除空分类');
        addGroup.onclick=()=>{
          const name=window.prompt('新分类名称');if(!name?.trim())return;
          const group={key:'group_'+UI.uuid().replaceAll('-',''),name:name.trim(),dimensions:[]};
          config.groups.push(group);activeGroup=group;selectedDimension=null;
          renderTabs();renderList();renderDetail();changed();
        };
        renameGroup.onclick=()=>{
          const name=window.prompt('分类名称',activeGroup.name);if(!name?.trim())return;
          activeGroup.name=name.trim();renderTabs();renderList();changed();
        };
        removeGroup.onclick=()=>{
          if(activeGroup.dimensions.length){setMessage('请先将字段移至其他分类，或停用后再删除空分类。','error');return;}
          if(config.groups.length===1)return;
          config.groups=config.groups.filter(g=>g!==activeGroup);activeGroup=config.groups[0];selectedDimension=activeGroup.dimensions[0]||null;
          renderTabs();renderList();renderDetail();changed();
        };
        tools.append(addGroup,renameGroup,removeGroup);root.insertBefore(tools,tabs);
      }

      const setMessage = (text, tone = '') => {
        message = text;
        messageTone = tone;
        status.className = `afm-status${tone ? ` ${tone}` : ''}`;
        status.textContent = text;
      };
      const isDirty = () => JSON.stringify(config.groups) !== baseline;
      const updateDirty = () => {
        const dirty = isDirty();
        dirtyPill.hidden = !dirty;
        const saveButton = drawer?.querySelector('.drawer-footer button:last-child');
        if (saveButton && !busy) saveButton.disabled = !dirty;
        if (!messageTone) {
          status.className = 'afm-status';
          status.textContent = message;
        }
      };
      const setBusy = value => {
        busy = value;
        root.querySelectorAll('button,input,select').forEach(node => { node.disabled = value || node.dataset.fixed === 'true'; });
        drawer?.querySelectorAll('.drawer-footer button,.modal-close').forEach(node => { node.disabled = value; });
      };
      const changed = () => {
        messageTone = '';
        message = '';
        renderList();
        updateDirty();
      };

      function renderTabs() {
        tabs.replaceChildren();
        tabButtons.clear();
        for (const group of config.groups) {
          const tab = button('', 'afm-tab');
          tab.append(el('span', group.name), el('small', `${group.dimensions.length}`));
          tab.setAttribute('aria-pressed', String(group === activeGroup));
          tab.classList.toggle('selected', group === activeGroup);
          tab.onclick = () => {
            if (group === activeGroup) return;
            activeGroup = group;
            selectedDimension = group.dimensions[0] || null;
            search.value = '';
            submittedQuery = '';
            renderTabs();
            renderList();
            renderDetail();
            updateDirty();
          };
          tabButtons.set(group.key, tab);
          tabs.append(tab);
        }
        tabs.append(dirtyPill);
      }

      function matchesSearch(dimension, query) {
        if (!query) return true;
        const categories = dimension.subcategories || [];
        const haystack = [dimension.name, dimension.id, ...(dimension.values || []),
          ...categories.flatMap(category => [category.name, ...(category.values || [])])]
          .join(' ').toLocaleLowerCase();
        return haystack.includes(query);
      }

      function renderList() {
        listTitle.textContent = `${activeGroup.name}维度`;
        const query = submittedQuery;
        const filtered = activeGroup.dimensions.filter(dimension => matchesSearch(dimension, query));
        resultCount.textContent = query ? `查询结果：${filtered.length} 项` : '';
        dimensionList.replaceChildren();
        if (!filtered.length) {
          const empty = el('div', null, 'afm-empty');
          empty.append(el('strong', query ? '没有匹配的维度' : '当前分类还没有维度'),
            el('span', query ? '试试其他关键词，或清空搜索。' : '添加一个维度开始配置。'));
          dimensionList.append(empty);
          return;
        }
        for (const dimension of filtered) {
          const row = button('', 'afm-dimension-row');
          row.classList.toggle('selected', dimension === selectedDimension);
          row.setAttribute('aria-current', dimension === selectedDimension ? 'true' : 'false');
          const copy = el('span', null, 'afm-dimension-copy');
          copy.append(el('strong', dimension.name || '未命名维度'), el('small', dimensionMeta(dimension)));
          const arrow = el('span', '›', 'afm-row-arrow');
          row.append(copy, arrow);
          row.onclick = () => {
            selectedDimension = dimension;
            renderList();
            renderDetail();
            updateDirty();
          };
          dimensionList.append(row);
        }
      }

      function field(label, value, className, placeholder) {
        const wrap = el('label', null, `afm-field${className ? ` ${className}` : ''}`);
        wrap.append(el('span', label));
        const input = el('input');
        input.value = value ?? '';
        if (placeholder) input.placeholder = placeholder;
        wrap.append(input);
        return { wrap, input };
      }

      function createValueEditor(target, dimension, title) {
        const section = el('div', null, 'afm-enum-section');
        const values = el('div', null, 'afm-enum-values');
        const addValue = button('＋ 添加枚举', 'afm-add-value');
        if (!target.values.length) {
          const empty = el('div', '暂无枚举值，可按需要添加。', 'afm-inline-empty');
          values.append(empty);
        }
        target.values.forEach((value, index) => {
          const chip = el('div', null, 'afm-value-chip');
          const input = el('input');
          input.value = value;
          input.type = 'text';
          input.className = 'afm-value-input';
          input.dataset.valueIndex = String(index);
          input.setAttribute('aria-label', `${title}枚举值 ${index + 1}`);
          input.title = value;
          input.style.width = `${Math.min(28, Math.max(7, String(value).length + 2))}ch`;
          input.oninput = () => {
            if(config.analysis_mode==='audience'){
              dimension.enum_ids ||= {};
              const previous=target.values[index],identifier=dimension.enum_ids[previous];
              if(identifier){delete dimension.enum_ids[previous];dimension.enum_ids[input.value]=identifier;}
            }
            target.values[index] = input.value;
            input.title = input.value;
            input.style.width = `${Math.min(28, Math.max(7, input.value.length + 2))}ch`;
            changed();
          };
          const remove = button('×', 'afm-remove-value');
          remove.setAttribute('aria-label', `${config.analysis_mode==='audience'?'停用':'删除'}枚举值：${value || '空值'}`);
          remove.onclick = () => {
            target.values.splice(index, 1);
            renderDetail();
            changed();
          };
          chip.append(input, remove);
          if(config.analysis_mode==='audience'){
            if(Array.isArray(dimension.default_enum_ids)){
              const identifier=dimension.enum_ids?.[value],wrap=el('label',null,'afm-usage'),toggle=el('input');toggle.type='checkbox';
              toggle.checked=!!identifier&&dimension.default_enum_ids.includes(identifier);toggle.disabled=!identifier||dimension.deprecated_enum_ids?.includes(identifier);
              toggle.setAttribute('aria-label','常用选项：'+value);
              toggle.onchange=()=>{const defaults=new Set(dimension.default_enum_ids);if(toggle.checked)defaults.add(identifier);else defaults.delete(identifier);dimension.default_enum_ids=[...defaults];changed();};
              wrap.append(toggle,el('span',dimension.deprecated_enum_ids?.includes(identifier)?'历史保留':!identifier?'保存后可设常用':'常用'));chip.append(wrap);
            }
            for(const [label,offset] of [['上移',-1],['下移',1]]){
              const move=button(label,'afm-enum-move');move.setAttribute('aria-label',label+'枚举：'+value);
              move.disabled=index+offset<0||index+offset>=target.values.length;
              move.onclick=()=>{[target.values[index],target.values[index+offset]]=[target.values[index+offset],target.values[index]];renderDetail();changed();};chip.append(move);
            }
            if(dimension.enum_ids?.[value] && itemCount(dimension)>1){
              const merge=el('select');merge.setAttribute('aria-label','合并枚举：'+value);merge.add(new Option('合并到…',''));
              const all=[...dimension.values,...dimension.subcategories.flatMap(c=>c.values)];
              for(const other of all)if(other!==value && dimension.enum_ids[other])merge.add(new Option(other,other));
              merge.onchange=()=>{if(!merge.value)return;
                dimension.enum_redirects ||= {};dimension.enum_redirects[dimension.enum_ids[value]]=dimension.enum_ids[merge.value];
                target.values.splice(index,1);renderDetail();changed();};chip.append(merge);
            }
          }
          values.append(chip);
        });
        addValue.onclick = () => {
          target.values.push('');
          renderDetail();
          changed();
          requestAnimationFrame(() => {
            const selector = target === dimension
              ? '.afm-enum-section .afm-value-chip:last-child .afm-value-input'
              : `.afm-category-card:nth-child(${dimension.subcategories.indexOf(target) + 1}) .afm-value-chip:last-child .afm-value-input`;
            detail.querySelector(selector)?.focus();
          });
        };
        values.append(addValue);
        if (title) section.append(el('strong', title, 'afm-direct-value-title'));
        section.append(values);
        return section;
      }

      function renderDetail() {
        detail.replaceChildren();
        const dimension = selectedDimension;
        if (!dimension) {
          const empty = el('div', null, 'afm-detail-empty');
          empty.append(el('div', '＋', 'afm-empty-icon'), el('strong', '选择或添加一个维度'));
          detail.append(empty);
          return;
        }
        const isGrouped = dimension.subcategories.length > 0;
        const header = el('div', null, 'afm-detail-header');
        const titleBlock = el('div', null, 'afm-detail-title');
        titleBlock.append(el('h3', dimension.name || '未命名维度'));
        const deleteDimension = button(config.analysis_mode==='audience'?'停用字段':'删除维度', 'afm-delete');
        deleteDimension.onclick = () => {
          const count = itemCount(dimension);
          if (!confirm(config.analysis_mode==='audience'?`停用“${dimension.name || '未命名维度'}”？历史案例保留，保存后不再用于新分析与创作。`:`删除“${dimension.name || '未命名维度'}”及其 ${count} 个枚举值？更改需保存后才会生效。`)) return;
          const index = activeGroup.dimensions.indexOf(dimension);
          activeGroup.dimensions.splice(index, 1);
          selectedDimension = activeGroup.dimensions[Math.min(index, activeGroup.dimensions.length - 1)] || null;
          renderTabs();
          renderList();
          renderDetail();
          changed();
        };
        header.append(titleBlock, deleteDimension);
        if(config.analysis_mode==='audience'){
          for(const [label,offset] of [['上移字段',-1],['下移字段',1]]){
            const move=button(label);const index=activeGroup.dimensions.indexOf(dimension);
            move.disabled=index+offset<0||index+offset>=activeGroup.dimensions.length;
            move.onclick=()=>{[activeGroup.dimensions[index],activeGroup.dimensions[index+offset]]=[activeGroup.dimensions[index+offset],activeGroup.dimensions[index]];renderList();renderDetail();changed();};header.append(move);
          }
          if(dimension.semantic_key==='content_type'||dimension.id==='content_type'){
            deleteDimension.disabled=true;deleteDimension.dataset.fixed='true';deleteDimension.title='内容形式是系统匹配所需字段，可改名和管理枚举。';
          }
        }

        const settings = el('div', null, 'afm-settings');
        const name = field('维度名称', dimension.name, 'afm-dimension-name', config.analysis_mode==='audience'?'例如：消费偏好':'例如：拍摄风格');
        name.input.oninput = () => {
          dimension.name = name.input.value;
          titleBlock.querySelector('h3').textContent = dimension.name || '未命名维度';
          changed();
        };
        const modeWrap = el('label', null, 'afm-field afm-mode-field');
        modeWrap.append(el('span', '枚举组织方式'));
        const mode = el('select');
        mode.append(new Option('直接枚举', 'values'), new Option('按子类分组', 'subcategories'));
        mode.value = isGrouped ? 'subcategories' : 'values';
        mode.setAttribute('aria-label', '枚举组织方式');
        mode.onchange = () => {
          if (mode.value === 'subcategories' && !dimension.subcategories.length) {
            dimension.subcategories = [{ name: '默认', values: [...dimension.values] }];
            dimension.values = [];
          } else if (mode.value === 'values' && dimension.subcategories.length) {
            dimension.values = dimension.subcategories.flatMap(category => category.values || []);
            dimension.subcategories = [];
          }
          renderDetail();
          changed();
        };
        modeWrap.append(mode);
        settings.append(name.wrap, modeWrap);

        if (config.analysis_mode && config.analysis_mode !== 'product') {
          const kindWrap = el('label', null, 'afm-field');
          kindWrap.append(el('span', '数据类型'));
          const kind = el('select');
          kind.setAttribute('aria-label','数据类型');
          for (const [value,label] of [['single','单选'],['multi','多选'],['text','文本'],['number','数字（可空）']]) kind.add(new Option(label,value));
          kind.value = dimension.type || 'multi';
          if(config.analysis_mode==='audience' && (dimension.semantic_key==='content_type'||dimension.id==='content_type')){kind.disabled=true;kind.dataset.fixed='true';}
          kind.onchange = () => {
            dimension.type = kind.value;
            if (['text','number'].includes(kind.value)) {dimension.values=[];dimension.subcategories=[];}
            if (kind.value==='single' && dimension.subcategories.length) {
              dimension.values=dimension.subcategories.flatMap(group=>group.values);dimension.subcategories=[];
            }
            if (kind.value==='number') dimension.nullable=true;
            renderDetail();changed();
          };
          kindWrap.append(kind);
          settings.append(kindWrap);
          modeWrap.hidden = dimension.type !== 'multi';
          if (dimension.source) {
            for (const node of [kind,name.input,deleteDimension]) {
              node.disabled=true;node.dataset.fixed='true';
            }
          }
        }

        const content = el('div', null, 'afm-editor-content');
        if (!dimension.source && config.analysis_mode==='audience'){
          const mapping=el('div',null,'afm-business-mapping');
          const groupWrap=el('label',null,'afm-field'),groupSelect=el('select');
          groupWrap.append(el('span','所属分类'),groupSelect);
          for(const group of config.groups)if(!group.dimensions.some(d=>d.source))groupSelect.add(new Option(group.name,group.key));
          groupSelect.value=activeGroup.key;
          groupSelect.onchange=()=>{
            const target=config.groups.find(g=>g.key===groupSelect.value);if(!target)return;
            activeGroup.dimensions=activeGroup.dimensions.filter(d=>d!==dimension);target.dimensions.push(dimension);activeGroup=target;
            renderTabs();renderList();renderDetail();changed();
          };mapping.append(groupWrap);
          const description=field('字段说明',dimension.description||'','afm-description','说明这个字段的含义和判断范围');description.input.maxLength=1000;
          description.input.oninput=()=>{dimension.description=description.input.value;changed();};mapping.append(description.wrap);
          const matchWrap=el('label',null,'afm-field'),match=el('select');matchWrap.append(el('span','匹配位置'),match);match.setAttribute('aria-label','匹配位置');
          for(const [value,label] of [['audience','人群条件'],['wearing','穿衣需求'],['story','故事情境'],['expression','表达偏好']])match.add(new Option(label,value));
          match.value=dimension.match_group || ({audience:'audience',wearing:'wearing',content:'story',expression:'expression'}[activeGroup.key]||'expression');
          match.onchange=()=>{dimension.match_group=match.value;renderDetail();changed();};mapping.append(matchWrap);
          const personWrap=el('label',null,'afm-usage'),personToggle=el('input');personToggle.type='checkbox';
          personToggle.checked=!!dimension.person_bound||match.value==='audience';
          if(match.value==='audience'){personToggle.disabled=true;personToggle.dataset.fixed='true';}
          personToggle.onchange=()=>{dimension.person_bound=personToggle.checked;changed();};
          personWrap.append(personToggle,el('span','按人物分别记录'));mapping.append(personWrap);
          const enumerated=!['text','number'].includes(dimension.type);
          for(const [value,label] of [['recall','参与原文召回'],['creation','显示为创作选项']]){
            const wrap=el('label',null,'afm-usage'),input=el('input');input.type='checkbox';input.checked=enumerated&&(dimension.uses||['analysis','recall','creation']).includes(value);
            if(!enumerated||dimension.id==='content_type'){input.disabled=true;input.dataset.fixed='true';}
            input.onchange=()=>{const uses=new Set(dimension.uses||['analysis','recall','creation']);if(input.checked)uses.add(value);else uses.delete(value);dimension.uses=[...uses];changed();};
            wrap.append(input,el('span',label));mapping.append(wrap);
          }
          content.append(mapping,el('p','新增枚举不会自动补标已有素材。','afm-inline-empty'));
        } else if (!dimension.source) {
          const mapping=el('div',null,'afm-business-mapping');
          const semantic={wrap:el('label',null,'afm-field'),input:el('select')};
          semantic.wrap.append(el('span','字段含义'),semantic.input);semantic.input.setAttribute('aria-label','字段含义');
          const defaults={customer_identity:'actual_customer',target_audience:'target_audience',purchase_scene:'scene',wearing_scene:'scene',product_benefits:'selling_point',selling_points:'selling_point',purchase_pain:'pain',core_contrast:'contrast',trust_proof:'trust',story_opening:'opening',opening_hook:'opening',story_structure:'structure',copy_structure:'structure',story_language:'style',language_expression:'style',story_ending:'ending',product_categories:'category',garment_category:'category'};
          const meanings={content_type:'内容类型',goal:'内容目标',actual_customer:'真实顾客身份',target_audience:'希望吸引的人群',scene:'购买或使用场景',selling_point:'核心卖点',pain:'购物痛点',contrast:'反差手法',trust:'信任证明',opening:'开头方式',structure:'叙事结构',style:'语言风格',ending:'结尾方式',category:'产品品类',step_node:'表达步骤节点',strategy_mechanism:'策略说服方法'};
          semantic.input.add(new Option('独立字段（当前维度）','self'));
          for(const [key,label] of Object.entries(meanings))semantic.input.add(new Option(label,key));
          const meaning=dimension.semantic_key || defaults[dimension.id] || dimension.id;
          semantic.input.value=meanings[meaning]?meaning:'self';
          semantic.input.onchange=()=>{if(semantic.input.value!=='self')dimension.semantic_key=semantic.input.value;else delete dimension.semantic_key;changed();};
          const roleWrap=el('label',null,'afm-field');roleWrap.append(el('span','业务含义'));
          const role=el('select');role.setAttribute('aria-label','业务含义');
          for(const [value,label] of [['fact','事实属性'],['direction','表达方向'],['format','成稿要求']])role.add(new Option(label,value));
          const key=meaning;
          role.value=dimension.business_role || (['opening','structure','style','ending','video_format','camera_design','video_pacing'].includes(key)?'format':'fact');
          role.onchange=()=>{dimension.business_role=role.value;changed();};roleWrap.append(role);
          mapping.append(semantic.wrap,roleWrap);
          const uses=dimension.uses || ['analysis','recall','creation'];
          for(const [value,label] of [['recall','用于策略匹配'],['creation','用于创作选项']]){
            const wrap=el('label',null,'afm-usage'),input=el('input');input.type='checkbox';input.checked=uses.includes(value);
            input.onchange=()=>{const next=new Set(dimension.uses || uses);if(input.checked)next.add(value);else next.delete(value);next.add('analysis');dimension.uses=[...next];changed();};
            wrap.append(input,el('span',label));mapping.append(wrap);
          }
          content.append(mapping);
        }
        if (dimension.type === 'text' || dimension.type === 'number') {
          content.append(el('p', dimension.source
            ? '直接保留源记录的内容，不配置枚举。'
            : config.analysis_mode==='audience'?'用于补充文案分析；文本和数字不作为枚举选项参与召回或创作表单。'
            : '保存为数字或 null。没有明确成交件数时保留为空，不使用 0 代替。','afm-inline-empty'));
        } else if (!isGrouped) {
          content.append(createValueEditor(dimension, dimension, '枚举值'));
        } else {
          const groupsHead = el('div', null, 'afm-subcategories-head');
          groupsHead.append(el('div', null, 'afm-enum-label'));
          groupsHead.firstElementChild.append(el('strong', '子类'));
          const addCategory = button('＋ 添加子类', 'afm-add-category');
          groupsHead.append(addCategory);
          addCategory.onclick = () => {
            dimension.subcategories.push({ name: uniqueName(dimension.subcategories, '新子类'), values: [] });
            renderDetail();
            changed();
            requestAnimationFrame(() => detail.querySelector('.afm-category-card:last-child .afm-category-name')?.focus());
          };
          content.append(groupsHead);
          const categoryList = el('div', null, 'afm-category-list');
          dimension.subcategories.forEach((category, index) => {
            const card = el('section', null, 'afm-category-card');
            const categoryHead = el('div', null, 'afm-category-card-head');
            const categoryName = el('label', null, 'afm-category-field');
            const categoryInput = el('input');
            categoryInput.className = 'afm-category-name';
            categoryInput.value = category.name || '';
            categoryInput.placeholder = '例如：场景与情绪';
            categoryInput.setAttribute('aria-label', `子类 ${index + 1} 名称`);
            categoryInput.oninput = () => {
              category.name = categoryInput.value;
              changed();
            };
            categoryName.append(categoryInput);
            const deleteCategory = button('删除', 'afm-delete afm-delete-category');
            deleteCategory.onclick = () => {
              if (category.values.length && !confirm(`删除子类“${category.name || '未命名'}”及其中 ${category.values.length} 个枚举值？`)) return;
              dimension.subcategories.splice(index, 1);
              if (!dimension.subcategories.length) dimension.values = [];
              renderDetail();
              changed();
            };
            categoryHead.append(categoryName, deleteCategory);
            card.append(categoryHead, createValueEditor(category, dimension, ''));
            categoryList.append(card);
          });
          content.append(categoryList);
        }
        detail.append(header, settings, content);
      }

      addDimension.onclick = () => {
        const dimension = { name: uniqueName(activeGroup.dimensions, '新维度'), values: [], subcategories: [] };
        if (config.analysis_mode && config.analysis_mode !== 'product') dimension.type='multi';
        activeGroup.dimensions.push(dimension);
        selectedDimension = dimension;
        renderTabs();
        renderList();
        renderDetail();
        changed();
        requestAnimationFrame(() => detail.querySelector('.afm-dimension-name input')?.focus());
      };
      const runSearch = () => {
        submittedQuery = search.value.trim().toLocaleLowerCase();
        renderList();
      };
      searchButton.onclick = runSearch;
      search.onkeydown = event => {
        if (event.key === 'Enter') { event.preventDefault(); runSearch(); }
      };
      search.oninput = () => {
        if (!search.value && submittedQuery) { submittedQuery = ''; renderList(); }
      };

      renderTabs();
      renderList();
      renderDetail();
      drawer = UI.openDrawer('文案分析字段管理', root, [
        { label: '重新加载', onclick: reload },
        { label: '取消', onclick: requestClose },
        { label: '保存', primary: true, onclick: save }
      ]);
      drawer.querySelector('.modal-close').onclick = requestClose;
      const backdrop = drawer.parentElement;
      backdrop.onclick = event => { if (event.target === backdrop) requestClose(); };
      if (UI._escape) document.removeEventListener('keydown', UI._escape);
      UI._escape = event => { if (event.key === 'Escape') requestClose(); };
      document.addEventListener('keydown', UI._escape);
      updateDirty();

      function requestClose() {
        if (busy) return;
        if (isDirty() && !confirm('有未保存更改。关闭后这些草稿将丢弃，仍要关闭吗？')) return;
        UI.closeDrawer();
      }

      async function reload() {
        if (busy) return;
        if (isDirty() && !confirm('重新加载会丢弃当前未保存的草稿，继续吗？')) return;
        setBusy(true);
        setMessage('正在重新加载字段配置…');
        try {
          config = prepareConfig(await UI.request(endpoint));
          baseline = JSON.stringify(config.groups);
          activeGroup = config.groups.find(group => group.key === activeGroup.key) || config.groups[0];
          selectedDimension = activeGroup.dimensions[0] || null;
          renderTabs();
          renderList();
          renderDetail();
          setMessage('已从服务器重新加载字段配置。', 'good');
          UI.toast('字段已重新加载');
        } catch (error) {
          setMessage(`重新加载失败：${error.message}`, 'error');
        } finally {
          setBusy(false);
          updateDirty();
        }
      }

      async function save() {
        if (busy || !isDirty()) return;
        setBusy(true);
        setMessage('正在保存…');
        try {
          const payload = validate(config);
          const previousGroupKey = activeGroup.key;
          const previousId = selectedDimension?.id;
          const previousName = selectedDimension?.name;
          const previousIndex = activeGroup.dimensions.indexOf(selectedDimension);
          const saved = await UI.request(endpoint, {
            method: 'PUT',
            body: { groups: payload.groups, revision: payload.revision }
          });
          config = prepareConfig(saved);
          baseline = JSON.stringify(config.groups);
          activeGroup = config.groups.find(group => group.key === previousGroupKey) || config.groups[0];
          selectedDimension = activeGroup.dimensions.find(dimension => previousId && dimension.id === previousId)
            || activeGroup.dimensions.find(dimension => dimension.name === previousName)
            || activeGroup.dimensions[Math.min(previousIndex, activeGroup.dimensions.length - 1)]
            || null;
          renderTabs();
          renderList();
          renderDetail();
          setMessage('字段配置已保存。', 'good');
          UI.toast('字段配置已保存');
        } catch (error) {
          const isConflict = /字段配置已在其他页面更新/.test(error.message);
          setMessage(`保存失败：${error.message}${isConflict ? ' 请重新加载后再保存。' : ''}`, 'error');
          if (error.groupKey) {
            activeGroup = config.groups.find(group => group.key === error.groupKey) || activeGroup;
            selectedDimension = activeGroup.dimensions.find(dimension => dimension.id === error.dimensionId) || selectedDimension;
            renderTabs();
            renderList();
            renderDetail();
            const focusSelector = error.selector === '.afm-dimension-name'
              ? '.afm-dimension-name input' : error.selector || 'input';
            requestAnimationFrame(() => detail.querySelector(focusSelector)?.focus());
          }
        } finally {
          setBusy(false);
          updateDirty();
        }
      }
    } catch (error) {
      UI.toast(`字段配置读取失败：${error.message}`, true);
    }
  }

  document.getElementById('analysis-fields')?.addEventListener('click', openFieldManager);
})();
