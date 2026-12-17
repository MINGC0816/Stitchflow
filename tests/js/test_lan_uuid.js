'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {webcrypto}=require('node:crypto');
const path=require('node:path');
const source=name=>fs.readFileSync(path.join(__dirname,'../../frontend/js',name),'utf8');
const uuidPattern=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function context(crypto){
  const ctx=vm.createContext({crypto});
  vm.runInContext(source('ui-common.js')+'\nglobalThis.testUI=UI;',ctx);
  return ctx;
}
const lanCrypto=()=>({getRandomValues:bytes=>webcrypto.getRandomValues(bytes)});

test('LAN HTTP without randomUUID generates distinct RFC 4122 v4 IDs',()=>{
  const {testUI:ui}=context(lanCrypto());
  const ids=Array.from({length:1000},()=>ui.uuid());
  for(const id of ids)assert.match(id,uuidPattern);
  assert.equal(new Set(ids).size,ids.length);
});

test('native randomUUID retains the crypto receiver',()=>{
  const expected=webcrypto.randomUUID();
  const crypto={randomUUID(){assert.equal(this,crypto);return expected;}};
  assert.equal(context(crypto).testUI.uuid(),expected);
});

test('fallback sets version and variant even for zero random bytes',()=>{
  const crypto={getRandomValues:bytes=>bytes.fill(0)};
  assert.equal(context(crypto).testUI.uuid(),'00000000-0000-4000-8000-000000000000');
});

test('generation submits over LAN and reuses the request key after a failed request',async()=>{
  const ctx=context(lanCrypto());
  const original=source('compose.js');
  assert.equal(original.split('  action(init)();').length,2);
  vm.runInContext(original.replace('  action(init)();','  globalThis.composeTest={state,submitTask}; renderSessions=()=>{}; watchTask=()=>{};'),ctx);
  const {state,submitTask}=ctx.composeTest;
  state.session={session_id:'test-session'};
  const requests=[];
  ctx.testUI.request=async(url,options)=>{
    requests.push({url,...options});
    if(requests.length===1)throw new Error('temporary connection failure');
    state.session=null; // Navigate away before completion, avoiding unrelated rendering.
    return {task_id:'test-task',kind:'generate',status:'queued'};
  };
  const endpoint='/api/creative/sessions/test-session/tasks';
  const body={kind:'generate',config_revision:1};
  await assert.rejects(submitTask(endpoint,body),/temporary connection failure/);
  assert.equal(state.pending.size,1);
  await submitTask(endpoint,body);
  assert.equal(requests.length,2);
  assert.equal(requests[0].url,endpoint);
  assert.equal(requests[0].method,'POST');
  assert.equal(requests[0].body.kind,'generate');
  assert.match(requests[0].body.request_key,uuidPattern);
  assert.equal(requests[0].body.request_key,requests[1].body.request_key);
  assert.equal(state.pending.size,0);
});
