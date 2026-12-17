"""A dropped stream must be retried, but a bad request must not be.

Long generations get truncated by the provider when the socket sits idle. That
is a transport problem, not a prompt problem, so resending is correct; retrying
a 401 or an empty reply would just burn quota.
"""
import unittest
from unittest.mock import patch

from app.shared.llm_settings import LLMSettings


class TransientClassificationTests(unittest.TestCase):
    def test_dropped_stream_is_transient(self):
        for text in ('模型响应在传输完成前中断。',
                     '模型流式连接在结果生成完毕前中断。',
                     '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol',
                     'RemoteDisconnected: Remote end closed connection without response',
                     'Remote end closed connection without response',
                     '模型流式传输中断（curl 18）：curl: (18) transfer closed with outstanding read data remaining',
                     '模型请求失败：curl: (35) OpenSSL SSL_connect: SSL_ERROR_SYSCALL in connection to apinebula.ai:443',
                     'Connection reset by peer'):
            self.assertTrue(LLMSettings._transient(text), text)

    def test_real_errors_are_not_transient(self):
        for text in ('模型接口返回了空内容。',
                     '模型输出达到 Token 上限，未能完整生成结果。',
                     '模型配置无效，请先填写 API Key。',
                     '模型流式请求失败：invalid_request_error',
                     'V2模型响应未正常结束（截断/拒绝/格式异常）'):
            self.assertFalse(LLMSettings._transient(text), text)


class ChatRetryTests(unittest.TestCase):
    def setUp(self):
        self.llm = LLMSettings.__new__(LLMSettings)

    def _chat(self, errors):
        """Patch the single-shot call to fail `errors` times, then succeed."""
        calls = []

        def fake(*args, **kwargs):
            calls.append(1)
            if len(calls) <= len(errors):
                raise RuntimeError(errors[len(calls) - 1])
            return 'ok'

        with patch.object(LLMSettings, '_chat_once', side_effect=fake), \
                patch('app.shared.llm_settings.time.sleep', return_value=None):
            return calls, self.llm.chat([{'role': 'user', 'content': 'x'}])

    def test_dropped_stream_is_retried_then_succeeds(self):
        calls, result = self._chat(['模型响应在传输完成前中断。'])
        self.assertEqual(result, 'ok')
        self.assertEqual(len(calls), 2)

    def test_retries_are_capped(self):
        calls = []
        with patch.object(LLMSettings, '_chat_once',
                          side_effect=RuntimeError('模型响应在传输完成前中断。')) as fake, \
                patch('app.shared.llm_settings.time.sleep', return_value=None):
            with self.assertRaises(RuntimeError):
                self.llm.chat([{'role': 'user', 'content': 'x'}])
            self.assertEqual(fake.call_count, LLMSettings.RETRY_LIMIT + 1)

    def test_hard_error_fails_immediately(self):
        with patch.object(LLMSettings, '_chat_once',
                          side_effect=RuntimeError('模型接口返回了空内容。')) as fake, \
                patch('app.shared.llm_settings.time.sleep', return_value=None):
            with self.assertRaises(RuntimeError):
                self.llm.chat([{'role': 'user', 'content': 'x'}])
            self.assertEqual(fake.call_count, 1)


if __name__ == '__main__':
    unittest.main()
