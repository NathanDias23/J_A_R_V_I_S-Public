// Módulo Poliglota Node.js de ultra-velocidade para indexação paralela de diretórios (Desktop, Downloads, D:\)
import fs from "node:fs/promises";
import path from "node:path";

const targetDir = process.argv[2] || process.cwd();
const maxItems = Math.min(200, Math.max(10, Number(process.argv[3] || 50)));

async function scan() {
  const t0 = performance.now();
  const entries = await fs.readdir(targetDir, { withFileTypes: true });
  let totalFiles = 0;
  let totalDirs = 0;
  let totalBytes = 0;
  const byExt = {};
  const sample = [];

  await Promise.all(
    entries.map(async (entry) => {
      const full = path.join(targetDir, entry.name);
      if (entry.isDirectory()) {
        totalDirs += 1;
        if (sample.length < maxItems) sample.push({ name: entry.name, type: "dir", bytes: 0 });
        return;
      }
      totalFiles += 1;
      const ext = (path.extname(entry.name) || "(sem_ext)").toLowerCase();
      byExt[ext] = (byExt[ext] || 0) + 1;
      try {
        const st = await fs.stat(full);
        totalBytes += st.size;
        if (sample.length < maxItems) sample.push({ name: entry.name, type: "file", bytes: st.size, ext });
      } catch {
        // ignora arquivos travados pelo SO
      }
    })
  );

  const elapsedMs = Number((performance.now() - t0).toFixed(2));
  console.log(
    JSON.stringify({
      runtime: `node-${process.version}`,
      directory: targetDir,
      dirs: totalDirs,
      files: totalFiles,
      total_mb: Number((totalBytes / (1024 * 1024)).toFixed(2)),
      elapsed_ms: elapsedMs,
      top_extensions: Object.entries(byExt)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 8),
      sample: sample.slice(0, 20),
    })
  );
}

scan().catch((err) => {
  console.error(JSON.stringify({ error: String(err?.message || err) }));
  process.exit(1);
});
