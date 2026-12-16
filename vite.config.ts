import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [svelte(), tailwindcss()],
  root: "ui",
  server: {
    port: 3000,
    proxy: {
      "/api": "http://localhost:3001"
    }
  }
});
