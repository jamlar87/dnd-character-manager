/* Shared portrait tile for lists built in the browser.
 *
 * Server-rendered pages use the Jinja macro in templates/_char_portrait.html;
 * this is the JS twin (DM tools' players panel, encounter participants, NPC
 * pickers, ...). Portraits are multi-MB base64 data URLs, so the tile always
 * points at the cacheable image route with a thumbnail size — never at a data:
 * URL.
 *
 * charPortraitTile(id, name, {size, hasPortrait, extraClass, kind})
 *   hasPortrait === false  → initial tile, no request
 *   hasPortrait === true   → <img>, falls back to the initial on load failure
 *   hasPortrait undefined  → <img> with the same onerror fallback
 *   kind === 'npc'         → /api/dm/npc/{id}/portrait-image instead of the
 *                            character route
 *   src                    → render this URL directly (shared reference art)
 */
function charPortraitTile(charId, name, opts) {
  opts = opts || {};
  const size = opts.size || 32;
  const mobile = Math.round(size * 0.86);
  const cls = 'char-portrait' + (opts.extraClass ? ' ' + opts.extraClass : '');
  const style = `--cp-size:${size}px;--cp-size-mobile:${mobile}px`;
  const label = String(name == null ? '?' : name);
  const initial = label.trim().charAt(0).toUpperCase() || '?';
  // Shared implementation in static/ui/dom.js.
  const esc = window.escapeHtml;
  // Reference art (shared library: monsters/items/NPCs). The caller passes the
  // full URL; a 404 (image not generated yet) falls back to the initial tile,
  // which is exactly the lazy-fill UX.
  const direct = opts.src || '';
  if (direct) {
    return `<img src="${esc(direct)}" alt="${esc(label)}" loading="lazy" decoding="async"
      class="${cls} cp-clickable" style="${style}" data-cp-fallback="${esc(initial)}"
      data-full="${esc(direct)}" data-label="${esc(label)}" title="Click to view full size">`;
  }
  if (!charId || opts.hasPortrait === false) {
    return `<span class="${cls} char-portrait-empty" style="${style};font-size:${Math.round(size * 0.42)}px" aria-hidden="true">${esc(initial)}</span>`;
  }
  const base = opts.kind === 'npc' ? '/api/dm/npc/' : '/api/character/';
  // Two sizes requested: the tile slot is 2x for crispness.
  const tile = `${base}${charId}/portrait-image?size=${size * 2}`;
  return `<img src="${tile}" alt="${esc(label)} portrait"
    loading="lazy" decoding="async" class="${cls} cp-clickable" style="${style}"
    data-cp-fallback="${esc(initial)}" data-full="${esc(tile)}" data-label="${esc(label)}"
    title="Click to view full size">`;
}

/* Click any portrait or reference image to see it full size.
 *
 * Every list in the app renders through charPortraitTile/refArtImg, so wiring the click here covers
 * monsters, items, NPCs and characters at once — previously only the character sheet's own 80px
 * portrait was clickable (openPortraitModal in sheet.js), which is why NPCs had no way to enlarge.
 *
 * Tiles deliberately request a thumbnail (`?size=` small) because they sit in dense rows. The viewer
 * swaps that parameter for a large one, so the browser pulls the full-resolution art only when asked
 * for. The overlay is built here rather than in a template so every page gets it from layout.html,
 * and the click stops propagation because these tiles sit inside clickable rows and pickers.
 */
function openPortraitFull(ev, img) {
  if (ev && ev.stopPropagation) ev.stopPropagation();
  if (ev && ev.preventDefault) ev.preventDefault();
  if (!img) return;
  const src = img.getAttribute('data-full') || img.getAttribute('src') || '';
  if (!src) return;
  const label = img.getAttribute('data-label') || img.getAttribute('alt') || '';
  // Ask for a large render. Replacing the parameter keeps this working for every route
  // (/api/ref-image/..., /api/character/.../portrait-image, /api/dm/npc/.../portrait-image) without
  // knowing each one's shape. No parameter at all (some external URLs) just gets one appended.
  const full = /([?&]size=)\d+/.test(src)
    ? src.replace(/([?&]size=)\d+/, '$1' + 1024)
    : src + (src.indexOf('?') === -1 ? '?' : '&') + 'size=1024';

  let ov = document.getElementById('cp-full-overlay');
  if (!ov) {
    ov = document.createElement('div');
    ov.id = 'cp-full-overlay';
    ov.setAttribute('style', 'display:none;position:fixed;inset:0;background:rgba(0,0,0,0.82);'
      + 'z-index:400;align-items:center;justify-content:center;flex-direction:column;gap:0.6rem;padding:1rem');
    ov.onclick = e => { if (e.target === ov) ov.style.display = 'none'; };
    const imgEl = document.createElement('img');
    imgEl.id = 'cp-full-image';
    imgEl.setAttribute('style', 'max-width:95vw;max-height:88vh;width:auto;height:auto;'
      + 'object-fit:contain;border-radius:8px;box-shadow:0 8px 40px rgba(0,0,0,0.6)');
    imgEl.onerror = () => { imgEl.alt = 'that image could not be loaded'; };
    const cap = document.createElement('div');
    cap.id = 'cp-full-caption';
    cap.setAttribute('style', 'color:#fff;font-size:0.9rem;opacity:0.85;text-align:center');
    ov.appendChild(imgEl);
    ov.appendChild(cap);
    document.body.appendChild(ov);
    // Escape closes it. Registered once, with the overlay.
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') ov.style.display = 'none';
    });
  }
  document.getElementById('cp-full-image').src = full;
  document.getElementById('cp-full-caption').textContent = label;
  ov.style.display = 'flex';
}

