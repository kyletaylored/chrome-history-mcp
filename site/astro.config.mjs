// @ts-check
import { defineConfig } from "astro/config";
import sitemap from "@astrojs/sitemap";

// Served from GitHub Pages as a project site: https://kyletaylored.github.io/chrome-history-mcp/
export default defineConfig({
  site: "https://kyletaylored.github.io",
  base: "/chrome-history-mcp",
  trailingSlash: "always",
  integrations: [sitemap({ filter: (page) => !page.includes("/404") })],
});
