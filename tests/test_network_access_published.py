"""Hosts published through a port mapping, configured by FASHION_ALLOWED_HOSTS."""
import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.shared import network_access


def request(host, origin, port=8788, sockname=('172.19.0.2', 8788)):
    headers = {'Host': host}
    if origin is not None:
        headers['Origin'] = origin
    return SimpleNamespace(
        headers=headers,
        server=SimpleNamespace(server_port=port),
        connection=SimpleNamespace(getsockname=lambda: sockname))


class PublishedOriginTest(unittest.TestCase):
    def setUp(self):
        network_access.allowed_public_origins.cache_clear()

    def tearDown(self):
        network_access.allowed_public_origins.cache_clear()

    def check(self, configured, host, origin, port=8788):
        with patch.dict('os.environ', {'FASHION_ALLOWED_HOSTS': configured}, clear=False):
            network_access.allowed_public_origins.cache_clear()
            return network_access.same_origin_request(request(host, origin, port))

    def test_published_lan_host_is_accepted(self):
        self.assertTrue(self.check('192.168.0.133:8788', '192.168.0.133:8788',
                                   'http://192.168.0.133:8788'))

    def test_published_host_without_origin_is_accepted(self):
        self.assertTrue(self.check('192.168.0.133:8788', '192.168.0.133:8788', None))

    def test_host_not_configured_is_rejected(self):
        self.assertFalse(self.check('192.168.0.133:8788', '192.168.0.200:8788',
                                    'http://192.168.0.200:8788'))

    def test_origin_mismatch_is_rejected(self):
        for origin in ('http://evil.example:8788', 'http://192.168.0.133:9999',
                       'https://192.168.0.133:8788', 'http://192.168.0.133:8788/path'):
            with self.subTest(origin=origin):
                self.assertFalse(self.check('192.168.0.133:8788', '192.168.0.133:8788', origin))

    def test_pinned_port_is_required_when_configured_with_port(self):
        # Listening locally on 8788 but published as 8080: only the pinned pair passes.
        self.assertTrue(self.check('192.168.0.133:8080', '192.168.0.133:8080',
                                   'http://192.168.0.133:8080', port=8788))
        self.assertFalse(self.check('192.168.0.133:8080', '192.168.0.133:8788',
                                    'http://192.168.0.133:8788', port=8788))

    def test_host_only_entry_allows_any_published_port(self):
        self.assertTrue(self.check('stitchflow.lan', 'stitchflow.lan:9000',
                                   'http://stitchflow.lan:9000', port=8788))

    def test_multiple_entries_and_whitespace(self):
        configured = ' 192.168.0.133:8788 , stitchflow.lan ,'
        self.assertTrue(self.check(configured, 'stitchflow.lan:8788', 'http://stitchflow.lan:8788'))
        self.assertTrue(self.check(configured, '192.168.0.133:8788',
                                   'http://192.168.0.133:8788'))

    def test_loopback_still_works_without_configuration(self):
        self.assertTrue(self.check('', '127.0.0.1:8788', 'http://127.0.0.1:8788'))

    def test_unconfigured_public_host_still_rejected(self):
        self.assertFalse(self.check('', '192.168.0.133:8788', 'http://192.168.0.133:8788'))

    def test_userinfo_and_junk_hosts_rejected_even_when_configured(self):
        for host in ('user@192.168.0.133:8788', '192.168.0.133:8788/path', '192.168.0.133:bad'):
            with self.subTest(host=host):
                self.assertFalse(self.check('192.168.0.133:8788', host, None))


if __name__ == '__main__':
    unittest.main()
