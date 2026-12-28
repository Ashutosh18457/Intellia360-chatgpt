/**
 * Server-only signed HTTP client for the independent Intellia Python AI Tutor service.
 *
 * Security & contract guarantees:
 * - Never callable from browser code (`typeof window !== "undefined"` fails closed).
 * - Fixed server-configured URL (`AI_TUTOR_SERVICE_URL`) validated against scheme/credential/query abuse.
 * - HMAC-SHA256 signing (`timestamp.nonce.POST./v1/tutor/ask.sha256(raw_body)`) over exact UTF-8 bytes.
 * - Single HTTP attempt with redirects rejected and a capped <= 35s end-to-end deadline (including body read).
 * - Strict Zod runtime validation of every Python field, requestId echo, grade match, citation grade match,
 *   and HTTP-vs-application status consistency.
 * - Zero fallback to direct Groq/OpenAI providers and zero automatic retries.
 */

import crypto from "node:crypto";
import { z } from "zod";
import type {
  AiTutorApplicationStatus,
  AiTutorCitation,
  AiTutorDiagram,
} from "@intellia360/shared/types/api/aiTutor";

const DEFAULT_TIMEOUT_MS = 35_000;
const MIN_TIMEOUT_MS = 1_000;
const MAX_TIMEOUT_MS = 35_000;
const MIN_SECRET_LENGTH = 32;
const MAX_RESPONSE_BYTES = 256 * 1024;
const MAX_AI_CONTEXT_CHARS = 1_500;
const PYTHON_TUTOR_PATH = "/v1/tutor/ask";
const SUBJECT_FILTER_RE = /^[a-z][a-z0-9_-]{1,63}$/;
const GRADE_ID_RE = /^grade([1-9]|1[0-2])$/;
const CONTROL_CHAR_RE = /[\x00-\x08\x0a-\x1f\x7f]/;

export const HEADER_INTERNAL_TIMESTAMP = "X-Internal-Timestamp";
export const HEADER_INTERNAL_NONCE = "X-Internal-Nonce";
export const HEADER_INTERNAL_SIGNATURE = "X-Internal-Signature";
export const HEADER_REQUEST_ID = "X-Request-Id";

export type PythonTutorErrorKind =
  | "not-configured"
  | "invalid-request"
  | "auth-failed"
  | "conflict"
  | "timeout"
  | "overloaded"
  | "model-failed"
  | "upstream"
  | "invalid-response";

export class PythonTutorError extends Error {
  readonly kind: PythonTutorErrorKind;
  readonly httpStatus: number;
  readonly requestId: string;
  readonly applicationStatus?: AiTutorApplicationStatus;

  constructor(
    message: string,
    kind: PythonTutorErrorKind,
    httpStatus: number,
    requestId: string,
    applicationStatus?: AiTutorApplicationStatus
  ) {
    super(message);
    this.name = "PythonTutorError";
    this.kind = kind;
    this.httpStatus = httpStatus;
    this.requestId = requestId;
    this.applicationStatus = applicationStatus;
  }
}

export interface VerifiedHistoryTurn {
  role: "user" | "assistant";
  content: string;
}

export interface AskPythonTutorInput {
  question: string;
  verifiedGrade: string;
  subject?: string;
  aiContext?: string;
  conversationHistory?: VerifiedHistoryTurn[];
}

export interface PythonTutorResult {
  requestId: string;
  status:
    | "success"
    | "insufficient_context"
    | "knowledge_base_empty"
    | "safety_refusal"
    | "conversational_response";
  verifiedSelectedGrade: number;
  answer: string;
  citations: AiTutorCitation[];
  diagram?: AiTutorDiagram | null;
  httpStatus: 200;
  latencyMs: number;
}

const HistoryTurnSchema = z
  .object({
    role: z.enum(["user", "assistant"]),
    content: z
      .string()
      .refine((v) => !v.includes("\x00") && v.trim().length >= 1 && v.trim().length <= 1000, {
        message: "Invalid history turn content length.",
      }),
  })
  .strict();

