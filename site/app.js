// PaperFeed v2 — client-side React app
// Data source: site/data/*.json (exported from SQLite via app/export.py)

const { useState, useEffect, useCallback, useRef, useMemo } = React;

// ─── Constants ───────────────────────────────────────────────────────────────

const API_BASE = "./data";

const SOURCE_LABELS = {
  arxiv:            "arXiv",
  semantic_scholar: "Semantic Scholar",
  openalex:         "OpenAlex",
};

const TYPE_LABELS = {
  article:    "Journal Article",
  preprint:   "Preprint",
  conference: "Conference",
};

// ─── Helpers ─────────────────────────────────────────────────────────────────

function formatDate(str) {
  if (!str) return "—";
  try {
    const d = new Date(str);
    return d.toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });
  } catch { return str; }
}

function formatDateShort(str) {
  if (!str) return "—";
  try {
    return new Date(str).toLocaleDateString("en-US", { year: "numeric", month: "short" });
  } catch { return str; }
}

function getPaperId(p) {
  return p.doi || p.arxiv_id || p.title;
}

function groupByYearMonth(papers) {
  const groups = {};
  for (const p of papers) {
    const dateStr = p.date || (p.year ? `${p.year}-01-01` : null);
    let key = "Unknown Date";
    if (dateStr) {
      try {
        const d = new Date(dateStr);
        key = d.toLocaleDateString("en-US", { year: "numeric", month: "long" });
      } catch {}
    }
    if (!groups[key]) groups[key] = [];
    groups[key].push(p);
  }
  // Sort keys by date descending
  return Object.fromEntries(
    Object.entries(groups).sort((a, b) => {
      const parse = s => {
        try { return new Date(s).getTime(); } catch { return 0; }
      };
      return parse(b[0]) - parse(a[0]);
    })
  );
}

// ─── localStorage ─────────────────────────────────────────────────────────────

const load = (key, fallback) => {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
  catch { return fallback; }
};
const save = (key, val) => localStorage.setItem(key, JSON.stringify(val));

// ─── SkeletonCard ─────────────────────────────────────────────────────────────

function SkeletonCard() {
  return (
    <div className="border border-gray-200 dark:border-gray-700 rounded-lg p-4 mb-3 space-y-3">
      <div className="skeleton h-5 w-3/4" />
      <div className="skeleton h-3 w-1/4" />
      <div className="skeleton h-3 w-full" />
      <div className="skeleton h-3 w-5/6" />
    </div>
  );
}

// ─── SourceBadge ─────────────────────────────────────────────────────────────

function SourceBadge({ src }) {
  return (
    <span className={`badge-${src} mr-1`}>
      {SOURCE_LABELS[src] || src}
    </span>
  );
}

// ─── PaperCard ───────────────────────────────────────────────────────────────

