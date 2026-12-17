'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

function fixture(){
  const node=()=>({children:[],value:'',append(...items){this.children.push(...items);},replaceChildren(...items){this.children=items;},querySelectorAll(){return [];},setAttribute(){},classList:{toggle(){}}});
  const nodes=new Map();
  class Stream{
    constructor(url){this.url=url;this.listeners={};this.closed=false;}
    addEventListener(name,handler){this.listeners[name]=handler;}
    close(){this.closed=true;}
  }
  const UI={el:node,uuid:()=> 'request-key',localAnalysisDate:()=>'',qs:()=>'',toast(message){throw Error(message);},
    request:async()=>({items:[],total_pages:1})};
  const context=vm.createContext({UI,EventSource:Stream,document:{getElementById(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);}},setTimeout,clearTimeout});
  const source=fs.readFileSync(path.join(__dirname,'../../frontend/js/compose.js'),'utf8');
  vm.runInContext(source.replace('  action(init)();','  globalThis.api={state,locked,watchTask,closeStream,submitTask};'),context);
  return {...context.api,UI};
}
const task=sid=>({session_id:sid,task_id:'task-'+sid,status:'running',kind:'generate',created_at:'2026-11-25'});

test('submission lock belongs only to its own session',()=>{
  const {state,locked}=fixture();state.session={session_id:'A'};state.submitting.add('A');
  assert.equal(locked(),true);state.session={session_id:'B'};assert.equal(locked(),false);
  state.submitting.add('B');state.submitting.delete('A');assert.equal(locked(),true);
});

test('switching keeps background progress and completion isolated',async()=>{
  const {state,watchTask,closeStream}=fixture();
  state.session={session_id:'A'};state.task=task('A');watchTask();const a=state.source;
  closeStream();state.session={session_id:'B'};state.task=task('B');watchTask();const b=state.source;
  assert.equal(a.closed,false);
  a.onmessage({data:JSON.stringify({stage:'generate',status:'running'})});
  assert.equal(state.taskEvent,null);
  await a.listeners.complete({data:JSON.stringify({...task('A'),status:'done'})});
  assert.equal(state.tasks.get('A').status,'done');assert.equal(state.task.session_id,'B');
  assert.equal(b.closed,false);assert.equal(state.source,b);
});

test('progress connections are bounded and prioritize the visible session',()=>{
  const {state,watchTask}=fixture();state.session={session_id:'A'};state.task=task('A');watchTask();
  for(let i=0;i<8;i++)watchTask(task(String(i)));
  assert.equal(state.sources.size,4);
  state.session={session_id:'new'};state.task=task('new');watchTask();
  assert.equal(state.sources.size,4);assert.equal(state.source.sessionId,'new');
});

test('late submission response cannot replace the newly selected session task',async()=>{
  const {state,submitTask,UI}=fixture();let finish;
  state.session={session_id:'A'};
  UI.request=()=>new Promise(resolve=>{finish=resolve;});
  const submitted=submitTask('/api/creative/sessions/A/tasks',{kind:'generate'});
  state.session={session_id:'B'};state.task=task('B');finish(task('A'));await submitted;
  assert.equal(state.task.session_id,'B');assert.equal(state.tasks.get('A').session_id,'A');
});
