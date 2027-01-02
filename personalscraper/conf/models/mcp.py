"""The MCP server's settings."""

from personalscraper.conf.models._base import _StrictModel


class McpConfig(_StrictModel):
    """The MCP server, served by the web process at ``/mcp``.

    Attributes:
        enabled: Whether the endpoint exists. On, it answers nothing without an access key an account
            created; off, the address answers 404.
    """

    enabled: bool = True