function PaperCard({ paper, starred, onStar }) {
  const [expanded, setExpanded] = useState(false);
  const pid       = getPaperId(paper);
  const abstract  = paper.abstract || "";
  const short     = abstract.slice(0, 240);
  const hasMore   = abstract.length > 240;

  const authors = paper.authors || [];
  const displayAuthors = authors.length > 3
    ? authors.slice(0, 3).join(", ") + ` and ${authors.length - 3} more`
    : authors.join(", ");

  const sourceHits = paper.source_hits || [paper.source].filter(Boolean);
  const isMulti    = sourceHits.length > 1;

  const typeClass = {
    article:    "badge-type-article",
    preprint:   "badge-type-preprint",
    conference: "badge-type-conference",
  }[paper.paper_type] || "badge-type-preprint";

  const borderCls = starred
    ? "border-yellow-400 dark:border-yellow-500"
    : "border-gray-200 dark:border-gray-700";

  return (
    <div className={`border ${borderCls} rounded-lg p-4 mb-3 bg-white dark:bg-gray-800 hover:shadow-md transition-shadow`}>
      {/* Title + star */}
      <div className="flex items-start gap-2 mb-1">
        <a
          href={paper.url || paper.pdf_url || "#"}
          target="_blank"
          rel="noopener noreferrer"
          className="flex-1 font-bold text-blue-700 dark:text-blue-400 hover:underline leading-snug"
          style={{ fontSize: "15px" }}
        >
          {paper.title || "(No title)"}
        </a>
        <button
          onClick={() => onStar(pid)}
          title={starred ? "Unstar" : "Star"}
          className={`flex-shrink-0 mt-0.5 text-lg transition-colors
            ${starred ? "text-yellow-400" : "text-gray-300 dark:text-gray-600 hover:text-yellow-400"}`}
        >★</button>
      </div>

      {/* Badges */}
      <div className="flex flex-wrap gap-1 items-center mb-2">
        {sourceHits.map(s => <SourceBadge key={s} src={s} />)}
        {isMulti && <span className="badge-multi">Multi-source ✓</span>}
        {paper.paper_type && (
          <span className={typeClass}>{TYPE_LABELS[paper.paper_type] || paper.paper_type}</span>
        )}
        {paper.citation_count > 0 && (
          <span className="citation-badge ml-1">Cited {paper.citation_count.toLocaleString()}</span>
        )}
      </div>

      {/* Date + authors */}
      <div className="text-xs text-gray-500 dark:text-gray-400 mb-2 flex flex-wrap gap-2">
        <span>{formatDate(paper.date || (paper.year ? `${paper.year}-01-01` : null))}</span>
        {displayAuthors && <span className="truncate max-w-sm">{displayAuthors}</span>}
        {paper.journal && (
          <span className="italic text-gray-400 dark:text-gray-500 truncate max-w-xs">
            {paper.journal}
          </span>
        )}
      </div>

      {/* Abstract */}
      {abstract && (
        <p className="text-sm text-gray-700 dark:text-gray-300 leading-relaxed mb-2">
          {expanded ? abstract : short}
          {hasMore && (
            <button
              onClick={() => setExpanded(!expanded)}
              className="ml-1 text-blue-500 hover:underline text-xs"
            >
              {expanded ? "Show less" : "Show more"}
            </button>
          )}
        </p>
      )}

      {/* ID chip */}
      <div className="flex gap-2 mt-1 flex-wrap">
        {paper.arxiv_id && (
          <a
            href={`https://arxiv.org/abs/${paper.arxiv_id}`}
            target="_blank" rel="noopener noreferrer"
            className="text-xs font-mono bg-gray-100 dark:bg-gray-700 text-gray-500 dark:text-gray-400 px-2 py-0.5 rounded hover:text-blue-500"
          >
            arXiv:{paper.arxiv_id}
          </a>
        )}
        {paper.doi && (
          <span className="text-xs font-mono bg-gray-100 dark:bg-gray-700 text-gray-500 dark:text-gray-400 px-2 py-0.5 rounded">
            DOI:{paper.doi}
          </span>
        )}
      </div>
    </div>
  );
}

// ─── MonthGroup ──────────────────────────────────────────────────────────────

function MonthGroup({ label, papers, starred, onStar }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="mb-6">
      <button
        onClick={() => setOpen(!open)}
        className="flex items-center gap-2 text-sm font-semibold text-gray-600 dark:text-gray-400 mb-3 hover:text-indigo-600 dark:hover:text-indigo-400"
      >
        <span>{open ? "▼" : "▶"}</span>
        <span>{label} ({papers.length})</span>
      </button>
      {open && papers.map((p, i) => (
        <PaperCard
          key={getPaperId(p) || i}
          paper={p}
          starred={starred.has(getPaperId(p))}
          onStar={onStar}
        />
      ))}
    </div>
  );
}

// ─── PapersPage ──────────────────────────────────────────────────────────────

