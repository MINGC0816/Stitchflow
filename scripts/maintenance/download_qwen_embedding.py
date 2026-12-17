"""Download the pinned official Qwen embedding weights into the existing models directory."""
import json
from app.paths import PROJECT_ROOT

REPOSITORY='Qwen/Qwen3-Embedding-0.6B'
REVISION='97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3'


def main():
    from huggingface_hub import snapshot_download
    folder=PROJECT_ROOT/'models/qwen3-embedding-0.6b'
    snapshot_download(REPOSITORY,revision=REVISION,local_dir=folder,
        allow_patterns=['config.json','model.safetensors','tokenizer.json','tokenizer_config.json','vocab.json','merges.txt','README.md'],max_workers=3)
    (folder/'deployment_source.json').write_text(json.dumps(dict(repository=REPOSITORY,revision=REVISION),indent=2),encoding='utf8')
    print('Qwen Embedding模型下载完成')

if __name__=='__main__':main()
