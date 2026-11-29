import {test} from "node:test";
import assert from "node:assert/strict";
import worker from "./worker.mjs";

test("requires HTTPS and only forwards the B7 endpoints", async () => {
    for (const [url, status] of [
        ["http://example.test/chat", 403],
        ["https://example.test/chat?leak=1", 404],
        ["https://example.test/elsewhere", 404],
        ["https://example.test/chat", 503],
    ]) {
        assert.equal((await worker.fetch(new Request(url, {method: "POST"}), {})).status, status);
    }
});

test("forwards device auth, replaces caller proof, drops forwarded headers, and refuses redirects", async (t) => {
    const key = "G".repeat(43);
    const token = "A".repeat(43);
    const body = JSON.stringify({message: "synthetic test"});
    t.mock.method(globalThis, "fetch", async (url, init) => {
        assert.equal(url, "https://b7-backend.onrender.com/chat");
        assert.equal(init.redirect, "manual");
        assert.deepEqual(Object.fromEntries(init.headers), {
            "content-type": "application/json", "x-b7-device-token": token, "x-b7-origin-key": key,
        });
        assert.equal(await new Response(init.body).text(), body);
        return new Response(null, {status: 302, headers: {Location: "https://example.test"}});
    });
    const request = new Request("https://example.test/chat", {method: "POST", body, headers: {
        "Content-Type": "application/json", "X-B7-Device-Token": token, "X-B7-Origin-Key": "spoof",
        "X-Forwarded-Proto": "spoof", "X-Forwarded-For": "spoof",
    }});
    const response = await worker.fetch(request, {B7_RENDER_ORIGIN_KEY: key});
    assert.equal(response.status, 502);
    assert.equal(response.headers.has("Location"), false);
});
