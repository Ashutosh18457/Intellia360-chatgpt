/**
 * Developer verification script for Node-to-Python HMAC compatibility against empty Grade 8.
 *
 * Reads apps/backend/.env safely without printing secrets and verifies:
 * 1. Valid signed Node -> Python POST /v1/tutor/ask targeting empty Grade 8 returns HTTP 200,
 *    status="knowledge_base_empty", verified_selected_grade=8, citations=[].
 * 2. Modified signed body is rejected by Python with HTTP 401 INVALID_SIGNATURE.
 * 3. Replayed nonce is rejected by Python with HTTP 401 REPLAYED_NONCE.
 *
 * Usage:
 *   node apps/backend/scripts/verify-python-tutor.mjs
 */
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const envPath = path.resolve(__dirname, "..", ".env");

function loadEnvMap(filePath) {
  const out = {};
  for (const rawLine of fs.readFileSync(filePath, "utf8").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const eq = line.indexOf("=");
    if (eq <= 0) continue;
    out[line.slice(0, eq).trim()] = line.slice(eq + 1).trim();
  }
  return out;
}

function signPayload(secret, method, routePath, rawBytes, timestamp, nonce) {
  const digest = crypto.createHash("sha256").update(rawBytes).digest("hex");
  const canonical = `${timestamp}.${nonce}.${method.toUpperCase()}.${routePath}.${digest}`;
  return crypto.createHmac("sha256", Buffer.from(secret, "utf8")).update(canonical, "utf8").digest("hex");
}

async function main() {
  const env = loadEnvMap(envPath);
  const baseUrl = env.AI_TUTOR_SERVICE_URL;
  const secret = env.AI_SERVICE_SHARED_SECRET;
  const timeoutMs = Number(env.AI_TUTOR_REQUEST_TIMEOUT_MS || "35000");

  if (!baseUrl || !secret || secret.length < 32) {
    throw new Error("AI_TUTOR_SERVICE_URL or AI_SERVICE_SHARED_SECRET (>=32 chars) missing in apps/backend/.env");
  }

  const endpoint = `${new URL(baseUrl).origin}/v1/tutor/ask`;
  const requestId = crypto.randomUUID();
  const payload = {
    request_id: requestId,
    question: "What are quadratic equations in Grade 8?",
    verified_selected_grade: 8,
  };
  const rawBytes = Buffer.from(JSON.stringify(payload), "utf8");
  const timestamp = Math.floor(Date.now() / 1000).toString();
  const nonce = crypto.randomBytes(16).toString("hex");
  const signature = signPayload(secret, "POST", "/v1/tutor/ask", rawBytes, timestamp, nonce);

  const validHeaders = {
    "Content-Type": "application/json",
    "X-Internal-Timestamp": timestamp,
    "X-Internal-Nonce": nonce,
    "X-Internal-Signature": signature,
    "X-Request-Id": requestId,
  };

  // 1. Valid signed request against empty Grade 8
  const validRes = await fetch(endpoint, {
    method: "POST",
    headers: validHeaders,
    body: rawBytes,
    redirect: "manual",
    signal: AbortSignal.timeout(timeoutMs),
  });
  const validJson = await validRes.json();
  if (
    validRes.status !== 200 ||
    validJson.status !== "knowledge_base_empty" ||
    validJson.verified_selected_grade !== 8 ||
    !Array.isArray(validJson.citations) ||
    validJson.citations.length !== 0
  ) {
    throw new Error(`Unexpected Grade 8 response: HTTP ${validRes.status} ${JSON.stringify(validJson)}`);
  }

  // 2. Modified body rejected with 401 INVALID_SIGNATURE
  const tamperedBytes = Buffer.from(
    JSON.stringify({ ...payload, verified_selected_grade: 1 }),
    "utf8"
  );
  const modRes = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Timestamp": timestamp,
      "X-Internal-Nonce": crypto.randomBytes(16).toString("hex"),
      "X-Internal-Signature": signature,
      "X-Request-Id": requestId,
    },
    body: tamperedBytes,
    redirect: "manual",
    signal: AbortSignal.timeout(timeoutMs),
  });
  const modJson = await modRes.json();
  if (modRes.status !== 401 || modJson?.error?.code !== "INVALID_SIGNATURE") {
    throw new Error(`Expected 401 INVALID_SIGNATURE for tampered body, got HTTP ${modRes.status}`);
  }

  // 3. Replayed nonce rejected with 401 REPLAYED_NONCE
  const replayRes = await fetch(endpoint, {
    method: "POST",
    headers: validHeaders,
    body: rawBytes,
    redirect: "manual",
    signal: AbortSignal.timeout(timeoutMs),
  });
  const replayJson = await replayRes.json();
  if (replayRes.status !== 401 || replayJson?.error?.code !== "REPLAYED_NONCE") {
    throw new Error(`Expected 401 REPLAYED_NONCE for duplicate nonce, got HTTP ${replayRes.status}`);
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        grade8Check: {
          httpStatus: validRes.status,
          status: validJson.status,
          verified_selected_grade: validJson.verified_selected_grade,
          citationsCount: validJson.citations.length,
        },
        modifiedBodyCheck: { httpStatus: modRes.status, code: modJson.error.code },
        replayedNonceCheck: { httpStatus: replayRes.status, code: replayJson.error.code },
      },
      null,
      2
    )
  );
}

main().catch((err) => {
  console.error("VERIFICATION_FAILED:", err?.message ?? String(err));
  process.exit(1);
});
