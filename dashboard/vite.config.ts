import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development, /api goes to a local SYKE (python -m syke with SYKE_WEB on). On Vercel, vercel.json does it.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: "http://localhost:8080", rewrite: (p) => p.replace(/^\/api/, "/api/v1") } } },
});
