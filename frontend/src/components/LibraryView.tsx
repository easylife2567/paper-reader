import { useCallback, useEffect, useState } from "react";

import { getLibrary } from "../lib/api";
import { formatAuthors, formatVenue } from "../lib/format";
import type {
  LibraryCounts,
  LibraryFilter,
  LibraryPaperItem,
  Paper,
  ReadingStatus,
  TopicSummary,
} from "../types/api";
import { FavoriteButton } from "./FavoriteButton";

const FILTER_TABS: Array<{ key: LibraryFilter; label: string }> = [
  { key: "favorites", label: "已收藏" },
  { key: "all", label: "全部" },
  { key: "reading", label: "在读" },
  { key: "to_read", label: "想读" },
  { key: "mastered", label: "已精读" },
  { key: "skimmed", label: "已略读" },
  { key: "deferred", label: "暂难" },
];

const LIBRARY_STATUS_LABEL: Record<ReadingStatus, string> = {
  reading: "在读",
  to_read: "想读",
  mastered: "已精读",
  skimmed: "已略读",
  deferred: "暂难",
};

const EMPTY_COUNTS: LibraryCounts = {
  favorites: 0,
  all: 0,
  reading: 0,
  to_read: 0,
  mastered: 0,
  skimmed: 0,
  deferred: 0,
};

interface LibraryViewProps {
  topics: TopicSummary[];
  activePaperId: string | null;
  favoriteOverrides: Record<string, { is_favorite: boolean; favorited_at: string | null }>;
  onOpenPaper: (paper: LibraryPaperItem) => void;
  onToggleFavorite: (paper: Paper) => Promise<void> | void;
  onBackToReader: () => void;
}

