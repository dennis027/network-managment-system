// Pick the theme before the first paint so the page doesn't flash (external file: the CSP forbids inline scripts).
(function () {
  var t = null;
  try { t = localStorage.getItem('nms.theme'); } catch (e) {}
  if (t !== 'light' && t !== 'dark') t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  document.documentElement.classList.toggle('dark', t === 'dark');
})();
