import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

const shared = path.resolve(import.meta.dirname, "../../shared/web/src");
const chatApi = process.env.VITE_CHAT_API ?? "http://localhost:8001";
const adminApi = process.env.VITE_ADMIN_API ?? "http://localhost:8002";
// Same routing as nginx.conf: admin-owned endpoints go to the admin API, everything else under /api to the chat API.
const ADMIN_PATHS = ["/api/domains", "/api/ontology", "/api/capabilities", "/api/playbooks", "/api/studio", "/api/knowledge-manager", "/api/evaluation",
                     "/api/explorer", "/api/settings", "/api/admin", "/api/feedback"];
const proxy = Object.fromEntries([
  ...ADMIN_PATHS.map((p) => [p, { target: adminApi, changeOrigin: true }]),
  ["/api", { target: chatApi, changeOrigin: true }],
]);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@shared": shared, "@": path.resolve(import.meta.dirname, "src") } },
  // 5173 is used by another project on this machine: keep away from it
  server: { port: 5180, strictPort: true, host: true, fs: { allow: [path.resolve(import.meta.dirname, "../..")] }, proxy },
  test: { environment: "jsdom", globals: true, setupFiles: [path.join(shared, "test-setup.ts")] },
} as any);
