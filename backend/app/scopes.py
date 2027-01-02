"""What Sheets' hub service accounts may be given (AMY-116): every API route and MCP tool
belongs to a scope. The main key isn't limited."""

from amy_common.hub_accounts import HubAccounts
from amy_common.scopes import NEVER, PUBLIC, TOOLS, Scope, ScopeMap

SCOPES = ScopeMap(
    [
        Scope("files:read", "Read workbooks", "Workbooks, sheets, history, exports, live changes"),
        Scope("files:write", "Change workbooks", "Create, edit, import, delete and restore"),
        Scope("ai:use", "Use writing help", "Ask, explain and fill with AI"),
    ],
    [
        *HubAccounts.RULES,
        ("POST /api/auth/*", PUBLIC),
        ("GET /api/suite/trash", "files:read"),
        ("* /api/suite/trash/*", "files:write"),
        ("GET /api/files", "files:read"),
        ("GET /api/search", "files:read"),
        ("GET /api/create", "files:read"),
        ("POST /api/create/*", "files:write"),
        ("* /api/files/*", "files:write"),
        ("* /api/backup*", NEVER),
        ("* /api/export*", NEVER),
        ("* /api/settings*", NEVER),
        ("* /api/people", NEVER),
        ("* /api/people/suggest", NEVER),
        ("* /api/shares*", NEVER),
        ("GET /mcp", PUBLIC),
        ("POST /mcp", TOOLS),
        ("GET /api/system", "files:read"),
        ("GET /api/events", "files:read"),
        ("* /api/workbooks/*/presence", "files:read"),
        ("GET /api/workbooks*", "files:read"),
        ("* /api/workbooks*", "files:write"),
        ("POST /api/import", "files:write"),
        ("* /api/ai/*", "ai:use"),
    ],
    tools=[
        ("list_*", "files:read"),
        ("read_*", "files:read"),
        ("calculate", "files:read"),
        ("*", "files:write"),
    ],  # fmt: skip
)
