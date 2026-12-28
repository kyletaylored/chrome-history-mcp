// @ts-check
import { defineConfig } from "astro/config";
import sitemap from "@astrojs/sitemap";

// Served from GitHub Pages as a project site under the owner's custom domain: https://kyletaylored.com/chrome-history-mcp/
export default defineConfig({
  site: "https://kyletaylored.com",
  base: "/chrome-history-mcp",
  trailingSlash: "always",
  integrations: [sitemap({ filter: (page) => !page.includes("/404") })],
});
