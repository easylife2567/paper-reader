import { useEffect, useRef, useState } from "react";

import { formatYearVenue, READING_STATUS_OPTIONS } from "../lib/format";
import type { LayoutMode, Paper, ReadingStatus, TopicSummary } from "../types/api";
import { FavoriteButton } from "./FavoriteButton";

interface TopBarProps {
  topics: TopicSummary[];
  currentTopic: TopicSummary;
  activePaper: Paper;
  previousPaper: { title: string } | null;
  isAnchor: boolean;
  isLibraryOpen: boolean;
  showCompareToggle: boolean;
  layoutMode: LayoutMode;
  readingStatus: ReadingStatus;
  displayName?: string | null;
  isUpdatingStatus: boolean;
  isSwitchingAnchor: boolean;
  sidebarOpen: boolean;
  onGoHome: () => void;
  onGoBack: () => void;
  onSelectTopic: (topicId: string) => void;
  onOpenNewSeed: () => void;
  onToggleCompare: () => void;
  onOpenTreeView: () => void;
  onToggleLibrary: () => void;
  onToggleFavorite: (paper: Paper) => void;
  onChangeStatus: (status: ReadingStatus) => void;
  onSetAnchor: () => void;
  onOpenSettings: () => void;
  onToggleSidebar: () => void;
}

