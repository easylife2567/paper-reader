import { useCallback, useEffect, useState } from "react";

import { AbstractPaperView } from "./components/AbstractPaperView";
import { PdfReader } from "./components/PdfReader";
import { SeedDropZone } from "./components/SeedDropZone";
import { SettingsModal } from "./components/SettingsModal";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import type { AskTurn } from "./components/sidebar/AskTab";
import type { TranslationEntry } from "./components/sidebar/TranslateTab";
import {
  askPaper,
  createQuestionBranch,
  createTopic,
  fetchPaperPdfFromArxiv,
  generatePaperSummary,
  getPaper,
  getPaperPdfUrl,
  getTopicDetail,
  getTopicRecommendations,
  getTopicTimeline,
  importSeed,
  listTopics,
  submitRecommendationFeedback,
  switchTopicAnchor,
  translatePaper,
  updateQuestionBranch,
  updateReadingState,
  uploadPaperPdf,
} from "./lib/api";
import { buildQuestionTextFromSelection } from "./lib/format";
import type {
  FeedbackAction,
  Paper,
  PaperSummaryCard,
  ReadingState,
  ReadingStatus,
  RecommendationItem,
  SidebarTabId,
  TopicRecommendations,
  TopicSummary,
  TopicTimeline,
} from "./types/api";

const SIDEBAR_OPEN_KEY = "paperreader.sidebar_open";
const LAST_TOPIC_KEY = "paperreader.last_topic_id";

function deriveTopicName(file: File | null, identifier: string): string {
  if (file) {
    return file.name.replace(/\.pdf$/i, "").trim() || "未命名课题";
  }
  const trimmed = identifier.trim();
  return trimmed.slice(0, 80) || "未命名课题";
}

function readStoredSidebarOpen(): boolean {
  try {
    const raw = window.localStorage.getItem(SIDEBAR_OPEN_KEY);
    return raw === null ? true : raw === "true";
  } catch {
    return true;
  }
}

