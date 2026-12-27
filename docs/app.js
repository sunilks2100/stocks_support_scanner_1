const SCREENER_BASE = 'https://www.' + 'screener.in';
const TV_BASE = 'https://in.' + 'tradingview.com';
const GH_API_BASE = 'https://api.' + 'github.com';

const TRACK_STATUSES = ['Watch', 'Bought', 'Alert'];
const LOCAL_TRACK_KEY = 'nse_scanner_tracked_v1';
const GH_CFG_KEY = 'nse_scanner_gh_sync_v1';
const UI_STATE_KEY = 'nse_scanner_ui_state_v1';

let rawData = {
  stocks: [],
  short_term_stocks: [],
  flag_stocks: [],
  long_flag_stocks: [],
  triangle_stocks: [],
  news_stocks: [],
  upcoming_ipos: [],
  indices: []
};
let trackedMap = {};
let currentTab = 'ALL';
let currentPage = 1;
let syncTimer = null;
let openPopoverSymbol = null;
let openSubNoteSymbol = null;
let subNoteCloseTimer = null;
let draftAlertDir = 'ABOVE';
let userSelectedBoard = null;
let isSyncingToGitHub = false;
let pendingSyncAfterCurrent = false;

const BROAD_INDEX_HIERARCHY = [
  'NIFTY 50',
  'NIFTY NEXT 50',
  'NIFTY MIDCAP 150',
  'NIFTY SMALLCAP 250',
  'NIFTY MICROCAP 250',
  'NIFTY 500',
  'NIFTY 1000'
];

function saveUIState() {
  try {
    const state = {
      tab: currentTab,
      page: currentPage,
      horizon: document.getElementById('horizonFilter')?.value || 'LONG',
      search: document.getElementById('search')?.value || '',
      index: document.getElementById('indexFilter')?.value || 'ALL',
      status: document.getElementById('statusFilter')?.value || 'ALL',
      track: document.getElementById('trackFilter')?.value || 'ALL',
      board: userSelectedBoard || document.getElementById('boardFilter')?.value || 'MAINBOARD'
    };
    localStorage.setItem(UI_STATE_KEY, JSON.stringify(state));
  } catch (e) {}
}

function getSavedUIState() {
  try {
    return JSON.parse(localStorage.getItem(UI_STATE_KEY) || 'null');
  } catch (e) {
    return null;
  }
}

function applyInitialSavedUIState() {
  const saved = getSavedUIState();
  if (!saved) return null;

  if (['ALL', 'BUY', 'IPO'].includes(saved.tab)) {
    currentTab = saved.tab;
    document.getElementById('tabAll').classList.toggle('active', currentTab === 'ALL');
    document.getElementById('tabBuy').classList.toggle('active', currentTab === 'BUY');
    document.getElementById('tabIpo').classList.toggle('active', currentTab === 'IPO');
  }
  if (saved.horizon) {
    const hEl = document.getElementById('horizonFilter');
    if ([...hEl.options].some(o => o.value === saved.horizon)) hEl.value = saved.horizon;
  }
  if (typeof saved.search === 'string') {
    document.getElementById('search').value = saved.search;
  }
  if (saved.status) {
    const sEl = document.getElementById('statusFilter');
    if ([...sEl.options].some(o => o.value === saved.status)) sEl.value = saved.status;
  }
  if (saved.board) {
    userSelectedBoard = saved.board;
  }
  updateControlsVisibility();
  return saved;
}

function mapLegacyTag(tag) {
  const t = String(tag || '').trim();
  if (t === 'Track') return 'Watch';
  return TRACK_STATUSES.includes(t) ? t : null;
}

function normalizeTrackedObject(obj) {
  const normalized = {};
  if (!obj || typeof obj !== 'object') return normalized;
  Object.entries(obj).forEach(([k, v]) => {
    const sym = String(k || '').toUpperCase().trim();
    if (!sym) return;

    let rawTags = [];
    let alertObj = null;

    if (Array.isArray(v)) {
      rawTags = v;
    } else if (typeof v === 'string') {
      rawTags = [v];
    } else if (v && typeof v === 'object') {
      if (Array.isArray(v.tags)) rawTags = v.tags;
      if (v.alert && typeof v.alert === 'object') {
        const dir = v.alert.dir === 'BELOW' ? 'BELOW' : 'ABOVE';
        const numPrice = parseFloat(v.alert.price);
        const price = (!isNaN(numPrice) && numPrice > 0) ? numPrice : null;
        if (price !== null) {
          alertObj = { dir, price };
        }
      }
    }

    const cleanSet = new Set(rawTags.map(mapLegacyTag).filter(Boolean));
    if (alertObj) cleanSet.add('Alert');
    const cleanTags = TRACK_STATUSES.filter(t => cleanSet.has(t));

    if (cleanTags.length > 0 || alertObj) {
      normalized[sym] = { tags: cleanTags, alert: alertObj };
    }
  });
  return normalized;
}

function getEntryForSymbol(sym) {
  return trackedMap[String(sym || '').toUpperCase()] || { tags: [], alert: null };
}

function getTagsForSymbol(sym) {
  return getEntryForSymbol(sym).tags;
}

function getAlertForSymbol(sym) {
  return getEntryForSymbol(sym).alert || null;
}

function getDefaultCloseForSymbol(sym) {
  const target = String(sym || '').toUpperCase();
  const all = getAllUniqueStocksAcrossHorizons();
  const found = all.find(s => String(s.symbol || '').toUpperCase() === target);
  if (found && found.close !== null && found.close !== undefined && !isNaN(Number(found.close))) {
    return Number(found.close);
  }
  return null;
}

function isAlertTriggeredForStock(stockObj) {
  if (!stockObj) return false;
  const sym = String(stockObj.symbol || '').toUpperCase();
  const alert = getAlertForSymbol(sym);
  if (!alert || alert.price === null || alert.price === undefined) return false;
  const closeVal = Number(stockObj.close);
  if (isNaN(closeVal)) return false;
  if (alert.dir === 'BELOW') {
    return closeVal <= Number(alert.price);
  }
  return closeVal >= Number(alert.price);
}

function getAllUniqueStocksAcrossHorizons() {
  const bySym = new Map();
  const buckets = [
    rawData.stocks || [],
    rawData.short_term_stocks || [],
    rawData.long_flag_stocks || [],
    rawData.flag_stocks || [],
    rawData.triangle_stocks || [],
    rawData.news_stocks || []
  ];
  buckets.forEach(list => {
    list.forEach(item => {
      const sym = String(item.symbol || '').toUpperCase();
      if (sym && !bySym.has(sym)) {
        bySym.set(sym, item);
      }
    });
  });
  return [...bySym.values()];
}

