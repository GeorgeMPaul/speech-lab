// Dark unless this person chose light. Only that choice is kept, in their own browser.
(function () {
  const root = document.documentElement;
  const saved = () => { try { return localStorage.getItem("se-theme"); } catch { return null; } };
  const show = (theme) => root.setAttribute("data-theme", theme === "light" ? "light" : "dark");
  show(saved());
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".theme-toggle")) return;
    const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    show(next);
    try { localStorage.setItem("se-theme", next); } catch {}
  });
})();
