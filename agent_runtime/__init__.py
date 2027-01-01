"""CTF Arena sandboxed agent runtime (stdlib-only)."""

from .agent import Agent
from .config import AgentConfig, DEFAULT_SYSTEM_PROMPT
from .providers import (
    GatewayClient,
    MockProvider,
    ModelReply,
    ModelResponseError,
    ModelTransportError,
    ToolCall,
    parse_chat_response,
)
from .tools import (
    TOOLS,
    ControlPlaneSubmitter,
    MockSubmitter,
    ToolResult,
    ToolRunner,
)

__version__ = "0.1.0"

__all__ = [
    "Agent",
    "AgentConfig",
    "DEFAULT_SYSTEM_PROMPT",
    "GatewayClient",
    "MockProvider",
    "ModelReply",
    "ModelResponseError",
    "ModelTransportError",
    "ToolCall",
    "parse_chat_response",
    "TOOLS",
    "ControlPlaneSubmitter",
    "MockSubmitter",
    "ToolResult",
    "ToolRunner",
    "__version__",
]
