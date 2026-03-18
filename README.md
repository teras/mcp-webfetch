# mcp-webfetch

MCP server that provides two web page fetching tools for Claude Code:

1. **`fetch_page`** — HTTP fetch (httpx) with a realistic Chrome User-Agent. Bypasses bot-detection that blocks Claude's built-in WebFetch.
2. **`fetch_dynamic_page`** — Playwright (headless Chromium) fetch for JS-rendered pages. Waits for JavaScript to execute before returning content.

## Prerequisites

- Python 3.12+

## Install in Claude Code

### With uv (recommended)

```bash
claude mcp add --scope user --transport stdio webfetch -- \
  uvx --from git+https://github.com/teras/mcp-webfetch mcp-webfetch

# Playwright browsers (once)
uvx --from playwright playwright install chromium
```

### With pipx

```bash
pipx install git+https://github.com/teras/mcp-webfetch
pipx runpip mcp-webfetch install playwright && playwright install chromium

claude mcp add --scope user --transport stdio webfetch -- mcp-webfetch
```

### With pip + venv

```bash
python3 -m venv ~/.local/share/mcp-webfetch/venv
~/.local/share/mcp-webfetch/venv/bin/pip install git+https://github.com/teras/mcp-webfetch
~/.local/share/mcp-webfetch/venv/bin/playwright install chromium

claude mcp add --scope user --transport stdio webfetch -- \
  ~/.local/share/mcp-webfetch/venv/bin/mcp-webfetch
```

## Team sharing: `.mcp.json`

Add to any project's `.mcp.json`:

```json
{
  "mcpServers": {
    "webfetch": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/teras/mcp-webfetch", "mcp-webfetch"]
    }
  }
}
```

## Usage

Once installed, Claude will have access to:

- `fetch_page(url)` — simple HTTP fetch with browser User-Agent
- `fetch_dynamic_page(url, wait_seconds=3, extract_text=False)` — full browser rendering

Verify with `/mcp` inside Claude Code.

## Updating

After a new version is pushed to GitHub, update your local installation:

### With uv (recommended)

```bash
uv cache clean
```

### With pipx

```bash
pipx upgrade mcp-webfetch
```

### With pip + venv

```bash
~/.local/share/mcp-webfetch/venv/bin/pip install --upgrade git+https://github.com/teras/mcp-webfetch
```

Then restart the MCP server — either via `/mcp` inside Claude Code or by restarting Claude Code.

## Development

```bash
git clone https://github.com/teras/mcp-webfetch
cd mcp-webfetch
uv sync
uv run playwright install chromium
```