export function LibraryView({
  topics,
  activePaperId,
  favoriteOverrides,
  onOpenPaper,
  onToggleFavorite,
  onBackToReader,
}: LibraryViewProps) {
  const [filter, setFilter] = useState<LibraryFilter>("favorites");
  const [topicId, setTopicId] = useState<string>("");
  const [queryInput, setQueryInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  const [items, setItems] = useState<LibraryPaperItem[]>([]);
  const [counts, setCounts] = useState<LibraryCounts>(EMPTY_COUNTS);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(queryInput.trim());
    }, 180);
    return () => window.clearTimeout(timer);
  }, [queryInput]);

  const fetchLibraryData = useCallback(async () => {
    setLoading(true);
    setErrorMessage(null);
    try {
      const res = await getLibrary({
        filter,
        topicId: topicId || null,
        q: debouncedQuery || undefined,
      });
      setItems(res.items);
      setCounts(res.counts);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "加载文献库失败");
    } finally {
      setLoading(false);
    }
  }, [filter, topicId, debouncedQuery]);

  useEffect(() => {
    void fetchLibraryData();
  }, [fetchLibraryData]);

  // Apply optimistic global favorite updates immediately while keeping counts in sync
  const resolvedItems = items
    .map((item) => {
      const override = favoriteOverrides[item.id];
      if (!override) return item;
      return {
        ...item,
        is_favorite: override.is_favorite,
        favorited_at: override.favorited_at,
      };
    })
    .filter((item) => (filter === "favorites" ? item.is_favorite : true));

  const handleItemToggleFavorite = async (item: LibraryPaperItem) => {
    const nextFav = !item.is_favorite;
    setCounts((prev) => ({
      ...prev,
      favorites: Math.max(0, prev.favorites + (nextFav ? 1 : -1)),
    }));
    await onToggleFavorite(item);
    void fetchLibraryData();
  };

  const renderEmptyText = () => {
    if (debouncedQuery) {
      return `未找到与「${debouncedQuery}」匹配的文献`;
    }
    if (filter === "favorites") {
      return "还没有收藏的论文。阅读或浏览脉络时点击书签，即可将重要文献收入这里。";
    }
    const label = FILTER_TABS.find((t) => t.key === filter)?.label ?? "当前筛选";
    return `「${label}」下暂无文献。`;
  };

  return (
    <div className="h-full overflow-y-auto bg-[#FAF9F6]">
      <div className="max-w-[920px] mx-auto px-6 sm:px-10 py-8 sm:py-10">
        {/* Top header: quiet return + title + search & optional topic filter */}
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 pb-6">
          <div className="space-y-1.5">
            <button
              type="button"
              onClick={onBackToReader}
              className="inline-flex items-center gap-1 text-[12.5px] text-[#7A756D] hover:text-[#1B1A18] transition-colors"
            >
              <span aria-hidden="true">←</span>
              <span>返回阅读</span>
            </button>
            <h2 className="font-paper-serif text-[22px] font-medium tracking-tight text-[#1B1A18]">
              文献库
            </h2>
          </div>

          <div className="flex items-center gap-3 flex-wrap sm:flex-nowrap">
            {/* Subtle search input */}
            <div className="relative flex-1 sm:w-64">
              <svg
                className="w-3.5 h-3.5 text-[#9B968D] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
              >
                <circle cx="7" cy="7" r="4.5" />
                <path d="M10.5 10.5L13.5 13.5" strokeLinecap="round" />
              </svg>
              <input
                type="text"
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                placeholder="搜索标题、作者、年份或出处…"
                className="w-full pl-8 pr-7 py-1.5 bg-transparent border-b border-[#DED9CF] focus:border-[#1B1A18] text-[13px] text-[#1B1A18] placeholder:text-[#A39E95] outline-none transition-colors"
              />
              {queryInput && (
                <button
                  type="button"
                  onClick={() => setQueryInput("")}
                  aria-label="清空搜索"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-[12px] text-[#9B968D] hover:text-[#1B1A18] px-1"
                >
                  ×
                </button>
              )}
            </div>

            {/* Optional topic scope selector */}
            {topics.length > 0 && (
              <select
                value={topicId}
                onChange={(e) => setTopicId(e.target.value)}
                aria-label="按课题筛选"
                className="py-1.5 pr-6 pl-2 bg-transparent border-b border-[#DED9CF] focus:border-[#1B1A18] text-[12.5px] text-[#5C5852] outline-none cursor-pointer transition-colors max-w-[180px] truncate"
              >
                <option value="">全部课题</option>
                {topics.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>

        {/* Single-line underline filter bar */}
        <nav
          aria-label="文献筛选"
          className="border-b border-[#E6E2DA] flex items-center gap-6 overflow-x-auto select-none"
        >
          {FILTER_TABS.map((tab) => {
            const active = tab.key === filter;
            const count = counts[tab.key];
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setFilter(tab.key)}
                className={`relative pb-2.5 text-[13px] whitespace-nowrap transition-colors flex items-baseline gap-1.5 ${
                  active
                    ? "text-[#1B1A18] font-medium"
                    : "text-[#7A756D] hover:text-[#2A2825]"
                }`}
              >
                <span>{tab.label}</span>
                <span className="text-[11.5px] text-[#A39E95] tabular-nums font-normal">
                  {count}
                </span>
                {active && (
                  <span
                    className="absolute left-0 right-0 bottom-0 h-[1.5px] bg-[#1B1A18]"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </nav>

        {/* Body list */}
        <div className="mt-2">
          {errorMessage && (
            <div className="py-8 flex items-center justify-between text-[13px] text-[#8F3A2B]">
              <span>{errorMessage}</span>
              <button
                type="button"
                onClick={() => void fetchLibraryData()}
                className="text-[#1B1A18] underline underline-offset-4 decoration-[#C7C2B8]"
              >
                重试
              </button>
            </div>
          )}

          {!errorMessage && loading && resolvedItems.length === 0 && (
            <p className="py-16 text-center text-[13px] text-[#9B968D]">
              正在整理文献…
            </p>
          )}

          {!errorMessage && !loading && resolvedItems.length === 0 && (
            <div className="py-16 text-center space-y-3">
              <p className="text-[13.5px] text-[#8C877E] leading-relaxed">
                {renderEmptyText()}
              </p>
              {filter === "favorites" && counts.all > 0 && !debouncedQuery && (
                <button
                  type="button"
                  onClick={() => setFilter("all")}
                  className="text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] transition-colors"
                >
                  查看全部 {counts.all} 篇文献
                </button>
              )}
            </div>
          )}

          {resolvedItems.length > 0 && (
            <ul className="divide-y divide-[#ECE9E2]">
              {resolvedItems.map((item) => {
                const authors = formatAuthors(item.authors, 4);
                const venue = formatVenue(item.venue);
                const status = item.reading_state?.status ?? null;
                const statusText = status ? LIBRARY_STATUS_LABEL[status] : null;
                const isActive = item.id === activePaperId;

                const metaParts: string[] = [];
                if (authors) metaParts.push(authors);
                if (item.year) metaParts.push(String(item.year));
                if (venue) metaParts.push(venue);

                const subtleHints: string[] = [];
                if (item.has_pdf) subtleHints.push("本地 PDF");
                if (item.has_summary) subtleHints.push("已存总结");

                return (
                  <li
                    key={item.id}
                    onClick={() => onOpenPaper(item)}
                    className="group py-4 flex items-start justify-between gap-4 cursor-pointer hover:bg-[#F5F2EB]/60 -mx-3 px-3 rounded-md transition-colors"
                  >
                    <div className="min-w-0 flex-1">
                      <h3 className="font-paper-serif text-[15.5px] font-medium leading-[1.45] text-[#1B1A18] group-hover:text-[#000000] transition-colors">
                        {item.title}
                      </h3>

                      <p className="mt-1 text-[12.5px] text-[#7A756D] leading-relaxed">
                        <span>{metaParts.join(" · ") || "未知元数据"}</span>
                        {subtleHints.length > 0 && (
                          <span className="text-[#A39E95]">
                            {" · "}
                            {subtleHints.join(" · ")}
                          </span>
                        )}
                      </p>
                    </div>

                    <div className="flex items-center gap-3 shrink-0 pt-0.5">
                      {(isActive || statusText) && (
                        <span className="text-[12px] text-[#8C877E] whitespace-nowrap">
                          {isActive ? "正在看" : statusText}
                        </span>
                      )}
                      <FavoriteButton
                        isFavorite={item.is_favorite}
                        onToggle={() => void handleItemToggleFavorite(item)}
                        size="sm"
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
