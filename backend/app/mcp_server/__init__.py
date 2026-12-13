"""Serveur MCP (Model Context Protocol) de ZLCompta.

Expose les données et actions comptables aux assistants IA compatibles MCP
(Claude, ChatGPT, Mistral Le Chat, Gemini, GLM, Claude Code, Cursor…) via :
- Streamable HTTP (`/mcp`) avec OAuth 2.1 intégré (enregistrement dynamique) ou jeton Bearer ;
- stdio pour les clients locaux (Claude Desktop, Gemini CLI…).

Voir docs/MCP.md.
"""
