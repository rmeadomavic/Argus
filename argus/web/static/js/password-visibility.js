(() => {
    const toggle = document.getElementById("reveal");
    const input = document.getElementById(toggle.getAttribute("aria-controls"));
    function reveal(visible) {
        input.type = visible ? "text" : "password";
        toggle.textContent = visible ? "Hide" : "Show";
        toggle.setAttribute("aria-pressed", String(visible));
    }
    toggle.addEventListener("click", () => reveal(input.type === "password"));
    input.form.addEventListener("submit", () => reveal(false));
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) reveal(false);
    });
})();
