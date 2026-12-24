{% load static %}
const CACHE_NAME = "mashrooi-static-v1";
const OFFLINE_URL = "/offline/";

const PRECACHE_URLS = [
    OFFLINE_URL,
    "{% static 'manifest.webmanifest' %}",
    "{% static 'css/mashrooi.css' %}",
    "{% static 'vendor/fonts.css' %}",
    "{% static 'vendor/webpixels/all.css' %}",
    "{% static 'vendor/bootstrap-icons/bootstrap-icons.min.css' %}",
    "{% static 'js/bootstrap.bundle.min.js' %}",
    "{% static 'js/chart.umd.min.js' %}",
    "{% static 'img/logo-light.png' %}",
    "{% static 'img/logo-dark.png' %}",
    "{% static 'img/pwa-192.png' %}",
    "{% static 'img/pwa-512.png' %}",
];

const SENSITIVE_PATH_PREFIXES = [
    "/admin/",
    "/accounts/",
    "/login/",
    "/logout/",
    "/register/",
    "/profile/",
    "/dashboard/",
    "/analytics/",
    "/coordinator/",
    "/proposals/",
    "/projects/",
    "/team/",
    "/jobs/",
    "/notifications/",
    "/i18n/",
    "/media/",
];

self.addEventListener("install", (event) => {
    event.waitUntil(
        caches
            .open(CACHE_NAME)
            .then((cache) => cache.addAll(PRECACHE_URLS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener("activate", (event) => {
    event.waitUntil(
        caches
            .keys()
            .then((keys) =>
                Promise.all(
                    keys
                        .filter((key) => key !== CACHE_NAME)
                        .map((key) => caches.delete(key))
                )
            )
            .then(() => self.clients.claim())
    );
});

function isSensitivePath(pathname) {
    return SENSITIVE_PATH_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}

self.addEventListener("fetch", (event) => {
    const request = event.request;

    // Network-only for non-GET / mutating requests (POST, PUT, PATCH, DELETE, etc.)
    if (request.method !== "GET") {
        return;
    }

    const url = new URL(request.url);

    // Ignore cross-origin requests and the service worker script itself
    if (url.origin !== self.location.origin || url.pathname === "/sw.js") {
        return;
    }

    // Network-first for HTML navigation with offline fallback (never cache HTML responses)
    const acceptHeader = request.headers.get("Accept") || "";
    if (request.mode === "navigate" || acceptHeader.includes("text/html")) {
        event.respondWith(
            fetch(request).catch(() => caches.match(OFFLINE_URL))
        );
        return;
    }

    // Never cache sensitive, authenticated, media, or dynamic API endpoints
    if (isSensitivePath(url.pathname)) {
        return;
    }

    // Cache-first for static assets under /static/
    if (url.pathname.startsWith("/static/")) {
        event.respondWith(
            caches.match(request).then((cached) => {
                if (cached) {
                    return cached;
                }
                return fetch(request).then((response) => {
                    if (
                        response &&
                        response.status === 200 &&
                        response.type === "basic" &&
                        !response.headers.get("Set-Cookie")
                    ) {
                        const copy = response.clone();
                        caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
                    }
                    return response;
                });
            })
        );
    }
});
