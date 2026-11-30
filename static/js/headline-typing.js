(function () {
    const CHAR_DELAY_MS = 50;

    function initHeadlineTyping() {
        const heading = document.querySelector("[data-typing-headline]");
        if (!heading) {
            return;
        }

        const target = heading.querySelector("[data-typing-target]");
        if (!target) {
            return;
        }

        const fullText = target.textContent.trim();
        if (!fullText) {
            return;
        }

        heading.setAttribute("aria-label", fullText);

        if (
            typeof window === "undefined" ||
            (window.matchMedia &&
                window.matchMedia("(prefers-reduced-motion: reduce)").matches)
        ) {
            target.textContent = fullText;
            return;
        }

        const chars = Array.from(fullText);
        let index = 0;
        let timerId = null;

        target.textContent = "";
        heading.classList.add("is-typing");

        const finishImmediately = () => {
            if (timerId !== null) {
                window.clearTimeout(timerId);
                timerId = null;
            }
            target.textContent = fullText;
            heading.classList.remove("is-typing");
            heading.classList.add("is-typed");
        };

        const tick = () => {
            index += 1;
            target.textContent = chars.slice(0, index).join("");
            if (index < chars.length) {
                timerId = window.setTimeout(tick, CHAR_DELAY_MS);
            } else {
                timerId = null;
                heading.classList.remove("is-typing");
                heading.classList.add("is-typed");
            }
        };

        timerId = window.setTimeout(tick, CHAR_DELAY_MS);

        if (window.matchMedia) {
            const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
            if (typeof motionQuery.addEventListener === "function") {
                motionQuery.addEventListener("change", (event) => {
                    if (event.matches) {
                        finishImmediately();
                    }
                });
            }
        }

        window.addEventListener(
            "pagehide",
            () => {
                if (timerId !== null) {
                    window.clearTimeout(timerId);
                    timerId = null;
                }
            },
            { once: true }
        );
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initHeadlineTyping, { once: true });
    } else {
        initHeadlineTyping();
    }
})();
