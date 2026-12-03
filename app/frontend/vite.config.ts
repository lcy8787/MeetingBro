import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";

const reportScript = readFileSync(new URL("../backend/meetingbro/reports/v2_interactions.js", import.meta.url), "utf8")
  .replace(/\r\n?/g, "\n");
const reportScriptHash = createHash("sha256").update(reportScript).digest("base64");

export default defineConfig({
  plugins: [react(), {
    name: "meetingbro-report-csp",
    transformIndexHtml: (html) => html.replace("MEETINGBRO_REPORT_SCRIPT_HASH", reportScriptHash),
  }],
  server: {
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
