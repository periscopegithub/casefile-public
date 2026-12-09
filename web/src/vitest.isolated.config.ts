import { defineConfig } from "vitest/config";

export default defineConfig({
  envDir: false,
  esbuild: { jsx: "automatic" },
  test: { include: ["src/**/*.test.{ts,tsx}"] },
});
