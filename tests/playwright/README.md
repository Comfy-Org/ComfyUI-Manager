# Playwright E2E Tests — Legacy Manager UI

Browser-based E2E tests for the ComfyUI-Manager legacy UI.

## Prerequisites

1. **E2E environment** built via `python tests/e2e/scripts/setup_e2e_env.py`
2. **Playwright runner and Chromium** (from the repository root):
   `npm install --no-save --package-lock=false @playwright/test@1.59.1`, then
   `npx playwright install chromium`.
3. **ComfyUI running** with legacy UI enabled:

```bash
E2E_ROOT=/tmp/e2e_full_test
PORT=8199
PYTHONPATH="$PWD" $E2E_ROOT/venv/bin/python $E2E_ROOT/comfyui/main.py \
  --listen 127.0.0.1 --port $PORT \
  --enable-manager --enable-manager-legacy-ui \
  --cpu
```

## Running Tests

Run from the repository root. XSS fixtures execute the checkout's Python renderer
using `python3`; set `PYTHON=/path/to/python` to select another interpreter.

```bash
# With server already running:
PORT=8199 npx playwright test

# Single file:
PORT=8199 npx playwright test tests/playwright/legacy-ui-manager-menu.spec.ts

# The spec that restarts the server alone (its project runs after the others otherwise):
PORT=8199 npx playwright test --project chromium-restart --no-deps

# Headed (visible browser):
PORT=8199 npx playwright test --headed

# Debug mode:
PORT=8199 npx playwright test --debug
```

## Test Files

| File | Scenarios |
|------|-----------|
| `legacy-ui-manager-menu.spec.ts` | Menu dialog rendering, settings dropdowns, API round-trip |
| `legacy-ui-custom-nodes.spec.ts` | Node list grid, filter, search, footer buttons |
| `legacy-ui-model-manager.spec.ts` | Model list grid, filter, search |
| `legacy-ui-snapshot.spec.ts` | Snapshot list, save, remove, failed restore and remove |
| `legacy-ui-navigation.spec.ts` | Dialog open/close, nested navigation, no duplicates |
| `custom-nodes-xss.spec.ts` | Node metadata, node preview, Markdown, links, errors, search highlighting |
| `model-manager-xss.spec.ts` | Model metadata, links, errors, search highlighting |
| `legacy-message-errors.spec.ts` | Batch rejection IDs, batch completion, name readability, DOM colors, lookup errors |
| `legacy-ui-node-fixer.spec.ts` | "Fix node (recreate)" context-menu entry: one node left, links rewired, numeric and string node ids, inside a subgraph |
