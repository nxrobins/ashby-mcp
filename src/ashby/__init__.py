import asyncio

from . import server

__all__ = ["main", "server"]


def main():
    asyncio.run(server.run())
