"""Narrow TCP relays for the network-disabled service container."""

from contextlib import contextmanager
from pathlib import Path
import selectors
import socket
import socketserver
import subprocess
import sys
from threading import Thread


class RelayRequest(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            with socket.socket(self.server.target_family, socket.SOCK_STREAM) as peer:
                peer.settimeout(10)
                peer.connect(self.server.target)
                with selectors.DefaultSelector() as ready:
                    ready.register(self.request, selectors.EVENT_READ, peer)
                    ready.register(peer, selectors.EVENT_READ, self.request)
                    while ready.get_map():
                        events = ready.select(timeout=60)
                        if not events:
                            break
                        for key, _ in events:
                            chunk = key.fileobj.recv(65536)
                            if chunk:
                                key.data.sendall(chunk)
                            else:
                                ready.unregister(key.fileobj)
                                key.data.shutdown(socket.SHUT_WR)
        except OSError:
            # Failed or closed connections are visible to the HTTP/SQL client.
            return


class _TcpRelay(socketserver.ThreadingTCPServer):
    daemon_threads = True


if hasattr(socketserver, "ThreadingUnixStreamServer"):
    class _UnixRelay(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True


@contextmanager
def relay(listener: tuple[str, int] | str, target: tuple[str, int] | str):
    if (isinstance(listener, str) or isinstance(target, str)) and not hasattr(socketserver, "ThreadingUnixStreamServer"):
        raise RuntimeError("Unix stream sockets are unavailable on this platform")
    server_type = _UnixRelay if isinstance(listener, str) else _TcpRelay
    with server_type(listener, RelayRequest) as server:
        server.target = target
        server.target_family = socket.AF_UNIX if isinstance(target, str) else socket.AF_INET
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


def main() -> int:
    # Invoked inside the container, with this file copied into the mounted bridge.
    bridge = Path(__file__).absolute().parent
    http_port, pg_port, *argv = sys.argv[1:]
    with relay(("127.0.0.1", int(pg_port)), str(bridge / "pg.sock")):
        with relay(str(bridge / "http.sock"), ("127.0.0.1", int(http_port))):
            return subprocess.call(argv, stdin=subprocess.DEVNULL)


if __name__ == "__main__":
    raise SystemExit(main())
