const TUBES_MODULE_URL =
    "https://cdn.jsdelivr.net/npm/threejs-components@0.0.19/build/cursors/tubes1.min.js";

const PALETTES = {
    light: {
        tubeColors: ["#0f766e", "#14b8a6", "#1e3a5f"],
        lightColors: ["#14b8a6", "#d4a853", "#0f766e", "#1e3a5f"],
        intensity: 145,
    },
    dark: {
        tubeColors: ["#14b8a6", "#0f766e", "#d4a853"],
        lightColors: ["#14b8a6", "#d4a853", "#0f766e", "#164932"],
        intensity: 165,
    },
};

function getCurrentTheme() {
    return document.documentElement.getAttribute("data-bs-theme") === "dark"
        ? "dark"
        : "light";
}

function shouldSkipWebGL() {
    if (typeof window === "undefined" || !window.matchMedia) {
        return true;
    }
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const smallViewport = window.matchMedia("(max-width: 767.98px)").matches;
    return reducedMotion || smallViewport;
}

async function initHeroTubesBackground() {
    const canvas = document.getElementById("heroTubesCanvas");
    if (!canvas || shouldSkipWebGL()) {
        return;
    }

    let app = null;
    let observer = null;

    const cleanup = () => {
        if (observer) {
            observer.disconnect();
            observer = null;
        }
        if (app && typeof app.dispose === "function") {
            try {
                app.dispose();
            } catch (_) {
                // Ignore cleanup errors on unload
            }
        }
        app = null;
    };

    try {
        const { default: TubesCursor } = await import(TUBES_MODULE_URL);
        if (shouldSkipWebGL()) {
            return;
        }

        const initialPalette = PALETTES[getCurrentTheme()];
        app = TubesCursor(canvas, {
            tubes: {
                colors: initialPalette.tubeColors,
                lights: {
                    intensity: initialPalette.intensity,
                    colors: initialPalette.lightColors,
                },
            },
        });

        observer = new MutationObserver((mutations) => {
            for (const mutation of mutations) {
                if (
                    mutation.type === "attributes" &&
                    mutation.attributeName === "data-bs-theme" &&
                    app &&
                    app.tubes
                ) {
                    const nextPalette = PALETTES[getCurrentTheme()];
                    if (typeof app.tubes.setColors === "function") {
                        app.tubes.setColors(nextPalette.tubeColors);
                    }
                    if (typeof app.tubes.setLightsColors === "function") {
                        app.tubes.setLightsColors(nextPalette.lightColors);
                    }
                }
            }
        });

        observer.observe(document.documentElement, {
            attributes: true,
            attributeFilter: ["data-bs-theme"],
        });

        const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
        if (typeof motionQuery.addEventListener === "function") {
            motionQuery.addEventListener("change", (event) => {
                if (event.matches) {
                    canvas.hidden = true;
                    cleanup();
                }
            });
        }

        window.addEventListener("pagehide", cleanup, { once: true });
    } catch (_) {
        // Gracefully fall back to solid #0d1b2a hero background when WebGL/CDN is unavailable
        canvas.hidden = true;
        cleanup();
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initHeroTubesBackground, { once: true });
} else {
    initHeroTubesBackground();
}
