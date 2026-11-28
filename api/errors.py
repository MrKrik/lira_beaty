"""Общие помощники HTTP-слоя."""

from aiohttp import web


def err(msg, status=400):
    return web.json_response({"error": msg}, status=status)
