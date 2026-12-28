import crypto from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  askPythonTutor,
  HEADER_INTERNAL_NONCE,
  HEADER_INTERNAL_SIGNATURE,
  HEADER_INTERNAL_TIMESTAMP,
  HEADER_REQUEST_ID,
  parseVerifiedGradeInt,
  PythonTutorError,
  resolveConfiguredTimeoutMs,
  resolvePythonTutorEndpoint,
  signInternalHttpPayload,
} from "@/lib/ai/pythonTutorClient";

const VALID_SECRET = "test-shared-secret-with-at-least-32-chars";
const VALID_URL = "http://127.0.0.1:8000";

function makeValidPythonResponse(args: {
  requestId: string;
  grade?: number;
  status?: string;
  answer?: string;
  citations?: Array<Record<string, unknown>>;
  errorCode?: string | null;
}) {
  const grade = args.grade ?? 1;
  const status = args.status ?? "success";
  return {
    request_id: args.requestId,
    status,
    verified_selected_grade: grade,
    answer: args.answer ?? "2 + 3 = 5 [S1].",
    citations:
      args.citations ??
      (status === "success"
        ? [
            {
              citation_id: "S1",
              document_title: "Grade 1 Math",
              grade,
              subject: "math",
              chapter: "Chapter 1",
              lesson: "Lesson 1: Addition",
              topic: "Adding numbers",
              page_number: 4,
              page_range: "4-5",
              lesson_number: 1,
              similarity_score: 0.89,
            },
          ]
        : []),
    error_code: args.errorCode ?? null,
  };
}

