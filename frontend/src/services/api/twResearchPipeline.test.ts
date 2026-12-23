import { afterEach, describe, expect, it, vi } from "vitest";

import { contentDispositionFilename } from "./client";
import {
  downloadTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassArtifact,
  fetchTwResearchFirstPassPipeline,
  fetchTwResearchFirstPassTicks,
} from "./twResearch";

function jsonResponse(body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json", ...headers },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("contentDispositionFilename", () => {
  it("reads the backend attachment filename", () => {
    expect(contentDispositionFilename("attachment; filename=TW-2330-first-pass-fps_1.json")).toBe(
      "TW-2330-first-pass-fps_1.json",
    );
    expect(contentDispositionFilename('attachment; filename="a b.json"')).toBe("a b.json");
  });

  it("prefers RFC 6266 filename* and tolerates missing headers", () => {
    expect(
      contentDispositionFilename("attachment; filename=plain.json; filename*=UTF-8''%E5%8F%B0.json"),
    ).toBe("台.json");
    expect(contentDispositionFilename(null)).toBeNull();
    expect(contentDispositionFilename("attachment")).toBeNull();
  });
});

describe("first-pass pipeline API", () => {
  it("requests pipeline and ticks with credentials and a bounded limit", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);

    await fetchTwResearchFirstPassPipeline("fpj_1");
    await fetchTwResearchFirstPassTicks("fpj_1", 999);
    await fetchTwResearchFirstPassTicks("fpj_1", 0);

    const calls = fetchMock.mock.calls as unknown as Array<[string, RequestInit]>;
    expect(calls[0][0]).toMatch(/\/tw-research\/first-pass\/jobs\/fpj_1\/pipeline$/);
    expect(calls[1][0]).toMatch(/\/jobs\/fpj_1\/ticks\?limit=200$/);
    expect(calls[2][0]).toMatch(/\/jobs\/fpj_1\/ticks\?limit=1$/);
    for (const [, init] of calls) expect(init.credentials).toBe("include");
  });

  it("routes artifacts to the snapshot or live endpoint", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ mutability: "live" }));
    vi.stubGlobal("fetch", fetchMock);

    await fetchTwResearchFirstPassArtifact({ kind: "snapshot", snapshotId: "fps_1" }, "TW:2330");
    await fetchTwResearchFirstPassArtifact({ kind: "live", jobId: "fpj_1" }, "TW:2330");

    const urls = (fetchMock.mock.calls as unknown as Array<[string]>).map(([url]) => url);
    expect(urls[0]).toMatch(/\/first-pass\/snapshots\/fps_1\/stocks\/TW%3A2330\/artifact$/);
    expect(urls[1]).toMatch(/\/first-pass\/jobs\/fpj_1\/stocks\/TW%3A2330\/artifact$/);
  });

  it("downloads the real endpoint with credentials and returns the server filename", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(
        { stockId: "TW:2330" },
        { "content-disposition": "attachment; filename=TW-2330-first-pass-fps_1.json" },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = await downloadTwResearchFirstPassArtifact(
      { kind: "snapshot", snapshotId: "fps_1" },
      "TW:2330",
    );

    const [url, init] = (fetchMock.mock.calls as unknown as Array<[string, RequestInit]>)[0];
    expect(url).toMatch(/\/snapshots\/fps_1\/stocks\/TW%3A2330\/artifact$/);
    expect(init.credentials).toBe("include");
    expect(file.filename).toBe("TW-2330-first-pass-fps_1.json");
    expect(JSON.parse(await file.blob.text())).toEqual({ stockId: "TW:2330" });
  });
});
