// Runs before the page paints: marks that scripts work (so reveal animations may hide things) and applies a saved theme.
document.documentElement.classList.add("js");
try {
  const saved = localStorage.getItem("lf-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch (e) {
  /* storage can be blocked; the system preference then decides */
}
