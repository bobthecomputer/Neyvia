"""Connection cards derive from the harness registry and fixed auth descriptors."""
from typing import Any
from .harness_registry import HARNESS_SPECS

SPECS: tuple[dict[str, Any], ...] = (
    {"id": "claude-code", "label": "Claude Code", "about": "Your Claude plan, through Claude Code.", "harness": "claude-code",
     "command": "claude", "app": "claude-code", "signin": ["claude", "auth", "login"], "signinLabel": "Sign in with Claude",
     "install": "npm install -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code", "proofModel": "claude-haiku-5-5", "docs": "https://code.claude.com/docs/en/quickstart"},
    {"id": "codex", "label": "Codex", "about": "Your ChatGPT plan, through Codex.", "harness": "codex",
     "command": "codex", "app": "codex", "signin": ["codex", "login"], "signinLabel": "Sign in with ChatGPT",
     "install": "npm install -g @openai/codex", "proofModel": "", "docs": "https://developers.openai.com/codex/cli"},
    {"id": "opencode", "label": "OpenCode", "about": "Open-source coding agent with your own providers.", "harness": "opencode",
     "command": "opencode", "app": "opencode", "signin": ["opencode", "auth", "login"], "signinLabel": "Connect a provider",
     "install": "npm install -g --allow-scripts=opencode-ai opencode-ai", "proofModel": "", "docs": "https://opencode.ai/docs"},
    {"id": "kimi-code", "label": "Kimi Code", "about": "Moonshot's Kimi coding agent.", "harness": "kimi-code",
     "command": "kimi", "app": None, "nativeProof": True, "signin": ["kimi", "login"], "signinLabel": "Sign in with Kimi",
     "install": "uv tool install kimi-cli", "proofModel": "", "docs": "https://moonshotai.github.io/kimi-cli/"},
    {"id": "gptme", "label": "gptme", "about": "Terminal agent that uses your API keys.", "harness": "gptme",
     "command": "gptme", "app": None, "nativeProof": True, "signin": None, "install": "uv tool install gptme", "proofModel": "", "docs": "https://gptme.org/docs/"},
)
# One plain line for each agent a person may not know, also for the ones harness_connections.extend_specs adds. The registry's own descriptions are written for developers.
ABOUT = {
    "hermes": "Nous Research's open-source agent, with your own providers.",
    "openclaw": "Open agent you can reach from your chat apps.",
    "grok-build": "xAI's coding agent, with an API key.",
    "cursor": "Cursor's coding agent, with your Cursor account.",
    "prime-agent": "Prime Intellect's agent for long runs.",
    "pi": "Small open coding agent for many providers.",
    "deepseek-harness": "DeepSeek's coding agent, an early preview.",
    "antigravity": "Your Google AI Pro or Ultra plan, through Google's Antigravity. Off until you accept the risk on its card.",
    "neyvia-agent": "Neyvia's own agent, built in. Works with a plan, a key or a model on this computer.",
    "fluxio-hybrid": "Splits one job between several agents: one plans, one does the work, one checks it.",
    "rook": "Looks for security holes in systems you own or may test. It is not a chat agent.",
    "wallbreaker": "Tests whether an AI model can be talked into breaking its rules, for models you may test. It is not a chat agent.",
}
_existing = {row["id"] for row in SPECS}
SPECS += tuple({"id": row.harness_id, "label": row.label, "about": ABOUT.get(row.harness_id, row.description),
    "harness": row.harness_id, "command": row.command_name,
    # Antigravity starts real Neyvia chats (connected app "antigravity"), so its card can run Test it (24 Nov).
    # Prime Agent keeps its sign-in to itself: Test it is the only way to see whether it works.
    "app": row.harness_id if row.harness_id in {"antigravity", "prime-agent"} else None, "signin": None,
    "install": "", "proofModel": "", "docs": row.docs_url}
    for row in HARNESS_SPECS if row.harness_id not in _existing
    and row.harness_id not in {"neyvia-agent", "fluxio-hybrid"} and not row.security_only)
SPECS += ({"id": "github", "label": "GitHub", "about": "Your repositories through GitHub's own sign-in.",
    "harness": "github", "command": "gh", "app": None, "signin": None, "install": "GitHub's official release (github.com/cli/cli)",
    "proofModel": "", "docs": "https://cli.github.com/"},)