function PapersPage({ papers, config, starred, onStar }) {
  const [search,    setSearch]    = useState("");
  const [sortBy,    setSortBy]    = useState("date");
  const [yearFrom,  setYearFrom]  = useState(config?.timeline_from_year ?? 2023);
  const [yearTo,    setYearTo]    = useState(config?.timeline_to_year   ?? 2025);
  const [sources,   setSources]   = useState({ arxiv: true, semantic_scholar: true, openalex: true });
  const [types,     setTypes]     = useState({ article: true, preprint: true, conference: true });
  const [starOnly,  setStarOnly]  = useState(false);
  const [page,      setPage]      = useState(1);
  const PAGE_SIZE = 30;

  useEffect(() => {
    if (config) {
      setYearFrom(config.timeline_from_year ?? 2023);
      setYearTo(config.timeline_to_year ?? 2025);
    }
  }, [config]);

  // Reset page on filter change
  useEffect(() => { setPage(1); }, [search, sortBy, yearFrom, yearTo, sources, types, starOnly]);

  const filtered = useMemo(() => {
    const q = search.toLowerCase();
    return papers
      .filter(p => {
        if (starOnly && !starred.has(getPaperId(p))) return false;
        const srcs = p.source_hits || [p.source];
        if (!srcs.some(s => sources[s])) return false;
        const pt = p.paper_type || "preprint";
        if (!types[pt]) return false;
        const yr = p.year || 0;
        if (yr && (yr < yearFrom || yr > yearTo)) return false;
        if (q) {
          const title    = (p.title    || "").toLowerCase();
          const abstract = (p.abstract || "").toLowerCase();
          const authors  = (p.authors  || []).join(" ").toLowerCase();
          if (!title.includes(q) && !abstract.includes(q) && !authors.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        if (sortBy === "date") {
          const da = new Date(a.date || `${a.year}-01-01` || 0);
          const db = new Date(b.date || `${b.year}-01-01` || 0);
          return db - da;
        }
        if (sortBy === "citation") return (b.citation_count || 0) - (a.citation_count || 0);
        if (sortBy === "source")   return (b.source_count   || 1) - (a.source_count   || 1);
        return 0;
      });
  }, [papers, search, sortBy, yearFrom, yearTo, sources, types, starOnly, starred]);

  const paged   = filtered.slice(0, page * PAGE_SIZE);
  const grouped = groupByYearMonth(paged);
  const hasMore = paged.length < filtered.length;

  return (
    <div className="flex h-screen overflow-hidden">

      {/* ── Sidebar ── */}
      <aside className="w-60 flex-shrink-0 border-r border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 h-screen overflow-y-auto p-4 space-y-5">

        {/* Star filter */}
        <div>
          <p className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-2">View</p>
          <button
            onClick={() => setStarOnly(!starOnly)}
            className={`w-full text-left text-sm px-2 py-1.5 rounded transition-colors
              ${starOnly
                ? "bg-yellow-100 dark:bg-yellow-900/30 text-yellow-700 dark:text-yellow-300 font-semibold"
                : "text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800"}`}
          >
            ★ Starred only ({[...starred].length})
          </button>
        </div>

        {/* Source filter */}
        <div>
          <p className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-2">Source</p>
          {Object.entries(SOURCE_LABELS).map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300 cursor-pointer mb-1">
              <input
                type="checkbox"
                checked={sources[k] ?? true}
                onChange={e => setSources(prev => ({ ...prev, [k]: e.target.checked }))}
                className="accent-indigo-600"
              />
              {label}
            </label>
          ))}
        </div>

        {/* Type filter */}
        <div>
          <p className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-2">Type</p>
          {Object.entries(TYPE_LABELS).map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300 cursor-pointer mb-1">
              <input
                type="checkbox"
                checked={types[k] ?? true}
                onChange={e => setTypes(prev => ({ ...prev, [k]: e.target.checked }))}
                className="accent-indigo-600"
              />
              {label}
            </label>
          ))}
        </div>

        {/* Year range */}
        <div>
          <p className="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-2">Year</p>
          <div className="flex items-center gap-2">
            <input type="number" value={yearFrom} min="2000" max="2030"
              onChange={e => setYearFrom(+e.target.value)}
              className="w-20 border border-gray-300 dark:border-gray-600 rounded px-2 py-1 text-sm dark:bg-gray-800 dark:text-white"
            />
            <span className="text-gray-400">~</span>
            <input type="number" value={yearTo} min="2000" max="2030"
              onChange={e => setYearTo(+e.target.value)}
              className="w-20 border border-gray-300 dark:border-gray-600 rounded px-2 py-1 text-sm dark:bg-gray-800 dark:text-white"
            />
          </div>
        </div>
      </aside>

      {/* ── Main ── */}
      <main className="flex-1 overflow-y-auto p-5 bg-gray-50 dark:bg-gray-950">
        {/* Search + sort bar */}
        <div className="flex items-center gap-3 mb-5 flex-wrap">
          <input
            type="text"
            placeholder="Search title, abstract, authors..."
            value={search}
            onChange={e => setSearch(e.target.value)}
            className="flex-1 min-w-48 border border-gray-300 dark:border-gray-600 rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-400"
          />
          <select
            value={sortBy}
            onChange={e => setSortBy(e.target.value)}
            className="border border-gray-300 dark:border-gray-600 rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:text-white focus:outline-none"
          >
            <option value="date">Latest</option>
            <option value="citation">Most Cited</option>
            <option value="source">Most Sources</option>
          </select>
          <span className="text-sm text-gray-500 dark:text-gray-400 whitespace-nowrap">
            {filtered.length.toLocaleString()} results
          </span>
        </div>

        {/* Empty state */}
        {papers.length === 0 && (
          <div className="text-center mt-24 text-gray-400 dark:text-gray-600">
            <p className="text-4xl mb-4">📭</p>
            <p className="text-base mb-2">No papers collected yet.</p>
            <code className="text-xs bg-gray-100 dark:bg-gray-800 px-3 py-1.5 rounded block mt-2 max-w-sm mx-auto">
              python -m app.run → python -m app.export
            </code>
          </div>
        )}

        {/* Paper groups */}
        {Object.entries(grouped).map(([label, ps]) => (
          <MonthGroup
            key={label}
            label={label}
            papers={ps}
            starred={starred}
            onStar={onStar}
          />
        ))}

        {/* Load more */}
        {hasMore && (
          <div className="text-center py-4">
            <button
              onClick={() => setPage(p => p + 1)}
              className="px-6 py-2 rounded-lg border border-indigo-400 text-indigo-600 dark:text-indigo-400 text-sm hover:bg-indigo-50 dark:hover:bg-indigo-900/20 transition-colors"
            >
              Load more ({filtered.length - paged.length} remaining)
            </button>
          </div>
        )}
      </main>
    </div>
  );
}

