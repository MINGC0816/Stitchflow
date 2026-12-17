import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.shared.network_access import same_origin_request


class NetworkAccessTest(unittest.TestCase):
    def request(self, host='192.168.0.109:8788', origin='http://192.168.0.109:8788'):
        headers = {'Host': host}
        if origin is not None:
            headers['Origin'] = origin
        handler = SimpleNamespace(headers=headers, server=SimpleNamespace(server_port=8788))
        with patch('app.shared.network_access.local_hosts', return_value={'127.0.0.1', 'localhost', '192.168.0.109', 'office-pc'}):
            return same_origin_request(handler)

    def test_lan_and_loopback_and_hostname(self):
        for host in ('192.168.0.109', '127.0.0.1', 'localhost', 'office-pc'):
            with self.subTest(host=host):
                self.assertTrue(self.request(host + ':8788', 'http://' + host + ':8788'))

    def test_non_browser_client(self):
        self.assertTrue(self.request(origin=None))

    def test_cross_origin_and_bad_ports(self):
        for origin in ('http://evil.example:8788', 'http://127.0.0.1:8788',
                       'http://192.168.0.109:9999', 'https://192.168.0.109:8788',
                       'null', 'http://user@192.168.0.109:8788',
                       'http://192.168.0.109:8788/path', 'http://192.168.0.109:bad'):
            with self.subTest(origin=origin):
                self.assertFalse(self.request(origin=origin))

    def test_untrusted_host_even_without_origin(self):
        for host in ('evil.example:8788', '192.168.0.109:9999', '',
                     'user@192.168.0.109:8788', '192.168.0.109:8788/path',
                     '192.168.0.109:bad'):
            with self.subTest(host=host):
                self.assertFalse(self.request(host, None))

    def test_socket_destination_supports_other_local_interfaces(self):
        handler = SimpleNamespace(
            headers={'Host': '192.168.1.10:8788', 'Origin': 'http://192.168.1.10:8788'},
            server=SimpleNamespace(server_port=8788),
            connection=SimpleNamespace(getsockname=lambda: ('192.168.1.10', 8788)))
        self.assertTrue(same_origin_request(handler))


if __name__ == '__main__':
    unittest.main()
