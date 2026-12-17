"""Local demo/mock model marker shared by seed and transport.

This is deliberately not a real provider integration: the transport intercepts
exactly this base URL and returns a clearly labelled canned response so a fresh
local database can prove the submit → run → settle loop without model keys.
"""
DEMO_MOCK_BASE_URL = "http://127.0.0.1:9/mock"
DEMO_MOCK_NOTICE = "【DEMO/MOCK 模型 · 非真实模型】"
