"""Local Qwen3-Embedding OpenAI-compatible endpoint with official last-token pooling."""
import argparse
import json
import threading
import sys
import os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from time import monotonic

from app.paths import PROJECT_ROOT


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-dir',type=Path,default=PROJECT_ROOT/'models/qwen3-embedding-0.6b')
    parser.add_argument('--port',type=int,default=8791)
    parser.add_argument('--device',choices=['cuda','cpu'],default='cuda')
    args=parser.parse_args()
    import torch
    from transformers import AutoTokenizer,AutoModel
    name='Qwen3-Embedding-0.6B';lock=threading.Lock()
    tokenizer=AutoTokenizer.from_pretrained(args.model_dir,local_files_only=True,padding_side='left')
    model=AutoModel.from_pretrained(args.model_dir,local_files_only=True,
                                   torch_dtype=torch.float16 if args.device=='cuda' else torch.float32,
                                   attn_implementation='sdpa').to(args.device).eval()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def send(self,value,status=200):
            data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        def do_GET(self):
            if self.path=='/health':self.send(dict(status='ok',model=name,device=args.device,dimension=1024,pid=os.getpid()))
            elif self.path=='/v1/models':self.send(dict(object='list',data=[dict(id=name,object='model',owned_by='local-qwen')]))
            else:self.send({'error':'not found'},404)
        def do_POST(self):
            if self.path!='/v1/embeddings':self.send({'error':'not found'},404);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=2_000_000:raise ValueError('请求容量超过2MB或为空')
                body=json.loads(self.rfile.read(size));inputs=body.get('input')
                if body.get('model')!=name:raise ValueError('本地服务只加载了'+name)
                if not isinstance(inputs,list) or not 1<=len(inputs)<=64 or any(not isinstance(t,str) or not t.strip() for t in inputs):raise ValueError('input须为1～64条非空字符串')
                if body.get('encoding_format','float')!='float' or body.get('dimensions',1024)!=1024:raise ValueError('本地接口输出1024维float向量')
                started=monotonic();vectors=[];tokens=0
                with lock,torch.inference_mode():
                    for offset in range(0,len(inputs),4):
                        encoded=tokenizer(inputs[offset:offset+4],padding=True,truncation=False,return_tensors='pt')
                        if encoded['input_ids'].shape[1]>8192:raise ValueError('单条输入超过8192 tokens，未截断')
                        tokens+=int(encoded['attention_mask'].sum())
                        encoded=encoded.to(args.device)
                        hidden=model(**encoded,use_cache=False).last_hidden_state
                        # Left padding: the final token is the actual final token for every item.
                        pooled=hidden[:,-1].float()
                        normalized=torch.nn.functional.normalize(pooled,p=2,dim=1)
                        if not torch.isfinite(normalized).all() or (normalized.norm(dim=1)==0).any():raise ValueError('模型输出无效')
                        vectors.extend(normalized.cpu().tolist())
                self.send(dict(object='list',model=name,data=[dict(object='embedding',index=i,embedding=vector) for i,vector in enumerate(vectors)],
                               usage=dict(prompt_tokens=tokens,total_tokens=tokens),elapsed_ms=round((monotonic()-started)*1000)))
            except ValueError as error:self.send({'error':str(error)},400)
            except Exception as error:
                print('Embedding inference failed: '+type(error).__name__,file=sys.stderr,flush=True)
                self.send({'error':'本地Embedding推理失败，请查看服务日志'},500)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'{name} ready on {args.device}, port {args.port}',flush=True)
    try:server.serve_forever()
    finally:server.server_close()

if __name__=='__main__':main()
