<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>NSE Support & Fundamental Scanner</title>
  <style>
    html, body { height: 100%; margin: 0; overflow: hidden; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif; background: #f6f7f9; color: #1e293b; padding: 12px 24px; box-sizing: border-box; display: flex; flex-direction: column; }
    .container { max-width: 1320px; width: 100%; margin: 0 auto; display: flex; flex-direction: column; height: 100%; }
    .header-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 8px; flex-shrink: 0; }
    h1 { margin: 0; font-size: 1.38rem; color: #0f172a; font-weight: 700; }
    .header-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .meta { margin: 0; color: #64748b; font-size: 0.84rem; }
    .sync-btn { padding: 4px 10px; border-radius: 6px; border: 1px solid #cbd5e1; background: #ffffff; color: #334155; font-size: 0.78rem; font-weight: 600; cursor: pointer; transition: all 0.15s; }
    .sync-btn:hover { border-color: #2f3ee6; color: #2f3ee6; }
    .sync-btn.connected { background: #ecfdf5; border-color: #6ee7b7; color: #065f46; }
    .sync-btn.error { background: #fef2f2; border-color: #fecaca; color: #b91c1c; }
    .tabs { display: flex; gap: 10px; margin-bottom: 8px; border-bottom: 1px solid #e2e8f0; padding-bottom: 7px; flex-shrink: 0; flex-wrap: wrap; }
    .tab-btn { padding: 5px 14px; border-radius: 6px; border: 1px solid #cbd5e1; background: #ffffff; color: #475569; cursor: pointer; font-weight: 600; font-size: 0.84rem; transition: all 0.15s; }
    .tab-btn:hover { border-color: #625df5; color: #625df5; }
    .tab-btn.active { background: #625df5; border-color: #625df5; color: #ffffff; }
    .controls { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; flex-shrink: 0; }
    input, select { padding: 5px 10px; border-radius: 6px; border: 1px solid #cbd5e1; background: #ffffff; color: #0f172a; font-size: 0.84rem; }
    .select-wrap { position: relative; display: inline-flex; align-items: center; }
    .select-wrap select { appearance: none; -webkit-appearance: none; -moz-appearance: none; padding-right: 30px; font-weight: 600; cursor: pointer; }
    .select-wrap::after { content: ""; position: absolute; right: 10px; top: 50%; transform: translateY(-35%); width: 0; height: 0; border-left: 6px solid transparent; border-right: 6px solid transparent; border-top: 8px solid #1e3a8a; pointer-events: none; }
    .select-wrap select:hover { border-color: #1e3a8a; }
    input:focus, select:focus { outline: none; border-color: #1e3a8a; box-shadow: 0 0 0 2px rgba(30, 58, 138, 0.16); }
    .sym-cell { position: relative; display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
    .tag-trigger { display: inline-flex; align-items: center; gap: 3px; height: 17px; padding: 0 5px; font-size: 0.65rem; font-weight: 700; border-radius: 3px; border: 1px solid #cbd5e1; background: #f8fafc; color: #475569; cursor: pointer; line-height: 1; max-width: 145px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .tag-trigger:hover { border-color: #1e3a8a; background: #eff6ff; color: #1e3a8a; }
    .tag-trigger.has-tags { background: #dbeafe; border-color: #60a5fa; color: #1e3a8a; }
    .tag-trigger.alert-hit { background: #fef3c7; border-color: #f59e0b; color: #92400e; }
    .tag-popover { position: fixed; z-index: 9999; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 6px; box-shadow: 0 8px 20px rgba(15, 23, 42, 0.18); padding: 8px 10px; width: 225px; display: none; flex-direction: column; gap: 6px; }
    .tag-popover.open { display: flex; }
    .tag-popover-title { font-size: 0.72rem; font-weight: 700; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin-bottom: 1px; }
    .pop-active-list { display: flex; flex-wrap: wrap; gap: 4px; padding-bottom: 4px; border-bottom: 1px solid #e2e8f0; margin-bottom: 1px; }
    .mini-tag { display: inline-flex; align-items: center; gap: 3px; height: 18px; padding: 0 5px; font-size: 0.66rem; font-weight: 700; border-radius: 3px; background: #f3e8ff; color: #6b21a8; border: 1px solid #d8b4fe; line-height: 1; }
    .mini-tag.tag-Bought { background: #dcfce7; color: #166534; border-color: #86efac; }
    .mini-tag.tag-Alert { background: #fef3c7; color: #92400e; border-color: #fcd34d; }
    .mini-tag.tag-Watch { background: #f3e8ff; color: #6b21a8; border-color: #d8b4fe; }
    .mini-tag-x { border: none; background: transparent; color: inherit; font-size: 0.78rem; font-weight: 700; padding: 0 1px; cursor: pointer; line-height: 1; opacity: 0.8; }
    .mini-tag-x:hover { opacity: 1; }
    .tag-opt { display: flex; align-items: center; gap: 6px; font-size: 0.77rem; font-weight: 600; color: #1e293b; cursor: pointer; padding: 2px 3px; border-radius: 4px; }
    .tag-opt:hover { background: #f1f5f9; }
    .tag-opt input[type="checkbox"] { margin: 0; width: 13px; height: 13px; accent-color: #2f3ee6; cursor: pointer; }
    .alert-builder { display: flex; flex-direction: column; gap: 6px; padding: 6px; border-radius: 5px; background: #fffbeb; border: 1px solid #fde68a; }
    .alert-dir-group { display: flex; gap: 6px; width: 100%; }
    .alert-dir-btn { flex: 1 1 0; padding: 4px 6px; font-size: 0.72rem; font-weight: 700; border-radius: 4px; border: 1px solid #fcd34d; background: #ffffff; color: #78350f; cursor: pointer; text-align: center; transition: all 0.12s; }
    .alert-dir-btn.active { background: #f59e0b; border-color: #d97706; color: #ffffff; }
    .alert-price-row { display: flex; align-items: stretch; gap: 6px; width: 100%; }
    .alert-price-input { flex: 1 1 auto; min-width: 0; box-sizing: border-box; padding: 5px 8px; font-size: 0.82rem; font-weight: 700; border-radius: 4px; border: 1px solid #fcd34d; background: #ffffff; color: #0f172a; -moz-appearance: textfield; }
    .alert-price-input::-webkit-outer-spin-button,
    .alert-price-input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
    .price-step-btn { flex: 0 0 36px; display: inline-flex; align-items: center; justify-content: center; font-size: 1.15rem; font-weight: 900; line-height: 1; border-radius: 4px; border: 1.5px solid #d97706; background: #fef3c7; color: #78350f; cursor: pointer; user-select: none; padding: 0; transition: all 0.1s; }
    .price-step-btn:hover { background: #fde68a; border-color: #b45309; }
    .price-step-btn:active { background: #f59e0b; color: #ffffff; }
    .tag-save-btn { margin-top: 2px; padding: 4px 6px; font-size: 0.72rem; font-weight: 700; border-radius: 4px; border: 1px solid #2f3ee6; background: #2f3ee6; color: #ffffff; cursor: pointer; text-align: center; }
    .tag-save-btn:hover { background: #2533cc; border-color: #2533cc; }
    .tag-clear-btn { margin-top: 1px; padding: 3px 6px; font-size: 0.71rem; font-weight: 700; border-radius: 4px; border: 1px solid #fecaca; background: #fef2f2; color: #b91c1c; cursor: pointer; text-align: center; }
    .tag-clear-btn:hover { background: #fee2e2; }
    .tag-cancel-btn { margin-top: 2px; padding: 3px 6px; font-size: 0.71rem; font-weight: 700; border-radius: 4px; border: 1px solid #cbd5e1; background: #f8fafc; color: #475569; cursor: pointer; text-align: center; }
    .tag-cancel-btn:hover { background: #f1f5f9; color: #0f172a; }
    .table-wrap { flex: 1 1 auto; overflow-y: hidden; overflow-x: auto; -webkit-overflow-scrolling: touch; }
    table { width: 100%; border-collapse: collapse; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04); }
    th, td { padding: 5px 10px; text-align: left; border-bottom: 1px solid #e2e8f0; font-size: 0.83rem; line-height: 1.25; }
    th { background: #f8fafc; color: #0f172a; font-weight: 700; border-bottom: 2px solid #cbd5e1; padding: 7px 10px; white-space: nowrap; }
    tr.strong-row { background: #eef2ff; }
    tr:hover { background: #f1f5f9; }
    tr.strong-row:hover { background: #e0e7ff; }
    .badge { padding: 2px 7px; border-radius: 4px; font-size: 0.71rem; font-weight: 600; white-space: nowrap; display: inline-block; }
    .holding { background: #dcfce7; color: #166534; border: 1px solid #bbf7d0; }
    .falling { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
    .moderate { background: #fef3c7; color: #92400e; border: 1px solid #fde68a; }
    .board-main { background: #e0e7ff; color: #3730a3; border: 1px solid #c7d2fe; }
    .board-sme { background: #f3e8ff; color: #6b21a8; border: 1px solid #e9d5ff; }
    .sub-text { font-size: 0.73rem; color: #64748b; margin-top: 2px; }
    .news-tag { background: #fef3c7; color: #92400e; border: 1px solid #fde68a; margin-right: 4px; }
    .news-line { margin-top: 2px; font-size: 0.74rem; line-height: 1.25; max-width: 360px; width: 100%; }
    .news-date-cell { white-space: nowrap; color: #475569; font-weight: 600; font-size: 0.79rem; }
    a { color: #625df5; text-decoration: none; font-weight: 500; }
    a:hover { text-decoration: underline; }
    .screener-btn { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; padding: 3px 8px; background: #eef2ff; color: #4f46e5; border: 1px solid #c7d2fe; border-radius: 4px; font-size: 0.75rem; font-weight: 600; }
    .screener-btn:hover { background: #625df5; color: #ffffff; border-color: #625df5; text-decoration: none; }
    .pagination { display: flex; justify-content: center; align-items: center; gap: 14px; margin-top: 8px; padding-bottom: 4px; flex-wrap: wrap; flex-shrink: 0; }
    .page-btn { display: inline-flex; align-items: center; justify-content: center; gap: 10px; min-width: 240px; padding: 6px 14px; border-radius: 6px; border: 1px solid #2f3ee6; background: #2f3ee6; color: #ffffff; font-size: 0.85rem; font-weight: 700; cursor: pointer; transition: all 0.15s; box-shadow: inset 0 -2px 0 #1f2ab3; }
    .page-btn:hover:not(:disabled) { background: #2533cc; border-color: #2533cc; }
    .page-btn:disabled { background: #cbd5e1; border-color: #cbd5e1; color: #64748b; box-shadow: none; cursor: not-allowed; }
    .page-btn svg { width: 22px; height: 15px; fill: currentColor; flex-shrink: 0; }
    .page-info { font-size: 0.85rem; color: #475569; font-weight: 600; }
    @media (max-width: 899px), (max-height: 639px) {
      html, body { height: auto; min-height: 100%; overflow-y: auto; overflow-x: hidden; }
      body { padding: 12px; display: block; }
      .container { height: auto; display: block; }
      .table-wrap { overflow-x: auto; overflow-y: visible; }
      .page-btn { min-width: 130px; flex: 1 1 auto; }
    }
  </style>
</head>
<body>
  <div class="container">
    <div class="header-row">
      <h1>NSE Support & Fundamental Scanner</h1>
      <div class="header-right">
        <div class="meta" id="meta">Loading latest scan...</div>
        <button class="sync-btn" id="syncBtn" onclick="configureGitHubSync()" title="Configure GitHub token to sync docs/tracked.json across devices">GitHub Sync</button>
      </div>
    </div>

    <div class="tabs">
      <button class="tab-btn active" id="tabAll" onclick="setTab('ALL')">All Support Stocks</button>
      <button class="tab-btn" id="tabBuy" onclick="setTab('BUY')">Strong fundamentals</button>
      <button class="tab-btn" id="tabIpo" onclick="setTab('IPO')">Upcoming & Open IPOs</button>
    </div>

    <div class="controls">
      <span class="select-wrap" id="horizonWrap">
        <select id="horizonFilter">
          <option value="LONG">Long Term (10Y Support)</option>
          <option value="LONG_BOUNCE">Long Term — Double/Triple Bottom Bounce</option>
          <option value="LONG_FLAG">Long Term — Upside Flag Pattern</option>
          <option value="SHORT">Short Term (Swing / 90D)</option>
          <option value="SHORT_BOUNCE">Short Term — Double/Triple Bottom Bounce</option>
          <option value="SHORT_FLAG">Short Term — Upside Flag Pattern</option>
          <option value="TRIANGLE">Symmetrical Triangle Pattern</option>
          <option value="NEWS">High-Impact News (Acquisitions / Orders / Catalysts)</option>
        </select>
      </span>
      <input type="text" id="search" placeholder="Search symbol (e.g. RECLTD)..." />
      <span class="select-wrap" id="indexWrap">
        <select id="indexFilter"><option value="ALL">All Indices</option></select>
      </span>
      <span class="select-wrap" id="statusWrap">
        <select id="statusFilter">
          <option value="ALL">All Statuses</option>
          <option value="HOLDING_SUPPORT">Holding Support</option>
          <option value="FALLING_TO_SUPPORT">Falling to Support</option>
        </select>
      </span>
      <span class="select-wrap" id="trackWrap">
        <select id="trackFilter"><option value="ALL">All Watchlist</option></select>
      </span>
      <span class="select-wrap" id="boardWrap" style="display:none;">
        <select id="boardFilter"><option value="MAINBOARD">Mainboard</option></select>
      </span>
    </div>

    <div class="table-wrap" id="tableWrap">
      <table id="stockTable">
        <thead id="tableHead"></thead>
        <tbody id="rows"></tbody>
      </table>
    </div>

    <div class="pagination" id="pagination">
      <button class="page-btn" id="prevBtn" onclick="changePage(-1)" aria-label="Previous page">
        <svg viewBox="0 0 28 20" aria-hidden="true"><path d="M12.5 2.2c.6-.5 1.5-.1 1.5.7v3.6h10.5c1.1 0 2 .9 2 2v3c0 1.1-.9 2-2 2H14v3.6c0 .8-.9 1.2-1.5.7l-9.2-7.1c-.5-.4-.5-1.1 0-1.5l9.2-7z"/></svg>
        <span>Previous</span>
      </button>
      <span class="page-info" id="pageInfo">Page 1 of 1</span>
      <button class="page-btn" id="nextBtn" onclick="changePage(1)" aria-label="Next page">
        <span>Next</span>
        <svg viewBox="0 0 28 20" aria-hidden="true"><polygon points="2,6.5 14,6.5 14,2 26,10 14,18 14,13.5 2,13.5"/></svg>
      </button>
    </div>
  </div>

  <div class="tag-popover" id="tagPopover" onclick="event.stopPropagation()"></div>
  <script src="./app.js?v=4"></script>
</body>
</html>