const ConversationHistorySchema = z
  .array(HistoryTurnSchema)
  .max(6)
  .superRefine((turns, ctx) => {
    if (turns.length === 0) return;
    if (turns.length % 2 !== 0) {
      ctx.addIssue({ code: "custom", message: "Conversation history must contain complete pairs." });
      return;
    }
    let totalChars = 0;
    for (let i = 0; i < turns.length; i++) {
      const expected = i % 2 === 0 ? "user" : "assistant";
      if (turns[i].role !== expected) {
        ctx.addIssue({
          code: "custom",
          message: "Conversation history must alternate strictly between user and assistant.",
        });
        return;
      }
      totalChars += turns[i].content.trim().length;
    }
    if (totalChars > 4000) {
      ctx.addIssue({ code: "custom", message: "Conversation history exceeds 4000 characters." });
    }
  });

const PythonCitationSchema = z
  .object({
    citation_id: z.string().min(1).max(32),
    document_title: z.string().min(1).max(300),
    grade: z.number().int().min(1).max(12),
    subject: z.string().min(1).max(64),
    chapter: z.string().min(1).max(256),
    lesson: z.string().min(1).max(256),
    topic: z.string().min(1).max(256),
    page_number: z.number().int().min(1),
    page_range: z.string().min(1).max(64).nullable().optional(),
    lesson_number: z.number().int().min(1).nullable().optional(),
    similarity_score: z.number().finite(),
  })
  .strict();

const PythonApplicationStatusSchema = z.enum([
  "success",
  "insufficient_context",
  "knowledge_base_empty",
  "safety_refusal",
  "conversational_response",
  "invalid_model_output",
  "grounding_failed",
  "provider_not_configured",
  "retrieval_error",
  "generation_error",
  "request_timeout",
  "service_overloaded",
  "invalid_query",
]);

const PythonTutorAskResponseSchema = z
  .object({
    request_id: z.string().uuid(),
    status: PythonApplicationStatusSchema,
    verified_selected_grade: z.number().int().min(1).max(12),
    answer: z.string().min(1).max(16_000),
    citations: z.array(PythonCitationSchema).max(20),
    diagram: z
      .object({
        kind: z.string().min(1).max(64),
        title: z.string().min(1).max(200),
        svg: z.string().min(1).max(64_000),
        caption: z.string().max(400).nullable().optional(),
      })
      .strict()
      .nullable()
      .optional(),
    error_code: z.string().max(128).nullable().optional(),
  })
  .strict();

const EXPECTED_HTTP_BY_APP_STATUS: Record<AiTutorApplicationStatus, number> = {
  success: 200,
  insufficient_context: 200,
  knowledge_base_empty: 200,
  safety_refusal: 200,
  conversational_response: 200,
  invalid_model_output: 502,
  grounding_failed: 502,
  provider_not_configured: 503,
  retrieval_error: 503,
  generation_error: 503,
  request_timeout: 504,
  service_overloaded: 429,
  invalid_query: 400,
};

/** Parse authoritative website grade ("grade1".."grade12") into strict int 1..12. */
export function parseVerifiedGradeInt(gradeId: string, requestId = "validation"): number {
  if (typeof gradeId !== "string") {
    throw new PythonTutorError("Invalid student grade.", "invalid-request", 400, requestId);
  }
  const match = GRADE_ID_RE.exec(gradeId.trim());
  if (!match) {
    throw new PythonTutorError(
      "Student grade must be one of grade1 through grade12.",
      "invalid-request",
      400,
      requestId
    );
  }
  return Number.parseInt(match[1], 10);
}

