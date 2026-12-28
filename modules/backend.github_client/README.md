# github_client

A small GitHub HTTP client that spends as few API requests as it can.

- **Public API:** `GitHubClient`, `GitHubError`, `GitHubRateLimited`, `GraphQlBudget`, `PullRequestWatch`, `RateGate`, `Response`, `TokenResolver`, `api_urls`, `is_rate_limited`, `pull_request_state`, `repo_from_remote`, `retry_at_from_headers`, `shared_watch`, `summarize_checks`, `urllib_transport`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/github_client.py](../../src/grant_agent/github_client.py).