// ─── HistoryPage ─────────────────────────────────────────────────────────────

function HistoryPage({ history }) {
  const runs = [...history]
    .filter(r => (r.total_new || 0) > 0)
    .sort((a, b) => new Date(b.executed_at) - new Date(a.executed_at));

  const totalNew = runs.reduce((s, r) => s + (r.total_new || 0), 0);
  const totalRun = runs.reduce((s, r) =>
    s + (r.source_arxiv_raw || 0) + (r.source_s2_raw || 0) + (r.source_oa_raw || 0), 0);

  return (
    <div className="p-6 max-w-4xl mx-auto">
      <div className="flex items-baseline gap-4 mb-6">
        <h1 className="text-xl font-bold text-gray-900 dark:text-white">Run History</h1>
        <span className="text-sm text-gray-500 dark:text-gray-400">
          {runs.length} runs · {totalRun.toLocaleString()} raw fetched · {totalNew.toLocaleString()} stored
        </span>
      </div>

      {runs.length === 0 && (
        <p className="text-gray-400 dark:text-gray-600 text-sm">No run history yet.</p>
      )}

      {runs.map((run, i) => (
        <div key={run.run_id || i}
          className="mb-5 border border-gray-200 dark:border-gray-700 rounded-xl overflow-hidden">

          {/* Header */}
          <div className="bg-gray-50 dark:bg-gray-800 px-5 py-3 border-b border-gray-200 dark:border-gray-700">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-sm font-bold text-gray-900 dark:text-white font-mono">
                  {run.run_id?.slice(0, 8)}
                </span>
                <span className="text-xs text-gray-500 dark:text-gray-400">
                  {formatDate(run.executed_at)}
                </span>
                {run.date_from && (
                  <span className="text-xs bg-indigo-100 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-300 px-2 py-0.5 rounded">
                    {run.date_from} ~ {run.date_to}
                  </span>
                )}
                <span className="text-xs text-gray-400 px-2 py-0.5 border border-gray-200 dark:border-gray-600 rounded">
                  {run.collection_mode}
                </span>
              </div>
              <span className="text-sm font-bold text-green-600 dark:text-green-400">
                +{(run.total_new || 0).toLocaleString()} new
              </span>
            </div>
          </div>

          {/* Source stats */}
          <div className="px-5 py-3 grid grid-cols-3 gap-4 text-xs">
            {[
              { key: "arxiv", label: "arXiv",            cls: "text-blue-600 dark:text-blue-400" },
              { key: "s2",    label: "Semantic Scholar",  cls: "text-green-600 dark:text-green-400" },
              { key: "oa",    label: "OpenAlex",          cls: "text-purple-600 dark:text-purple-400" },
            ].map(({ key, label, cls }) => (
              <div key={key}>
                <p className={`font-semibold mb-1 ${cls}`}>{label}</p>
                <div className="text-gray-500 dark:text-gray-400 space-y-0.5">
                  <p>Raw fetched: <span className="font-mono text-gray-700 dark:text-gray-300">
                    {(run[`source_${key}_raw`] || 0).toLocaleString()}
                  </span></p>
                  <p>New stored: <span className="font-mono text-green-600 dark:text-green-400">
                    {(run[`source_${key}_new`] || 0).toLocaleString()}
                  </span></p>
                  {run[`source_${key}_raw`] > 0 && (
                    <p>Efficiency: <span className="font-mono">
                      {((run[`source_${key}_new`] / run[`source_${key}_raw`]) * 100).toFixed(0)}%
                    </span></p>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

// ─── App ─────────────────────────────────────────────────────────────────────

function App() {
  const [papers,  setPapers]  = useState([]);
  const [history, setHistory] = useState([]);
  const [config,  setConfig]  = useState(null);
  const [status,  setStatus]  = useState(null);
  const [loading, setLoading] = useState(true);
  const [tab,     setTab]     = useState("papers");
  const [darkMode, setDarkMode] = useState(() => load("pf2_dark", false));
  const [starred,  setStarred]  = useState(() => new Set(load("pf2_starred", [])));

  useEffect(() => {
    document.documentElement.classList.toggle("dark", darkMode);
    save("pf2_dark", darkMode);
  }, [darkMode]);

  useEffect(() => {
    async function loadAll() {
      const [p, h, cfg, st] = await Promise.all([
        fetch(`${API_BASE}/papers.json`).then(r => r.ok ? r.json() : []).catch(() => []),
        fetch(`${API_BASE}/run_history.json`).then(r => r.ok ? r.json() : []).catch(() => []),
        fetch(`${API_BASE}/survey_config.json`).then(r => r.ok ? r.json() : null).catch(() => null),
        fetch(`${API_BASE}/system_status.json`).then(r => r.ok ? r.json() : null).catch(() => null),
      ]);
      setPapers(p); setHistory(h); setConfig(cfg); setStatus(st);
      setLoading(false);
    }
    loadAll();
  }, []);

  const handleStar = useCallback((pid) => {
    setStarred(prev => {
      const next = new Set(prev);
      next.has(pid) ? next.delete(pid) : next.add(pid);
      save("pf2_starred", [...next]);
      return next;
    });
  }, []);

  const tabs = [
    ["papers",  "Papers",  papers.length],
    ["history", "History", history.length],
  ];

  return (
    <div className={`flex flex-col h-screen ${darkMode ? "dark" : ""}`}>

      {/* ── Top Nav ── */}
      <header className="flex-shrink-0 border-b border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 px-5 py-3 flex items-center gap-5">
        <div className="flex items-center gap-2 mr-3">
          <span className="text-base font-bold text-gray-900 dark:text-white tracking-tight">PaperFeed v2</span>
          {config?.topic_overview && (
            <span className="text-xs text-gray-400 dark:text-gray-500 hidden sm:inline">
              · {config.topic_overview}
            </span>
          )}
        </div>

        {/* Tabs */}
        <nav className="flex gap-1">
          {tabs.map(([val, label, cnt]) => (
            <button
              key={val}
              onClick={() => setTab(val)}
              className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors
                ${tab === val
                  ? "bg-indigo-600 text-white"
                  : "text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800"}`}
            >
              {label}
              {cnt != null && cnt > 0 && (
                <span className="ml-1.5 text-xs opacity-70">{cnt.toLocaleString()}</span>
              )}
            </button>
          ))}
        </nav>

        {/* Right */}
        <div className="ml-auto flex items-center gap-4 text-xs text-gray-500 dark:text-gray-400">
          {status?.status && status.status !== "idle" && (
            <span className="text-blue-500 status-pulse font-medium capitalize">{status.status}...</span>
          )}
          {status?.last_run && (
            <span className="hidden sm:inline">Last run: {formatDateShort(status.last_run)}</span>
          )}
          {starred.size > 0 && <span className="text-yellow-500">★ {starred.size}</span>}
          <button
            onClick={() => setDarkMode(!darkMode)}
            className="border border-gray-300 dark:border-gray-600 rounded-lg px-3 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-700 dark:text-white"
          >
            {darkMode ? "☀" : "🌙"}
          </button>
        </div>
      </header>

      {/* ── Body ── */}
      <div className="flex-1 overflow-hidden bg-gray-50 dark:bg-gray-950">
        {loading ? (
          <div className="p-6"><SkeletonCard /><SkeletonCard /><SkeletonCard /></div>
        ) : tab === "papers" ? (
          <PapersPage papers={papers} config={config} starred={starred} onStar={handleStar} />
        ) : (
          <div className="h-full overflow-y-auto">
            <HistoryPage history={history} />
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Mount ───────────────────────────────────────────────────────────────────
const root = ReactDOM.createRoot(document.getElementById("root"));
root.render(<App />);
