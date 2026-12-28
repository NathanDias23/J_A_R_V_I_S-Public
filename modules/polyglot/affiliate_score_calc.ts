// Módulo poliglota TypeScript (Node 24+ native strip-types) para ranking de ofertas de afiliados.
// Contrato JSON: recebe `{ offers: [...] }` em stdin e devolve `{ ok: true, engine: "typescript", ranked: [...] }` em stdout.

import * as fs from "node:fs";

interface OfferInput {
  title: string;
  program?: string;
  price_brl?: number;
  commission_pct?: number;
  conversion_est_pct?: number;
  angle?: string;
}

interface RankedOffer extends OfferInput {
  epc_brl: number;
  score: number;
  roi_tier: "A+" | "A" | "B" | "C";
}

function readStdin(): string {
  try {
    return fs.readFileSync(0, "utf8").trim();
  } catch {
    return "";
  }
}

function scoreOffer(item: OfferInput): RankedOffer {
  const price = Math.max(0, Number(item.price_brl ?? 199));
  const comm = Math.max(0, Number(item.commission_pct ?? 10));
  const conv = Math.max(0, Number(item.conversion_est_pct ?? 3.0));
  const epc = Math.round(price * (comm / 100) * (conv / 100) * 100) / 100;
  const rawScore = Math.min(100, epc * 12 + comm * 1.45 + conv * 4.2);
  const score = Math.round(rawScore * 10) / 10;
  const roi_tier: "A+" | "A" | "B" | "C" =
    score >= 82 ? "A+" : score >= 65 ? "A" : score >= 45 ? "B" : "C";
  return {
    ...item,
    price_brl: price,
    commission_pct: comm,
    conversion_est_pct: conv,
    epc_brl: epc,
    score,
    roi_tier,
  };
}

const raw = readStdin();
let parsed: { offers?: OfferInput[] } = {};
if (raw) {
  parsed = JSON.parse(raw) as { offers?: OfferInput[] };
}

const offers = Array.isArray(parsed.offers) ? parsed.offers : [];
const ranked = offers.map(scoreOffer).sort((a, b) => b.score - a.score);

process.stdout.write(
  JSON.stringify({
    ok: true,
    engine: "typescript",
    count: ranked.length,
    ranked,
  }) + "\n"
);
