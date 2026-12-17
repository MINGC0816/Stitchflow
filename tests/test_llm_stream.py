import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from app.shared.llm_settings import LLMSettings


class ModelResponse(io.BytesIO):
    def __init__(self, data, mime):
        super().__init__(data.encode('utf-8'))
        self.headers = Message()
        self.headers['Content-Type'] = mime


class ModelStreamTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.llm = LLMSettings(Path(folder.name) / 'test.db')
        self.config = {'api_key': 'unit-test-key', 'timeout_seconds': 120}

    def test_stream_joins_json_fragments_and_keeps_reasoning_separate(self):
        payloads = [
            {'choices': [{'delta': {'reasoning_content': '先分析'}}]},
            {'choices': [{'delta': {'content': '{"sample":'}}]},
            {'choices': [{'delta': {'content': '1}'}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'total_tokens': 3}},
        ]
        stream = ': keep-alive\n\n' + ''.join(
            'data: ' + json.dumps(payload, ensure_ascii=False) + '\n\n' for payload in payloads
        ) + 'data: [DONE]\n\n'
        reasoning = []
        with patch('app.shared.llm_settings.urlopen', return_value=ModelResponse(stream, 'text/event-stream')) as opened:
            output = self.llm.chat([], overrides=self.config, response_callback=reasoning.append, return_envelope=True)
        request = opened.call_args.args[0]
        self.assertIs(json.loads(request.data)['stream'], True)
        self.assertIn('text/event-stream', request.get_header('Accept'))
        self.assertEqual(json.loads(output['choices'][0]['message']['content']), {'sample': 1})
        self.assertEqual(output['choices'][0]['finish_reason'], 'stop')
        self.assertEqual(output['usage'], {'total_tokens': 3})
        self.assertEqual(reasoning, ['先分析'])

    def test_stream_request_accepts_a_regular_json_response(self):
        data = json.dumps({'choices': [{'message': {'content': '{"ok":true}'}}]})
        with patch('app.shared.llm_settings.urlopen', return_value=ModelResponse(data, 'application/json')):
            self.assertEqual(self.llm.chat([], overrides=self.config), '{"ok":true}')

    def test_connection_uses_the_streaming_default(self):
        stream = 'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        with patch('app.shared.llm_settings.urlopen', return_value=ModelResponse(stream, 'text/event-stream')) as opened:
            self.assertTrue(self.llm.test_connection(self.config)['ok'])
        self.assertIs(json.loads(opened.call_args.args[0].data)['stream'], True)

    def test_curl_transport_defaults_to_streaming(self):
        def run(command, **options):
            body = Path(command[command.index('--data-binary') + 1].removeprefix('@'))
            self.assertIs(json.loads(body.read_text(encoding='utf-8'))['stream'], True)
            stream = 'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
            return CompletedProcess(command, 0, stdout=stream, stderr='')

        with patch('app.shared.llm_settings.shutil.which', return_value='curl.exe'), patch('app.shared.llm_settings.subprocess.run', side_effect=run):
            self.assertEqual(self.llm.chat_curl([], overrides=self.config), 'OK')

    def test_legacy_nonstreaming_flag_also_uses_streaming_transport(self):
        data = json.dumps({'choices': [{'message': {'content': 'OK'}}]})
        with patch('app.shared.llm_settings.urlopen', return_value=ModelResponse(data, 'application/json')) as opened:
            self.assertEqual(self.llm.chat([], overrides=self.config, stream=False), 'OK')
        self.assertIs(json.loads(opened.call_args.args[0].data)['stream'], True)

    def test_json_mode_survives_curl_transport(self):
        def run(command,**options):
            body=Path(command[command.index('--data-binary')+1].removeprefix('@'))
            self.assertEqual({'type':'json_object'},json.loads(body.read_text(encoding='utf-8'))['response_format'])
            return CompletedProcess(command,0,stdout='{"choices":[{"message":{"content":"{}"}}]}',stderr='')
        with patch('app.shared.llm_settings.shutil.which',return_value='curl.exe'),patch('app.shared.llm_settings.subprocess.run',side_effect=run):
            self.assertEqual('{}',self.llm.chat_curl([],overrides=self.config,response_format={'type':'json_object'}))

    def test_reports_truncated_stream_and_timeout(self):
        incomplete = 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        # A truncated stream is retried now, so each attempt needs a fresh body;
        # the assertion covers the exhausted-retries case: it must still raise.
        with patch('app.shared.llm_settings.urlopen',
                   side_effect=lambda *a, **k: ModelResponse(incomplete, 'text/event-stream')):
            with self.assertRaisesRegex(RuntimeError, '生成完毕前中断'):
                self.llm.chat([], overrides=self.config, stream=True)
        with patch('app.shared.llm_settings.urlopen', side_effect=TimeoutError('read timed out')):
            with self.assertRaisesRegex(RuntimeError, '等待模型响应超过 120 秒'):
                self.llm.chat([], overrides=self.config, stream=True)

    def test_curl_partial_stream_reports_transport_error_without_echoing_content(self):
        partial='data: {"choices":[{"delta":{"content":"private source words"}}]}\n\n'
        with patch('app.shared.llm_settings.shutil.which',return_value='curl.exe'),patch(
                'app.shared.llm_settings.subprocess.run',return_value=CompletedProcess([],28,stdout=partial,stderr='curl: (28) timeout')):
            with self.assertRaisesRegex(RuntimeError,'流式传输中断.*curl 28') as caught:
                self.llm.chat_curl([],overrides=self.config)
        self.assertNotIn('private source words',str(caught.exception))

    def test_curl_keeps_complete_model_result_when_socket_close_times_out(self):
        stream='data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n'
        with patch('app.shared.llm_settings.shutil.which',return_value='curl.exe'),patch(
                'app.shared.llm_settings.subprocess.run',return_value=CompletedProcess([],28,stdout=stream,stderr='curl: (28) timeout')):
            self.assertEqual(self.llm.chat_curl([],overrides=self.config),'OK')

    def test_curl_retries_only_empty_tls_handshake_once_with_tls12(self):
        stream='data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n'
        replies=[CompletedProcess([],35,stdout='',stderr='SSL/TLS connection failed'),CompletedProcess([],0,stdout=stream,stderr='')]
        with patch('app.shared.llm_settings.shutil.which',return_value='curl.exe'),patch(
                'app.shared.llm_settings.subprocess.run',side_effect=replies) as run:
            self.assertEqual(self.llm.chat_curl([],overrides=self.config),'OK')
        self.assertEqual(run.call_count,2)
        self.assertIn('--tls-max',run.call_args_list[1].args[0])
        self.assertNotIn('--insecure',run.call_args_list[1].args[0])

    def test_explicit_curl_json_fallback_disables_streaming(self):
        reply = json.dumps({'choices': [{'message': {'content': 'OK'}, 'finish_reason': 'stop'}]})
        def run(command, **options):
            path = Path(command[command.index('--data-binary') + 1].removeprefix('@'))
            self.assertIs(json.loads(path.read_text(encoding='utf-8'))['stream'], False)
            return CompletedProcess(command, 0, stdout=reply, stderr='')
        with patch('app.shared.llm_settings.shutil.which', return_value='curl.exe'), patch(
                'app.shared.llm_settings.subprocess.run', side_effect=run):
            self.assertEqual(self.llm.chat_curl([], overrides=self.config, force_nonstream=True), 'OK')
