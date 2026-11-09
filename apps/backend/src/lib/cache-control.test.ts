/**
 * The API's CloudFront stores answers marked "public" and ignores the query
 * string, so a public answer to one country or grade went to all of them.
 * Answers that differ by query string may only be cached by the browser.
 */
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ db: {} as Record<string, unknown> }));
vi.mock("@/lib/db", () => ({ db: new Proxy({}, { get: (_t, prop) => h.db[prop as string] }) }));

import { createFakeDb } from "@/lib/adaptive/test-support/fake-db";
import { browserCache } from "@/lib/cache-control";
import { GET as catalog } from "@/app/api/billing/catalog/route";
import { GET as leaderboard } from "@/app/api/student/leaderboard/route";

const get = (path: string) => new NextRequest(`http://localhost${path}`);

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("browserCache", () => {
  it("lets only the browser keep an answer", () => {
    expect(browserCache(60)).toBe("private, max-age=60");
    expect(browserCache(60, 300)).toBe("private, max-age=60, stale-while-revalidate=300");
  });
});

describe("answers that differ by query string", () => {
  it("the price list answers for the country asked, and only the browser caches it", async () => {
    h.db = createFakeDb().db as unknown as Record<string, unknown>;
    for (const country of ["IN", "US"]) {
      const res = await catalog(get(`/api/billing/catalog?country=${country}`));
      expect(res.status).toBe(200);
      expect((await res.json()).data.country).toBe(country);
      expect(res.headers.get("cache-control")).toMatch(/^private,/);
    }
  });

  it("the leaderboard is not shared through the CDN either", async () => {
    h.db = {
      studentProfile: { findMany: async () => [], count: async () => 0 },
    };
    const res = await leaderboard(get("/api/student/leaderboard?grade=grade7"));
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toMatch(/^private,/);
    expect(res.headers.get("cache-control")).not.toContain("s-maxage");
  });
});