/** Validate fixed server-side AI_TUTOR_SERVICE_URL configuration cleanly. */
export function resolvePythonTutorEndpoint(rawBaseUrl: string | undefined, requestId = "config"): string {
  const trimmed = (rawBaseUrl ?? "").trim();
  if (!trimmed) {
    throw new PythonTutorError(
      "Python AI Tutor service URL is not configured.",
      "not-configured",
      503,
      requestId
    );
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new PythonTutorError(
      "Python AI Tutor service URL is invalid.",
      "not-configured",
      503,
      requestId
    );
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new PythonTutorError(
      "Python AI Tutor service URL must use http or https.",
      "not-configured",
      503,
      requestId
    );
  }
  if (parsed.username || parsed.password) {
    throw new PythonTutorError(
      "Python AI Tutor service URL must not embed credentials.",
      "not-configured",
      503,
      requestId
    );
  }
  if (parsed.search || parsed.hash) {
    throw new PythonTutorError(
      "Python AI Tutor service URL must not contain query parameters or fragments.",
      "not-configured",
      503,
      requestId
    );
  }
  if (parsed.pathname !== "" && parsed.pathname !== "/") {
    throw new PythonTutorError(
      "Python AI Tutor service URL must be a base origin without a path prefix.",
      "not-configured",
      503,
      requestId
    );
  }

  return `${parsed.origin}${PYTHON_TUTOR_PATH}`;
}

export function resolveConfiguredTimeoutMs(rawTimeoutMs: string | undefined): number {
  const parsed = Number(rawTimeoutMs);
  if (!Number.isFinite(parsed) || parsed < MIN_TIMEOUT_MS) {
    return DEFAULT_TIMEOUT_MS;
  }
  return Math.min(Math.floor(parsed), MAX_TIMEOUT_MS);
}

export function signInternalHttpPayload(args: {
  secret: string;
  method: "POST";
  path: string;
  rawBodyBytes: Buffer;
  timestamp: string;
  nonce: string;
}): string {
  const bodySha256Hex = crypto.createHash("sha256").update(args.rawBodyBytes).digest("hex");
  const canonical = `${args.timestamp}.${args.nonce}.${args.method.toUpperCase()}.${args.path}.${bodySha256Hex}`;
  return crypto
    .createHmac("sha256", Buffer.from(args.secret, "utf8"))
    .update(canonical, "utf8")
    .digest("hex");
}

async function readBoundedResponseText(
  response: Response,
  requestId: string,
  signal: AbortSignal,
  maxBytes = MAX_RESPONSE_BYTES
): Promise<string> {
  const declaredLen = response.headers.get("content-length");
  if (declaredLen !== null) {
    const parsedLen = Number(declaredLen.trim());
    if (!Number.isFinite(parsedLen) || parsedLen < 0 || parsedLen > maxBytes) {
      await response.body?.cancel().catch(() => {});
      throw new PythonTutorError(
        "Python AI Tutor response exceeded maximum allowed size.",
        "invalid-response",
        502,
        requestId
      );
    }
  }

  if (response.body) {
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let totalBytes = 0;

    const abortPromise = new Promise<never>((_, reject) => {
      if (signal.aborted) {
        reject(new Error("Python AI Tutor response body timeout"));
        return;
      }
      signal.addEventListener(
        "abort",
        () => reject(new Error("Python AI Tutor response body timeout")),
        { once: true }
      );
    });

    try {
      while (true) {
        const { done, value } = await Promise.race([reader.read(), abortPromise]);
        if (done) break;
        if (!value || value.byteLength === 0) continue;
        totalBytes += value.byteLength;
        if (totalBytes > maxBytes) {
          await reader.cancel().catch(() => {});
          throw new PythonTutorError(
            "Python AI Tutor response stream exceeded maximum allowed size.",
            "invalid-response",
            502,
            requestId
          );
        }
        chunks.push(value);
      }
    } catch (err) {
      await reader.cancel().catch(() => {});
      throw err;
    }

    return Buffer.concat(chunks.map((c) => Buffer.from(c.buffer, c.byteOffset, c.byteLength))).toString("utf8");
  }

  const buffer = await response.arrayBuffer();
  if (buffer.byteLength > maxBytes) {
    throw new PythonTutorError(
      "Python AI Tutor response buffer exceeded maximum allowed size.",
      "invalid-response",
      502,
      requestId
    );
  }
  return Buffer.from(buffer).toString("utf8");
}

