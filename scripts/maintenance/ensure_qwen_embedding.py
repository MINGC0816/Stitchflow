"""Start the optional local embedding service, waiting once for readiness."""
import json
import os
import subprocess
import argparse
from pathlib import Path
from urllib.request import urlopen
from app.paths import PROJECT_ROOT
from app.shared.venv_python import venv_python


def ensure(root=PROJECT_ROOT,*,port=8791,device='cuda'):
    root=Path(root).resolve()
    if type(port) is not int or not 1<=port<=65535 or device not in ('cuda','cpu'):
        raise ValueError('本地Embedding端口或设备无效')
    try:
        with urlopen(f'http://127.0.0.1:{port}/health',timeout=2) as response:
            health=json.load(response)
    except OSError:
        health=None
    if health is not None:
        if health.get('model')!='Qwen3-Embedding-0.6B' or health.get('status')!='ok':
            raise RuntimeError(str(port)+'端口不是预期的Qwen Embedding服务')
        return dict(status='ready',reused=True,model=health['model'])
    python=venv_python(root,'qwen-embedding-env')
    if not python.is_file() or not (root/'models/qwen3-embedding-0.6b/model.safetensors').is_file():
        raise RuntimeError('本地Embedding依赖或模型尚未安装')
    logs=root/('data/video_match_v2/local-embedding'+('' if port==8791 else '-'+str(port)));logs.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ);env['PYTHONPATH']=''
    with (logs/'server.stderr.log').open('ab') as error:
        child=subprocess.Popen([str(python),'-m','scripts.maintenance.qwen_embedding_server','--port',str(port),'--device',device],cwd=root,env=env,
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=error,text=True,encoding='utf8',
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        (logs/'server.pid').write_text(str(child.pid),encoding='utf8')
        line=child.stdout.readline().strip()  # Blocking readiness event, no status polling.
        child.stdout.close()
    if not line.startswith('Qwen3-Embedding-0.6B ready on '):
        raise RuntimeError('本地Embedding未返回就绪消息，请查看server.stderr.log')
    result=dict(status='ready',reused=False,pid=child.pid,message=line)
    (logs/'startup.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8791)
    parser.add_argument('--device',choices=('cuda','cpu'),default='cuda')
    args=parser.parse_args()
    print(json.dumps(ensure(port=args.port,device=args.device),ensure_ascii=False))
