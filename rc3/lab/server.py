"""Candidate adapter for official MCP Python SDK 1.30.0; not deployment approved."""
import json
import os
import time
from lab_core import Policy, Gate, health, cpl
from pydantic import BaseModel, ConfigDict


class HealthResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    synthetic_only: bool
    production: str
    model_calls: int
    build: str


class CPLResult(HealthResult):
    cost: int
    leads: int
    cpl: float


def create_app():
    policy = Policy.from_env(os.environ)
    if policy.public:
        raise RuntimeError('PUBLIC_DEPLOYMENT_NO_GO')
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations
    mcp = FastMCP('MAS Lab HTTPS', stateless_http=True, json_response=True,
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                      allowed_hosts=[policy.host], allowed_origins=[policy.origin]))
    def log(name):
        print(json.dumps({'time':int(time.time()),'tool':name,'status':'OK','build':policy.build}), flush=True)
    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def mas_lab_health() -> HealthResult:
        """Return fixed synthetic lab status, not production telemetry. No arguments."""
        result = HealthResult(**health(policy))
        log('mas_lab_health')
        return result
    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def mas_lab_cpl() -> CPLResult:
        """Return a fixed synthetic CPL calculation. No arguments."""
        result = CPLResult(**cpl(policy))
        log('mas_lab_cpl')
        return result
    return Gate(mcp.streamable_http_app(), policy)
