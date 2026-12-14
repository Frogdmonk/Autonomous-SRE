import { NextRequest, NextResponse } from "next/server";

// Server-side ONLY environment variables (never exposed via NEXT_PUBLIC_*)
const API_BASE_URL = process.env.API_BASE_URL || "http://127.0.0.1:8000";
const API_DEV_TOKEN = process.env.API_DEV_TOKEN || "change-me-locally";

async function proxyRequest(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await context.params;
  const search = request.nextUrl.search || "";
  const targetUrl = `${API_BASE_URL.replace(/\/$/, "")}/${path.join("/")}${search}`;

  const headers = new Headers();
  headers.set("X-API-Token", API_DEV_TOKEN);
  const auth = request.headers.get("authorization");
  if (auth) headers.set("Authorization", auth);
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const operator = request.headers.get("x-operator");
  if (operator) headers.set("X-Operator", operator);

  let body: string | undefined;
  if (!["GET", "HEAD"].includes(request.method)) {
    body = await request.text();
  }

  try {
    const upstream = await fetch(targetUrl, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
    });
    const text = await upstream.text();
    return new NextResponse(text, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") || "application/json",
      },
    });
  } catch (err) {
    return NextResponse.json(
      {
        error: {
          code: "API_UNREACHABLE",
          message: "Unable to reach the Autonomous SRE platform API.",
          details: { detail: err instanceof Error ? err.message : String(err) },
        },
      },
      { status: 502 },
    );
  }
}

export const GET = proxyRequest;
export const POST = proxyRequest;
export const PUT = proxyRequest;
export const DELETE = proxyRequest;
