// Tests run in Node. Wrangler loads sql/*.sql as text (wrangler.jsonc "rules"); do the same here.
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [{
    name: "sql-as-text",
    transform(code, id) {
      if (id.endsWith(".sql")) return { code: `export default ${JSON.stringify(code)};`, map: null };
    },
  }],
  test: { include: ["test/**/*.test.ts"] },
});
