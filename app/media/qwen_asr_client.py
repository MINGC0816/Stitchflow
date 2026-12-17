"""Client for the isolated, persistent Qwen3-ASR worker process."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import uuid
from pathlib import Path

from app.shared.venv_python import venv_python


class QwenASRError(RuntimeError):
    pass


class QwenASRClient:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.python = venv_python(self.root, 'qwen-asr-env')
        self.worker = Path(__file__).with_name('qwen_asr_worker.py')
        self.model = self.root / 'models' / 'qwen3-asr-1.7b'
        self.aligner = self.root / 'models' / 'qwen3-forced-aligner-0.6b'
        self.process = None
        self.lock = threading.Lock()
        self.log_handle = None

    def available(self):
        return (self.python.is_file() and self.worker.is_file()
                and (self.model / 'config.json').is_file()
                and (self.aligner / 'config.json').is_file())

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=5)
        if self.log_handle:self.log_handle.close()

    def _start(self):
        if self.process and self.process.poll() is None:
            return
        if not self.available():
            raise QwenASRError('Qwen3-ASR 本地环境或模型尚未安装完整。')
        log_dir = self.root / 'data' / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_handle = (log_dir / 'qwen-asr-worker.log').open('a', encoding='utf-8')
        environment = os.environ.copy()
        environment.update({'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1'})
        # The web server's PYTHONPATH includes deps, whose packages can shadow
        # the compatible versions installed in the ASR virtual environment.
        self.process = subprocess.Popen(
            [str(self.python), '-I', '-X', 'utf8', '-u', str(self.worker)],
            cwd=str(self.root), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log_handle, text=True, encoding='utf-8', errors='replace',
            bufsize=1, env=environment,
        )

    def _send(self, request: dict, stage=None):
        with self.lock:
            self._start()
            request_id = uuid.uuid4().hex
            payload = dict(request, id=request_id, model_dir=str(self.model), aligner_dir=str(self.aligner))
            try:
                self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
                self.process.stdin.flush()
                while True:
                    line = self.process.stdout.readline()
                    if not line:
                        raise QwenASRError('Qwen3-ASR Worker 意外退出，请查看本地日志。')
                    try:
                        message = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if message.get('id') != request_id:
                        continue
                    if message.get('type') == 'progress':
                        if stage:
                            stage(message.get('stage') or 'Qwen3-ASR 正在处理')
                    elif message.get('type') == 'error':
                        raise QwenASRError(message.get('error') or 'Qwen3-ASR 识别失败。')
                    elif message.get('type') == 'result':
                        return message
            except (BrokenPipeError, OSError) as error:
                raise QwenASRError('无法与 Qwen3-ASR Worker 通信。') from error

    def transcribe(self, wav: Path, stage=None):
        return self._send({'action': 'transcribe', 'audio': str(Path(wav).resolve())}, stage=stage)

    def align(self, wav: Path, text: str, language: str = 'Chinese'):
        return self._send({'action': 'align', 'audio': str(Path(wav).resolve()), 'text': str(text or ''), 'language': language})

    def align_batch(self, items: list[dict], language: str = 'Chinese'):
        norm = [{'audio': str(Path(it['audio']).resolve()), 'text': str(it.get('text') or '')} for it in items]
        return self._send({'action': 'align', 'items': norm, 'language': language})


_CLIENTS = {}
_CLIENTS_LOCK = threading.Lock()


def client_for(root: Path):
    key = str(Path(root).resolve())
    with _CLIENTS_LOCK:
        if key not in _CLIENTS:
            _CLIENTS[key] = QwenASRClient(Path(root))
        return _CLIENTS[key]


def close_clients():
    with _CLIENTS_LOCK:
        for client in _CLIENTS.values():client.close()
