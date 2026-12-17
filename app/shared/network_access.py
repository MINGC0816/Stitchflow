"""Allow browser requests from this deployment's own HTTP origins only.

Originally the service ran directly on one workstation, so the host part of a
request could only ever be loopback, the machine name, or one of that machine's
own interface addresses. Behind a port mapping (a container published with
``-p``, a reverse proxy, or an SSH forward) the browser addresses a host that the
service process cannot see on its own interfaces: ``getsockname()`` reports the
container address, not the LAN address the browser typed. Such deployments set
``FASHION_ALLOWED_HOSTS`` to the exact origins users browse.

DNS rebinding stays blocked either way: a request is accepted only when its Host
is one this deployment can name in advance, and a browser Origin must equal that
Host exactly.
"""
import os
import socket
from functools import lru_cache
from urllib.parse import urlsplit


@lru_cache(maxsize=1)
def local_hosts():
    hosts = {'127.0.0.1', 'localhost', '::1'}
    for name in (socket.gethostname(), socket.getfqdn()):
        hosts.add(name.lower())
        try:
            hosts.update(info[4][0].lower() for info in socket.getaddrinfo(name, None))
        except OSError:
            pass
    return frozenset(hosts)


@lru_cache(maxsize=1)
def allowed_public_origins():
    """Hosts (optionally with a port) this deployment is published under.

    ``FASHION_ALLOWED_HOSTS`` is a comma separated list, for example
    ``192.168.0.133:8788,stitchflow.lan``. An entry with a port pins that exact
    ``host:port``; an entry without a port allows any port for that host.
    """
    raw = os.environ.get('FASHION_ALLOWED_HOSTS', '')
    hosts, pinned = set(), set()
    for item in raw.split(','):
        value = item.strip().lower()
        if not value:
            continue
        # Reject anything that is not a bare host or host:port before parsing,
        # so a stray scheme or path cannot smuggle an unchecked value in.
        if '://' in value or '/' in value:
            continue
        try:
            parts = urlsplit('http://' + value)
            hostname = (parts.hostname or '').lower()
            port = parts.port
        except ValueError:
            continue
        if not hostname:
            continue
        hosts.add(hostname)
        if port:
            pinned.add((hostname, port))
    return frozenset(hosts), frozenset(pinned)


def same_origin_request(handler):
    """Check the destination as well as Origin, preserving non-browser clients.

    Never accept arbitrary Host values: that would allow DNS rebinding. Browser
    requests must use the same address and port they loaded the page from.
    """
    host = handler.headers.get('Host', '')
    origin = handler.headers.get('Origin')
    try:
        destination = urlsplit('http://' + host)
        allowed = set(local_hosts())
        try:
            allowed.add(handler.connection.getsockname()[0].lower())
        except (AttributeError, OSError):
            pass
        if (not host or destination.username is not None or destination.password is not None or
                destination.path or destination.query or destination.fragment):
            return False
        port = destination.port or 80
        public_hosts, pinned = allowed_public_origins()
        pinned_here = (destination.hostname, port) in pinned
        if destination.hostname in allowed:
            # A local address must use the port this server actually listens on,
            # unless the deployment explicitly pins that host:port (a forward).
            if port != handler.server.server_port and not pinned_here:
                return False
        elif destination.hostname in public_hosts:
            if pinned_here:
                pass  # explicitly pinned, nothing more to check below
            # A published deployment may be reached on a different port than the
            # one it listens on locally; a configured host:port pins that exact
            # pair, while a bare host entry allows any published port.
            elif not any(h == destination.hostname for h, _ in pinned):
                pass  # bare host entry: any published port is fine
            else:
                return False
        else:
            return False
        if origin is None:
            return True
        source = urlsplit(origin)
        return (source.scheme == 'http' and source.hostname == destination.hostname and
                (source.port or 80) == port and
                source.username is None and source.password is None and
                not source.path and not source.query and not source.fragment)
    except ValueError:
        return False
