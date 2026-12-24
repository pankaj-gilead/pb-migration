/* Classic views inside the dashboard shell (?embed=1).
   - marks the page as embedded (static/embed.css hides its own header and sidebar);
   - links to other classic views stay embedded inside the shell's frame;
   - links to the dashboard itself ("/") open in the whole window. */
(function () {
  'use strict';
  document.documentElement.classList.add('embedded');

  function embedded(url) {
    url.searchParams.set('embed', '1');
    return url.pathname + url.search + url.hash;
  }

  document.addEventListener('click', function (event) {
    const link = event.target.closest && event.target.closest('a[href]');
    if (!link || link.target === '_blank' || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const url = new URL(link.getAttribute('href'), location.href);
    if (url.origin !== location.origin) return;
    if (url.pathname === '/' || url.pathname === '/extraction') {
      link.target = '_top';
      return;
    }
    if (/^\/(?:files|preview|runs\/[^/]+\/)/.test(url.pathname)) return; // documents and run files
    event.preventDefault();
    location.href = embedded(url);
  }, true);

  // Pages that rewrite their own address (document journey) keep the embed flag.
  const replace = history.replaceState.bind(history);
  history.replaceState = function (state, title, href) {
    if (href) {
      const url = new URL(href, location.href);
      if (url.origin === location.origin) href = embedded(url);
    }
    return replace(state, title, href);
  };
})();