function detectGitHubRepo() {
  try {
    const host = window.location.hostname;
    const parts = window.location.pathname.split('/').filter(Boolean);
    if (host.endsWith('.github.io') && parts.length >= 1) {
      return { owner: host.replace('.github.io', ''), repo: parts[0] };
    }
  } catch (e) {}
  return { owner: '', repo: '' };
}

function getGitHubConfig() {
  try {
    return JSON.parse(localStorage.getItem(GH_CFG_KEY) || 'null');
  } catch (e) {
    return null;
  }
}

function updateSyncButtonUI(statusText = null, errorTitle = null) {
  const btn = document.getElementById('syncBtn');
  if (!btn) return;
  const isErr = statusText === 'Sync Error';
  btn.classList.toggle('error', isErr);
  btn.classList.remove('connected');
  btn.title = errorTitle || 'Configure GitHub token to sync docs/tracked.json across devices';

  if (isErr) {
    btn.textContent = 'Sync Error';
    btn.style.display = '';
  } else {
    btn.style.display = 'none';
  }
}

async function configureGitHubSync() {
  const detected = detectGitHubRepo();
  const existing = getGitHubConfig() || {};
  const defaultRepo = existing.repoPath || (detected.owner && detected.repo ? `${detected.owner}/${detected.repo}` : '');

  const repoInput = prompt(
    'Enter GitHub repository (owner/repo) to save docs/tracked.json:\n(Leave blank to disable GitHub sync)',
    defaultRepo
  );
  if (repoInput === null) return;
  const trimmedRepo = repoInput
    .trim()
    .replace(/^https?:\/\/github\.com\//i, '')
    .replace(/\.git$/i, '')
    .replace(/^\/+|\/+$/g, '');
  if (!trimmedRepo) {
    localStorage.removeItem(GH_CFG_KEY);
    updateSyncButtonUI();
    return;
  }

  const tokenInput = prompt(
    'Paste your GitHub Fine-Grained Personal Access Token (with Contents: Read & Write permission on this repo):',
    existing.token || ''
  );
  if (tokenInput === null) return;
  const trimmedToken = tokenInput.trim();
  if (!trimmedToken) {
    localStorage.removeItem(GH_CFG_KEY);
    updateSyncButtonUI();
    return;
  }

  localStorage.setItem(GH_CFG_KEY, JSON.stringify({ repoPath: trimmedRepo, token: trimmedToken }));
  updateSyncButtonUI('Syncing...');
  await pushTrackedToGitHub();
}

async function loadTrackedState() {
  try {
    const localSaved = JSON.parse(localStorage.getItem(LOCAL_TRACK_KEY) || '{}');
    trackedMap = normalizeTrackedObject(localSaved);
  } catch (e) {}

  try {
    const res = await fetch('./tracked.json?t=' + Date.now(), { cache: 'no-store' });
    if (res.ok) {
      const remoteData = normalizeTrackedObject(await res.json());
      trackedMap = { ...remoteData, ...trackedMap };
      localStorage.setItem(LOCAL_TRACK_KEY, JSON.stringify(trackedMap));
    }
  } catch (e) {}
  updateSyncButtonUI();
}

async function pushTrackedToGitHub() {
  const cfg = getGitHubConfig();
  if (!cfg || !cfg.repoPath || !cfg.token) return;

  if (isSyncingToGitHub) {
    pendingSyncAfterCurrent = true;
    return;
  }

  isSyncingToGitHub = true;
  const apiUrl = `${GH_API_BASE}/repos/${cfg.repoPath}/contents/docs/tracked.json`;
  const headers = {
    'Authorization': `Bearer ${cfg.token}`,
    'Accept': 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
    'Content-Type': 'application/json'
  };

  const attemptPut = async () => {
    let sha = null;
    const getResp = await fetch(`${apiUrl}?ref=main&t=${Date.now()}`, {
      headers,
      cache: 'no-store'
    });
    if (getResp.ok) {
      const existingFile = await getResp.json();
      sha = existingFile.sha;
    } else if (getResp.status !== 404) {
      const errJson = await getResp.json().catch(() => ({}));
      throw new Error(`GET ${getResp.status}: ${errJson.message || getResp.statusText}`);
    }

    const cleanSorted = {};
    Object.keys(trackedMap).sort().forEach(k => {
      const item = trackedMap[k];
      if (item && Array.isArray(item.tags) && item.tags.length > 0) {
        cleanSorted[k] = item.alert ? { tags: item.tags, alert: item.alert } : { tags: item.tags };
      }
    });

    const contentB64 = btoa(unescape(encodeURIComponent(JSON.stringify(cleanSorted, null, 2) + '\n')));
    const body = {
      message: 'Update tracked stocks watchlist',
      content: contentB64,
      branch: 'main'
    };
    if (sha) body.sha = sha;

    return fetch(apiUrl, {
      method: 'PUT',
      headers,
      body: JSON.stringify(body)
    });
  };

  try {
    updateSyncButtonUI('Saving...');
    let putResp = await attemptPut();
    if (putResp.status === 409) {
      putResp = await attemptPut();
    }
    if (!putResp.ok) {
      const errJson = await putResp.json().catch(() => ({}));
      throw new Error(`PUT ${putResp.status}: ${errJson.message || errJson.statusText}`);
    }
    updateSyncButtonUI('Synced');
  } catch (e) {
    console.error('GitHub Sync Error:', e);
    updateSyncButtonUI('Sync Error', `Sync Error: ${e.message}`);
  } finally {
    isSyncingToGitHub = false;
    if (pendingSyncAfterCurrent) {
      pendingSyncAfterCurrent = false;
      pushTrackedToGitHub();
    }
  }
}

function persistTrackedChanges(keepPopoverOpen = false) {
  localStorage.setItem(LOCAL_TRACK_KEY, JSON.stringify(trackedMap));
  refreshSummaryAndDropdown();
  render();
  if (keepPopoverOpen && openPopoverSymbol) {
    renderPopoverContent(openPopoverSymbol);
    const pop = document.getElementById('tagPopover');
    if (pop) pop.classList.add('open');
  }
  clearTimeout(syncTimer);
  syncTimer = setTimeout(() => { pushTrackedToGitHub(); }, 500);
}

function setDraftAlertDir(event, dir) {
  if (event) {
    event.preventDefault();
    event.stopPropagation();
  }
  draftAlertDir = dir === 'BELOW' ? 'BELOW' : 'ABOVE';
  const aboveBtn = document.getElementById('dirAboveBtn');
  const belowBtn = document.getElementById('dirBelowBtn');
  if (aboveBtn) aboveBtn.classList.toggle('active', draftAlertDir === 'ABOVE');
  if (belowBtn) belowBtn.classList.toggle('active', draftAlertDir === 'BELOW');
}

function stepAlertPrice(event, deltaSign) {
  if (event) {
    event.preventDefault();
    event.stopPropagation();
  }
  const inp = document.getElementById('alertPriceInput');
  if (!inp) return;
  const curr = parseFloat(inp.value);
  const base = !isNaN(curr) ? curr : (getDefaultCloseForSymbol(openPopoverSymbol) || 0);
  const next = Math.max(0.05, Math.round((base + deltaSign * 1) * 100) / 100);
  inp.value = next;
}

function toggleStockTag(event, symbol, tagLabel) {
  if (event) event.stopPropagation();
  const sym = String(symbol || '').toUpperCase();
  const entry = getEntryForSymbol(sym);
  const current = new Set(entry.tags);
  let nextAlert = entry.alert;

  if (current.has(tagLabel)) {
    current.delete(tagLabel);
    if (tagLabel === 'Alert') nextAlert = null;
  } else {
    current.add(tagLabel);
    if (tagLabel === 'Alert') {
      const defaultClose = getDefaultCloseForSymbol(sym);
      nextAlert = nextAlert || { dir: 'ABOVE', price: defaultClose };
      draftAlertDir = nextAlert.dir || 'ABOVE';
    }
  }

  const nextArr = TRACK_STATUSES.filter(t => current.has(t));
  if (nextArr.length > 0) {
    trackedMap[sym] = { tags: nextArr, alert: nextAlert };
  } else {
    delete trackedMap[sym];
  }
  persistTrackedChanges(true);
}

function savePopoverChanges(event, symbol) {
  if (event) event.stopPropagation();
  const sym = String(symbol || '').toUpperCase();
  const priceEl = document.getElementById('alertPriceInput');

  if (priceEl) {
    const dir = draftAlertDir === 'BELOW' ? 'BELOW' : 'ABOVE';
    const numPrice = parseFloat(priceEl.value);
    const price = (!isNaN(numPrice) && numPrice > 0) ? numPrice : getDefaultCloseForSymbol(sym);

    const entry = getEntryForSymbol(sym);
    const current = new Set(entry.tags);
    current.add('Alert');
    const nextArr = TRACK_STATUSES.filter(t => current.has(t));
    trackedMap[sym] = { tags: nextArr, alert: { dir, price } };
  }

  closeTagPopover();
  persistTrackedChanges(false);
}

function clearAllStockTags(event, symbol) {
  if (event) event.stopPropagation();
  const sym = String(symbol || '').toUpperCase();
  delete trackedMap[sym];
  closeTagPopover();
  persistTrackedChanges(false);
}

function escapeHtmlAttr(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function formatAlertSummary(alert) {
  if (!alert) return 'Alert';
  const arrow = alert.dir === 'BELOW' ? '≤' : '≥';
  if (alert.price !== null && alert.price !== undefined) {
    return `${arrow} ₹${Number(alert.price).toLocaleString('en-IN')}`;
  }
  return 'Alert';
}

function renderPopoverContent(sym) {
  const pop = document.getElementById('tagPopover');
  const activeTags = getTagsForSymbol(sym);
  const defaultClose = getDefaultCloseForSymbol(sym);
  const savedAlert = getAlertForSymbol(sym);
  const alertObj = savedAlert || { dir: draftAlertDir || 'ABOVE', price: defaultClose };
  draftAlertDir = alertObj.dir || 'ABOVE';
  const displayPrice = (alertObj.price !== null && alertObj.price !== undefined) ? alertObj.price : (defaultClose || '');
  const showAlertBuilder = activeTags.includes('Alert');

  const activePillsHtml = activeTags.length > 0
    ? `<div class="pop-active-list">${activeTags.map(tag => {
        const label = tag === 'Alert' ? formatAlertSummary(savedAlert || alertObj) : tag;
        return `
          <span class="mini-tag tag-${tag}">
            ${label}<button type="button" class="mini-tag-x" title="Remove ${tag}" onclick="toggleStockTag(event, '${sym}', '${tag}')">×</button>
          </span>
        `;
      }).join('')}</div>`
    : '';

  const checksHtml = TRACK_STATUSES.map(st => `
    <label class="tag-opt" onclick="event.stopPropagation()">
      <input type="checkbox" ${activeTags.includes(st) ? 'checked' : ''} onchange="toggleStockTag(event, '${sym}', '${st}')" />
      <span>${st}</span>
    </label>
  `).join('');

  const alertBuilderHtml = showAlertBuilder
    ? `
      <div class="alert-builder" onclick="event.stopPropagation()">
        <div class="alert-dir-group">
          <button type="button" id="dirAboveBtn" class="alert-dir-btn ${draftAlertDir === 'ABOVE' ? 'active' : ''}" onclick="setDraftAlertDir(event, 'ABOVE')">Above ≥</button>
          <button type="button" id="dirBelowBtn" class="alert-dir-btn ${draftAlertDir === 'BELOW' ? 'active' : ''}" onclick="setDraftAlertDir(event, 'BELOW')">Below ≤</button>
        </div>
        <div class="alert-price-row">
          <input
            type="number"
            step="any"
            inputmode="decimal"
            id="alertPriceInput"
            class="alert-price-input"
            placeholder="Target Price (₹)..."
            value="${displayPrice}"
            onclick="event.stopPropagation()"
            onkeydown="if (event.key === 'Enter') { event.preventDefault(); savePopoverChanges(event, '${sym}'); }"
          />
          <button type="button" class="price-step-btn" title="Decrease price" onclick="stepAlertPrice(event, -1)">−</button>
          <button type="button" class="price-step-btn" title="Increase price" onclick="stepAlertPrice(event, 1)">+</button>
        </div>
      </div>
    `
    : '';

  const actionsHtml = activeTags.length > 0
    ? `
      <button type="button" class="tag-save-btn" onclick="savePopoverChanges(event, '${sym}')">Save</button>
      <button type="button" class="tag-clear-btn" onclick="clearAllStockTags(event, '${sym}')">Clear all</button>
    `
    : `<button type="button" class="tag-cancel-btn" onclick="closeTagPopover()">Cancel</button>`;

  pop.innerHTML = `
    <div class="tag-popover-title">${sym} Flags</div>
    ${activePillsHtml}
    ${checksHtml}
    ${alertBuilderHtml}
    ${actionsHtml}
  `;
}

function positionPopover(pop, triggerEl) {
  if (!pop || !triggerEl) return;
  const rect = triggerEl.getBoundingClientRect();
  const popHeight = pop.offsetHeight || 225;
  const popWidth = 225;

  if (isCompactOrMobileViewport()) {
    const topMobile = Math.min(
      Math.max(12, rect.bottom + 6),
      Math.max(12, window.innerHeight - popHeight - 12)
    );
    const leftMobile = Math.max(12, Math.round((window.innerWidth - popWidth) / 2));
    pop.style.top = `${topMobile}px`;
    pop.style.left = `${leftMobile}px`;
    return;
  }

  const topPos = (rect.bottom + popHeight + 8 > window.innerHeight)
    ? Math.max(8, rect.top - popHeight - 4)
    : (rect.bottom + 4);
  const leftPos = Math.min(window.innerWidth - 240, Math.max(8, rect.left));
  pop.style.top = `${topPos}px`;
  pop.style.left = `${leftPos}px`;
}

function openTagPopover(event, symbol) {
  event.stopPropagation();
  closeSubNotePopover();
  const sym = String(symbol || '').toUpperCase();
  const pop = document.getElementById('tagPopover');

  if (openPopoverSymbol === sym && pop.classList.contains('open')) {
    closeTagPopover();
    return;
  }

  const savedAlert = getAlertForSymbol(sym);
  draftAlertDir = (savedAlert && savedAlert.dir) ? savedAlert.dir : 'ABOVE';
  openPopoverSymbol = sym;
  renderPopoverContent(sym);
  pop.classList.add('open');
  positionPopover(pop, event.currentTarget);
}

function closeTagPopover() {
  openPopoverSymbol = null;
  const pop = document.getElementById('tagPopover');
  if (pop) pop.classList.remove('open');
}

function cancelSubNoteClose() {
  clearTimeout(subNoteCloseTimer);
}

function scheduleSubNoteClose() {
  clearTimeout(subNoteCloseTimer);
  subNoteCloseTimer = setTimeout(() => {
    closeSubNotePopover();
  }, 160);
}

function closeSubNotePopover() {
  clearTimeout(subNoteCloseTimer);
  openSubNoteSymbol = null;
  const pop = document.getElementById('subNotePopover');
  if (pop) pop.classList.remove('open');
}

function openSubNotePopover(event, symbol, isHover = false) {
  if (event) event.stopPropagation();
  cancelSubNoteClose();
  closeTagPopover();

  const sym = String(symbol || '').toUpperCase();
  const pop = document.getElementById('subNotePopover');
  if (!pop) return;

  if (!isHover && openSubNoteSymbol === sym && pop.classList.contains('open')) {
    closeSubNotePopover();
    return;
  }

  const ipo = (rawData.upcoming_ipos || []).find(
    item => String(item.symbol || item.company || '').toUpperCase().trim() === sym
  );
  if (!ipo) return;

  const statusUpper = String(ipo.status || ipo.ipo_status || 'UPCOMING').toUpperCase();
  const isUpcoming = statusUpper === 'UPCOMING';
  const fmtSub = (v) => (v !== null && v !== undefined) ? `${v}x` : (isUpcoming ? 'Upcoming' : 'N/A');
  const anchors = Array.isArray(ipo.anchor_investors) ? ipo.anchor_investors : [];

  const anchorSectionHtml = anchors.length > 0
    ? `
      <div class="anchor-box">
        <div class="anchor-hdr">Anchor Mutual Funds & Institutions (${anchors.length})</div>
        <ul class="anchor-list">
          ${anchors.map(a => `
            <li>
              <strong>${escapeHtmlAttr(a.name)}</strong>${a.amount_cr ? ` <span class="anchor-amt">(₹${Number(a.amount_cr).toLocaleString('en-IN')} Cr)</span>` : ''}
            </li>
          `).join('')}
        </ul>
      </div>
    `
    : `<div class="sub-text" style="color:#64748b;">${isUpcoming ? 'Bidding not yet opened. Anchor mutual fund & institutional list appears 1 day before open.' : 'Anchor mutual fund / institutional breakdown not yet disclosed.'}</div>`;

  pop.innerHTML = `
    <div class="sub-note-title">
      <span>${escapeHtmlAttr(sym)} Subscription</span>
      <span style="font-size:0.68rem; color:#64748b; font-weight:600;">${escapeHtmlAttr(statusUpper)}</span>
    </div>
    <div class="sub-grid">
      <div class="sub-stat">
        <div class="sub-stat-lbl">QIB (MFs / FPIs)</div>
        <div class="sub-stat-val">${fmtSub(ipo.sub_qib)}</div>
      </div>
      <div class="sub-stat">
        <div class="sub-stat-lbl">NII (HNI)</div>
        <div class="sub-stat-val">${fmtSub(ipo.sub_nii)}</div>
      </div>
      <div class="sub-stat">
        <div class="sub-stat-lbl">Retail (RII)</div>
        <div class="sub-stat-val">${fmtSub(ipo.sub_retail)}</div>
      </div>
      <div class="sub-stat">
        <div class="sub-stat-lbl">Total Sub.</div>
        <div class="sub-stat-val">${fmtSub(ipo.sub_total)}</div>
      </div>
    </div>
    ${anchorSectionHtml}
  `;

  openSubNoteSymbol = sym;
  pop.classList.add('open');

  const triggerEl = event && event.currentTarget;
  if (triggerEl) {
    const rect = triggerEl.getBoundingClientRect();
    const popHeight = pop.offsetHeight || 220;
    const popWidth = Math.min(270, window.innerWidth - 24);
    const topPos = (rect.bottom + popHeight + 8 > window.innerHeight)
      ? Math.max(8, rect.top - popHeight - 6)
      : (rect.bottom + 6);
    const leftPos = Math.min(window.innerWidth - popWidth - 12, Math.max(12, rect.left - 40));
    pop.style.top = `${topPos}px`;
    pop.style.left = `${leftPos}px`;
  }
}

document.addEventListener('click', (e) => {
  const tagPop = document.getElementById('tagPopover');
  if (tagPop && tagPop.classList.contains('open')) {
    if (!tagPop.contains(e.target) && !(e.target && e.target.closest && e.target.closest('.tag-trigger'))) {
      closeTagPopover();
    }
  }
  const subPop = document.getElementById('subNotePopover');
  if (subPop && subPop.classList.contains('open')) {
    if (!subPop.contains(e.target) && !(e.target && e.target.closest && e.target.closest('.sub-trigger'))) {
      closeSubNotePopover();
    }
  }
});

function cleanIndexName(name) {
  return String(name || '')
    .replace(/^NIFTY\s+/i, 'N-')
    .replace(/CAP\b/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function formatDisplayIndices(indicesList) {
  const upperList = (indicesList || []).map(x => String(x).toUpperCase().trim());
  const broadMatches = BROAD_INDEX_HIERARCHY.filter(idx => upperList.includes(idx));
  const primaryBroad = broadMatches.length > 0 ? [broadMatches[0]] : [];
  const sectorIndices = upperList.filter(idx => !BROAD_INDEX_HIERARCHY.includes(idx));
  return [...primaryBroad, ...sectorIndices].map(cleanIndexName).join(', ');
}

function getNewsTimestampMs(item) {
  if (item.news_ts) {
    const t = Date.parse(item.news_ts);
    if (!isNaN(t)) return t;
  }
  if (item.news_date) {
    const t = Date.parse(item.news_date);
    if (!isNaN(t)) return t;
  }
  return 0;
}

function isCompactOrMobileViewport() {
  return window.innerWidth < 900 || window.innerHeight < 640;
}

function calculatePageSize(isTallRowMode) {
  if (isCompactOrMobileViewport()) {
    return isTallRowMode ? 12 : 20;
  }
  const wrap = document.getElementById('tableWrap');
  const thead = document.querySelector('#stockTable thead');
  const wrapHeight = wrap ? wrap.clientHeight : (window.innerHeight - 190);
  const theadHeight = thead ? thead.offsetHeight : 34;
  const usableHeight = Math.max(120, wrapHeight - theadHeight - 6);
  const rowHeight = isTallRowMode ? 68 : 33;
  return Math.max(3, Math.floor(usableHeight / rowHeight));
}

function getActiveDataset() {
  if (currentTab === 'IPO') {
    return rawData.upcoming_ipos || [];
  }
  const horizon = document.getElementById('horizonFilter').value;
  if (horizon === 'LONG_BOUNCE') {
    return (rawData.stocks || []).filter(s => (s.touches || 0) >= 2 && s.status === 'HOLDING_SUPPORT');
  }
  if (horizon === 'LONG_FLAG') {
    return rawData.long_flag_stocks || [];
  }
  if (horizon === 'SHORT') {
    return rawData.short_term_stocks || [];
  }
  if (horizon === 'SHORT_BOUNCE') {
    return (rawData.short_term_stocks || []).filter(s => (s.touches || 0) >= 2 && s.status === 'HOLDING_SUPPORT');
  }
  if (horizon === 'SHORT_FLAG') {
    return rawData.flag_stocks || [];
  }
  if (horizon === 'TRIANGLE') {
    return rawData.triangle_stocks || [];
  }
  if (horizon === 'NEWS') {
    return [...(rawData.news_stocks || [])].sort((a, b) => getNewsTimestampMs(b) - getNewsTimestampMs(a));
  }
  return rawData.stocks || [];
}

function updateControlsVisibility() {
  const isIpoTab = currentTab === 'IPO';
  document.getElementById('horizonWrap').style.display = isIpoTab ? 'none' : '';
  document.getElementById('indexWrap').style.display = isIpoTab ? 'none' : '';
  document.getElementById('statusWrap').style.display = isIpoTab ? 'none' : '';
  document.getElementById('trackWrap').style.display = isIpoTab ? 'none' : '';
  document.getElementById('boardWrap').style.display = isIpoTab ? '' : 'none';
  document.getElementById('search').placeholder = isIpoTab
    ? 'Search IPO company or symbol...'
    : 'Search symbol (e.g. RECLTD)...';
}

function setTab(tab) {
  currentTab = tab;
  currentPage = 1;
  closeTagPopover();
  closeSubNotePopover();
  document.getElementById('tabAll').classList.toggle('active', tab === 'ALL');
  document.getElementById('tabBuy').classList.toggle('active', tab === 'BUY');
  document.getElementById('tabIpo').classList.toggle('active', tab === 'IPO');
  updateControlsVisibility();
  refreshSummaryAndDropdown();
  render();
}

function changePage(delta) {
  currentPage += delta;
  closeTagPopover();
  closeSubNotePopover();
  render();
  if (isCompactOrMobileViewport()) {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
}

function refreshSummaryAndDropdown() {
  const ipoList = rawData.upcoming_ipos || [];
  document.getElementById('tabIpo').textContent = `Upcoming & Open IPOs (${ipoList.length})`;

  if (currentTab === 'IPO') {
    const openCount = ipoList.filter(i => ['OPEN', 'OPEN NOW', 'CLOSING TODAY'].includes(String(i.status || i.ipo_status || '').toUpperCase())).length;
    const mainCount = ipoList.filter(i => String(i.board || i.issue_type || '').toUpperCase() === 'MAINBOARD').length;
    const smeCount = ipoList.filter(i => String(i.board || i.issue_type || '').toUpperCase() === 'SME').length;

    document.getElementById('meta').textContent =
      `Last updated: ${rawData.updated_at} | Total IPOs: ${ipoList.length} | Open Now: ${openCount} | Mainboard: ${mainCount} | SME: ${smeCount}`;

    const boardSelect = document.getElementById('boardFilter');
    let boardHtml = '';
    if (mainCount > 0) boardHtml += `<option value="MAINBOARD">Mainboard (${mainCount})</option>`;
    if (smeCount > 0) boardHtml += `<option value="SME">SME (${smeCount})</option>`;
    boardHtml += `<option value="ALL">All Boards (${ipoList.length})</option>`;
    boardSelect.innerHTML = boardHtml;

    if (userSelectedBoard && [...boardSelect.options].some(o => o.value === userSelectedBoard)) {
      boardSelect.value = userSelectedBoard;
    } else {
      boardSelect.value = mainCount > 0 ? 'MAINBOARD' : 'ALL';
    }
    return;
  }

  const activeStocks = getActiveDataset();
  const strongCount = activeStocks.filter(s => s.strong_fundamentals).length;
  const scannedText = rawData.scanned_count ? ` | Total Scanned: ${rawData.scanned_count}` : '';

  document.getElementById('meta').textContent =
    `Last updated: ${rawData.updated_at} | Total at support: ${activeStocks.length} | Strong fundamentals: ${strongCount}${scannedText}`;
  document.getElementById('tabAll').textContent = `All Support Stocks (${activeStocks.length})`;
  document.getElementById('tabBuy').textContent = `Strong fundamentals (${strongCount})`;

  const q = document.getElementById('search').value.trim().toUpperCase();
  const st = document.getElementById('statusFilter').value;
  const trk = document.getElementById('trackFilter').value;

  const baseMatches = (s) => {
    const sym = String(s.symbol || '').toUpperCase();
    return (
      (currentTab === 'ALL' || s.strong_fundamentals) &&
      (!q || sym.includes(q) || (s.news_title && s.news_title.toUpperCase().includes(q))) &&
      (st === 'ALL' || s.status === st)
    );
  };

  const matchesWatchlist = (s) => {
    const sym = String(s.symbol || '').toUpperCase();
    const itemTags = getTagsForSymbol(sym);
    return (
      trk === 'ALL' ||
      (trk === 'ALERT_TRIGGERED' && isAlertTriggeredForStock(s)) ||
      (trk === 'ANY_TRACKED' && itemTags.length > 0) ||
      itemTags.includes(trk)
    );
  };

  const stocksForIndexCounts = activeStocks.filter(s => baseMatches(s) && matchesWatchlist(s));

  const idxSelect = document.getElementById('indexFilter');
  const prevIdx = idxSelect.value;
  idxSelect.innerHTML = '<option value="ALL">All Indices</option>';
  const indexList = rawData.indices || [...new Set(activeStocks.flatMap(s => s.indices || [s.index]))];

  indexList.forEach(idx => {
    const count = stocksForIndexCounts.filter(s => (s.indices || [s.index]).includes(idx)).length;
    if (count === 0 && idx !== prevIdx) return;
    const opt = document.createElement('option');
    opt.value = idx;
    opt.textContent = `${cleanIndexName(idx)} (${count})`;
    idxSelect.appendChild(opt);
  });
  idxSelect.value = [...idxSelect.options].some(o => o.value === prevIdx) ? prevIdx : 'ALL';

  const currentIdx = idxSelect.value;
  const stocksForTrackCounts = activeStocks.filter(
    s => baseMatches(s) && (currentIdx === 'ALL' || (s.indices || [s.index]).includes(currentIdx))
  );
  const allUniqueStocks = getAllUniqueStocksAcrossHorizons().filter(s => currentTab === 'ALL' || s.strong_fundamentals);

  const trackSelect = document.getElementById('trackFilter');
  const prevTrack = trackSelect.value;
  const anyMarkedCount = stocksForTrackCounts.filter(s => getTagsForSymbol(s.symbol).length > 0).length;
  const triggeredAlertCount = allUniqueStocks.filter(s => isAlertTriggeredForStock(s)).length;

  let trackOptionsHtml = `<option value="ALL">All Watchlist</option>`;
  if (triggeredAlertCount > 0 || prevTrack === 'ALERT_TRIGGERED') {
    trackOptionsHtml += `<option value="ALERT_TRIGGERED">Alert Triggered (${triggeredAlertCount})</option>`;
  }
  if (anyMarkedCount > 0 || prevTrack === 'ANY_TRACKED') {
    trackOptionsHtml += `<option value="ANY_TRACKED">Any Marked (${anyMarkedCount})</option>`;
  }
  TRACK_STATUSES.forEach(stLabel => {
    const stCount = stocksForTrackCounts.filter(s => getTagsForSymbol(s.symbol).includes(stLabel)).length;
    if (stCount === 0 && stLabel !== prevTrack) return;
    trackOptionsHtml += `<option value="${stLabel}">${stLabel} (${stCount})</option>`;
  });

  trackSelect.innerHTML = trackOptionsHtml;
  trackSelect.value = [...trackSelect.options].some(o => o.value === prevTrack) ? prevTrack : 'ALL';
}

async function loadData() {
  const saved = applyInitialSavedUIState();
  await loadTrackedState();
  const res = await fetch('./data.json?t=' + Date.now());
  rawData = await res.json();

  updateControlsVisibility();
  refreshSummaryAndDropdown();

  if (saved) {
    if (saved.index) {
      const iEl = document.getElementById('indexFilter');
      if ([...iEl.options].some(o => o.value === saved.index)) iEl.value = saved.index;
    }
    if (saved.track) {
      const tEl = document.getElementById('trackFilter');
      if ([...tEl.options].some(o => o.value === saved.track)) tEl.value = saved.track;
    }
    refreshSummaryAndDropdown();
    if (saved.page && Number.isInteger(saved.page) && saved.page >= 1) {
      currentPage = saved.page;
    }
  }

  render();
}

function fmtNum(val, suffix = '') {
  return (val !== null && val !== undefined) ? `${val}${suffix}` : '—';
}

function formatShortIpoDate(rawDate) {
  const s = String(rawDate || '').trim();
  if (!s || s === '—' || s === 'TBA') return s || '—';
  return s.replace(/\b20(\d{2})\b/, '$1');
}

function renderIpoTableHeader() {
  document.getElementById('tableHead').innerHTML = `
    <tr>
      <th style="padding:6px 6px; font-size:0.78rem;">Company / Board</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Open – Close</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Price & Lot</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Size</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Sub.</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Fundamentals</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Valuation</th>
      <th style="padding:6px 6px; font-size:0.78rem;">Verdict</th>
    </tr>
  `;
}

function renderStockTableHeader(isNewsMode) {
  document.getElementById('tableHead').innerHTML = `
    <tr>
      <th>Symbol</th>
      <th id="newsDateHeader" style="display:${isNewsMode ? '' : 'none'};">News Date</th>
      <th>Screener</th>
      <th>Chart</th>
      <th>Indices</th>
      <th>Close (₹)</th>
      <th>Support (₹)</th>
      <th>Dist %</th>
      <th>Touches</th>
      <th>ROE %</th>
      <th>Sales Gr %</th>
      <th>Profit Gr %</th>
      <th>D/E</th>
      <th>P/E</th>
      <th>Status</th>
    </tr>
  `;
}

function getValuationBadgeClass(valLabel) {
  const v = String(valLabel || '').toLowerCase();
  if (v.includes('reason') || v.includes('cheap') || v.includes('under') || v.includes('fair')) return 'holding';
  if (v.includes('high') || v.includes('expens') || v.includes('over')) return 'falling';
  return 'moderate';
}

function getVerdictBadgeClass(verdict) {
  const v = String(verdict || '').toUpperCase();
  if (v.includes('APPLY') && !v.includes('NOT') && !v.includes('AVOID')) return 'holding';
  if (v.includes('AVOID') || v.includes('NOT')) return 'falling';
  return 'moderate';
}

function getIpoStatusBadgeClass(status) {
  const st = String(status || '').toUpperCase();
  if (st.includes('OPEN') || st.includes('CLOSING')) return 'holding';
  if (st.includes('CLOSED')) return 'falling';
  return 'moderate';
}

function renderIpoRows(items) {
  if (!items.length) {
    document.getElementById('rows').innerHTML = `
      <tr>
        <td colspan="8" style="text-align:center; padding: 20px; color: #64748b; font-weight: 600;">
          No upcoming or open IPOs match the current filter.
        </td>
      </tr>
    `;
    return;
  }

  const cellStyle = 'padding:4px 6px; font-size:0.78rem; white-space:nowrap;';

  document.getElementById('rows').innerHTML = items.map(ipo => {
    const sym = String(ipo.symbol || ipo.company || ipo.company_name || '').toUpperCase().trim();
    const companyName = ipo.company || ipo.company_name || sym;
    const boardRaw = String(ipo.board || ipo.issue_type || 'Mainboard').trim();
    const isSme = boardRaw.toUpperCase() === 'SME';

    const openDate = formatShortIpoDate(ipo.open_date || ipo.start_date);
    const closeDate = formatShortIpoDate(ipo.close_date || ipo.end_date);
    const statusText = ipo.status || ipo.ipo_status || 'UPCOMING';
    const isUpcoming = String(statusText).toUpperCase() === 'UPCOMING';

    const priceBand = ipo.price_band || (
      (ipo.price_low && ipo.price_high)
        ? `₹${Number(ipo.price_low).toLocaleString('en-IN')}–₹${Number(ipo.price_high).toLocaleString('en-IN')}`
        : (ipo.price_high ? `₹${Number(ipo.price_high).toLocaleString('en-IN')}` : '—')
    );
    const minLotText = (ipo.min_investment || ipo.min_invest)
      ? `Lot: ₹${Number(ipo.min_investment || ipo.min_invest).toLocaleString('en-IN')}`
      : (ipo.lot_size ? `Lot: ${ipo.lot_size} sh` : '');

    const issueSizeText = ipo.issue_size_cr ? `₹${Number(ipo.issue_size_cr).toLocaleString('en-IN')} Cr` : '—';

    const subVal = ipo.sub_total !== undefined ? ipo.sub_total : ipo.subscription_x;
    const hasSubNum = (subVal !== null && subVal !== undefined);
    const anchors = Array.isArray(ipo.anchor_investors) ? ipo.anchor_investors : [];

    let btnText = 'N/A ▼';
    let extraCls = '';
    if (hasSubNum) {
      btnText = `${subVal}x ▼`;
    } else if (anchors.length > 0) {
      btnText = `Anchor (${anchors.length}) ▼`;
      extraCls = 'has-anchor';
    } else if (isUpcoming) {
      btnText = 'UPCOMING ▼';
    }
    const subCellHtml = `<button type="button" class="sub-trigger ${extraCls}" onclick="openSubNotePopover(event, '${sym}', false)" onmouseenter="openSubNotePopover(event, '${sym}', true)" onmouseleave="scheduleSubNoteClose()">${btnText}</button>`;

    const line1Parts = [
      ipo.roe_pct !== null && ipo.roe_pct !== undefined ? `ROE ${ipo.roe_pct}%` : '',
      ipo.debt_to_equity !== null && ipo.debt_to_equity !== undefined ? `D/E ${ipo.debt_to_equity}` : ''
    ].filter(Boolean);

    const line2Parts = [
      ipo.rev_growth_pct !== null && ipo.rev_growth_pct !== undefined ? `Sales ${ipo.rev_growth_pct}%` : '',
      ipo.profit_growth_pct !== null && ipo.profit_growth_pct !== undefined ? `PAT ${ipo.profit_growth_pct}%` : ''
    ].filter(Boolean);

    const fundHtml = (line1Parts.length || line2Parts.length)
      ? `<div><strong>${line1Parts.join(' • ') || '—'}</strong></div><div class="sub-text">${line2Parts.join(' • ')}</div>`
      : '—';

    const peText = (ipo.pe !== null && ipo.pe !== undefined) ? `${ipo.pe}x` : '—';
    const valTag = ipo.valuation_label || ipo.price_valuation || 'Moderate';

    const verdictText = ipo.review_verdict || ipo.verdict || 'NEUTRAL (0/0)';
    const reviewLink = ipo.review_url
      ? `<div class="sub-text"><a href="${ipo.review_url}" target="_blank" rel="noopener">${ipo.review_source || 'Review'} ↗</a></div>`
      : '';

    const isStrong = Boolean(ipo.strong_fundamentals) || getVerdictBadgeClass(verdictText) === 'holding';

    return `
      <tr class="${isStrong ? 'strong-row' : ''}">
        <td style="padding:4px 6px; font-size:0.78rem; max-width:210px;">
          <div style="display:flex; align-items:center; gap:4px; flex-wrap:wrap;">
            <strong>${companyName}</strong>
            <span class="badge ${isSme ? 'board-sme' : 'board-main'}">${isSme ? 'SME' : 'Main'}</span>
          </div>
          ${ipo.symbol ? `<div class="sub-text">${sym}</div>` : ''}
        </td>
        <td style="${cellStyle}">
          <div><strong>${openDate} → ${closeDate}</strong></div>
          <div style="margin-top:2px;"><span class="badge ${getIpoStatusBadgeClass(statusText)}">${statusText}</span></div>
        </td>
        <td style="${cellStyle}">
          <div><strong>${priceBand}</strong></div>
          ${minLotText ? `<div class="sub-text">${minLotText}</div>` : ''}
        </td>
        <td style="${cellStyle}"><strong>${issueSizeText}</strong></td>
        <td style="${cellStyle}">${subCellHtml}</td>
        <td style="${cellStyle}">${fundHtml}</td>
        <td style="${cellStyle}">
          <div><strong>${peText}</strong></div>
          <div style="margin-top:2px;"><span class="badge ${getValuationBadgeClass(valTag)}">${valTag}</span></div>
        </td>
        <td style="${cellStyle}">
          <div><span class="badge ${getVerdictBadgeClass(verdictText)}">${verdictText}</span></div>
          ${reviewLink}
        </td>
      </tr>
    `;
  }).join('');
}

function renderRows(items, isNewsMode) {
  document.getElementById('rows').innerHTML = items.map(s => {
    const sym = String(s.symbol || '').toUpperCase();
    const encodedSym = encodeURIComponent(sym);
    const screenerUrl = s.screener_url || `${SCREENER_BASE}/company/${encodedSym}/`;
    const chartUrl = `${TV_BASE}/chart/?symbol=NSE:${encodedSym}`;
    const activeTags = getTagsForSymbol(sym);
    const alertObj = getAlertForSymbol(sym);
    const alertHit = isAlertTriggeredForStock(s);

    const displayParts = activeTags.map(tag => {
      if (tag === 'Alert') {
        return `${alertHit ? '🔔 ' : ''}${formatAlertSummary(alertObj)}`;
      }
      return tag;
    });
    const triggerLabel = displayParts.length > 0 ? displayParts.join(', ') : '+';

    const tooltipParts = activeTags.map(tag => {
      if (tag === 'Alert' && alertObj) {
        return `${alertHit ? 'TRIGGERED ' : ''}${formatAlertSummary(alertObj)}`;
      }
      return tag;
    });
    const tooltipText = tooltipParts.length > 0 ? tooltipParts.join(' | ') : 'Add flags / price alert';

    const newsLine = s.news_title
      ? `<div class="news-line"><span class="badge news-tag">${s.catalyst_type}</span><a href="${s.news_url}" target="_blank" rel="noopener">${s.news_title} ↗</a></div>`
      : '';
    const newsDateCell = isNewsMode
      ? `<td class="news-date-cell">${s.news_date || '—'}</td>`
      : '';

    return `
      <tr class="${s.strong_fundamentals ? 'strong-row' : ''}">
        <td>
          <div class="sym-cell">
            <strong>${sym}</strong>
            <button type="button" class="tag-trigger ${activeTags.length > 0 ? 'has-tags' : ''} ${alertHit ? 'alert-hit' : ''}" title="${escapeHtmlAttr(tooltipText)}" onclick="openTagPopover(event, '${sym}')">${triggerLabel} ▾</button>
          </div>
          ${newsLine}
        </td>
        ${newsDateCell}
        <td><a class="screener-btn" href="${screenerUrl}" target="_blank" rel="noopener">Screener ↗</a></td>
        <td><a class="screener-btn" href="${chartUrl}" target="_blank" rel="noopener">Chart ↗</a></td>
        <td>${formatDisplayIndices(s.indices || [s.index])}</td>
        <td>₹${s.close.toLocaleString('en-IN')}</td>
        <td>₹${s.support.toLocaleString('en-IN')}</td>
        <td>${s.dist_pct}%</td>
        <td>${s.touches}</td>
        <td>${fmtNum(s.roe_pct, '%')}</td>
        <td>${fmtNum(s.rev_growth_pct, '%')}</td>
        <td>${fmtNum(s.profit_growth_pct, '%')}</td>
        <td>${fmtNum(s.debt_to_equity)}</td>
        <td>${fmtNum(s.pe)}</td>
        <td><span class="badge ${s.status === 'HOLDING_SUPPORT' ? 'holding' : 'falling'}">${s.status}</span></td>
      </tr>
    `;
  }).join('');
}

function render() {
  saveUIState();
  const trk = document.getElementById('trackFilter').value;
  const q = document.getElementById('search').value.trim().toUpperCase();

  if (currentTab === 'IPO') {
    renderIpoTableHeader();
    const boardVal = document.getElementById('boardFilter').value;
    const ipos = getActiveDataset();

    const filteredIpos = ipos.filter(ipo => {
      const sym = String(ipo.symbol || ipo.company || ipo.company_name || '').toUpperCase();
      const comp = String(ipo.company || ipo.company_name || '').toUpperCase();
      const board = String(ipo.board || ipo.issue_type || 'MAINBOARD').toUpperCase();

      const matchesBoard = boardVal === 'ALL' || board === boardVal;
      const matchesSearch = !q || sym.includes(q) || comp.includes(q);

      return matchesBoard && matchesSearch;
    });

    let pageSize = calculatePageSize(true);
    let totalPages = Math.max(1, Math.ceil(filteredIpos.length / pageSize));
    if (currentPage > totalPages) currentPage = totalPages;
    if (currentPage < 1) currentPage = 1;

    let startIdx = (currentPage - 1) * pageSize;
    let pageItems = filteredIpos.slice(startIdx, startIdx + pageSize);
    renderIpoRows(pageItems);

    if (!isCompactOrMobileViewport()) {
      const wrap = document.getElementById('tableWrap');
      const table = document.getElementById('stockTable');
      while (pageItems.length > 3 && table && wrap && table.offsetHeight > wrap.clientHeight) {
        pageSize -= 1;
        totalPages = Math.max(1, Math.ceil(filteredIpos.length / pageSize));
        if (currentPage > totalPages) currentPage = totalPages;
        startIdx = (currentPage - 1) * pageSize;
        pageItems = filteredIpos.slice(startIdx, startIdx + pageSize);
        renderIpoRows(pageItems);
      }
    }

    document.getElementById('pageInfo').textContent = `Page ${currentPage} of ${totalPages} (${filteredIpos.length} IPOs)`;
    document.getElementById('prevBtn').disabled = currentPage <= 1;
    document.getElementById('nextBtn').disabled = currentPage >= totalPages;
    saveUIState();
    return;
  }

  const isNewsMode = (trk !== 'ALERT_TRIGGERED') && (document.getElementById('horizonFilter').value === 'NEWS');
  renderStockTableHeader(isNewsMode);

  const sourcePool = (trk === 'ALERT_TRIGGERED') ? getAllUniqueStocksAcrossHorizons() : getActiveDataset();
  const idx = document.getElementById('indexFilter').value;
  const st = document.getElementById('statusFilter').value;

  const filtered = sourcePool.filter(s => {
    const sym = String(s.symbol || '').toUpperCase();
    const itemTags = getTagsForSymbol(sym);

    const matchesTrack =
      trk === 'ALL' ||
      (trk === 'ALERT_TRIGGERED' && isAlertTriggeredForStock(s)) ||
      (trk === 'ANY_TRACKED' && itemTags.length > 0) ||
      itemTags.includes(trk);

    return (
      (currentTab === 'ALL' || s.strong_fundamentals) &&
      (!q || sym.includes(q) || (s.news_title && s.news_title.toUpperCase().includes(q))) &&
      (idx === 'ALL' || (s.indices || [s.index]).includes(idx)) &&
      (st === 'ALL' || s.status === st) &&
      matchesTrack
    );
  });

  let pageSize = calculatePageSize(isNewsMode);
  let totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  if (currentPage > totalPages) currentPage = totalPages;
  if (currentPage < 1) currentPage = 1;

  let startIdx = (currentPage - 1) * pageSize;
  let pageItems = filtered.slice(startIdx, startIdx + pageSize);
  renderRows(pageItems, isNewsMode);

  if (!isCompactOrMobileViewport()) {
    const wrap = document.getElementById('tableWrap');
    const table = document.getElementById('stockTable');
    while (pageItems.length > 3 && table && wrap && table.offsetHeight > wrap.clientHeight) {
      pageSize -= 1;
      totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
      if (currentPage > totalPages) currentPage = totalPages;
      startIdx = (currentPage - 1) * pageSize;
      pageItems = filtered.slice(startIdx, startIdx + pageSize);
      renderRows(pageItems, isNewsMode);
    }
  }

  document.getElementById('pageInfo').textContent = `Page ${currentPage} of ${totalPages} (${filtered.length} stocks)`;
  document.getElementById('prevBtn').disabled = currentPage <= 1;
  document.getElementById('nextBtn').disabled = currentPage >= totalPages;
  saveUIState();
}

document.getElementById('horizonFilter').addEventListener('change', () => {
  currentPage = 1;
  closeTagPopover();
  refreshSummaryAndDropdown();
  render();
});
document.getElementById('search').addEventListener('input', () => { currentPage = 1; closeTagPopover(); refreshSummaryAndDropdown(); render(); });
document.getElementById('indexFilter').addEventListener('change', () => { currentPage = 1; closeTagPopover(); refreshSummaryAndDropdown(); render(); });
document.getElementById('statusFilter').addEventListener('change', () => { currentPage = 1; closeTagPopover(); refreshSummaryAndDropdown(); render(); });
document.getElementById('trackFilter').addEventListener('change', () => { currentPage = 1; closeTagPopover(); refreshSummaryAndDropdown(); render(); });
document.getElementById('boardFilter').addEventListener('change', (e) => {
  userSelectedBoard = e.target.value;
  currentPage = 1;
  closeSubNotePopover();
  render();
});
window.addEventListener('resize', () => {
  if (!openPopoverSymbol && !openSubNoteSymbol) render();
});
loadData();
