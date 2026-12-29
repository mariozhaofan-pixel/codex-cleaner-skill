"""Agent registry, home resolution and item filters from codex-clean 1.8.0.
Copyright (c) 2026 Merlin-Arthur05. See LICENSE.codex-clean.
Only inventory and filter definitions are imported. See codex_clean.py for local policy.
"""
from __future__ import annotations
import os
import tempfile
from pathlib import Path

VERSION = "1.8.0"


AGENTS = {
    "codex": {
        "label": "Codex",
        "home_env": "CODEX_HOME",
        "home_rel": ".codex",
        "deletable": [
            ("tmp", ".tmp", "desc.tmp"),
            ("tmp2", "tmp", "desc.tmp2"),
            ("plugin-cache", "plugins/cache", "desc.plugin-cache"),
        ],
        "dbs": [
            ("logs-db", "logs_2.sqlite", "desc.logs-db"),
            ("state-db", "state_5.sqlite", "desc.state-db"),
            ("threads-db", "thread_history_1.sqlite", "desc.threads-db"),
            ("queue-db", "queue_1.sqlite", "desc.queue-db"),
            ("goals-db", "goals_1.sqlite", "desc.goals-db"),
            ("memories-db", "memories_1.sqlite", "desc.memories-db"),
        ],
        "protected": [
            "sessions", "config.toml", "auth.json", "backups", "backups_state",
            "cc-switch-model-catalog.json", "rules", "skills",
        ],
        "rebuild_db": None,
        "discover_dbs": False,
        "capabilities": {"vacuum": True, "rebuild_logs": False},
        # Desktop ships as an Appx package, hence the dotted name.
        "procs": ["codex", "openai.codex", "chatgpt"],
    },
    "claude-code": {
        "label": "Claude Code",
        "home_env": "CLAUDE_HOME",
        "home_rel": ".claude",
        # Conversations are JSONL; no fixed DB list -> databases are discovered
        # at runtime (see the LIMITATIONS block above).
        "deletable": [
            ("claude-cache", "cache", "desc.claude-cache"),
            ("claude-debug", "debug", "desc.claude-debug"),
            ("claude-shell-snapshots", "shell-snapshots", "desc.claude-snapshots"),
            ("claude-statsig", "statsig", "desc.claude-statsig"),
        ],
        "dbs": [],
        "protected": [
            "projects", "memory", "plugins", "skills", "settings.json", "config.json",
            "backups", "sessions", "ide", "history.jsonl",
        ],
        "rebuild_db": None,
        "discover_dbs": True,
        "capabilities": {"vacuum": True, "rebuild_logs": False},
        "procs": ["claude"],
    },
    "pi": {
        "label": "Pi",
        "home_env": "PI_AGENT_HOME",
        "home_rel": ".pi/agent",
        # Verified against pi source (packages/coding-agent/src/config.ts and
        # core/package-manager.ts). ~/.pi/agent holds sessions/, skills/,
        # extensions/, npm/ (node_modules of user-installed packages), git/
        # (cloned packages), bin/, tools/, prompts/, themes/, settings.json,
        # trust.json, auth.json, models.json, models-store.json, AGENTS.md,
        # SYSTEM.md -- all user data, all protected.
        # Regenerable: tmp/ (incl. tmp/extensions/<hash> package checkouts) and
        # the debug log. cache/ and logs/ are not documented by pi; they are
        # kept as best-effort entries and only touched if they actually exist.
        "deletable": [
            ("pi-cache", "cache", "desc.pi-cache"),
            ("pi-tmp", "tmp", "desc.pi-tmp"),
            ("pi-logs", "logs", "desc.pi-logs"),
            ("pi-debug-log", "pi-debug.log", "desc.pi-debug-log"),
        ],
        "dbs": [],
        "protected": [
            "sessions", "skills", "extensions", "npm", "git", "bin", "tools",
            "prompts", "themes", "settings.json", "trust.json", "auth.json",
            "AGENTS.md", "SYSTEM.md", "models.json", "models-store.json",
        ],
        "rebuild_db": None,
        "discover_dbs": True,
        "capabilities": {"vacuum": True, "rebuild_logs": False},
        "procs": ["pi"],
    },
    "opencode": {
        "label": "opencode",
        # opencode spreads its data across SEVERAL XDG roots, so it needs the
        # extra-roots mechanism (see `roots`) instead of a single home dir.
        "home_env": "XDG_DATA_HOME",
        "home_rel": ".local/share",
        "home_sub": "opencode",
        # Verified against opencode source (packages/core/src/global.ts) and
        # xdg-basedir@5.1.0, the version it declares. xdg-basedir 5.x has NO
        # macOS/Windows fallback, so the XDG roots are used verbatim on every
        # platform: on Windows the data dir is ~/.local/share/opencode, NOT
        # %LOCALAPPDATA%. Counter-intuitive, hence spelled out here.
        #   data  = $XDG_DATA_HOME/opencode  | ~/.local/share/opencode
        #   cache = $XDG_CACHE_HOME/opencode | ~/.cache/opencode
        #   tmp   = os.tmpdir()/opencode
        #   log   = data/log    bin = cache/bin    repos = data/repos
        #   db    = data/opencode.db (journal_mode=WAL, per database.ts)
        # OPENCODE_TEST_HOME is test-only and OPENCODE_CONFIG_DIR redirects
        # only the config dir, so neither is used to resolve the data home.
        "deletable": [
            ("opencode-log", "log", "desc.opencode-log"),
            ("opencode-cache", "@cache", "desc.opencode-cache"),
            ("opencode-tmp", "@tmp", "desc.opencode-tmp"),
        ],
        "dbs": [
            ("opencode-db", "opencode.db", "desc.opencode-db"),
        ],
        # repos/ holds cloned user repos; state/ holds Flock lock files.
        "protected": ["repos", "config", "state", "auth.json"],
        "rebuild_db": None,
        "discover_dbs": True,
        "capabilities": {"vacuum": True, "rebuild_logs": False},
        "procs": ["opencode"],
        "roots": {
            # name -> env override, subdir joined onto that env value, and the
            # default used when the env var is unset.
            "cache": {"env": "XDG_CACHE_HOME", "dir": "opencode",
                      "base": "home", "default": ".cache/opencode"},
            "tmp": {"env": "OPENCODE_TMPDIR", "dir": "opencode",
                    "base": "tmp", "default": "opencode"},
        },
    },
    "gemini": {
        "label": "Gemini CLI",
        # home_env_mode="base": GEMINI_CLI_HOME replaces the *home* directory
        # and GEMINI_DIR ('.gemini') is still appended -- unlike CODEX_HOME,
        # which names the directory itself.
        "home_env": "GEMINI_CLI_HOME",
        "home_rel": ".gemini",
        "home_env_mode": "base",
        # Verified against gemini-cli source, not its docs:
        #   packages/core/src/utils/paths.ts  -> GEMINI_DIR='.gemini';
        #       homedir() returns $GEMINI_CLI_HOME or os.homedir()
        #   packages/core/src/config/storage.ts -> the layout below
        #   dir = $GEMINI_CLI_HOME/.gemini  |  ~/.gemini
        #
        # Only tmp/ is regenerable: it holds scratch files plus the binaries
        # downloaded into tmp/bin (TMP_DIR_NAME / BIN_DIR_NAME).
        #
        # Everything else must be treated as user data, because by default
        # getGlobalRuntimeDir() returns the SAME directory as the config dir:
        # ~/.gemini mixes config AND runtime state -- settings.json,
        # oauth_creds.json, google_accounts.json, trustedFolders.json,
        # installation_id, policy_integrity.json, mcp-oauth-tokens.json,
        # a2a-oauth-tokens.json, chat history, and the user's own commands/,
        # skills/, agents/, policies/, keybindings.json.
        # (~/.cache/.gemini is used only under the macOS seatbelt sandbox,
        # SANDBOX=sandbox-exec, so it is deliberately not scanned.)
        # User skills also live in ~/.agents, outside this home entirely, so
        # they are never in scan scope.
        "deletable": [
            ("gemini-tmp", "tmp", "desc.gemini-tmp"),
        ],
        "dbs": [],
        "protected": [
            "settings.json", "oauth_creds.json", "google_accounts.json",
            "trustedFolders.json", "installation_id", "policy_integrity.json",
            "mcp-oauth-tokens.json", "a2a-oauth-tokens.json", "auto-saved.toml",
            "commands", "skills", "agents", "policies", "keybindings.json",
            "history",
        ],
        "rebuild_db": None,
        "discover_dbs": True,
        "capabilities": {"vacuum": True, "rebuild_logs": False},
        "procs": ["gemini"],
    },
}

