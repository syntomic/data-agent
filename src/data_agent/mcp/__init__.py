"""MCP 协议层(README §3.6)。需要 `pip install data-agent[mcp]`。"""

__all__ = ["build_server"]


def build_server(*args, **kwargs):
    from data_agent.mcp.server import build_server as _b

    return _b(*args, **kwargs)
