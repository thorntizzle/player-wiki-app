(() => {
  const pane = document.querySelector('[data-play-combat-url]');
  if (!(pane instanceof HTMLElement)) return;
  let active = false, timer = 0, generation = 0, request = null;
  let revision = '', token = '';
  const ready = () => active && !pane.hidden && !document.hidden && navigator.onLine;
  const stop = () => {
    generation += 1;
    window.clearTimeout(timer); timer = 0;
    request?.abort(); request = null;
  };
  const refresh = async () => {
    if (!ready() || request) return;
    const ownGeneration = generation;
    const controller = new AbortController(); request = controller;
    try {
      const headers = {'X-Requested-With': 'XMLHttpRequest'};
      if (revision && token) {
        headers['X-Live-Revision'] = revision;
        headers['X-Live-View-Token'] = token;
      }
      const response = await fetch(pane.dataset.playCombatUrl, {
        headers, credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      });
      if (!response.ok || response.redirected) throw new Error('Combat read unavailable');
      const payload = await response.json();
      if (!ready() || ownGeneration !== generation || controller.signal.aborted) return;
      if (!Number.isSafeInteger(payload.live_revision) || payload.live_revision < 0
          || typeof payload.live_view_token !== 'string' || typeof payload.changed !== 'boolean'
          || (payload.changed && typeof payload.html !== 'string')) throw new Error('Invalid Combat response');
      if (payload.changed) pane.innerHTML = payload.html;
      revision = String(payload.live_revision); token = payload.live_view_token;
    } catch (error) {
      if (ready() && ownGeneration === generation && !controller.signal.aborted) {
        pane.textContent = 'Combat could not be refreshed. Reopen this view or use Combat controls.';
        revision = ''; token = '';
      }
    } finally {
      if (request === controller) request = null;
      if (ready() && ownGeneration === generation) timer = window.setTimeout(refresh, 3000);
    }
  };
  window.__playerWikiPlayCombat = {
    activate(value) {
      stop(); active = value;
      if (ready()) refresh();
    },
  };
  document.addEventListener('visibilitychange', () => {
    stop(); if (ready()) refresh();
  });
  window.addEventListener('offline', stop);
  window.addEventListener('online', () => { stop(); if (ready()) refresh(); });
  window.addEventListener('pagehide', stop);
  window.addEventListener('pageshow', () => { stop(); if (ready()) refresh(); });
})();
