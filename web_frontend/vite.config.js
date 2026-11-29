import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// The backend returns image URLs like "/api/images/annotated/x.jpg",
// so in development every /api request is proxied to FastAPI.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.VITE_API_TARGET || "http://127.0.0.1:8000";

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": { target, changeOrigin: true },
      },
    },
  };
});
