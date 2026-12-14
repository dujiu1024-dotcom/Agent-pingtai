"""Trusted plugin tool handlers.

Each module in this subpackage should import and call
:func:`agent_platform.tools.registry_tools.register_tool_def` at import
time to register its :class:`ToolDefinition`. Example::

    # agent_platform/tools/handlers/query_sales.py
    from agent_platform.tools.gateway import ToolDefinition
    from agent_platform.approval.policy import RiskLevel
    from agent_platform.tools.registry_tools import register_tool_def

    async def _sales_handler(arguments):
        ...

    register_tool_def(ToolDefinition(
        name="query_sales",
        handler=_sales_handler,
        risk=RiskLevel.READ_ONLY,
        description="查询销售数据",
        allowed_roles=("*",),
    ))

Core handlers defined in ``registry_tools.py`` itself are immutable — plugins
may not overwrite names that collide with core entries. The auto-discovery
runs once at ``registry_tools`` module import time.
"""
