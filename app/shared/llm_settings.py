"""Local, provider-neutral configuration for OpenAI-compatible language models."""

from __future__ import annotations

import json
import http.client
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


DEFAULTS = {
    'base_url': 'https://apinebula.cc/v1',
    'model': 'gpt-6-astra',
    'temperature': 0.3,
    'max_tokens': 4096,
    'timeout_seconds': 120,
}


class StructuredOutputUnsupported(RuntimeError):
    """Raised when a provider explicitly rejects a requested structured format."""


class LLMSettings:
    def __init__(self, database: Path):
        self.database = Path(database)
        self._create_table()

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def _create_table(self):
        with closing(self._connect()) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS llm_settings (
                setting_id INTEGER PRIMARY KEY CHECK (setting_id = 1),
                provider_name TEXT NOT NULL,
                website_url TEXT NOT NULL,
                base_url TEXT NOT NULL,
                api_key TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL,
                temperature REAL NOT NULL,
                max_tokens INTEGER NOT NULL,
                timeout_seconds INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            db.execute('''INSERT OR IGNORE INTO llm_settings
                (setting_id, provider_name, website_url, base_url, api_key, model,
                 temperature, max_tokens, timeout_seconds, updated_at)
                VALUES (1, ?, ?, ?, '', ?, ?, ?, ?, ?)''', (
                    'APINebula', 'https://apinebula.cc/', DEFAULTS['base_url'],
                    DEFAULTS['model'], DEFAULTS['temperature'], DEFAULTS['max_tokens'],
                    DEFAULTS['timeout_seconds'], self._now()))
            db.commit()

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec='seconds')

    @staticmethod
    def _url(value, label, *, allow_blank=False):
        value = str(value or '').strip()
        if allow_blank and not value:
            return ''
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError(f'{label}必须是完整的 http/https 地址。')
        if parsed.query or parsed.fragment:
            raise ValueError(f'{label}不能包含查询参数或锚点。')
        return value.rstrip('/')

    def get(self, *, include_key=False):
        with closing(self._connect()) as db:
            row = dict(db.execute('SELECT * FROM llm_settings WHERE setting_id=1').fetchone())
        row.pop('setting_id', None)
        row.pop('provider_name', None)
        row.pop('website_url', None)
        if not include_key:
            key = row.pop('api_key', '')
            row['has_api_key'] = bool(key)
        return row

    def validate(self, values, *, existing=None, require_key=False):
        if not isinstance(values, dict):
            raise ValueError('模型配置格式不正确。')
        current = dict(existing or self.get(include_key=True))
        model = str(values.get('model', current['model'])).strip()
        if not 1 <= len(model) <= 120 or any(ch.isspace() for ch in model):
            raise ValueError('模型名称不能为空或包含空格。')
        base_url = self._url(values.get('base_url', current['base_url']), 'API Base URL')
        try:
            temperature = float(values.get('temperature', current['temperature']))
            max_tokens = int(values.get('max_tokens', current['max_tokens']))
            timeout = int(values.get('timeout_seconds', current['timeout_seconds']))
        except (TypeError, ValueError):
            raise ValueError('模型参数必须是有效数字。') from None
        if not 0 <= temperature <= 2:
            raise ValueError('Temperature 必须在 0～2 之间。')
        if not 1 <= max_tokens <= 100000:
            raise ValueError('最大输出 Token 必须在 1～100000 之间。')
        if not 5 <= timeout <= 600:
            raise ValueError('请求超时必须在 5～600 秒之间。')
        api_key = current.get('api_key', '')
        if 'api_key' in values and str(values.get('api_key') or '').strip():
            api_key = str(values['api_key']).strip()
        if values.get('clear_api_key') is True:
            api_key = ''
        if len(api_key) > 1000:
            raise ValueError('API Key 长度不正确。')
        if require_key and not api_key:
            raise ValueError('请先填写 API Key。')
        return {
            'base_url': base_url,
            'api_key': api_key,
            'model': model,
            'temperature': temperature,
            'max_tokens': max_tokens,
            'timeout_seconds': timeout,
        }

    def save(self, values):
        clean = self.validate(values)
        clean['updated_at'] = self._now()
        with closing(self._connect()) as db:
            db.execute('''UPDATE llm_settings SET base_url=:base_url, api_key=:api_key,
                model=:model, temperature=:temperature, max_tokens=:max_tokens,
                timeout_seconds=:timeout_seconds, updated_at=:updated_at
                WHERE setting_id=1''', clean)
            db.commit()
        return self.get()

    @staticmethod
    def _error_message(error, *, body=None):
        if isinstance(error, HTTPError):
            detail = ''
            try:
                if body is None:
                    body = error.read(8192)
                payload = json.loads(body.decode('utf-8', 'replace'))
                detail = payload.get('error', {})
                if isinstance(detail, dict):
                    detail = detail.get('message') or detail.get('code') or ''
                detail = str(detail)
            except Exception:
                detail = ''
            suffix = f'：{detail[:240]}' if detail else ''
            return f'模型接口返回 HTTP {error.code}{suffix}'
        if isinstance(error, URLError):
            return f'无法连接模型接口：{str(error.reason)[:200]}'
        return str(error).splitlines()[0][:300]

    @staticmethod
    def _rejects_structured_output(body):
        """Recognize explicit unsupported-format errors without surfacing provider text."""
        try:
            payload = json.loads(body.decode('utf-8', 'replace'))
        except (AttributeError, TypeError, ValueError):
            return False
        if not isinstance(payload, dict):
            return False
        detail = payload.get('error', payload)
        if isinstance(detail, dict):
            detail = ' '.join(value for key, value in detail.items()
                              if key in ('message', 'code', 'type', 'param', 'parameter', 'field', 'field_name')
                              and isinstance(value, str))
        if not isinstance(detail, str):
            return False
        text = detail.lower()
        mentions_format = 'response_format' in text or 'json_schema' in text
        rejects_format = any(marker in text for marker in (
            'unsupported',
            'not supported',
            'not support',
            'unrecognized',
            'unknown parameter',
            'unknown field',
            'unknown argument',
            'extra field',
            'unexpected field',
        ))
        return mentions_format and rejects_format

    # Transport failures that mean "the connection died mid-answer", not "the
    # request was wrong". The provider drops long generations on an idle socket,
    # so resending the same prompt is the correct recovery: the work is stateless.
    TRANSIENT = (
        '模型响应在传输完成前中断',
        '模型流式连接在结果生成完毕前中断',
        '模型流式传输中断',
        'UNEXPECTED_EOF_WHILE_READING',
        'EOF occurred in violation of protocol',
        'SSL_ERROR_SYSCALL',
        'SSL_connect',
        '[SSL:',
        'RemoteDisconnected',
        'Remote end closed connection without response',
        'Connection reset',
        'Connection aborted',
        'Broken pipe',
        'Tunnel connection failed',
        'Errno 104',
        'Errno 110',
        'timed out',
        'curl: (18)',
        'curl: (28)',
        'curl: (35)',
        'curl: (52)',
        'curl: (55)',
        'curl: (56)',
    )
    RETRY_LIMIT = 3

    @staticmethod
    def _enable_keepalive(response):
        """Enable 15s TCP keepalive on real sockets so NAT/portproxy/Clash tunnels never drop during long LLM reasoning."""
        try:
            fp = getattr(response, 'fp', None)
            raw = getattr(fp, 'raw', fp)
            sock = getattr(raw, '_sock', None)
            if sock is not None and hasattr(sock, 'setsockopt'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                if hasattr(socket, 'TCP_KEEPIDLE'):
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 15)
                if hasattr(socket, 'TCP_KEEPINTVL'):
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
                if hasattr(socket, 'TCP_KEEPCNT'):
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
        except Exception:
            pass

    @classmethod
    def _transient(cls, reason):
        text = str(reason)
        return any(token in text for token in cls.TRANSIENT)

    def chat(self, messages, *, token_limit=None, overrides=None, response_callback=None,
             stream=True, response_format=None, return_envelope=False):
        """Retry a dropped stream a couple of times before giving up.

        A long generation can exceed how long the provider keeps an idle socket
        open; the reply is truncated mid-flight with IncompleteRead or an OpenSSL
        EOF. Regexing that as a hard failure wasted an 11-minute generation, so
        transient transport errors are retried with a short backoff.
        """
        attempt = 0
        while True:
            try:
                return self._chat_once(messages, token_limit=token_limit, overrides=overrides,
                                       response_callback=response_callback, stream=stream,
                                       response_format=response_format,
                                       return_envelope=return_envelope)
            except RuntimeError as error:
                if attempt >= self.RETRY_LIMIT or not self._transient(error):
                    raise
                attempt += 1
                time.sleep(min(2 ** attempt, 8))

    def _chat_once(self, messages, *, token_limit=None, overrides=None, response_callback=None,
                   stream=True, response_format=None, return_envelope=False):
        # Keep the legacy keyword compatible while enforcing streaming transport
        # for every generation request. Callers still receive a complete result.
        stream = True
        config = self.validate(overrides or {}, require_key=True)
        limit = config['max_tokens'] if token_limit is None else min(int(token_limit), config['max_tokens'])
        endpoint = config['base_url'] + '/chat/completions'
        payload = {
            'model': config['model'],
            'messages': messages,
            'temperature': config['temperature'],
            'max_tokens': limit,
        }
        if response_format is not None:
            payload['response_format'] = response_format
        if stream:
            payload['stream'] = True
        request = Request(endpoint, method='POST', data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Authorization': f"Bearer {config['api_key']}",
                                   'Content-Type': 'application/json',
                                   'Accept': 'text/event-stream, application/json' if stream else 'application/json',
                                   'Accept-Encoding': 'identity',
                                   'Connection': 'close',
                                   'User-Agent': 'FashionCopyWorkbench/0.4.8'})
        try:
            with urlopen(request, timeout=config['timeout_seconds']) as response:
                self._enable_keepalive(response)
                if stream and response.headers.get_content_type() == 'text/event-stream':
                    result = self._read_chat_stream(response)
                else:
                    result = self._read_json_tolerant(response)
        except TimeoutError:
            raise RuntimeError(f'等待模型响应超过 {config["timeout_seconds"]} 秒。') from None
        except http.client.IncompleteRead:
            raise RuntimeError('模型响应在传输完成前中断。') from None
        except HTTPError as error:
            try:
                body = error.read(8192)
            except Exception:
                body = b''
            if (response_format is not None and error.code in (400, 422)
                    and self._rejects_structured_output(body)):
                raise StructuredOutputUnsupported('模型接口不支持请求的结构化输出格式。') from None
            raise RuntimeError(self._error_message(error, body=body)) from None
        except (URLError, TimeoutError, OSError, ssl.SSLError) as error:
            # APINebula may close OpenSSL connections without a TLS close_notify.
            # On Windows, retry that transport failure through Schannel/curl.
            if 'UNEXPECTED_EOF_WHILE_READING' in str(error):
                return self.chat_curl(messages, token_limit=limit, overrides=config,
                                      stream=stream, response_callback=response_callback,response_format=response_format,
                                      return_envelope=return_envelope)
            raise RuntimeError(self._error_message(error)) from None
        if response_callback:
            try:
                reasoning = result['choices'][0]['message'].get('reasoning_content')
            except (KeyError, IndexError, TypeError, AttributeError):
                reasoning = None
            response_callback(reasoning if isinstance(reasoning, str) else None)
        return result if return_envelope else self._chat_content(result)

    @staticmethod
    def _chat_content(result):
        try:
            content = result['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError):
            raise RuntimeError('模型接口返回的数据格式不正确。') from None
        content = LLMSettings._content_text(content).strip()
        if not content:
            raise RuntimeError('模型接口返回了空内容。')
        return content

    @staticmethod
    def _content_text(content):
        if isinstance(content, list):
            return ''.join(str(part.get('text', '')) for part in content if isinstance(part, dict))
        return str(content or '')

    @staticmethod
    def _stream_events(lines):
        event = []
        for raw in lines:
            line = raw.decode('utf-8') if isinstance(raw, bytes) else raw
            line = line.rstrip('\r\n').removeprefix('\ufeff')
            if line.startswith('data:'):
                event.append(line[5:].removeprefix(' '))
            elif not line and event:
                yield '\n'.join(event)
                event.clear()
        if event:
            yield '\n'.join(event)

    @classmethod
    def _read_chat_stream(cls, lines):
        content, reasoning = [], []
        finished = False
        final_reason = None
        usage = None
        for event in cls._stream_events(lines):
            if event == '[DONE]':
                finished = True
                break
            try:
                payload = json.loads(event)
            except (ValueError, TypeError):
                raise RuntimeError('模型流式响应的数据格式不正确。') from None
            if not isinstance(payload, dict):
                raise RuntimeError('模型流式响应的数据格式不正确。')
            if payload.get('error'):
                error = payload['error']
                detail = error.get('message', '') if isinstance(error, dict) else str(error)
                raise RuntimeError('模型流式请求失败：' + str(detail)[:240])
            if payload.get('usage') is not None:usage=payload['usage']
            choices = payload.get('choices')
            if not choices:
                continue
            if not isinstance(choices, list) or not isinstance(choices[0], dict):
                raise RuntimeError('模型流式响应的数据格式不正确。')
            choice = choices[0]
            delta = choice.get('delta') or choice.get('message') or {}
            if not isinstance(delta, dict):
                raise RuntimeError('模型流式响应的数据格式不正确。')
            content.append(cls._content_text(delta.get('content')))
            reasoning.append(cls._content_text(delta.get('reasoning_content')))
            finish_reason = choice.get('finish_reason')
            if finish_reason:final_reason=finish_reason
            if finish_reason == 'length':
                raise RuntimeError('模型输出达到 Token 上限，未能完整生成结果。')
            finished = finished or bool(finish_reason)
        if not finished:
            raise RuntimeError('模型流式连接在结果生成完毕前中断。')
        result={'choices': [{'finish_reason': final_reason or 'stop', 'message': {'content': ''.join(content),
                                         'reasoning_content': ''.join(reasoning) or None}}]}
        if usage is not None:result['usage']=usage
        return result

    def chat_curl(self, messages, *, token_limit=None, overrides=None, stream=True,
                  response_callback=None,response_format=None,return_envelope=False,
                  force_nonstream=False):
        """Use Windows Schannel for gateways that break Python/OpenSSL."""
        stream = not force_nonstream
        config = self.validate(overrides or {}, require_key=True)
        limit = config['max_tokens'] if token_limit is None else min(int(token_limit), config['max_tokens'])
        payload = {'model': config['model'], 'messages': messages,
                   'temperature': config['temperature'], 'max_tokens': limit}
        if response_format is not None:
            payload['response_format']=response_format
        payload['stream'] = stream
        accept = 'text/event-stream, application/json' if stream else 'application/json'
        executable = shutil.which('curl.exe') or shutil.which('curl')
        if not executable:
            raise RuntimeError('系统没有可用的兼容网络客户端。')
        timeout = config['timeout_seconds']
        try:
            with tempfile.TemporaryDirectory() as folder:
                header_file = Path(folder) / 'headers.txt'
                body_file = Path(folder) / 'body.json'
                header_file.write_text('Authorization: Bearer ' + config['api_key'] + '\n'
                    f'Content-Type: application/json\nAccept: {accept}\n'
                    'Accept-Encoding: identity\nConnection: close\n'
                    'User-Agent: FashionCopyWorkbench/0.4.8\n', encoding='utf-8')
                body_file.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
                command = [executable,'--silent','--show-error','--fail-with-body',
                    '--ipv4','--http1.1','--keepalive-time','15','--tcp-nodelay',
                    '--request','POST','--header','@'+str(header_file),
                    '--data-binary','@'+str(body_file),'--max-time',str(timeout),
                    '--connect-timeout','15',config['base_url']+'/chat/completions']
                completed = subprocess.run(command,
                    text=True,capture_output=True,timeout=timeout+5,check=False,encoding='utf-8')
                # A TLS handshake failure happens before an HTTP request reaches
                # the model. Retry once with TLS 1.2; keep certificate validation.
                if completed.returncode==35 and not completed.stdout.strip():
                    completed = subprocess.run(command[:-1]+['--tlsv1.2','--tls-max','1.2',command[-1]],
                        text=True,capture_output=True,timeout=timeout+5,check=False,encoding='utf-8')
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f'无法连接模型接口：{str(error).splitlines()[0][:200]}') from None
        if stream and completed.stdout.lstrip().startswith(('data:', ':', 'event:')):
            try:
                result = self._read_chat_stream(completed.stdout.splitlines())
            except RuntimeError as error:
                if completed.returncode:
                    detail=completed.stderr.strip().splitlines()
                    raise RuntimeError(f'模型流式传输中断（curl {completed.returncode}）：'+
                        (detail[0][:200] if detail else str(error))) from None
                raise
        else:
            try:
                result = json.loads(completed.stdout)
            except ValueError:
                if completed.returncode:
                    detail = completed.stdout.strip() or completed.stderr.strip()
                    raise RuntimeError('模型请求失败：'+str(detail)[:240]) from None
                raise RuntimeError('模型接口返回的数据格式不正确。') from None
        if completed.returncode and isinstance(result, dict) and result.get('error'):
            if response_format is not None and self._rejects_structured_output(completed.stdout.encode('utf-8')):
                raise StructuredOutputUnsupported('模型接口不支持请求的结构化输出格式。')
            error = result['error']
            detail = error.get('message') if isinstance(error, dict) else error
            raise RuntimeError('模型请求失败：'+str(detail)[:240])
        if response_callback:
            try:
                reasoning = result['choices'][0]['message'].get('reasoning_content')
            except (KeyError, IndexError, TypeError, AttributeError):
                reasoning = None
            response_callback(reasoning if isinstance(reasoning, str) else None)
        return result if return_envelope else self._chat_content(result)

    def list_models(self, overrides):
        config = self.validate(overrides or {}, require_key=True)
        result = self._models_via_urllib(config)
        rows = result.get('data') if isinstance(result, dict) else None
        if not isinstance(rows, list):
            raise RuntimeError('模型列表接口返回的数据格式不正确。')
        models = []
        for row in rows:
            model_id = row.get('id') if isinstance(row, dict) else row if isinstance(row, str) else None
            model_id = str(model_id or '').strip()
            if model_id and model_id not in models:
                models.append(model_id)
        if not models:
            raise RuntimeError('模型列表为空，请直接输入模型名称。')
        return {'models': sorted(models, key=str.lower), 'count': len(models)}

    def _models_via_urllib(self, config):
        request = Request(config['base_url'] + '/models', method='GET',
                          headers={'Authorization': f"Bearer {config['api_key']}",
                                   'Accept': 'application/json',
                                   'Accept-Encoding': 'identity',
                                   'Connection': 'close',
                                   'User-Agent': 'FashionCopyWorkbench/0.4.8'})
        try:
            with urlopen(request, timeout=config['timeout_seconds']) as response:
                result = self._read_json_tolerant(response)
        except (HTTPError, URLError, TimeoutError, OSError, ssl.SSLError) as error:
            # APINebula's /models response can close the OpenSSL connection
            # without a TLS close_notify. Chat completions are unaffected.
            # On Windows, retry only that transport failure through Schannel.
            if 'UNEXPECTED_EOF_WHILE_READING' not in str(error):
                raise RuntimeError(self._error_message(error)) from None
            return self._models_via_curl(config)
        return result

    @staticmethod
    def _read_json_tolerant(response):
        """Keep a complete body when a gateway omits TLS close_notify."""
        chunks, total, eof_error = [], 0, None
        while True:
            try:
                chunk = response.read(65536)
            except http.client.IncompleteRead as error:
                chunk = error.partial
                eof_error = error
            except ssl.SSLError as error:
                chunk = b''
                eof_error = error
            if chunk:
                chunks.append(chunk)
                total += len(chunk)
                if total > 10 * 1024 * 1024:
                    raise RuntimeError('模型列表响应过大。')
            if eof_error or not chunk:
                break
        payload = b''.join(chunks)
        try:
            return json.loads(payload.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            if eof_error:
                raise eof_error
            raise RuntimeError('模型列表接口返回的数据格式不正确。') from None

    def _models_via_curl(self, config):
        executable = shutil.which('curl.exe') or shutil.which('curl')
        if not executable:
            raise RuntimeError('模型列表连接被中断，且系统没有可用的兼容网络客户端。')
        headers = ('Authorization: Bearer ' + config['api_key'] + '\n'
                   'Accept: application/json\nAccept-Encoding: identity\n'
                   'Connection: close\nUser-Agent: FashionCopyWorkbench/0.4.8\n')
        timeout = min(config['timeout_seconds'], 30)
        try:
            completed = subprocess.run([
                executable, '--silent', '--show-error', '--fail-with-body',
                '--ipv4', '--http1.1', '--request', 'GET', '--header', '@-', '--max-time',
                str(timeout), '--connect-timeout', '10', config['base_url'] + '/models'],
                input=headers, text=True, capture_output=True,
                timeout=timeout + 5, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f'无法连接模型接口：{str(error).splitlines()[0][:200]}') from None
        if completed.returncode:
            detail = completed.stdout.strip() or completed.stderr.strip()
            try:
                payload = json.loads(completed.stdout)
                info = payload.get('error', {}) if isinstance(payload, dict) else {}
                detail = info.get('message') if isinstance(info, dict) else detail
            except (ValueError, TypeError):
                pass
            raise RuntimeError(f'模型列表请求失败：{str(detail)[:240]}')
        try:
            return json.loads(completed.stdout)
        except ValueError:
            raise RuntimeError('模型列表接口返回的数据格式不正确。') from None

    def test_connection(self, overrides):
        clean = self.validate(overrides or {}, require_key=True)
        content = self.chat([{'role': 'user', 'content': '只回复 OK'}], token_limit=8, overrides=clean)
        return {'ok': True, 'model': clean['model'],
                'message': f'连接成功，模型返回：{content[:40]}'}

    def _get_json_url(self, url, *, api_key=None, timeout=12):
        headers = {
            'Accept': 'application/json',
            'Accept-Encoding': 'identity',
            'Connection': 'close',
            'User-Agent': 'FashionCopyWorkbench/0.4.8',
        }
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        request = Request(url, method='GET', headers=headers)
        with urlopen(request, timeout=timeout) as response:
            return self._read_json_tolerant(response)

    def check_balance(self, overrides=None):
        """Query account/token balance from OpenAI-compatible relays (NewAPI / OneAPI / OpenAI billing)."""
        clean = self.validate(overrides or {}, require_key=True)
        parsed = urlsplit(clean['base_url'])
        origin = f'{parsed.scheme}://{parsed.netloc}'
        api_key = clean['api_key']
        timeout = min(int(clean.get('timeout_seconds') or 15), 15)

        quota_per_unit = 500000.0
        currency = 'USD'
        symbol = '$'
        provider_name = parsed.netloc
        try:
            status_payload = self._get_json_url(f'{origin}/api/status', timeout=min(timeout, 8))
            sdata = status_payload.get('data') if isinstance(status_payload, dict) else None
            if isinstance(sdata, dict):
                qpu = float(sdata.get('quota_per_unit') or 0)
                if qpu > 0:
                    quota_per_unit = qpu
                disp = str(sdata.get('quota_display_type') or '').upper().strip()
                if disp == 'CNY':
                    currency, symbol = 'CNY', '¥'
                elif disp == 'USD':
                    currency, symbol = 'USD', '$'
                elif disp == 'CUSTOM' and sdata.get('custom_currency_symbol'):
                    currency = disp
                    symbol = str(sdata.get('custom_currency_symbol'))
                if sdata.get('system_name'):
                    provider_name = str(sdata['system_name']).strip()
        except Exception:
            pass

        # 1. Preferred: NewAPI / OneAPI /api/usage/token (exact remaining/used/granted quota & token name)
        try:
            token_payload = self._get_json_url(f'{origin}/api/usage/token', api_key=api_key, timeout=timeout)
            tdata = token_payload.get('data') if isinstance(token_payload, dict) else None
            if isinstance(tdata, dict) and ('total_available' in tdata or 'total_used' in tdata):
                available = round(float(tdata.get('total_available') or 0) / quota_per_unit, 4)
                used = round(float(tdata.get('total_used') or 0) / quota_per_unit, 4)
                granted = round(float(tdata.get('total_granted') or 0) / quota_per_unit, 4)
                return {
                    'ok': True,
                    'provider': provider_name,
                    'token_name': str(tdata.get('name') or '').strip(),
                    'currency': currency,
                    'symbol': symbol,
                    'available': available,
                    'used': used,
                    'granted': granted,
                    'unlimited_quota': bool(tdata.get('unlimited_quota')),
                    'expires_at': int(tdata.get('expires_at') or 0),
                    'low_balance': available < 5.0,
                    'critical_balance': available < 1.0,
                    'source': 'token_usage',
                }
        except HTTPError as error:
            if error.code in (401, 403):
                raise RuntimeError(self._error_message(error)) from None
        except Exception:
            pass

        # 2. Fallback: OpenAI-style /v1/dashboard/billing/subscription + /usage
        sub, usage = None, None
        last_err = None
        for base in dict.fromkeys([clean['base_url'], origin + '/v1']):
            try:
                sub = self._get_json_url(f'{base}/dashboard/billing/subscription', api_key=api_key, timeout=timeout)
                break
            except HTTPError as error:
                if error.code in (401, 403):
                    raise RuntimeError(self._error_message(error)) from None
                last_err = error
            except Exception as error:
                last_err = error
        for base in dict.fromkeys([clean['base_url'], origin + '/v1']):
            try:
                usage = self._get_json_url(f'{base}/dashboard/billing/usage', api_key=api_key, timeout=timeout)
                break
            except Exception as error:
                last_err = error

        if isinstance(sub, dict) or isinstance(usage, dict):
            hard_limit = float((sub or {}).get('hard_limit_usd') or (sub or {}).get('soft_limit_usd') or 0)
            used = round(float((usage or {}).get('total_usage') or 0) / 100.0, 4)
            is_unlimited_cap = hard_limit >= 10_000_000
            available = None if (hard_limit <= 0 or is_unlimited_cap) else round(max(0.0, hard_limit - used), 4)
            granted = None if (hard_limit <= 0 or is_unlimited_cap) else round(hard_limit, 4)
            return {
                'ok': True,
                'provider': provider_name,
                'token_name': '',
                'currency': currency,
                'symbol': symbol,
                'available': available,
                'used': used,
                'granted': granted,
                'unlimited_quota': is_unlimited_cap,
                'expires_at': int((sub or {}).get('access_until') or 0),
                'low_balance': available is not None and available < 5.0,
                'critical_balance': available is not None and available < 1.0,
                'source': 'billing_dashboard',
            }

        if last_err is not None:
            raise RuntimeError('当前中转站暂不支持自动查询余额（' + self._error_message(last_err) + '）')
        raise RuntimeError('当前中转站暂不支持自动查询余额。')
