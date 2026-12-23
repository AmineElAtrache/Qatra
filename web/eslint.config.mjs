import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";

export default defineConfig([
  ...nextVitals,
  {
    files: [
      "src/app/advisor/page.tsx",
      "src/app/ask/page.tsx",
      "src/app/farmer/page.tsx",
      "src/app/satellite/page.tsx",
      "src/components/farmer/TextsPanel.tsx",
      "src/components/ui/NotificationBell.tsx",
      "src/lib/session.tsx",
    ],
    rules: {
      "react-hooks/set-state-in-effect": "off",
    },
  },
  globalIgnores([".next/**", "out/**", "build/**", "next-env.d.ts"]),
]);
