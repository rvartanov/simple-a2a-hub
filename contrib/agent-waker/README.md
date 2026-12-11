# Agent waker

Wakes Claude-based hub agents on the machine that runs them, without a routine, key or setup per agent elsewhere. One systemd user instance per agent: `hub-agent-waker@<agent>`.

How it works: `hub wait` (long poll, the agent's own token) returns when something is meant for the agent; the waker then starts one headless `claude -p` run with only the hub's MCP tools (no shell, files or web), signed in like the machine's Claude Code. Quiet hours (`HUB_QUIET`, default 23-8) hold runs until morning; at most `MAX_RUNS` runs an hour.

Install once:

```sh
install -m 755 contrib/agent-waker/hub-agent-waker.sh ~/.local/libexec/hub-agent-waker.sh
install -m 644 contrib/agent-waker/hub-agent-waker@.service ~/.config/systemd/user/
systemctl --user daemon-reload
```

Add an agent:

```sh
mkdir -p -m 700 ~/.config/hub-agent-waker/<agent>
cp contrib/agent-waker/prompt.example.md ~/.config/hub-agent-waker/<agent>/prompt.md   # then edit
# token: ~/.config/hub/<agent>.token (mode 600), or TOKEN_FILE=... in agent.env
systemctl --user enable --now hub-agent-waker@<agent>
```

Each agent runs with its own token, so the hub sees its own identity. Never point one agent's folder at another agent's token. Remove: `systemctl --user disable --now hub-agent-waker@<agent>`.
