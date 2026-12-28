import { AskTab, type AskTurn } from "./sidebar/AskTab";
import { RecommendTab } from "./sidebar/RecommendTab";
import { SummaryTab } from "./sidebar/SummaryTab";
import { TimelineTab } from "./sidebar/TimelineTab";
import { TranslateTab, type TranslationEntry } from "./sidebar/TranslateTab";
import type {
  FeedbackAction,
  Paper,
  PaperSummaryCard,
  ReadingStatus,
  RecommendationItem,
  SidebarTabId,
  TopicRecommendations,
  TopicTimeline,
} from "../types/api";

const TABS: Array<{ id: SidebarTabId; label: string }> = [
  { id: "recommend", label: "推荐" },
  { id: "timeline", label: "脉络" },
  { id: "summary", label: "总结" },
  { id: "translate", label: "翻译" },
  { id: "ask", label: "问 AI" },
];

interface SidebarProps {
  activeTab: SidebarTabId;
  onSelectTab: (tab: SidebarTabId) => void;
  activePaper: Paper;
  currentPage: number;
  // Recommend
  recommendations: TopicRecommendations | null;
  recLoading: boolean;
  recError: string | null;
  readingStatusMap: Record<string, ReadingStatus>;
  busyPaperId: string | null;
  onOpenPaper: (paper: Paper, item?: RecommendationItem) => void;
  onSetAnchor: (paper: Paper) => void;
  onToggleFavorite: (paper: Paper) => void;
  onFeedback: (item: RecommendationItem, action: FeedbackAction) => void;
  onDismissQuestion: (questionId: string) => void;
  onRefreshRecommendations: () => void;
  // Timeline
  timeline: TopicTimeline | null;
  timelineLoading: boolean;
  timelineError: string | null;
  isTreeOpen: boolean;
  onToggleTreeView: () => void;
  onRefreshTimeline: () => void;
  // Summary
  summary: PaperSummaryCard | null;
  summaryChecking: boolean;
  summaryLoading: boolean;
  summaryError: string | null;
  onGenerateSummary: (refresh: boolean) => void;
  // Translate
  translations: TranslationEntry[];
  translateLoading: boolean;
  translateError: string | null;
  onTranslateCurrentPage: () => void;
  onClearTranslations: () => void;
  // Ask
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
  recommendations,
  recLoading,
  recError,
  readingStatusMap,
  busyPaperId,
  onOpenPaper,
  onSetAnchor,
  onToggleFavorite,
  onFeedback,
  onDismissQuestion,
  onRefreshRecommendations,
  timeline,
  timelineLoading,
  timelineError,
  isTreeOpen,
  onToggleTreeView,
  onRefreshTimeline,
  summary,
  summaryChecking,
  summaryLoading,
  summaryError,
  onGenerateSummary,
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
    <aside className="w-[340px] lg:w-[370px] xl:w-[400px] shrink-0 h-full min-h-0 bg-[#FAF9F6] border-l border-[#E6E2DA] flex flex-col">
      {/* Single quiet underline tab bar */}
      <nav
        aria-label="侧边栏视图"
        className="h-10 shrink-0 px-5 border-b border-[#E6E2DA] flex items-center gap-5 select-none"
      >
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
      </nav>

      {/* Active tab body */}
      <div
        className={`flex-1 min-h-0 px-5 pt-4 ${
          activeTab === "ask" ? "flex flex-col pb-4" : "overflow-y-auto"
        }`}
      >
        {activeTab === "recommend" && (
          <RecommendTab
            recommendations={recommendations}
            loading={recLoading}
            errorMessage={recError}
            activePaperId={activePaper.id}
            readingStatusMap={readingStatusMap}
            busyPaperId={busyPaperId}
            onOpenPaper={onOpenPaper}
            onSetAnchor={onSetAnchor}
            onToggleFavorite={onToggleFavorite}
            onFeedback={onFeedback}
            onDismissQuestion={onDismissQuestion}
            onRefresh={onRefreshRecommendations}
          />
        )}

        {activeTab === "timeline" && (
          <TimelineTab
            timeline={timeline}
            loading={timelineLoading}
            errorMessage={timelineError}
            activePaperId={activePaper.id}
            isTreeOpen={isTreeOpen}
            onOpenPaper={(paper) => onOpenPaper(paper)}
            onSetAnchor={onSetAnchor}
            onToggleFavorite={onToggleFavorite}
            onToggleTreeView={onToggleTreeView}
            onRefresh={onRefreshTimeline}
          />
        )}

        {activeTab === "summary" && (
          <SummaryTab
            summary={summary}
            checkingCache={summaryChecking}
            loading={summaryLoading}
            errorMessage={summaryError}
            onGenerate={onGenerateSummary}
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
      </div>
    </aside>
  );
}