export function App() {
  const [booting, setBooting] = useState(true);
  const [topics, setTopics] = useState<TopicSummary[]>([]);
  const [currentTopic, setCurrentTopic] = useState<TopicSummary | null>(null);
  const [activePaper, setActivePaper] = useState<Paper | null>(null);
  const [readingStates, setReadingStates] = useState<Record<string, ReadingState>>({});

  // Cold-start import state
  const [isImportingSeed, setIsImportingSeed] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);

  // Layout & modals
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(readStoredSidebarOpen);
  const [activeTab, setActiveTab] = useState<SidebarTabId>("recommend");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsInitialFocus, setSettingsInitialFocus] = useState<"llm" | "seed">("llm");

  // Reader navigation state
  const [currentPage, setCurrentPage] = useState(1);
  const [jumpRequest, setJumpRequest] = useState<{ page: number; seq: number } | null>(null);

  // Recommendations & timeline
  const [recommendations, setRecommendations] = useState<TopicRecommendations | null>(null);
  const [recLoading, setRecLoading] = useState(false);
  const [recError, setRecError] = useState<string | null>(null);
  const [busyPaperId, setBusyPaperId] = useState<string | null>(null);
  const [isUpdatingStatus, setIsUpdatingStatus] = useState(false);
  const [isSwitchingAnchor, setIsSwitchingAnchor] = useState(false);

  const [timeline, setTimeline] = useState<TopicTimeline | null>(null);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineError, setTimelineError] = useState<string | null>(null);

  // Per-paper AI states (cached in memory across paper switches in current session)
  const [summariesByPaper, setSummariesByPaper] = useState<Record<string, PaperSummaryCard>>({});
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const [translationsByPaper, setTranslationsByPaper] = useState<
    Record<string, TranslationEntry[]>
  >({});
  const [translateLoading, setTranslateLoading] = useState(false);
  const [translateError, setTranslateError] = useState<string | null>(null);

  const [askTurnsByPaper, setAskTurnsByPaper] = useState<Record<string, AskTurn[]>>({});
  const [askDraftQuote, setAskDraftQuote] = useState<string | null>(null);
  const [askLoading, setAskLoading] = useState(false);
  const [askExpandingId, setAskExpandingId] = useState<string | null>(null);
  const [askError, setAskError] = useState<string | null>(null);

  const persistSidebarOpen = (next: boolean) => {
    setSidebarOpen(next);
    try {
      window.localStorage.setItem(SIDEBAR_OPEN_KEY, String(next));
    } catch {
      // ignore storage failure
    }
  };

  const refreshRecommendations = useCallback(async (topicId: string) => {
    setRecLoading(true);
    setRecError(null);
    try {
      const rec = await getTopicRecommendations(topicId);
      setRecommendations(rec);
    } catch (err) {
      setRecError(err instanceof Error ? err.message : "推荐加载失败");
    } finally {
      setRecLoading(false);
    }
  }, []);

  const refreshTimeline = useCallback(async (topicId: string) => {
    setTimelineLoading(true);
    setTimelineError(null);
    try {
      const tl = await getTopicTimeline(topicId);
      setTimeline(tl);
    } catch (err) {
      setTimelineError(err instanceof Error ? err.message : "脉络加载失败");
    } finally {
      setTimelineLoading(false);
    }
  }, []);

  const loadTopicWorkspace = useCallback(
    async (topicId: string, preferredPaper?: Paper | null) => {
      const detail = await getTopicDetail(topicId);
      const stateMap: Record<string, ReadingState> = {};
      for (const p of detail.papers) {
        if (p.reading_state) {
          stateMap[p.id] = p.reading_state;
        }
      }
      setCurrentTopic(detail.topic);
      setReadingStates(stateMap);
      try {
        window.localStorage.setItem(LAST_TOPIC_KEY, detail.topic.id);
      } catch {
        // ignore
      }

      const paperToShow = preferredPaper ?? detail.anchor_paper;
      if (paperToShow) {
        setActivePaper(paperToShow);
        setCurrentPage(stateMap[paperToShow.id]?.last_page ?? 1);
      } else {
        setActivePaper(null);
      }

      setSummaryError(null);
      setTranslateError(null);
      setAskError(null);
      setAskDraftQuote(null);

      void refreshRecommendations(detail.topic.id);
      void refreshTimeline(detail.topic.id);
    },
    [refreshRecommendations, refreshTimeline],
  );

  // Initial startup flow: jump straight into workspace if an anchored topic exists
  useEffect(() => {
    let cancelled = false;
    const bootstrap = async () => {
      try {
        const allTopics = await listTopics();
        if (cancelled) return;
        const anchoredTopics = allTopics.filter((t) => Boolean(t.anchor_paper_id));
        setTopics(anchoredTopics);

        if (anchoredTopics.length > 0) {
          let storedId: string | null = null;
          try {
            storedId = window.localStorage.getItem(LAST_TOPIC_KEY);
          } catch {
            storedId = null;
          }
          const initialTopic =
            anchoredTopics.find((t) => t.id === storedId) ?? anchoredTopics[0];
          await loadTopicWorkspace(initialTopic.id);
        }
      } catch {
        // Fall back to cold-start drop zone
      } finally {
        if (!cancelled) {
          setBooting(false);
        }
      }
    };
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, [loadTopicWorkspace]);

  const handleImportSeed = async (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => {
    setSeedError(null);
    setIsImportingSeed(true);
    try {
      const topic = await createTopic(
        deriveTopicName(payload.file, payload.identifier),
        payload.goal,
      );
      const result = await importSeed({
        topicId: topic.id,
        file: payload.file,
        identifier: payload.identifier,
        goal: payload.goal,
      });
      const updatedTopics = await listTopics();
      setTopics(updatedTopics.filter((t) => Boolean(t.anchor_paper_id)));
      setActiveTab("recommend");
      await loadTopicWorkspace(result.topic.id, result.seed_paper);
    } catch (err) {
      const message = err instanceof Error ? err.message : "导入失败，请稍后重试";
      setSeedError(message);
      throw err;
    } finally {
      setIsImportingSeed(false);
    }
  };

  const handleOpenPaper = async (paper: Paper, recItem?: RecommendationItem) => {
    setSummaryError(null);
    setTranslateError(null);
    setAskError(null);
    setAskDraftQuote(null);
    setJumpRequest(null);

    try {
      const latestPaper = await getPaper(paper.id);
      setActivePaper(latestPaper);
      setCurrentPage(readingStates[latestPaper.id]?.last_page ?? 1);
    } catch {
      setActivePaper(paper);
      setCurrentPage(readingStates[paper.id]?.last_page ?? 1);
    }

    if (currentTopic && recItem) {
      void submitRecommendationFeedback(currentTopic.id, {
        candidate_paper_id: recItem.paper.id,
        direction: recItem.direction,
        action: "click",
        question_id: recItem.question_id,
        log_id: recItem.log_id,
      }).catch(() => {});
    }
  };

  const handlePageChange = useCallback(
    (page: number) => {
      setCurrentPage(page);
      if (!currentTopic || !activePaper) return;
      const prevPage = readingStates[activePaper.id]?.last_page;
      if (prevPage === page) return;

      void updateReadingState(currentTopic.id, activePaper.id, {
        last_page: page,
      })
        .then((saved) => {
          setReadingStates((prev) => ({ ...prev, [activePaper.id]: saved }));
        })
        .catch(() => {});
    },
    [currentTopic, activePaper, readingStates],
  );

  const handleChangeStatus = async (status: ReadingStatus) => {
    if (!currentTopic || !activePaper) return;
    setIsUpdatingStatus(true);
    try {
      const saved = await updateReadingState(currentTopic.id, activePaper.id, {
        status,
        last_page: currentPage,
      });
      setReadingStates((prev) => ({ ...prev, [activePaper.id]: saved }));
      void refreshRecommendations(currentTopic.id);
      void refreshTimeline(currentTopic.id);
    } finally {
      setIsUpdatingStatus(false);
    }
  };

  const handleSetAnchor = async (paper: Paper) => {
    if (!currentTopic) return;
    setIsSwitchingAnchor(true);
    setRecError(null);
    try {
      const res = await switchTopicAnchor(currentTopic.id, paper.id);
      setCurrentTopic(res.topic);
      setActivePaper(res.anchor_paper);
      setCurrentPage(readingStates[res.anchor_paper.id]?.last_page ?? 1);
      setRecommendations(res.recommendations);
      setTopics((prev) =>
        prev.map((t) => (t.id === res.topic.id ? res.topic : t)),
      );
      void refreshTimeline(currentTopic.id);
    } catch (err) {
      setRecError(err instanceof Error ? err.message : "切换锚点失败");
    } finally {
      setIsSwitchingAnchor(false);
    }
  };

  const handleFeedback = async (item: RecommendationItem, action: FeedbackAction) => {
    if (!currentTopic) return;
    setBusyPaperId(item.paper.id);
    setRecError(null);
    try {
      const res = await submitRecommendationFeedback(currentTopic.id, {
        candidate_paper_id: item.paper.id,
        direction: item.direction,
        action,
        question_id: item.question_id,
        log_id: item.log_id,
      });
      if (res.reading_state) {
        setReadingStates((prev) => ({
          ...prev,
          [item.paper.id]: res.reading_state!,
        }));
      }
      if (res.recommendations) {
        setRecommendations(res.recommendations);
      } else {
        void refreshRecommendations(currentTopic.id);
      }
      void refreshTimeline(currentTopic.id);
    } catch (err) {
      setRecError(err instanceof Error ? err.message : "提交反馈失败");
    } finally {
      setBusyPaperId(null);
    }
  };

  const handleDismissQuestion = async (questionId: string) => {
    if (!currentTopic) return;
    try {
      await updateQuestionBranch(currentTopic.id, questionId, { status: "dismissed" });
      void refreshRecommendations(currentTopic.id);
      void refreshTimeline(currentTopic.id);
    } catch {
      // ignore
    }
  };

  const handleFetchArxivPdf = async () => {
    if (!activePaper) return;
    const updated = await fetchPaperPdfFromArxiv(activePaper.id);
    setActivePaper(updated);
    setCurrentPage(readingStates[updated.id]?.last_page ?? 1);
  };

  const handleUploadPdf = async (file: File) => {
    if (!activePaper) return;
    const updated = await uploadPaperPdf(activePaper.id, file);
    setActivePaper(updated);
    setCurrentPage(1);
  };

  const handleGenerateSummary = async (refresh: boolean) => {
    if (!activePaper) return;
    setSummaryLoading(true);
    setSummaryError(null);
    try {
      const card = await generatePaperSummary(activePaper.id, refresh);
      setSummariesByPaper((prev) => ({ ...prev, [activePaper.id]: card }));
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : "生成总结失败");
    } finally {
      setSummaryLoading(false);
    }
  };

  const runTranslate = async (payload: { text?: string; page?: number }) => {
    if (!activePaper) return;
    setTranslateLoading(true);
    setTranslateError(null);
    try {
      const res = await translatePaper(activePaper.id, payload);
      const entry: TranslationEntry = {
        ...res,
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      };
      setTranslationsByPaper((prev) => ({
        ...prev,
        [activePaper.id]: [entry, ...(prev[activePaper.id] ?? [])].slice(0, 12),
      }));
    } catch (err) {
      setTranslateError(err instanceof Error ? err.message : "翻译失败");
    } finally {
      setTranslateLoading(false);
    }
  };

  const handleTranslateSelection = (text: string) => {
    persistSidebarOpen(true);
    setActiveTab("translate");
    void runTranslate({ text });
  };

  const handleAskSelection = (text: string) => {
    persistSidebarOpen(true);
    setActiveTab("ask");
    setAskDraftQuote(text);
  };

  const handleExpandSelection = async (text: string) => {
    if (!currentTopic || !activePaper) return;
    persistSidebarOpen(true);
    setActiveTab("recommend");
    setRecLoading(true);
    setRecError(null);
    try {
      await createQuestionBranch(currentTopic.id, {
        text: buildQuestionTextFromSelection(text),
        anchor_paper_id: currentTopic.anchor_paper_id ?? activePaper.id,
        quote_snippet: text,
        direction: "both",
      });
      await Promise.all([
        refreshRecommendations(currentTopic.id),
        refreshTimeline(currentTopic.id),
      ]);
    } catch (err) {
      setRecError(err instanceof Error ? err.message : "拓展文献失败");
      setRecLoading(false);
    }
  };

  const handleSubmitAsk = async (question: string, quoteSnippet: string | null) => {
    if (!activePaper) return;
    setAskLoading(true);
    setAskError(null);
    try {
      const res = await askPaper(activePaper.id, {
        question,
        quote_snippet: quoteSnippet,
      });
      const turn: AskTurn = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        question: res.question,
        quoteSnippet,
        answer: res.answer,
        citations: res.citations,
      };
      setAskTurnsByPaper((prev) => ({
        ...prev,
        [activePaper.id]: [...(prev[activePaper.id] ?? []), turn],
      }));
      setAskDraftQuote(null);
    } catch (err) {
      setAskError(err instanceof Error ? err.message : "提问失败");
    } finally {
      setAskLoading(false);
    }
  };

  const handleExpandFromTurn = async (turn: AskTurn) => {
    if (!currentTopic || !activePaper) return;
    setAskExpandingId(turn.id);
    try {
      await createQuestionBranch(currentTopic.id, {
        text: turn.question,
        anchor_paper_id: currentTopic.anchor_paper_id ?? activePaper.id,
        quote_snippet: turn.quoteSnippet,
        direction: "both",
      });
      await Promise.all([
        refreshRecommendations(currentTopic.id),
        refreshTimeline(currentTopic.id),
      ]);
      setActiveTab("recommend");
    } catch (err) {
      setAskError(err instanceof Error ? err.message : "生成疑问分支失败");
    } finally {
      setAskExpandingId(null);
    }
  };

  const handleJumpToPage = (page: number) => {
    setJumpRequest((prev) => ({ page, seq: (prev?.seq ?? 0) + 1 }));
  };

  if (booting) {
    return (
      <div className="h-screen flex items-center justify-center bg-[#FAF9F6] text-[13px] text-[#8C877E]">
        PaperReader
      </div>
    );
  }

  if (!currentTopic || !activePaper) {
    return (
      <SeedDropZone
        onSubmit={async (payload) => {
          try {
            await handleImportSeed(payload);
          } catch {
            // error already captured in seedError
          }
        }}
        isSubmitting={isImportingSeed}
        errorMessage={seedError}
      />
    );
  }

  const currentStatus: ReadingStatus =
    readingStates[activePaper.id]?.status ?? "reading";
  const readingStatusMap: Record<string, ReadingStatus> = {};
  Object.entries(readingStates).forEach(([pid, st]) => {
    readingStatusMap[pid] = st.status;
  });

  const isAnchor = currentTopic.anchor_paper_id === activePaper.id;

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#FAF9F6]">
      <TopBar
        topics={topics}
        currentTopic={currentTopic}
        activePaper={activePaper}
        isAnchor={isAnchor}
        readingStatus={currentStatus}
        isUpdatingStatus={isUpdatingStatus}
        isSwitchingAnchor={isSwitchingAnchor}
        sidebarOpen={sidebarOpen}
        onSelectTopic={(topicId) => void loadTopicWorkspace(topicId)}
        onOpenNewSeed={() => {
          setSettingsInitialFocus("seed");
          setSettingsOpen(true);
        }}
        onChangeStatus={(status) => void handleChangeStatus(status)}
        onSetAnchor={() => void handleSetAnchor(activePaper)}
        onOpenSettings={() => {
          setSettingsInitialFocus("llm");
          setSettingsOpen(true);
        }}
        onToggleSidebar={() => persistSidebarOpen(!sidebarOpen)}
      />

      <div className="flex-1 min-h-0 flex">
        {/* Primary reading canvas (~68–72% width when sidebar open) */}
        <main className="flex-1 min-w-0 h-full min-h-0">
          {activePaper.has_pdf ? (
            <PdfReader
              paperId={activePaper.id}
              pdfUrl={getPaperPdfUrl(activePaper.id)}
              initialPage={readingStates[activePaper.id]?.last_page ?? 1}
              jumpRequest={jumpRequest}
              readingStatus={currentStatus}
              onPageChange={handlePageChange}
              onMarkStatus={(status) => void handleChangeStatus(status)}
              onTranslateSelection={handleTranslateSelection}
              onAskSelection={handleAskSelection}
              onExpandSelection={(text) => void handleExpandSelection(text)}
            />
          ) : (
            <AbstractPaperView
              paper={activePaper}
              readingStatus={currentStatus}
              onFetchArxivPdf={handleFetchArxivPdf}
              onUploadPdf={handleUploadPdf}
              onMarkStatus={(status) => void handleChangeStatus(status)}
              onTranslateSelection={handleTranslateSelection}
              onAskSelection={handleAskSelection}
              onExpandSelection={(text) => void handleExpandSelection(text)}
            />
          )}
        </main>

        {/* Quiet unified sidebar */}
        {sidebarOpen && (
          <Sidebar
            activeTab={activeTab}
            onSelectTab={(tab) => {
              setActiveTab(tab);
              if (tab === "timeline" && currentTopic) {
                void refreshTimeline(currentTopic.id);
              }
            }}
            activePaper={activePaper}
            currentPage={currentPage}
            recommendations={recommendations}
            recLoading={recLoading}
            recError={recError}
            readingStatusMap={readingStatusMap}
            busyPaperId={busyPaperId}
            onOpenPaper={(paper, item) => void handleOpenPaper(paper, item)}
            onSetAnchor={(paper) => void handleSetAnchor(paper)}
            onFeedback={(item, action) => void handleFeedback(item, action)}
            onDismissQuestion={(qid) => void handleDismissQuestion(qid)}
            onRefreshRecommendations={() => void refreshRecommendations(currentTopic.id)}
            timeline={timeline}
            timelineLoading={timelineLoading}
            timelineError={timelineError}
            onRefreshTimeline={() => void refreshTimeline(currentTopic.id)}
            summary={summariesByPaper[activePaper.id] ?? null}
            summaryLoading={summaryLoading}
            summaryError={summaryError}
            onGenerateSummary={(refresh) => void handleGenerateSummary(refresh)}
            translations={translationsByPaper[activePaper.id] ?? []}
            translateLoading={translateLoading}
            translateError={translateError}
            onTranslateCurrentPage={() => void runTranslate({ page: currentPage })}
            onClearTranslations={() =>
              setTranslationsByPaper((prev) => ({ ...prev, [activePaper.id]: [] }))
            }
            askTurns={askTurnsByPaper[activePaper.id] ?? []}
            askDraftQuote={askDraftQuote}
            askLoading={askLoading}
            askExpandingId={askExpandingId}
            askError={askError}
            onClearAskQuote={() => setAskDraftQuote(null)}
            onSubmitAsk={handleSubmitAsk}
            onJumpToPage={handleJumpToPage}
            onExpandFromTurn={handleExpandFromTurn}
            onOpenSettings={() => {
              setSettingsInitialFocus("llm");
              setSettingsOpen(true);
            }}
          />
        )}
      </div>

      <SettingsModal
        open={settingsOpen}
        initialFocus={settingsInitialFocus}
        onClose={() => setSettingsOpen(false)}
        onImportNewSeed={handleImportSeed}
        onWeightsUpdated={() => {
          void refreshRecommendations(currentTopic.id);
          void refreshTimeline(currentTopic.id);
        }}
      />
    </div>
  );
}

export default App;
