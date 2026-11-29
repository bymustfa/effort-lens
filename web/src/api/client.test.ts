import { expect, it } from "vitest";

import { api, ApiError, CSRF_HEADER, unwrap } from "@/api/client";

function capture() {
  const seen: Request[] = [];
  const fetch = async (request: Request) => {
    seen.push(request);
    return new Response(JSON.stringify({ detail: "nope" }), {
      status: 403,
      headers: { "Content-Type": "application/json" },
    });
  };
  return { seen, fetch };
}

it("adds the CSRF header to writes only", async () => {
  const { seen, fetch } = capture();
  await api.GET("/api/v1/auth/me", { fetch });
  await api.POST("/api/v1/auth/logout", { fetch });
  expect(seen[0]?.headers.get(CSRF_HEADER)).toBeNull();
  expect(seen[1]?.headers.get(CSRF_HEADER)).toBe("1");
});

it("turns an error response into an ApiError with the server's detail", async () => {
  const { fetch } = capture();
  const error = await unwrap(api.GET("/api/v1/auth/me", { fetch })).catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 403, message: "nope" });
});
