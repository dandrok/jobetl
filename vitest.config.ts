import path from "node:path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: {
      "@core": path.resolve(import.meta.dirname, "./src/core"),
      "@server": path.resolve(import.meta.dirname, "./src/server"),
      "@scrapers": path.resolve(import.meta.dirname, "./src/scrapers"),
      "@matching": path.resolve(import.meta.dirname, "./src/matching"),
      "@notion": path.resolve(import.meta.dirname, "./src/notion"),
      "@pipeline": path.resolve(import.meta.dirname, "./src/pipeline"),
      "@storage": path.resolve(import.meta.dirname, "./src/storage"),
      "@jina": path.resolve(import.meta.dirname, "./src/jina"),
      "@progress": path.resolve(import.meta.dirname, "./src/progress")
    }
  },
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
    coverage: {
      reporter: ["text", "html"]
    }
  }
});
