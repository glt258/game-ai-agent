"use strict";

const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");

const projectRoot = path.resolve(__dirname, "..", "..");
const webRoot = path.join(projectRoot, "web");
const nextRoot = path.join(webRoot, "node_modules", "next");
const nextOutputRoot = path.join(webRoot, ".next");
const tsconfigPath = path.join(webRoot, "tsconfig.json");
const tsconfigNewline = fs.existsSync(tsconfigPath)
  && fs.readFileSync(tsconfigPath).includes(Buffer.from("\r\n"))
  ? "\r\n"
  : "\n";
const port = Number(process.env.E2E_FRONTEND_PORT ?? "3100");
const backendUrl = process.env.BACKEND_API_URL;

if (backendUrl !== "http://127.0.0.1:18501") {
  throw new Error("Isolated E2E Next server requires BACKEND_API_URL=http://127.0.0.1:18501.");
}
if (!Number.isInteger(port) || port < 1 || port > 65535 || port === 3000 || port === 8000) {
  throw new Error(`Refusing unsafe E2E frontend port: ${port}.`);
}

if (!process.env.NEXT_E2E_OUTPUT_PARENT) {
  throw new Error("NEXT_E2E_OUTPUT_PARENT must identify a task-owned temporary directory.");
}
const outputParent = path.resolve(process.env.NEXT_E2E_OUTPUT_PARENT);
if (!outputParent.startsWith(`${path.resolve(nextOutputRoot)}${path.sep}`)) {
  throw new Error("E2E output parent must stay inside the task-owned directory under web/.next.");
}
fs.mkdirSync(outputParent, {recursive: true});
const outputDirectory = fs.mkdtempSync(path.join(outputParent, "game-ai-agent-e2e-next-"));
const relativeOutputDirectory = path.relative(webRoot, outputDirectory).split(path.sep).join(path.posix.sep);

const configModulePath = require.resolve(path.join(nextRoot, "dist", "server", "config"));
const configModule = require(configModulePath);
const loadConfig = configModule.default;
require.cache[configModulePath].exports = {
  ...configModule,
  __esModule: true,
  default: async (phase, directory, options) => {
    const config = await loadConfig(phase, directory, options);
    if (path.resolve(directory) !== webRoot) return config;
    return {
      ...config,
      distDir: path.join(relativeOutputDirectory, "dev"),
      distDirRoot: relativeOutputDirectory,
    };
  },
};

const next = require(nextRoot);

let nextApp;
let server;
let stopping = false;

function removeOwnedTypeScriptIncludes() {
  if (!fs.existsSync(tsconfigPath)) return;
  const content = fs.readFileSync(tsconfigPath, "utf8");
  const lines = content.split(/\r?\n/);
  const retained = lines.filter((line) => !line.includes(relativeOutputDirectory));
  if (retained.length === lines.length) return;
  const trailingNewline = content.endsWith("\n") ? tsconfigNewline : "";
  fs.writeFileSync(tsconfigPath, `${retained.join(tsconfigNewline)}${trailingNewline}`, "utf8");
}

async function shutdown(exitCode = 0) {
  if (stopping) return;
  stopping = true;
  if (server?.listening) {
    await new Promise((resolve) => {
      server.close(resolve);
      server.closeAllConnections?.();
    });
  }
  if (nextApp) {
    await nextApp.close();
  }
  removeOwnedTypeScriptIncludes();
  const resolvedOutputDirectory = path.resolve(outputDirectory);
  const resolvedOutputParent = path.resolve(outputParent);
  if (!resolvedOutputDirectory.startsWith(`${resolvedOutputParent}${path.sep}`)
    || !resolvedOutputDirectory.startsWith(`${nextOutputRoot}${path.sep}`)) {
    throw new Error("Refusing to remove E2E output outside its task-owned temporary directory.");
  }
  fs.rmSync(resolvedOutputDirectory, {recursive: true, force: true});
  process.exitCode = exitCode;
}

async function main() {
  nextApp = next({
    dev: true,
    dir: webRoot,
    hostname: "127.0.0.1",
    port,
  });
  await nextApp.prepare();
  const handler = nextApp.getRequestHandler();
  server = http.createServer(async (request, response) => {
    try {
      await handler(request, response);
    } catch (error) {
      console.error("Isolated E2E frontend request failed:", error);
      if (!response.headersSent) response.statusCode = 500;
      response.end("Isolated E2E frontend request failed.");
    }
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", resolve);
  });
  console.log(`Isolated E2E frontend ready at http://127.0.0.1:${port}/studio`);
  console.log(`Isolated Next output directory: ${relativeOutputDirectory}`);
}

for (const signal of ["SIGINT", "SIGTERM", "SIGBREAK"]) {
  process.on(signal, () => {
    shutdown(0).catch((error) => {
      console.error("Isolated E2E frontend shutdown failed:", error);
      process.exitCode = 1;
    });
  });
}

main().catch(async (error) => {
  console.error("Isolated E2E frontend failed to start:", error);
  try {
    await shutdown(1);
  } catch (cleanupError) {
    console.error("Isolated E2E frontend cleanup failed:", cleanupError);
    process.exitCode = 1;
  }
  process.exitCode = 1;
});
