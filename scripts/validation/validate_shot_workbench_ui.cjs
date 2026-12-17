/* End-to-end checks against isolated SQLite and real encoded videos. */
const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const dir=path.resolve('data/shot-workbench-uiqa-20261202'),fixture=JSON.parse(fs.readFileSync(path.join(dir,'fixture.json'),'utf8')),base='http://127.0.0.1:8799';
 const browser=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1920,height:1080}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  const node=n=>page.locator('[data-sw="'+n+'"]');
  const ready=()=>page.waitForFunction(()=>window.videoShotWorkbench?.player?.state==='ready');
  const saved=()=>page.waitForFunction(()=>window.videoShotWorkbench&&!window.videoShotWorkbench.busy);
  await page.goto(base+'/video-projects?id='+fixture.project_id);await ready();
  assert.match(await node('counts').textContent(),/12 个镜头/);
  await node('shot-track').locator('button').nth(2).click();await ready();
  assert.equal(await page.locator('.sw-sentence.is-related').count(),2);
  await node('sentences').locator('button').nth(7).click();await ready();
  assert.equal(await node('shot-track').locator('.is-related').count(),2);
  await node('shot-track').locator('button').nth(2).click();await ready();
  await node('lock').click();await saved();await ready();assert.equal(await node('split').isDisabled(),true);
  assert.equal(await node('options').locator('button:disabled').count(),3);
  await node('lock').click();await saved();await ready();
  await node('split').click();await page.locator('.drawer-footer').getByRole('button',{name:'确认拆分',exact:true}).click();await saved();
  await page.waitForFunction(()=>window.videoShotWorkbench.project.shot_count===13);
  await node('undo').click();await saved();await page.waitForFunction(()=>window.videoShotWorkbench.project.shot_count===12);await ready();
  await node('options').locator('button').nth(1).click();await saved();await ready();
  assert.equal(await page.evaluate(()=>window.videoShotWorkbench.current().selection.source_start_ms),20000);
  await node('trim').click();const input=page.locator('.sw-trim input[type="number"]');await input.fill('23');await input.blur();await page.waitForFunction(()=>document.querySelector('.sw-trim video')?.readyState>=1);
  await page.locator('.drawer-footer').getByRole('button',{name:'确认使用此片段',exact:true}).click();await saved();await ready();
  assert.equal(await page.evaluate(()=>window.videoShotWorkbench.current().selection.source_start_ms),23000);
  await page.reload();await ready();await node('shot-track').locator('button').nth(2).click();await ready();
  assert.equal(await page.evaluate(()=>window.videoShotWorkbench.current().selection.source_start_ms),23000);
  await node('play').click();await page.waitForFunction(()=>window.videoShotWorkbench.player.playing);await node('play').click();
  const geometry=await page.locator('.sw-app').evaluate(el=>({width:el.clientWidth,height:el.getBoundingClientRect().height,overflow:document.documentElement.scrollWidth>1920}));assert.equal(geometry.overflow,false);
  await page.screenshot({path:path.join(dir,'desktop-editor.png'),fullPage:true});
  await page.goto(base+'/video-projects?id='+fixture.export_project_id);await ready();await node('export').click();
  const start=page.locator('.sw-export').getByRole('button',{name:'开始导出',exact:true});await start.waitFor();await page.waitForFunction(()=>!document.querySelector('.sw-export>button').disabled);await start.click();
  await page.locator('.sw-export a').filter({hasText:'下载 MP4'}).waitFor({timeout:120000});
  assert.deepEqual(errors,[]);
  const report={checks:'passed',geometry,scriptErrors:errors,project_id:fixture.project_id,export_project_id:fixture.export_project_id};fs.writeFileSync(path.join(dir,'browser-result.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
