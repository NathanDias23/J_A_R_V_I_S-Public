// Módulo poliglota nativo em Node.js (ESM) — telemetria ultrarrápida de host para o JARVIS
import os from "node:os";

const memTotal = os.totalmem();
const memFree = os.freemem();
const payload = {
  runtime: `node ${process.version}`,
  platform: `${os.platform()} ${os.arch()}`,
  hostname: os.hostname(),
  cpus: os.cpus().length,
  uptime_hours: Number((os.uptime() / 3600).toFixed(2)),
  ram_used_pct: Number((((memTotal - memFree) / memTotal) * 100).toFixed(1)),
  timestamp: new Date().toISOString(),
};

console.log(JSON.stringify(payload, null, 2));
