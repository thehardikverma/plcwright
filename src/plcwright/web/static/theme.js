/* Applies the saved colour theme before the page paints (no flash). Loaded in <head>; app.js owns the toggle. */
(function () {
  try {
    var t = localStorage.getItem("plcwright.theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* storage blocked: follow the system */ }
})();
