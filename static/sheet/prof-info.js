// Pop-out detail cards for every proficiency badge on the sheet.
// Payload arrives server-built in window.SHEETCFG.profInfo (core/prof_info.py),
// keyed "<kind>|<display name>" — matching each badge's data-kind/data-prof.
// Visuals reuse the .cond-popout language from status.js so the sheet stays
// consistent; positioning anchors under the clicked chip with flip/clamp.
(function () {
  'use strict';

  function infoFor(badge) {
    const cfg = window.SHEETCFG || {};
    const store = cfg.profInfo || {};
    const kind = badge.getAttribute('data-kind') || '';
    const name = badge.getAttribute('data-prof') || '';
    return store[kind + '|' + name] || null;
  }

  function escHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  }

  let currentPopout = null;
  let currentBadge = null;
  let dismissListener = null;

  function removePopout() {
    if (currentPopout) { currentPopout.remove(); currentPopout = null; }
    if (dismissListener) { document.removeEventListener('click', dismissListener, true); dismissListener = null; }
    document.removeEventListener('keydown', escListener, true);
    currentBadge = null;
  }

  function escListener(e) {
    if (e.key === 'Escape') removePopout();
  }

  function openPopout(badge) {
    // Re-clicking the open badge toggles it closed instead of re-rendering.
    if (currentPopout && currentBadge === badge) { removePopout(); return; }
    removePopout();
    const info = infoFor(badge);
    if (!info) return; // unknown bubble (free-text custom entry) — nothing invented for it
    const kind = badge.getAttribute('data-kind') || '';

    const popout = document.createElement('div');
    popout.className = 'cond-popout prof-info-popout';
    popout.innerHTML =
      '<div class="pi-head"><span class="pi-tag">' + escHtml(info.tag || '') + '</span>' +
      '<strong class="pi-title">' + escHtml(info.title || '') + '</strong></div>' +
      (info.html || '') +
      bonusLineForKind(kind) +
      '<div class="pi-foot">Click anywhere outside to close</div>';
    document.body.appendChild(popout);
    currentPopout = popout;

    const rect = badge.getBoundingClientRect();
    const pw = popout.offsetWidth, ph = popout.offsetHeight;
    let left = rect.left;
    if (left + pw > window.innerWidth - 8) left = Math.max(8, window.innerWidth - pw - 8);
    let top = rect.bottom + 4;
    if (top + ph > window.innerHeight - 8) {           // no room below → open above
      const above = rect.top - ph - 4;
      top = above >= 8 ? above : Math.max(8, window.innerHeight - ph - 8);
    }
    popout.style.left = left + 'px';
    popout.style.top = top + 'px';
    currentBadge = badge;

    // Dismiss on any click outside — capture phase so stopPropagation from
    // sheet widgets (item badges, steppers) can't swallow it; proficiency-badge
    // clicks are skipped here since the toggle handler above owns them.
    setTimeout(() => {
      dismissListener = e => {
        if (!popout.isConnected) { if (dismissListener) document.removeEventListener('click', dismissListener, true); dismissListener = null; return; }
        if (popout.contains(e.target)) return;
        if (e.target && e.target.closest && e.target.closest('.prof-badge[data-kind], .defense-badge[data-kind]')) return;
        removePopout();
      };
      document.addEventListener('click', dismissListener, true);
      document.addEventListener('keydown', escListener, true);
    }, 0);
  }

  function bonusLineForKind(kind) {
    const cfg = window.SHEETCFG || {};
    const n = parseInt(cfg.charProfBonusOrDefault, 10) || 2;
    if (kind === 'weapon') return `<div class="pi-bonus">Adds your proficiency bonus <strong>+${n}</strong> to attack rolls with this weapon.</div>`;
    if (kind === 'save') return `<div class="pi-bonus">When you make a saving throw of this type you add your proficiency bonus <strong>+${n}</strong>.</div>`;
    if (kind === 'tool') return `<div class="pi-bonus">Expertise would double your roll chip to <strong>+${n * 2}</strong>.</div>`;
    return '';
  }

  document.addEventListener('click', function (e) {
    const badge = e.target && e.target.closest ? e.target.closest('.prof-badge[data-kind][data-prof], .defense-badge[data-kind][data-prof]') : null;
    if (!badge) return;
    e.preventDefault();
    e.stopPropagation();
    openPopout(badge);
  });

  // Close on scroll/resize — a fixed-position card drifting away from its chip reads as broken.
  window.addEventListener('scroll', removePopout, true);
  window.addEventListener('resize', removePopout);
})();