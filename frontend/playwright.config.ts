import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";

const PORT = 7899;
// A throwaway data folder per run, so the smoke test never touches ~/.paperpath.
const HOME = process.env.PAPERPATH_E2E_HOME ?? mkdtempSync(join(tmpdir(), "paperpath-e2e-"));
process.env.PAPERPATH_E2E_HOME = HOME; // workers re-evaluate this file; keep one folder per run

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: 0,
  workers: 1, // specs share one server and data folder; run them in file order
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    // build the SPA into the backend's static folder, then serve it exactly as `paperpath serve` does
    command: `npm run build && cp -R dist/. ../backend/paperpath/static/ && cd .. && uv run python -m tests.backend.fixtures.pdfs.make_pdfs ${join(HOME, "pdfs")} && uv run paperpath serve --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/health`,
    timeout: 180_000,
    reuseExistingServer: false,
    env: {
      PAPERPATH_DEV: "1", // enables the `test` provider (pydantic-ai TestModel)
      PAPERPATH_HOME: HOME,
      PAPERPATH_SCHOLAR: "synthetic", // the path builder reads the stubbed scholarly world, never the network
      PYTHON_KEYRING_BACKEND: "keyring.backends.null.Keyring", // never write to the real OS keychain
    },
  },
});