function jsonReply(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

beforeEach(() => {
  vi.stubEnv("AI_TUTOR_SERVICE_URL", VALID_URL);
  vi.stubEnv("AI_SERVICE_SHARED_SECRET", VALID_SECRET);
  vi.stubEnv("AI_TUTOR_REQUEST_TIMEOUT_MS", "35000");
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("pythonTutorClient configuration and helpers", () => {
  it("validates AI_TUTOR_SERVICE_URL strictly and rejects unsafe schemes, credentials, queries, fragments, or paths", () => {
    expect(resolvePythonTutorEndpoint("http://127.0.0.1:8000")).toBe("http://127.0.0.1:8000/v1/tutor/ask");
    expect(resolvePythonTutorEndpoint("https://tutor.internal:8443/")).toBe("https://tutor.internal:8443/v1/tutor/ask");

    for (const badUrl of [
      "",
      "   ",
      "ftp://127.0.0.1:8000",
      "file:///etc/passwd",
      "http://user:pass@127.0.0.1:8000",
      "http://127.0.0.1:8000?foo=bar",
      "http://127.0.0.1:8000#frag",
      "http://127.0.0.1:8000/custom/prefix",
      "not-a-url",
    ]) {
      expect(() => resolvePythonTutorEndpoint(badUrl)).toThrowError(PythonTutorError);
    }
  });

  it("caps timeout at 35,000ms and validates grade1..grade12 strictly", () => {
    expect(resolveConfiguredTimeoutMs(undefined)).toBe(35_000);
    expect(resolveConfiguredTimeoutMs("90000")).toBe(35_000);
    expect(resolveConfiguredTimeoutMs("15000")).toBe(15_000);
    expect(resolveConfiguredTimeoutMs("abc")).toBe(35_000);

    expect(parseVerifiedGradeInt("grade1")).toBe(1);
    expect(parseVerifiedGradeInt("grade12")).toBe(12);
    for (const badGrade of ["grade0", "grade13", "Grade 1", "1", "admin", ""]) {
      expect(() => parseVerifiedGradeInt(badGrade)).toThrowError(PythonTutorError);
    }
  });
});

describe("askPythonTutor signing, transport, and runtime validation", () => {
  it("signs exact transmitted UTF-8 bytes (including Unicode) with valid HMAC, timestamp, and nonce once without retries", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url, init) => {
      const headers = init?.headers as Record<string, string>;
      const rawBytes = Buffer.from(init?.body as Uint8Array);
      const parsedPayload = JSON.parse(rawBytes.toString("utf8"));

      expect(url).toBe("http://127.0.0.1:8000/v1/tutor/ask");
      expect(init?.redirect).toBe("manual");
      expect(headers["Content-Type"]).toBe("application/json");
      expect(headers[HEADER_REQUEST_ID]).toBe(parsedPayload.request_id);
      expect(headers[HEADER_INTERNAL_TIMESTAMP]).toMatch(/^\d+$/);
      expect(headers[HEADER_INTERNAL_NONCE]).toMatch(/^[0-9a-f]{32}$/);

      const expectedSig = signInternalHttpPayload({
        secret: VALID_SECRET,
        method: "POST",
        path: "/v1/tutor/ask",
        rawBodyBytes: rawBytes,
        timestamp: headers[HEADER_INTERNAL_TIMESTAMP],
        nonce: headers[HEADER_INTERNAL_NONCE],
      });
      expect(headers[HEADER_INTERNAL_SIGNATURE]).toBe(expectedSig);

      const digestHex = crypto.createHash("sha256").update(rawBytes).digest("hex");
      const canonical = `${headers[HEADER_INTERNAL_TIMESTAMP]}.${headers[HEADER_INTERNAL_NONCE]}.POST./v1/tutor/ask.${digestHex}`;
      const independentHmac = crypto.createHmac("sha256", VALID_SECRET).update(canonical).digest("hex");
      expect(headers[HEADER_INTERNAL_SIGNATURE]).toBe(independentHmac);

      return jsonReply(200, makeValidPythonResponse({ requestId: parsedPayload.request_id, grade: 2 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await askPythonTutor({
      question: "What is ½ + ½ in മലയാളം / maths? 😊",
      verifiedGrade: "grade2",
      subject: "math",
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(res.status).toBe("success");
    expect(res.verifiedSelectedGrade).toBe(2);
    expect(res.citations).toHaveLength(1);
    expect(res.citations[0]).toEqual({
      citationId: "S1",
      grade: 2,
      documentTitle: "Grade 1 Math",
      subject: "math",
      chapter: "Chapter 1",
      lessonTitle: "Lesson 1: Addition",
      topic: "Adding numbers",
      lessonNumber: 1,
      pageNumber: 4,
      pageRange: "4-5",
    });
  });

  it("rejects missing or short shared secrets before any network call", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    vi.stubEnv("AI_SERVICE_SHARED_SECRET", "");
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "not-configured",
    });

    vi.stubEnv("AI_SERVICE_SHARED_SECRET", "too-short-secret");
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "not-configured",
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects redirects and performs zero automatic retries or direct provider fallbacks", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response("", { status: 302, headers: { location: "https://evil.example" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
      httpStatus: 502,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("enforces request header timeout cleanly", async () => {
    vi.useFakeTimers();
    try {
      vi.stubEnv("AI_TUTOR_REQUEST_TIMEOUT_MS", "1000");
      const fetchMock = vi.fn().mockImplementation(
        (_url, init) =>
          new Promise((_resolve, reject) => {
            init.signal.addEventListener("abort", () => {
              reject(Object.assign(new Error("Aborted"), { name: "AbortError" }));
            });
          })
      );
      vi.stubGlobal("fetch", fetchMock);

      const pending = askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" });
      const assertion = expect(pending).rejects.toMatchObject({
        kind: "timeout",
        httpStatus: 504,
        applicationStatus: "request_timeout",
      });
      await vi.advanceTimersByTimeAsync(1_100);
      await assertion;
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("enforces timeout during slow response body streaming", async () => {
    vi.useFakeTimers();
    try {
      vi.stubEnv("AI_TUTOR_REQUEST_TIMEOUT_MS", "1000");
      const slowStream = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"request_id":'));
        },
      });
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(slowStream, { status: 200 })));

      const pending = askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" });
      const assertion = expect(pending).rejects.toMatchObject({
        kind: "timeout",
        httpStatus: 504,
      });
      await vi.advanceTimersByTimeAsync(1_100);
      await assertion;
    } finally {
      vi.useRealTimers();
    }
  });

  it("rejects oversized upstream responses via Content-Length or streamed bytes", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response("{}", { status: 200, headers: { "content-length": String(512 * 1024) } })
      )
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    const hugeBytes = new Uint8Array(300 * 1024).fill(97);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(hugeBytes, { status: 200 })));
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });
  });

  it("rejects invalid schema, unknown status, request_id mismatch, grade mismatch, cross-grade citations, and HTTP mismatches", async () => {
    // 1. Invalid JSON
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonReply(200, "{broken-json")));
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 2. Request ID mismatch
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonReply(200, makeValidPythonResponse({ requestId: crypto.randomUUID(), grade: 1 })))
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 3. Grade mismatch in response
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(200, makeValidPythonResponse({ requestId: reqId, grade: 2 }));
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 4. Cross-grade citation inside grade1 response
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        const body = makeValidPythonResponse({ requestId: reqId, grade: 1 });
        body.citations = [{ ...(body.citations[0] as Record<string, unknown>), grade: 5 }];
        return jsonReply(200, body);
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 5. Unknown application status
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(200, { ...makeValidPythonResponse({ requestId: reqId, grade: 1 }), status: "invented_status" });
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 6. HTTP / application status mismatch (200 with grounding_failed)
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(200, makeValidPythonResponse({ requestId: reqId, grade: 1, status: "grounding_failed", citations: [] }));
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 7. Successful grounded response missing citations
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(200, makeValidPythonResponse({ requestId: reqId, grade: 1, status: "success", citations: [] }));
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // 8. Non-success response carrying unauthorized citations
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        const okCits = makeValidPythonResponse({ requestId: reqId, grade: 1 }).citations;
        return jsonReply(
          200,
          makeValidPythonResponse({
            requestId: reqId,
            grade: 1,
            status: "knowledge_base_empty",
            citations: okCits as Array<Record<string, unknown>>,
          })
        );
      })
    );
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "invalid-response",
    });
  });

  it("maps Python 502/503/504/429/401/409 and network failures cleanly with zero retries", async () => {
    const cases: Array<[number, string | null, string]> = [
      [502, "invalid_model_output", "model-failed"],
      [502, "grounding_failed", "model-failed"],
      [503, "provider_not_configured", "upstream"],
      [503, "retrieval_error", "upstream"],
      [503, "generation_error", "upstream"],
      [504, "request_timeout", "timeout"],
      [429, "service_overloaded", "overloaded"],
    ];

    for (const [httpStatus, appStatus, expectedKind] of cases) {
      const fetchMock = vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(
          httpStatus,
          makeValidPythonResponse({
            requestId: reqId,
            grade: 1,
            status: appStatus!,
            citations: [],
            errorCode: appStatus!.toUpperCase(),
          })
        );
      });
      vi.stubGlobal("fetch", fetchMock);
      await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
        kind: expectedKind,
        httpStatus,
        applicationStatus: appStatus,
      });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    }

    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonReply(401, { success: false, error: { code: "INVALID_SIGNATURE" } })));
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "auth-failed",
    });

    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonReply(409, { success: false, error: { code: "REQUEST_ID_CONFLICT" } })));
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "conflict",
    });

    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed: ECONNREFUSED")));
    await expect(askPythonTutor({ question: "2+2?", verifiedGrade: "grade1" })).rejects.toMatchObject({
      kind: "upstream",
      httpStatus: 503,
    });
  });

  it("validates bounded conversationHistory at client level and rejects >3 exchanges or non-alternating roles", async () => {
    await expect(
      askPythonTutor({
        question: "Follow up?",
        verifiedGrade: "grade1",
        conversationHistory: [{ role: "user", content: "Incomplete pair" }],
      })
    ).rejects.toMatchObject({ kind: "invalid-request" });

    await expect(
      askPythonTutor({
        question: "Follow up?",
        verifiedGrade: "grade1",
        conversationHistory: Array.from({ length: 8 }, (_, idx) => ({
          role: idx % 2 === 0 ? "user" : "assistant",
          content: `Turn ${idx}`,
        })),
      })
    ).rejects.toMatchObject({ kind: "invalid-request" });
  });

  it("accepts HTTP 200 conversational_response with empty citations and rejects unauthorized citations or HTTP mismatch", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(
          200,
          makeValidPythonResponse({
            requestId: reqId,
            grade: 8,
            status: "conversational_response",
            answer: "Hello! 👋 I'm Intellia AI Tutor, your learning buddy on Intellia360.",
            citations: [],
          })
        );
      })
    );
    const convRes = await askPythonTutor({ question: "Hello", verifiedGrade: "grade8" });
    expect(convRes.status).toBe("conversational_response");
    expect(convRes.verifiedSelectedGrade).toBe(8);
    expect(convRes.citations).toEqual([]);

    // Reject conversational_response unexpectedly carrying citations
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        const fakeCits = makeValidPythonResponse({ requestId: reqId, grade: 8 }).citations;
        return jsonReply(
          200,
          makeValidPythonResponse({
            requestId: reqId,
            grade: 8,
            status: "conversational_response",
            answer: "Hello",
            citations: fakeCits as Array<Record<string, unknown>>,
          })
        );
      })
    );
    await expect(askPythonTutor({ question: "Hello", verifiedGrade: "grade8" })).rejects.toMatchObject({
      kind: "invalid-response",
    });

    // Reject conversational_response on non-200 HTTP status
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (_u, init) => {
        const reqId = JSON.parse(Buffer.from(init.body).toString("utf8")).request_id;
        return jsonReply(
          502,
          makeValidPythonResponse({
            requestId: reqId,
            grade: 8,
            status: "conversational_response",
            answer: "Hello",
            citations: [],
          })
        );
      })
    );
    await expect(askPythonTutor({ question: "Hello", verifiedGrade: "grade8" })).rejects.toMatchObject({
      kind: "invalid-response",
    });
  });

  it("forwards bounded aiContext as signed ai_context and rejects invalid control chars or oversized values", async () => {
    const sampleContext = "Use the Decimal Wall and Base-10 scaling step-by-step.";
    const fetchMock = vi.fn().mockImplementation(async (_url, init) => {
      const rawBytes = Buffer.from(init?.body as Uint8Array);
      const parsedPayload = JSON.parse(rawBytes.toString("utf8"));
      expect(parsedPayload.ai_context).toBe(sampleContext);
      const headers = init?.headers as Record<string, string>;
      expect(headers[HEADER_INTERNAL_SIGNATURE]).toBe(
        signInternalHttpPayload({
          secret: VALID_SECRET,
          method: "POST",
          path: "/v1/tutor/ask",
          rawBodyBytes: rawBytes,
          timestamp: headers[HEADER_INTERNAL_TIMESTAMP],
          nonce: headers[HEADER_INTERNAL_NONCE],
        })
      );
      return jsonReply(200, makeValidPythonResponse({ requestId: parsedPayload.request_id, grade: 4 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await askPythonTutor({
      question: "Compare 0.2 and 0.12",
      verifiedGrade: "grade4",
      subject: "math",
      aiContext: `  ${sampleContext}  `,
    });
    expect(res.status).toBe("success");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    for (const badContext of ["", "   ", "bad\x00context", "bad\ncontext", "x".repeat(1501)]) {
      await expect(
        askPythonTutor({
          question: "Compare 0.2 and 0.12",
          verifiedGrade: "grade4",
          aiContext: badContext,
        })
      ).rejects.toMatchObject({ kind: "invalid-request", httpStatus: 400 });
    }
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