/* Swap a failed portrait request for the initial tile (no portrait stored,
   or not visible to this user). */
function charPortraitFallback(img) {
  if (!img || !img.parentNode) return;
  const initial = img.getAttribute('data-cp-fallback') || '?';
  const span = document.createElement('span');
  span.className = img.className.replace(/\s*char-portrait-empty\s*/, ' ') + ' char-portrait-empty';
  span.setAttribute('style', (img.getAttribute('style') || '') +
    ';display:flex;align-items:center;justify-content:center;border-style:dashed;color:var(--text-muted);font-weight:600');
  span.setAttribute('aria-hidden', 'true');
  span.textContent = initial;
  img.parentNode.replaceChild(span, img);
}

/* Full-size reference art for a detail view (bestiary card, item popup, NPC
 * stat card). Floats right so the existing copy keeps its layout. A tile-sized
 * thumbnail is useless here — the point of a detail view is the picture — and a
 * not-yet-generated image hides itself instead of showing a broken glyph,
 * because the heading already names the thing.
 */
function refArtImg(kind, name, px) {
  if (!name) return '';
  const size = px || 256;
  const src = `/api/ref-image/${kind}/${encodeURIComponent(name)}?size=${size * 2}`;
  return `<img src="${src}"
    alt="${String(name)}" loading="lazy" decoding="async" class="cp-clickable"
    data-full="${src}" data-label="${String(name)}" title="Click to view full size"
    data-cp-hide-if-broken="1"
    style="float:right;width:${size}px;max-width:40%;height:auto;border-radius:8px;margin:0 0 0.6rem 0.9rem;border:1px solid var(--border);cursor:zoom-in">`;
}

/* Wire the tiles once, from here, instead of writing onclick/onerror into every
 * tile's markup.
 *
 * `error` does not bubble, so the fallback needs the capture phase; the click
 * is delegated on the bubble phase and `openPortraitFull` still stops the event
 * so tiles keep working inside clickable rows. A CSP without 'unsafe-inline'
 * would silently kill the attributes this replaces, leaving broken-image
 * glyphs in every list.
 */
if (!window.__cpTileWiring) {
  window.__cpTileWiring = true;
  document.addEventListener('error', function (ev) {
    const el = ev.target;
    if (!el || el.tagName !== 'IMG') return;
    if (el.hasAttribute('data-cp-hide-if-broken')) { el.style.display = 'none'; return; }
    if (el.hasAttribute('data-cp-fallback')) charPortraitFallback(el);
  }, true);
  document.addEventListener('click', function (ev) {
    const el = ev.target && ev.target.closest ? ev.target.closest('img[data-full]') : null;
    if (el) openPortraitFull(ev, el);
  });
  // Tiles that already errored before this file ran (cached 404, bfcache restore)
  // would never be revisited by the capture listener.
  document.querySelectorAll('img[data-cp-fallback]').forEach(function (img) {
    if (img.complete && img.naturalWidth === 0) charPortraitFallback(img);
  });
}

/* Read an <input type=file> pick and downscale it in the browser.
 *
 * Portraits are stored as data URLs in the DB, so an unresized phone photo
 * would add megabytes to every row that references it — the same thing that
 * made the old portraits 1.9-3.4 MB. Downscaling here keeps the stored image
 * to a couple hundred KB while staying sharp at tile sizes (tiles request
 * ?size=<=1024px thumbnails anyway).
 *
 * Returns a Promise<string dataURL>; resolves with '' when there is no file.
 */
function downscaleImageFile(file, maxPx) {
  return new Promise((resolve, reject) => {
    if (!file) { resolve(''); return; }
    const limit = maxPx || 1024;
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('could not read the file'));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error('that file is not a readable image'));
      img.onload = () => {
        try {
          const scale = Math.min(1, limit / Math.max(img.width, img.height));
          if (scale >= 1 && file.size < 400 * 1024) { resolve(reader.result); return; }
          const canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.round(img.width * scale));
          canvas.height = Math.max(1, Math.round(img.height * scale));
          canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
          const out = canvas.toDataURL('image/webp', 0.85);
          // Some browsers ignore the webp type and hand back a PNG; accept it
          // only if it is actually smaller than the original.
          if (out.startsWith('data:image/webp') || out.length < String(reader.result).length) {
            resolve(out);
          } else {
            resolve(reader.result);
          }
        } catch (err) { resolve(reader.result); }
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}