def agent_home(target: str) -> Path:
    """Resolve an agent's data directory.

    `home_env_mode` selects how the env var is interpreted:
      "dir"  (default) -- the env var names the agent's directory itself
                          (CODEX_HOME / CLAUDE_HOME / PI_AGENT_HOME);
      "base"           -- the env var replaces the user's *home*, and the
                          relative path is still appended. Gemini CLI works
                          this way: GEMINI_CLI_HOME=/x means the directory is
                          /x/.gemini, not /x.

    With no env var set both modes fall back to home / home_rel. `home_sub` is
    appended in every branch, which is what keeps opencode working: its env var
    points at a shared XDG root rather than at opencode's own directory.
    """
    spec = AGENTS[target]
    env = os.environ.get(spec["home_env"])
    if not env:
        base = Path.home() / spec["home_rel"]
    elif spec.get("home_env_mode") == "base":
        base = Path(env) / spec["home_rel"]
    else:
        base = Path(env)
    sub = spec.get("home_sub")
    return base / sub if sub else base

def agent_root(target: str, name: str) -> Path:
    """Resolve a secondary directory from an agent's `roots` map.

    Needed by agents that spread data over several roots -- opencode keeps its
    cache under XDG_CACHE_HOME and its temp files under the OS temp dir, and
    neither lives under its data home.
    """
    r = AGENTS[target]["roots"][name]
    if os.environ.get(r["env"]):
        return Path(os.environ[r["env"]]) / r["dir"]
    base = Path.home() if r.get("base", "home") == "home" else Path(tempfile.gettempdir())
    return base / r["default"]

