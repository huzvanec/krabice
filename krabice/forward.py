"""Make one web server in a krabice available on the computer's 127.0.0.1.

Runs as its own small process: forward.py <container pid> <port in krabice> <port on computer>.
It listens on the computer, then joins the krabice's network, and ends together with the krabice.
"""

import asyncio
import os
import socket
import sys


async def copy(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()
    except (OSError, RuntimeError):
        writer.close()


async def main(process: int, inside: int, outside: int) -> None:
    krabice = os.pidfd_open(process)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", outside))
    listener.listen(64)
    os.setns(krabice, os.CLONE_NEWUSER | os.CLONE_NEWNET)

    async def serve(reader, writer):
        for address in ("127.0.0.1", "::1"):
            try:
                there, back = await asyncio.open_connection(address, inside)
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
    asyncio.get_running_loop().add_reader(krabice, ended.set)
    server = await asyncio.start_server(serve, sock=listener)
    print("ready", flush=True)
    os.dup2(os.open(os.devnull, os.O_RDWR), 1)
    await ended.wait()
    server.close()
    os._exit(0)


if __name__ == "__main__":
    try:
        asyncio.run(main(*map(int, sys.argv[1:4])))
    except OSError as error:
        sys.exit(f"{error.strerror}")
