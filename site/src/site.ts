import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// Read the version from the extension manifest so the site never advertises a stale release. Resolved from the
// site folder (where astro runs) because import.meta.url points into the bundle at build time.
const manifestPath = resolve(process.cwd(), "../manifest.json");
const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as { version: string };

export const site = {
  name: "Chrome History MCP",
  version: manifest.version,
  repo: "https://github.com/kyletaylored/chrome-history-mcp",
  download: "https://github.com/kyletaylored/chrome-history-mcp/releases/latest/download/chrome-history-mcp.mcpb",
  releases: "https://github.com/kyletaylored/chrome-history-mcp/releases/latest",
  author: "Kyle Taylor",
};
