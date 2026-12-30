import {defineConfig, devices} from "@playwright/test";
import {existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {delimiter, relative, resolve} from "node:path";

const projectRoot = resolve(process.cwd(), "..");
const isolatedApiUrl = "http://127.0.0.1:18501";
const nextOutputRoot = resolve(projectRoot, "web", ".next");
const webRoot = resolve(projectRoot, "web");
const tsconfigPath = resolve(webRoot, "tsconfig.json");
const nextEnvPath = resolve(webRoot, "next-env.d.ts");
const originalTsconfig = readFileSync(tsconfigPath);
const originalNextEnv = existsSync(nextEnvPath) ? readFileSync(nextEnvPath) : null;
mkdirSync(nextOutputRoot, {recursive: true});
const nextOutputParent = mkdtempSync(resolve(nextOutputRoot, ".playwright-e2e-"));
const outputParentMarker = relative(webRoot, nextOutputParent).split(/[\\/]/).join("/");

function restoreE2eTypeScriptFiles(): void {
  const marker = Buffer.from(outputParentMarker);
  for (const [filePath, originalContents] of [
    [tsconfigPath, originalTsconfig],
    [nextEnvPath, originalNextEnv],
  ] as const) {
    if (!originalContents || !existsSync(filePath)) continue;
    if (!readFileSync(filePath).includes(marker)) continue;
    // Next records the isolated distDir in these files. Restore the exact
    // pre-run bytes so generated paths do not alter the user's dirty config.
    writeFileSync(filePath, originalContents);
  }
}

// E2E always starts its own API and frontend. These defaults deliberately
// avoid the local Studio ports so a browser run cannot borrow or disturb it.
process.env.FAKE_API_BASE = isolatedApiUrl;

const python = process.env.COMBAT_E2E_PYTHON ?? (process.platform === "win32" ? "py" : "python3");
const pythonArgs = process.platform === "win32" && python === "py" ? "-3 " : "";
const quote = (value: string) => `"${value.replaceAll('"', '\\"')}"`;
const fakeApiCommand = `${quote(python)} ${pythonArgs}${quote(resolve(projectRoot, "tests/combat_authoring_fake_server.py"))}`;
const nextServerCommand = `${quote(process.execPath)} ${quote(resolve(projectRoot, "scripts/ci/e2e_next_server.cjs"))}`;
const inheritedEnvironment: Record<string, string> = {};
for (const [key, value] of Object.entries(process.env)) {
  if (value !== undefined) inheritedEnvironment[key] = value;
}
const isolatedEnvironment: Record<string, string> = {
  ...inheritedEnvironment,
  BACKEND_API_URL: isolatedApiUrl,
  PYTHONPATH: [projectRoot, inheritedEnvironment.PYTHONPATH].filter(Boolean).join(delimiter),
  E2E_FRONTEND_PORT: "3100",
  NEXT_E2E_OUTPUT_PARENT: nextOutputParent,
  NEXT_TELEMETRY_DISABLED: "1",
};
for (const key of ["NPC_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"]) {
  delete isolatedEnvironment[key];
}
process.env.NEXT_E2E_OUTPUT_PARENT = nextOutputParent;

process.on("exit", () => {
  restoreE2eTypeScriptFiles();
  const relativePath = resolve(projectRoot, nextOutputParent);
  if (!relativePath.startsWith(`${nextOutputRoot}\\.playwright-e2e-`)) {
    throw new Error("Refusing to remove Playwright output outside its task-owned directory.");
  }
  rmSync(relativePath, {recursive: true, force: true});
});

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: "line",
  use: {
    baseURL: "http://127.0.0.1:3100",
    trace: "retain-on-failure",
    ...devices["Desktop Chrome"],
  },
  webServer: [
    {
      command: `${fakeApiCommand}`,
      cwd: projectRoot,
      url: `${isolatedApiUrl}/api/system/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: isolatedEnvironment,
    },
    {
      command: nextServerCommand,
      cwd: projectRoot,
      url: "http://127.0.0.1:3100/studio",
      reuseExistingServer: false,
      timeout: 120_000,
      env: isolatedEnvironment,
    },
  ],
});
