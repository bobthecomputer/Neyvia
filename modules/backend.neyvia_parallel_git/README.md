# neyvia_parallel_git

Git effects for Parallel; all removal is confined to this run's worktree root.

- **Public API:** `Astray`, `GitError`, `add_worktree`, `ahead`, `branch_of`, `cache_files`, `checkout`, `clean`, `commit_of`, `conflict_sides`, `conflicted`, `dirty`, `fast_forward`, `follow_head`, `forget_worktree`, `git`, `inner_projects`, `loose`, `marks`, `marks_committed`, `merged`, `merging`, `moved_to`, `named`, `only_there`, `owned_worktree`, `print_of`, `purge_caches`, `put_back`, `remove_worktree`, `shown`, `staged`, `stamp`, `tracked_links`, `unlink_reparse_points`, `unsent`, `verify_resolution`, `worktree_status`, `worktrees`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `parallel.done-reason`, `parallel.orphan-settle`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.folder_moves](../backend.folder_moves/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_parallel_git.py](../../src/grant_agent/neyvia_parallel_git.py).