export function TopBar({
  topics,
  currentTopic,
  activePaper,
  previousPaper,
  isAnchor,
  isLibraryOpen,
  showCompareToggle,
  layoutMode,
  readingStatus,
  displayName,
  isUpdatingStatus,
  isSwitchingAnchor,
  sidebarOpen,
  onGoHome,
  onGoBack,
  onSelectTopic,
  onOpenNewSeed,
  onToggleCompare,
  onOpenTreeView,
  onToggleLibrary,
  onToggleFavorite,
  onChangeStatus,
  onSetAnchor,
  onOpenSettings,
  onToggleSidebar,
}: TopBarProps) {
  const [topicMenuOpen, setTopicMenuOpen] = useState(false);
  const [statusMenuOpen, setStatusMenuOpen] = useState(false);
  const topicMenuRef = useRef<HTMLDivElement>(null);
  const statusMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (topicMenuRef.current && !topicMenuRef.current.contains(target)) {
        setTopicMenuOpen(false);
      }
      if (statusMenuRef.current && !statusMenuRef.current.contains(target)) {
        setStatusMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const currentStatusLabel =
    READING_STATUS_OPTIONS.find((item) => item.value === readingStatus)?.label ?? "想读";

  return (
    <header className="h-12 shrink-0 bg-[#FAF9F6] border-b border-[#E6E2DA] px-4 flex items-center justify-between gap-4 select-none z-20">
      {/* Left: Brand home button + Topic switcher + Paper title & venue */}
      <div className="flex items-center gap-3 min-w-0 flex-1">
        <div className="relative shrink-0 flex items-center gap-0.5" ref={topicMenuRef}>
          <button
            type="button"
            onClick={onGoHome}
            className="text-[13.5px] font-paper-serif text-[#4C4943] hover:text-[#1B1A18] transition-colors py-1 pr-1"
            title="返回书房主页"
          >
            PaperReader
          </button>
          <button
            type="button"
            onClick={() => setTopicMenuOpen((v) => !v)}
            className="p-1 text-[#8C877E] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors"
            title="切换研究方向或导入新论文"
            aria-label="切换研究方向或导入新论文"
          >
            <svg
              className="w-3.5 h-3.5"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
            >
              <path d="M4.5 6.5L8 10l3.5-3.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>

          {topicMenuOpen && (
            <div className="absolute left-0 top-full mt-1.5 w-72 bg-white border border-[#E6E2DA] rounded-lg shadow-[0_8px_24px_rgba(27,26,24,0.08)] py-1.5 z-40">
              <div className="pb-1 mb-1 border-b border-[#EFECE5]">
                <button
                  type="button"
                  onClick={() => {
                    setTopicMenuOpen(false);
                    onGoHome();
                  }}
                  className="w-full text-left px-3.5 py-2 text-[13px] text-[#4C4943] hover:text-[#1B1A18] hover:bg-[#FAF9F6] transition-colors"
                >
                  回到书房主页
                </button>
              </div>
              <div className="max-h-60 overflow-y-auto">
                {topics.map((topic) => {
                  const selected = topic.id === currentTopic.id;
                  return (
                    <button
                      key={topic.id}
                      type="button"
                      onClick={() => {
                        setTopicMenuOpen(false);
                        if (!selected) onSelectTopic(topic.id);
                      }}
                      className={`w-full text-left px-3.5 py-2 text-[13px] transition-colors flex items-center justify-between gap-2 ${
                        selected
                          ? "bg-[#F5F2EB] text-[#1B1A18] font-medium"
                          : "text-[#4C4943] hover:bg-[#FAF9F6]"
                      }`}
                    >
                      <span className="truncate">{topic.name}</span>
                      {selected && <span className="text-[11px] text-[#8C877E] shrink-0">当前</span>}
                    </button>
                  );
                })}
              </div>
              <div className="mt-1 pt-1 border-t border-[#EFECE5]">
                <button
                  type="button"
                  onClick={() => {
                    setTopicMenuOpen(false);
                    onOpenNewSeed();
                  }}
                  className="w-full text-left px-3.5 py-2 text-[13px] text-[#1B1A18] hover:bg-[#FAF9F6] transition-colors"
                >
                  + 导入新种子论文
                </button>
              </div>
            </div>
          )}
        </div>

        <span className="h-3.5 w-px bg-[#E0DCD3] shrink-0" aria-hidden="true" />

        {previousPaper && (
          <>
            <button
              type="button"
              onClick={onGoBack}
              title={`返回：${previousPaper.title}`}
              className="flex items-center gap-1 px-1.5 py-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors shrink-0"
            >
              <span aria-hidden="true">←</span>
              <span>返回</span>
            </button>
            <span className="h-3.5 w-px bg-[#E0DCD3] shrink-0" aria-hidden="true" />
          </>
        )}

        <div className="flex items-center gap-2 min-w-0 flex-1">
          <h1
            className="font-paper-serif text-[14.5px] font-medium text-[#1B1A18] truncate"
            title={activePaper.title}
          >
            {activePaper.title}
          </h1>
          <span className="text-[12px] text-[#8C877E] shrink-0 hidden sm:inline tabular-nums">
            {formatYearVenue(activePaper)}
          </span>
          <FavoriteButton
            isFavorite={Boolean(activePaper.is_favorite)}
            onToggle={() => onToggleFavorite(activePaper)}
            size="sm"
          />
          {!isAnchor && (
            <button
              type="button"
              onClick={onSetAnchor}
              disabled={isSwitchingAnchor}
              className="text-[12px] text-[#6E6A63] hover:text-[#1B1A18] underline underline-offset-4 decoration-[#D4CFC6] shrink-0 transition-colors disabled:opacity-40"
            >
              {isSwitchingAnchor ? "切换中…" : "设为锚点"}
            </button>
          )}
        </div>
      </div>

      {/* Right: Compare toggle + Library entry + Quiet reading status + Settings + Sidebar toggle */}
      <div className="flex items-center gap-2 shrink-0">
        {showCompareToggle && (
          <>
            <button
              type="button"
              onClick={onToggleCompare}
              className={`px-2.5 py-1 text-[12.5px] rounded-md transition-colors ${
                layoutMode === "compare"
                  ? "text-[#1B1A18] font-medium bg-[#EFECE5]"
                  : "text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
              }`}
              title={
                layoutMode === "compare"
                  ? "收起原文，回到精读视图（Esc）"
                  : "左右对照论文原文与中文精读"
              }
            >
              {layoutMode === "compare" ? "收起原文" : "对照原文"}
            </button>
            <span className="h-3.5 w-px bg-[#E0DCD3]" aria-hidden="true" />
          </>
        )}

        <button
          type="button"
          onClick={onOpenTreeView}
          className="px-2.5 py-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors"
          title="打开当前方向的持久文献树"
        >
          文献树
        </button>

        <button
          type="button"
          onClick={onToggleLibrary}
          className={`px-2.5 py-1 text-[12.5px] rounded-md transition-colors ${
            isLibraryOpen
              ? "text-[#1B1A18] font-medium bg-[#EFECE5]"
              : "text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
          }`}
          title={isLibraryOpen ? "返回阅读器" : "打开文献库"}
        >
          文献库
        </button>

        <span className="h-3.5 w-px bg-[#E0DCD3]" aria-hidden="true" />
        <div className="relative" ref={statusMenuRef}>
          <button
            type="button"
            disabled={isUpdatingStatus}
            onClick={() => setStatusMenuOpen((v) => !v)}
            className="flex items-center gap-1.5 px-2.5 py-1 text-[12.5px] text-[#4C4943] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors disabled:opacity-50"
            title="切换当前论文阅读状态"
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                readingStatus === "mastered" || readingStatus === "skimmed"
                  ? "bg-[#7A756D]"
                  : readingStatus === "reading"
                    ? "bg-[#1B1A18]"
                    : "bg-[#C7C2B8]"
              }`}
            />
            <span>{currentStatusLabel}</span>
            <svg
              className="w-3 h-3 text-[#8C877E]"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
            >
              <path d="M4.5 6.5L8 10l3.5-3.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>

          {statusMenuOpen && (
            <div className="absolute right-0 top-full mt-1.5 w-28 bg-white border border-[#E6E2DA] rounded-lg shadow-[0_8px_24px_rgba(27,26,24,0.08)] py-1 z-40">
              {READING_STATUS_OPTIONS.map((opt) => {
                const active = opt.value === readingStatus;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => {
                      setStatusMenuOpen(false);
                      if (!active) onChangeStatus(opt.value);
                    }}
                    className={`w-full text-left px-3 py-1.5 text-[12.5px] transition-colors flex items-center justify-between ${
                      active
                        ? "text-[#1B1A18] font-medium bg-[#F5F2EB]"
                        : "text-[#5C5852] hover:bg-[#FAF9F6] hover:text-[#1B1A18]"
                    }`}
                  >
                    <span>{opt.label}</span>
                    {active && <span className="text-[11px] text-[#8C877E]">·</span>}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <span className="h-3.5 w-px bg-[#E0DCD3]" aria-hidden="true" />

        <button
          type="button"
          onClick={onOpenSettings}
          className="p-1.5 text-[#6E6A63] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors"
          title={displayName ? `设置与本地档案 · ${displayName}` : "设置"}
          aria-label="设置"
        >
          <svg
            className="w-4 h-4"
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
          >
            <circle cx="10" cy="10" r="2.7" />
            <path
              d="M10 3.2v1.6m0 10.4v1.6M3.2 10h1.6m10.4 0h1.6M5.2 5.2l1.1 1.1m7.4 7.4l1.1 1.1M14.8 5.2l-1.1 1.1m-7.4 7.4l-1.1 1.1"
              strokeLinecap="round"
            />
          </svg>
        </button>

        <button
          type="button"
          onClick={onToggleSidebar}
          className={`p-1.5 rounded-md transition-colors ${
            sidebarOpen
              ? "text-[#1B1A18] bg-[#EFECE5]"
              : "text-[#6E6A63] hover:text-[#1B1A18] hover:bg-[#F2EFE8]"
          }`}
          title={sidebarOpen ? "收起侧栏" : "展开侧栏"}
          aria-label={sidebarOpen ? "收起侧栏" : "展开侧栏"}
        >
          <svg
            className="w-4 h-4"
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
          >
            <rect x="2.75" y="3.75" width="14.5" height="12.5" rx="2" />
            <path d="M12.5 3.75v12.5" />
          </svg>
        </button>
      </div>
    </header>
  );
}
