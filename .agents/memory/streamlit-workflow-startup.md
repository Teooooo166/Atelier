---
name: Streamlit workflow startup
description: Streamlit's first-run email prompt can block a non-interactive Replit workflow.
---

When Streamlit is launched for the first time in a non-interactive workflow, its optional welcome-email prompt can wait on stdin and prevent the server from opening its port. Piping one blank line into the startup command allows the prompt to finish.

**Why:** The workflow timed out while Streamlit was waiting for input, even though the app code and port configuration were correct.

**How to apply:** If logs stop at the `Email:` welcome prompt, supply a newline to stdin before starting Streamlit rather than changing the app or port.
