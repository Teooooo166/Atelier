---
name: Streamlit Webview routing
description: Routing a standalone Streamlit process through a root web artifact in this workspace.
---

When a standalone Streamlit workflow needs a root URL in this artifact-based workspace, register a web artifact at `/` and proxy its requests, including WebSockets, to Streamlit. A Vite proxy needs `rewriteWsOrigin: true`; otherwise Streamlit can reject the proxied connection because the browser origin and upstream host differ.

**Why:** The root development URL did not route to a standalone workflow, and HTTP could return the Streamlit shell while its interactive WebSocket was rejected.

**How to apply:** Keep Streamlit on its own port and route the root web artifact to it with WebSocket origin rewriting. Let the artifact use its managed workflow; do not also launch it from the Project workflow, which creates a duplicate listener.
