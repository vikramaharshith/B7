// The Worker authenticates its HTTPS request to the fixed Render origin.
// The shared key is a Worker secret and a Render environment secret.
const origin = "https://b7-backend.onrender.com";

export default {
    async fetch(request, env) {
        const url = new URL(request.url);
        if (url.protocol !== "https:") return new Response("HTTPS required.", {status: 403});
        const health = request.method === "GET" && url.pathname === "/health";
        const chat = request.method === "POST" && url.pathname === "/chat";
        if (url.search || (!health && !chat)) return new Response("Not found.", {status: 404});
        if (!health && !/^[A-Za-z0-9_-]{43,128}$/.test(env.B7_RENDER_ORIGIN_KEY ?? "")) {
            return new Response("Gateway is unavailable.", {status: 503});
        }

        // Construct headers from scratch. Caller-supplied forwarding and origin headers never pass through.
        const headers = new Headers();
        if (chat) {
            headers.set("X-B7-Origin-Key", env.B7_RENDER_ORIGIN_KEY);
            for (const name of ["Content-Type", "X-B7-Device-Token"]) {
                const value = request.headers.get(name);
                if (value !== null) headers.set(name, value);
            }
        }
        const response = await fetch(origin + url.pathname, {
            method: request.method, headers, body: chat ? request.body : undefined, redirect: "manual",
        });
        if (response.status >= 300 && response.status < 400) {
            return new Response("Unexpected origin redirect.", {status: 502});
        }
        return response;
    },
};
