# Clearpour

Cloud layer for Clearpour (FastAPI on Vercel). See VERCEL.md for env vars and setup.

- GitHub: `Staticdj/Clearpour` (default branch `main`)
- Vercel: team `freddies-projects-9110ee1b`, project `clearpour` (`prj_xckSnQjyfh1JqFmfDD4EvWZvHZ1a`), linked locally via `.vercel/`

## gstack

Use the /browse skill from gstack for all web browsing. Never use `mcp__claude-in-chrome__*` tools.
Useful here: /review before landing, /qa against https://clearpour.vercel.app, /cso for security audits,
/land-and-deploy to merge and verify a deploy, /canary after deploys.

## Headroom

Headroom (context compression) is available via the `headroom` MCP server
(`headroom_compress`, `headroom_retrieve`, `headroom_stats`). Use `headroom_compress` on large
tool outputs (big logs, query dumps, long files) before reasoning over them; `headroom_retrieve`
gets the original back. Check `headroom doctor` if the proxy looks down.

## Deploy Configuration (configured by /setup-deploy)
- Platform: Vercel
- Production URL: https://clearpour.vercel.app
- Deploy workflow: auto-deploy on push
- Deploy status command: HTTP health check
- Merge method: squash
- Project type: web app / API
- Post-deploy health check: https://clearpour.vercel.app/api/health

### Custom deploy hooks
- Pre-merge: none
- Deploy trigger: automatic on push to main
- Deploy status: HTTP health check
- Health check: https://clearpour.vercel.app/api/health
