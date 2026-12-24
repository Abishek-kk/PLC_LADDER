const { spawn } = require("node:child_process");

const backend = spawn("python", ["main.py"], {
  cwd: "backend",
  stdio: "inherit",
  shell: process.platform === "win32",
});

const frontend = spawn("npm", ["run", "dev", "--prefix", "client"], {
  stdio: "inherit",
  shell: process.platform === "win32",
});

let stopping = false;
function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  for (const child of [backend, frontend]) {
    if (!child.killed) child.kill();
  }
  process.exitCode = code;
}

for (const child of [backend, frontend]) {
  child.on("error", (error) => {
    console.error(`Could not start a project service: ${error.message}`);
    stop(1);
  });
  child.on("exit", (code) => {
    if (!stopping) stop(code ?? 1);
  });
}

process.on("SIGINT", () => stop());
process.on("SIGTERM", () => stop());
