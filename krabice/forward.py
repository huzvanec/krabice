"""Pass one port along between the computer and a krabice, in one of two directions.

Runs as a service of the owner's systemd, named after the krabice and the port. It ends with the krabice.

    forward.py krabice-to-host <container pid> <port inside> <port on the computer> [network]
        A web server inside becomes available on the computer: only there, or for all devices in the network.
    forward.py host-to-krabice <container pid> <port>
        A server on the computer's own 127.0.0.1 becomes available inside, at the same port.
"""

import asyncio
import os
import socket
import sys


def enter(process: int) -> None:
    """From now on, new connections of this program are made inside the krabice."""
    os.setns(process, os.CLONE_NEWUSER | os.CLONE_NEWNET)


def listen(address: str, port: int) -> socket.socket:
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((address, port))
    listener.listen(64)
    return listener


def listen_inside(process: int, port: int) -> socket.socket:
    """A child process makes the socket inside and hands it over, so this program can stay outside."""
    ours, theirs = socket.socketpair()
    child = os.fork()
    if not child:
        try:
            enter(process)
            listener = listen("127.0.0.1", port)
            socket.send_fds(theirs, [b"ok"], [listener.fileno()])
        finally:
            os._exit(0)
    theirs.close()
    _, sockets, *_ = socket.recv_fds(ours, 16, 1)
    os.waitpid(child, 0)
    if not sockets:
        sys.exit(f"Port {port} is already used inside.")
    return socket.socket(fileno=sockets[0])


def tell_systemd() -> None:
    """Now the port is open, so `krabice` doesn't have to wait any longer."""
    if place := os.environ.get("NOTIFY_SOCKET"):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.connect("\0" + place[1:] if place.startswith("@") else place)
            notify.send(b"READY=1")


async def copy(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except (OSError, RuntimeError):
        writer.close()


async def serve(listener: socket.socket, process: int, port: int) -> None:
    async def connected(reader, writer):
        for address in ("127.0.0.1", "::1"):
            try:
                there, back = await asyncio.open_connection(address, port)
                break
            except OSError:
                continue
        else:
            writer.close()
            return
        await asyncio.gather(copy(reader, back), copy(there, writer))
        writer.close()
        back.close()

    ended = asyncio.Event()
    asyncio.get_running_loop().add_reader(process, ended.set)  # readable once the krabice has stopped
    await asyncio.start_server(connected, sock=listener)
    tell_systemd()
    await ended.wait()
    os._exit(0)


if __name__ == "__main__":
    way, pid, port, *more = sys.argv[1:]
    try:
        krabice = os.pidfd_open(int(pid))
        if way == "krabice-to-host":
            listener = listen("0.0.0.0" if more[1:] == ["network"] else "127.0.0.1", int(more[0]))
            enter(krabice)
        else:
            listener = listen_inside(krabice, int(port))
        asyncio.run(serve(listener, krabice, int(port)))
    except OSError as error:
        sys.exit(error.strerror)