def resolve_item_path(target: str, home: Path, rel: str) -> Path:
    """Resolve a registry item path, honouring `@root[/sub]` secondary roots."""
    if not rel.startswith("@"):
        return home / rel
    root_name, _, sub = rel[1:].partition("/")
    base = agent_root(target, root_name)
    return base / sub if sub else base

def resolve_targets(target: str) -> list:
    """`--target all` expands to every registered agent (alphabetical)."""
    return sorted(AGENTS) if target == "all" else [target]

def filter_items(items, exclude_csv: str, only_csv: str) -> list:
    """Apply `--exclude` / `--only`.

    Patterns match a bare item name, an `agent:name` pair, or a whole agent.
    Filtering can only narrow the whitelist: protected entries are never part of
    the scanned items, so no pattern can surface one.
    """
    ex = [s.strip() for s in (exclude_csv or "").split(",") if s.strip()]
    on = [s.strip() for s in (only_csv or "").split(",") if s.strip()]
    if not ex and not on:
        return items
    out = []
    for it in items:
        labels = {it["name"], f"{it.get('agent', 'codex')}:{it['name']}",
                  it.get("agent", "codex")}
        if ex and (labels & set(ex)):
            continue
        if on and not (labels & set(on)):
            continue
        out.append(it)
    return out
