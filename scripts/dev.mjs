// Starts the Python API (no Docker) and Next.js together for local development.
import { spawn, spawnSync } from "node:child_process";

const apiOnly = process.argv.includes("--api-only");
const isWin = process.platform === "win32";

function findPython() {
  const candidates = isWin ? [["py", ["-3"]], ["python", []]] : [["python3", []], ["python", []]];
  for (const [cmd, pre] of candidates) {
    const r = spawnSync(cmd, [...pre, "--version"], { shell: isWin });
    if (r.status === 0) return [cmd, pre];
  }
  console.error("Python 3 was not found on PATH.");
  process.exit(1);
}

const [py, pre] = findPython();
const children = [spawn(py, [...pre, "scripts/dev_server.py"], { stdio: "inherit", shell: isWin })];
if (!apiOnly) {
  children.push(spawn("npx", ["next", "dev"], { stdio: "inherit", shell: isWin }));
}
const stop = () => children.forEach((c) => c.kill());
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
children.forEach((c) => c.on("exit", stop));
