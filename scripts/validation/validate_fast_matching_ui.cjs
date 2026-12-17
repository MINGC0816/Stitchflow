/* Browser acceptance of the fast online path with a deterministic local model. */
const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const dir=path.resolve('data/fast-matching-uiqa-20261202'),f=JSON.parse(fs.readFileSync(path.join(dir,'fixture.json'),'utf8')),base='http://127.0.0.1:8799';
 const browser=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1920,height:1080}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  const n=x=>page.locator('[data-sw="'+x+'"]');const settled=()=>page.waitForFunction(()=>window.videoShotWorkbench&&!window.videoShotWorkbench.busy);
  await page.goto(base+'/video-projects?id='+f.project_id);await n('match').waitFor();
  await n('match').click();await page.waitForFunction(()=>window.videoShotWorkbench?.view==='draft'&&window.videoShotWorkbench.job?.input.algorithm_version==='v2.1.fast',{timeout:30000});
  assert.equal(await page.locator('.sw-rec-card').count(),5);
  const job=await page.evaluate(()=>window.videoShotWorkbench.job);assert.equal(job.result.plan_complete,true);assert.equal(job.result.online_image_calls,0);
  const firstIds=job.result.recommendations[0].candidates.map(c=>c.clip_id),nextIds=job.result.recommendations[1].candidates.map(c=>c.clip_id);assert.ok(firstIds.some(id=>nextIds.includes(id)));
  await page.locator('.sw-rec-card').first().getByRole('button',{name:'预览',exact:true}).click();await page.locator('.sw-trim video').waitFor();await page.getByRole('dialog').getByRole('button',{name:'关闭',exact:true}).last().click();
  await page.locator('.sw-rec-card').nth(1).getByRole('button',{name:'优先使用',exact:true}).click();await settled();await page.waitForFunction(()=>window.videoShotWorkbench.job.result.draft_revision===2);
  await page.locator('.sw-rec-card').nth(2).getByRole('button',{name:'加入组合',exact:true}).click();await settled();await page.waitForFunction(()=>window.videoShotWorkbench.job.result.draft_revision===3);
  await page.getByRole('button',{name:'前移候选',exact:true}).nth(1).click();await settled();await page.waitForFunction(()=>window.videoShotWorkbench.job.result.draft_revision===4);
  await n('adopt').click();await settled();await page.waitForFunction(()=>window.videoShotWorkbench.view==='saved');
  await n('sentences').locator('button').first().click();assert.equal(await page.locator('.sw-rec-card').count(),5);
  await page.locator('.sw-rec-card').nth(3).getByRole('button',{name:'优先使用',exact:true}).click();await settled();
  const p=await(await page.request.get(base+'/api/video-projects/'+f.project_id)).json();const intervals={};for(const s of p.shots){const sel=s.selection;assert.ok(sel);for(const [a,b] of intervals[sel.asset_id]||[])assert.ok(!(sel.source_start_ms<b&&a<sel.source_end_ms));(intervals[sel.asset_id]??=[]).push([sel.source_start_ms,sel.source_end_ms]);}
  assert.equal(p.shots.at(-1).end_ms,p.duration_ms);assert.equal(p.recommendations.length,7);
  await page.reload();await n('counts').waitFor();await n('sentences').locator('button').first().click();assert.equal(await page.locator('.sw-rec-card').count(),5);
  const geometry=await page.locator('.sw-app').evaluate(el=>({width:el.clientWidth,height:el.getBoundingClientRect().height,overflow:document.documentElement.scrollWidth>1920}));assert.equal(geometry.overflow,false);await page.screenshot({path:path.join(dir,'desktop-top-k.png'),fullPage:true});
  await page.goto(base+'/video-projects?id='+f.export_project_id);await n('match').click();await page.waitForFunction(()=>window.videoShotWorkbench?.view==='draft');await n('adopt').click();await settled();await page.waitForFunction(()=>window.videoShotWorkbench.view==='saved');await n('export').click();
  const start=page.locator('.sw-export').getByRole('button',{name:'开始导出',exact:true});await start.waitFor();await page.waitForFunction(()=>!document.querySelector('.sw-export>button').disabled);await start.click();await page.locator('.sw-export a').filter({hasText:'下载 MP4'}).waitFor({timeout:120000});
  assert.deepEqual(errors,[]);const calls=fs.readFileSync(path.join(dir,'model-calls.jsonl'),'utf8').trim().split('\n').map(JSON.parse);assert.ok(calls.every(c=>c.images===0&&['v2.retrieval.units','v2.fast.rank'].includes(c.task)));
  const report={checks:'passed',geometry,errors,source_intervals_unique:true,top_k_candidates_may_repeat:true,model_calls:calls};fs.writeFileSync(path.join(dir,'browser-result.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
