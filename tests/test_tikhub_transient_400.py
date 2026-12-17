"""The provider returns a generic 400 for calls it simply failed to run.

Measured on 小红书 get_user_posted_notes: ~5% of valid calls (including TikHub's
own demo parameters) answer 400 "Request failed. Please retry." A single one
used to abort a whole profile collection, and the UI blamed the API key.
"""
import unittest
from unittest.mock import patch

from app.collection.tikhub_client import TikHubClient, TikHubError


class CallRetryTests(unittest.TestCase):
    def setUp(self):
        self.client = TikHubClient.__new__(TikHubClient)

    def _run(self, failures):
        calls = []

        def fake(self_, method, endpoint, *, params=None, body=None):
            calls.append(1)
            if len(calls) <= failures:
                raise TikHubError('TikHub HTTP 400：调用失败；请检查接口权限及账户状态。')
            return {'ok': True}

        with patch.object(TikHubClient, '_call_once', fake), \
                patch('app.collection.tikhub_client.time.sleep', return_value=None):
            return calls, self.client._call('GET', '/x')

    def test_transient_400_is_retried(self):
        calls, result = self._run(1)
        self.assertEqual(result, {'ok': True})
        self.assertEqual(len(calls), 2)

    def test_retries_are_capped(self):
        with patch.object(TikHubClient, '_call_once',
                          side_effect=TikHubError('TikHub HTTP 400：调用失败')) as fake, \
                patch('app.collection.tikhub_client.time.sleep', return_value=None):
            with self.assertRaises(TikHubError):
                self.client._call('GET', '/x')
            self.assertEqual(fake.call_count, TikHubClient.CALL_RETRIES + 1)

    def test_transient_timeout_and_5xx_are_retried(self):
        for msg in ('TikHub 网络请求失败：timed out', 'TikHub HTTP 503：接口暂时无法完成该请求'):
            calls = []
            def fake(self_, method, endpoint, *, params=None, body=None, _msg=msg):
                calls.append(1)
                if len(calls) == 1:
                    raise TikHubError(_msg)
                return {'ok': True}
            with patch.object(TikHubClient, '_call_once', fake), \
                    patch('app.collection.tikhub_client.time.sleep', return_value=None):
                result = self.client._call('GET', '/x')
            self.assertEqual(result, {'ok': True})
            self.assertEqual(len(calls), 2)


class NoRetryTests(unittest.TestCase):
    def setUp(self):
        self.client = TikHubClient.__new__(TikHubClient)

    def test_auth_and_quota_errors_fail_immediately(self):
        for message in ('TikHub HTTP 401：API Key 无效或未激活',
                        'TikHub HTTP 402：TikHub 余额不足',
                        'TikHub HTTP 403：接口无权限或账号未通过验证',
                        'TikHub HTTP 429：请求频率限制',
                        'TikHub 没有返回有效的 JSON。'):
            with patch.object(TikHubClient, '_call_once',
                              side_effect=TikHubError(message)) as fake, \
                    patch('app.collection.tikhub_client.time.sleep', return_value=None):
                with self.assertRaises(TikHubError):
                    self.client._call('GET', '/x')
                self.assertEqual(fake.call_count, 1, message)


class ErrorMessageTests(unittest.TestCase):
    """A generic 400 must not send the user chasing permissions that are fine."""

    def _message(self, code):
        from urllib.error import HTTPError
        import io
        err = HTTPError('http://x', code, 'msg', {}, io.BytesIO(b'{}'))
        client = TikHubClient.__new__(TikHubClient)
        client.key = "test-key"
        client.transport = None
        client.api_requests = 0
        client.capture_raw = False
        client.raw_response_files = []
        client.raw_capture_warnings = []
        client.transport = lambda *a, **k: (_ for _ in ()).throw(err)
        with patch.object(TikHubClient, 'TRANSIENT_400', 'disabled-token'), \
                patch.object(TikHubClient, '_archive_response', lambda *a, **k: None):
            with self.assertRaises(TikHubError) as caught:
                client._call_once('GET', '/x')
        return str(caught.exception)

    def test_generic_400_does_not_blame_credentials(self):
        message = self._message(400)
        self.assertNotIn('权限及账户状态', message)
        self.assertIn('与账号权限无关', message)

    def test_named_errors_keep_their_hint(self):
        self.assertIn('API Key 无效', self._message(401))
        self.assertIn('余额不足', self._message(402))


if __name__ == '__main__':
    unittest.main()
