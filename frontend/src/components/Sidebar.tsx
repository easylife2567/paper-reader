import { AskTab, type AskTurn } from "./sidebar/AskTab";
import { TimelineTab } from "./sidebar/TimelineTab";
import { TranslateTab, type TranslationEntry } from "./sidebar/TranslateTab";
import type { Paper, SidebarTabId, TopicTree } from "../types/api";

const TABS: Array<{ id: SidebarTabId; label: string }> = [
  { id: "timeline", label: "脉络" },
  { id: "ask", label: "问 AI" },
  { id: "translate", label: "翻译" },
];

interface SidebarProps {
  activeTab: SidebarTabId;
  onSelectTab: (tab: SidebarTabId) => void;
  activePaper: Paper;
  currentPage: number;
  overlay?: boolean;
  onCloseOverlay?: () => void;
  // Persistent Tree / Local Context (脉络)
  topicTree: TopicTree | null;
  treeLoading: boolean;
  treeError: string | null;
  busyPaperId: string | null;
  favoriteOverrides: Record<
    string,
    { is_favorite: boolean; favorited_at: string | null }
  >;
  onOpenPaper: (paper: Paper) => void;
  onSetAnchor: (paper: Paper) => Promise<void>;
  onExpandNode: (paper: Paper, direction: "backward" | "forward") => Promise<void>;
  onHideNode: (paper: Paper) => Promise<void>;
  onDismissQuestion: (questionId: string) => void;
  onToggleFavorite: (paper: Paper) => void;
  onOpenTreeView: () => void;
  onRefreshTree: () => void;
  // Translate (翻译)
  translations: TranslationEntry[];
  translateLoading: boolean;
  translateError: string | null;
  onTranslateCurrentPage: () => void;
  onClearTranslations: () => void;
  // Ask (问 AI)
  askTurns: AskTurn[];
  askDraftQuote: string | null;
  askLoading: boolean;
  askExpandingId: string | null;
  askError: string | null;
  onClearAskQuote: () => void;
  onSubmitAsk: (question: string, quoteSnippet: string | null) => Promise<void>;
  onJumpToPage: (page: number) => void;
  onExpandFromTurn: (turn: AskTurn) => Promise<void>;
  // Shared
  onOpenSettings: () => void;
}

export function Sidebar({
  activeTab,
  onSelectTab,
  activePaper,
  currentPage,
  overlay = false,
  onCloseOverlay,
  topicTree,
  treeLoading,
  treeError,
  busyPaperId,
  favoriteOverrides,
  onOpenPaper,
  onSetAnchor,
  onExpandNode,
  onHideNode,
  onDismissQuestion,
  onToggleFavorite,
  onOpenTreeView,
  onRefreshTree,
  translations,
  translateLoading,
  translateError,
  onTranslateCurrentPage,
  onClearTranslations,
  askTurns,
  askDraftQuote,
  askLoading,
  askExpandingId,
  askError,
  onClearAskQuote,
  onSubmitAsk,
  onJumpToPage,
  onExpandFromTurn,
  onOpenSettings,
}: SidebarProps) {
  return (
    <aside
      className={`${
        overlay
          ? "w-[350px] max-w-[88vw] shadow-[-10px_0_32px_rgba(27,26,24,0.09)]"
          : "w-[32%] min-w-[310px] max-w-[440px]"
      } shrink-0 h-full min-h-0 bg-[#FAF9F6] border-l border-[#E6E2DA] flex flex-col`}
    >
      {/* Single quiet underline 3-tab bar: 脉络（默认）| 问 AI | 翻译 */}
      <nav
        aria-label="侧边栏视图"
        className="h-10 shrink-0 px-5 border-b border-[#E6E2DA] flex items-center justify-between gap-2 select-none"
      >
        <div className="h-full flex items-center gap-6">
          {TABS.map((tab) => {
            const active = tab.id === activeTab;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                className={`relative h-full text-[13px] transition-colors ${
                  active
                    ? "text-[#1B1A18] font-medium"
                    : "text-[#8C877E] hover:text-[#4C4943]"
                }`}
              >
                {tab.label}
                {active && (
                  <span
                    className="absolute left-0 right-0 bottom-0 h-[1.5px] bg-[#1B1A18]"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </div>

        {overlay && onCloseOverlay && (
          <button
            type="button"
            onClick={onCloseOverlay}
            aria-label="收起侧栏"
            title="收起侧栏"
            className="text-[15px] leading-none text-[#8C877E] hover:text-[#1B1A18] px-1 py-0.5 rounded transition-colors"
          >
            ×
          </button>
        )}
      </nav>

      {/* Active tab body */}
      <div
        className={`flex-1 min-h-0 px-5 pt-4 ${
          activeTab === "ask" ? "flex flex-col pb-4" : "overflow-y-auto"
        }`}
      >
        {activeTab === "timeline" && (
          <TimelineTab
            tree={topicTree}
            loading={treeLoading}
            errorMessage={treeError}
            activePaperId={activePaper.id}
            busyPaperId={busyPaperId}
            favoriteOverrides={favoriteOverrides}
            onOpenPaper={onOpenPaper}
            onSetAnchor={onSetAnchor}
            onExpandNode={onExpandNode}
            onHideNode={onHideNode}
            onDismissQuestion={onDismissQuestion}
            onToggleFavorite={onToggleFavorite}
            onOpenTreeView={onOpenTreeView}
            onRefresh={onRefreshTree}
          />
        )}

        {activeTab === "ask" && (
          <AskTab
            turns={askTurns}
            draftQuote={askDraftQuote}
            loading={askLoading}
            expandingId={askExpandingId}
            errorMessage={askError}
            hasPdf={activePaper.has_pdf}
            onClearDraftQuote={onClearAskQuote}
            onSubmitQuestion={onSubmitAsk}
            onJumpToPage={onJumpToPage}
            onExpandFromTurn={onExpandFromTurn}
            onOpenSettings={onOpenSettings}
          />
        )}

        {activeTab === "translate" && (
          <TranslateTab
            paperId={activePaper.id}
            entries={translations}
            loading={translateLoading}
            errorMessage={translateError}
            hasPdf={activePaper.has_pdf}
            currentPage={currentPage}
            onTranslateCurrentPage={onTranslateCurrentPage}
            onClearHistory={onClearTranslations}
            onOpenSettings={onOpenSettings}
          />
        )}
      </div>
    </aside>
  );
}
