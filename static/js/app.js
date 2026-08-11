(() => {
  const sidebar = document.getElementById("app-sidebar");
  const button = document.getElementById("menu-button");
  const scrim = document.getElementById("sidebar-scrim");
  if (!sidebar || !button || !scrim) return;

  const close = () => {
    sidebar.classList.remove("sidebar-open");
    scrim.hidden = true;
    button.setAttribute("aria-expanded", "false");
  };
  button.addEventListener("click", () => {
    const open = sidebar.classList.toggle("sidebar-open");
    scrim.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
  });
  scrim.addEventListener("click", close);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });
})();