function isAbortOrTimeoutError(err: unknown): boolean {
  if (!(err instanceof Error)) return false;
  return (
    err.name === "AbortError" ||
    err.name === "TimeoutError" ||
    err.message.toLowerCase().includes("aborted") ||
    err.message.toLowerCase().includes("timeout")
  );
}

/**
 * Send one authenticated, signed request to the private Python AI Tutor service (`POST /v1/tutor/ask`).
 */
export async function askPythonTutor(input: AskPythonTutorInput): Promise<PythonTutorResult> {
  if (typeof window !== "undefined") {
    throw new PythonTutorError(
      "Python AI Tutor client cannot run in browser context.",
      "not-configured",
      500,
      "browser-forbidden"
    );
  }

  const started = Date.now();
  const requestId = crypto.randomUUID();
  const endpointUrl = resolvePythonTutorEndpoint(process.env.AI_TUTOR_SERVICE_URL, requestId);

  const secret = (process.env.AI_SERVICE_SHARED_SECRET ?? "").trim();
  if (!secret || secret.length < MIN_SECRET_LENGTH) {
    throw new PythonTutorError(
      "Python AI Tutor shared secret is not configured safely.",
      "not-configured",
      503,
      requestId
    );
  }

  const cleanedQuestion = typeof input.question === "string" ? input.question.trim() : "";
  if (!cleanedQuestion || cleanedQuestion.length > 1000 || cleanedQuestion.includes("\x00")) {
    throw new PythonTutorError(
      "Student question failed validation.",
      "invalid-request",
      400,
      requestId
    );
  }

  const verifiedGradeInt = parseVerifiedGradeInt(input.verifiedGrade, requestId);

  let validatedSubject: string | undefined;
  if (input.subject !== undefined) {
    const normalizedSubj = input.subject.trim().toLowerCase();
    if (!SUBJECT_FILTER_RE.test(normalizedSubj)) {
      throw new PythonTutorError("Invalid curriculum subject filter.", "invalid-request", 400, requestId);
    }
    validatedSubject = normalizedSubj;
  }

  let validatedAiContext: string | undefined;
  if (input.aiContext !== undefined) {
    if (typeof input.aiContext !== "string" || CONTROL_CHAR_RE.test(input.aiContext)) {
      throw new PythonTutorError("Invalid lesson aiContext provided.", "invalid-request", 400, requestId);
    }
    const normalizedAiContext = input.aiContext.trim();
    if (!normalizedAiContext || normalizedAiContext.length > MAX_AI_CONTEXT_CHARS) {
      throw new PythonTutorError("Lesson aiContext length failed validation.", "invalid-request", 400, requestId);
    }
    validatedAiContext = normalizedAiContext;
  }

  let validatedHistory: VerifiedHistoryTurn[] | undefined;
  if (input.conversationHistory && input.conversationHistory.length > 0) {
    const histResult = ConversationHistorySchema.safeParse(input.conversationHistory);
    if (!histResult.success) {
      throw new PythonTutorError(
        "Invalid conversation history provided to Python AI Tutor client.",
        "invalid-request",
        400,
        requestId
      );
    }
    validatedHistory = histResult.data.map((t) => ({ role: t.role, content: t.content.trim() }));
  }

  const outgoingPayload: {
    request_id: string;
    question: string;
    verified_selected_grade: number;
    subject?: string;
    ai_context?: string;
    conversation_history?: VerifiedHistoryTurn[];
  } = {
    request_id: requestId,
    question: cleanedQuestion,
    verified_selected_grade: verifiedGradeInt,
  };
  if (validatedSubject) {
    outgoingPayload.subject = validatedSubject;
  }
  if (validatedAiContext) {
    outgoingPayload.ai_context = validatedAiContext;
  }
  if (validatedHistory && validatedHistory.length > 0) {
    outgoingPayload.conversation_history = validatedHistory;
  }

  const rawBodyText = JSON.stringify(outgoingPayload);
  const rawBodyBytes = Buffer.from(rawBodyText, "utf8");
  const timestamp = Math.floor(Date.now() / 1000).toString();
  const nonce = crypto.randomBytes(16).toString("hex");
  const signature = signInternalHttpPayload({
    secret,
    method: "POST",
    path: PYTHON_TUTOR_PATH,
    rawBodyBytes,
    timestamp,
    nonce,
  });

  const timeoutMs = resolveConfiguredTimeoutMs(process.env.AI_TUTOR_REQUEST_TIMEOUT_MS);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error("Python AI Tutor timeout")), timeoutMs);

  let response: Response;
  let responseText: string;

  try {
    response = await fetch(endpointUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [HEADER_INTERNAL_TIMESTAMP]: timestamp,
        [HEADER_INTERNAL_NONCE]: nonce,
        [HEADER_INTERNAL_SIGNATURE]: signature,
        [HEADER_REQUEST_ID]: requestId,
      },
      body: rawBodyBytes,
      redirect: "manual",
      cache: "no-store",
      signal: controller.signal,
    });

    if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) {
      await response.body?.cancel().catch(() => {});
      throw new PythonTutorError(
        "Redirects are forbidden for internal AI Tutor calls.",
        "invalid-response",
        502,
        requestId
      );
    }

    responseText = await readBoundedResponseText(response, requestId, controller.signal);
  } catch (err) {
    if (err instanceof PythonTutorError) throw err;
    if (isAbortOrTimeoutError(err) || controller.signal.aborted) {
      throw new PythonTutorError(
        "Python AI Tutor request timed out.",
        "timeout",
        504,
        requestId,
        "request_timeout"
      );
    }
    throw new PythonTutorError(
      "Could not reach the internal Python AI Tutor service.",
      "upstream",
      503,
      requestId
    );
  } finally {
    clearTimeout(timer);
  }

  // Handle internal transport/auth failures cleanly before application response schema check.
  if (response.status === 401 || response.status === 403) {
    throw new PythonTutorError(
      "Internal service authentication with Python AI Tutor failed.",
      "auth-failed",
      503,
      requestId
    );
  }
  if (response.status === 409) {
    throw new PythonTutorError(
      "Duplicate conflicting in-flight request rejected by Python AI Tutor.",
      "conflict",
      503,
      requestId
    );
  }
  if (response.status === 413 || response.status === 415 || response.status === 422) {
    throw new PythonTutorError(
      "Internal request rejected by Python AI Tutor validation.",
      "invalid-request",
      502,
      requestId
    );
  }

  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(responseText);
  } catch {
    throw new PythonTutorError(
      "Python AI Tutor returned malformed JSON.",
      "invalid-response",
      502,
      requestId
    );
  }

  // Handle FastAPI error envelope returned on auth/rate-limit/unavailable errors (e.g. 503 INTERNAL_AUTH_NOT_CONFIGURED, 429 NONCE_STORE_CAPACITY_EXCEEDED).
  const isErrorEnvelope =
    typeof parsedJson === "object" &&
    parsedJson !== null &&
    "success" in parsedJson &&
    (parsedJson as { success?: unknown }).success === false &&
    "error" in parsedJson;

  if (isErrorEnvelope) {
    const errObj = (parsedJson as { error?: { code?: unknown } }).error;
    const code = typeof errObj?.code === "string" ? errObj.code : "UPSTREAM_ERROR";
    if (code === "NONCE_STORE_CAPACITY_EXCEEDED") {
      throw new PythonTutorError(
        "Python AI Tutor replay protection capacity exceeded.",
        "overloaded",
        429,
        requestId,
        "service_overloaded"
      );
    }
    if (code === "INTERNAL_AUTH_NOT_CONFIGURED" || code === "INTERNAL_AUTH_WEAK_SECRET") {
      throw new PythonTutorError(
        "Internal service authentication configuration rejected by Python AI Tutor.",
        "auth-failed",
        503,
        requestId
      );
    }
    throw new PythonTutorError(
      `Python AI Tutor returned internal error (${code}).`,
      "upstream",
      502,
      requestId
    );
  }

  const parsed = PythonTutorAskResponseSchema.safeParse(parsedJson);
  if (!parsed.success) {
    throw new PythonTutorError(
      "Python AI Tutor response failed runtime schema verification.",
      "invalid-response",
      502,
      requestId
    );
  }

  const data = parsed.data;
  if (data.request_id !== requestId) {
    throw new PythonTutorError(
      "Python AI Tutor response request_id mismatch.",
      "invalid-response",
      502,
      requestId
    );
  }
  if (data.verified_selected_grade !== verifiedGradeInt) {
    throw new PythonTutorError(
      "Python AI Tutor response grade mismatch.",
      "invalid-response",
      502,
      requestId
    );
  }

  const expectedHttp = EXPECTED_HTTP_BY_APP_STATUS[data.status];
  if (response.status !== expectedHttp) {
    throw new PythonTutorError(
      `Python AI Tutor HTTP status (${response.status}) contradicted application status (${data.status}).`,
      "invalid-response",
      502,
      requestId
    );
  }

  for (const cit of data.citations) {
    if (cit.grade !== verifiedGradeInt) {
      throw new PythonTutorError(
        "Cross-grade citation returned by Python AI Tutor was rejected.",
        "invalid-response",
        502,
        requestId
      );
    }
  }

  if (data.status === "success" && data.citations.length === 0) {
    throw new PythonTutorError(
      "Successful grounded Python answer lacked required source citations.",
      "invalid-response",
      502,
      requestId
    );
  }
  if (data.status !== "success" && data.citations.length > 0) {
    throw new PythonTutorError(
      "Non-success Python response unexpectedly included citations.",
      "invalid-response",
      502,
      requestId
    );
  }

  if (data.status === "invalid_model_output" || data.status === "grounding_failed") {
    throw new PythonTutorError(
      "Python AI Tutor failed output or grounding validation.",
      "model-failed",
      502,
      requestId,
      data.status
    );
  }
  if (
    data.status === "provider_not_configured" ||
    data.status === "retrieval_error" ||
    data.status === "generation_error"
  ) {
    throw new PythonTutorError(
      "Python AI Tutor upstream provider or retrieval service unavailable.",
      "upstream",
      503,
      requestId,
      data.status
    );
  }
  if (data.status === "request_timeout") {
    throw new PythonTutorError(
      "Python AI Tutor request timed out.",
      "timeout",
      504,
      requestId,
      data.status
    );
  }
  if (data.status === "service_overloaded") {
    throw new PythonTutorError(
      "Python AI Tutor service is currently overloaded.",
      "overloaded",
      429,
      requestId,
      data.status
    );
  }
  if (data.status === "invalid_query") {
    throw new PythonTutorError(
      "Question rejected by Python AI Tutor validation.",
      "invalid-request",
      400,
      requestId,
      data.status
    );
  }

  const sanitizedCitations: AiTutorCitation[] = data.citations.map((cit) => ({
    citationId: cit.citation_id,
    grade: cit.grade,
    documentTitle: cit.document_title,
    subject: cit.subject,
    chapter: cit.chapter,
    lessonTitle: cit.lesson,
    topic: cit.topic,
    lessonNumber: cit.lesson_number ?? null,
    pageNumber: cit.page_number,
    pageRange: cit.page_range ?? null,
  }));

  return {
    requestId: data.request_id,
    status: data.status,
    verifiedSelectedGrade: data.verified_selected_grade,
    answer: data.answer,
    citations: sanitizedCitations,
    diagram:
      data.status === "success" && data.diagram
        ? {
            kind: data.diagram.kind,
            title: data.diagram.title,
            svg: data.diagram.svg,
            caption: data.diagram.caption ?? null,
          }
        : null,
    httpStatus: 200,
    latencyMs: Date.now() - started,
  };
}
