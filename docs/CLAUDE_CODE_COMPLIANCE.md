# Claude Code integration boundary

Neyvia invokes the official `claude` executable as a user-owned child process.
It does not extract, copy, translate, or reuse OAuth tokens from Codex, ChatGPT,
or another subscription product.

## Supported authentication

- Official Claude Code login with a Claude subscription or Anthropic Console.
- `ANTHROPIC_API_KEY` supplied to the child process by the operator.
- Amazon Bedrock or Google Vertex AI using Claude Code's documented flags and
  ambient enterprise credentials.
- An operator-owned gateway that implements Anthropic's Messages API and uses
  its own gateway credential. A custom base URL must use the explicit
  `anthropic-gateway` or `enterprise-gateway` profile mode.
- An explicit `cliproxy` profile may launch the official Claude Code executable
  against Neyvia's loopback-only CLIProxyAPI service. CLIProxyAPI owns its
  upstream provider authentication; it is never reported as a Claude account.

Generic OpenAI-compatible URLs remain rejected because Claude Code needs an
Anthropic Messages-compatible client route. The narrowly named CLIProxyAPI mode
is accepted only on loopback and uses a separate private client credential.

## What Claude Code may do

You choose this for each chat, and a chat keeps your choice.

- **Read only** (also Plan): it can use Read, Glob and Grep. It cannot change a file or run a command.
- **Ask first**: it asks before each file edit and each command. You allow or refuse every one.
- **Workspace** (also Accept edits): it edits files without asking. In a Neyvia chat that runs on Claude Code it also
  runs commands and uses the web without asking (Read, Glob, Grep, Edit, Write, Bash, WebFetch, WebSearch). In a chat
  of your own Claude Code app, opened in Neyvia, it still asks before most commands.
- **Full access**: Claude Code's own permission checks are off. It can do whatever your account on this computer can.

A new Neyvia chat is Read only until you choose something else, or Full access if you turned on "Full access to this
PC" for every chat. Your own Claude Code chats start the way Claude Code is set up on this computer. A mission you start
works like Workspace. Neyvia's own tools follow Neyvia's permission rules in every mode.

A turn has no step limit: it runs until the work is done or you stop it. Neyvia keeps the chat history, approvals,
memory and records outside Claude Code.

## Operator setup

1. Install the official package: `npm install -g --allow-scripts=@anthropic-ai/claude-code @anthropic-ai/claude-code`.
2. Use `claude auth login`, an Anthropic API key, Bedrock, or Vertex.
3. Verify with `claude auth status` and `claude --version`.
4. Select Claude Code in Neyvia and run a bounded read-only conversation before
   authorizing file-editing missions.

For another-model route, keep plain `claude` unchanged, authenticate
CLIProxyAPI's chosen upstream separately, and select the visible CLIProxyAPI
profile (or use the `claudex` wrapper).

Official references:

- https://docs.anthropic.com/en/docs/claude-code/getting-started
- https://docs.anthropic.com/en/docs/claude-code/cli-usage
- https://docs.anthropic.com/en/docs/claude-code/llm-gateway
