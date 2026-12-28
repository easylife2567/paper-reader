import { useCallback, useEffect, useRef, useState } from "react";

import { AbstractPaperView } from "./components/AbstractPaperView";
import { LoginPortal } from "./components/LoginPortal";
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
  getAuthStatus,
  getCachedPaperSummary,
  getPaper,
  getPaperPdfUrl,
  getTopicDetail,
  getTopicRecommendations,
  getTopicTimeline,
  importSeed,
  listTopics,
  logoutAuth,
  setUnauthorizedHandler,
  submitRecommendationFeedback,
  switchTopicAnchor,
  translatePaper,
  updateQuestionBranch,
  updateReadingState,
  uploadPaperPdf,
} from "./lib/api";
import { buildQuestionTextFromSelection } from "./lib/format";
import type {
  AuthStatus,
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

interface NavHistoryEntry {
  topicId: string;
  paperId: string;
  title: string;
  page: number;
}

interface BrowserNavState extends NavHistoryEntry {
  __prNav: true;
  idx: number;
}

type HistoryMode = "push" | "replace" | "none";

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

function buildNavigationUrl(topicId: string, paperId: string): string {
  const url = new URL(window.location.href);
  url.searchParams.set("topic", topicId);
  url.searchParams.set("paper", paperId);
  return `${url.pathname}${url.search}${url.hash}`;
}

function readUrlNavigationParams(): { topicId: string | null; paperId: string | null } {
  try {
    const params = new URLSearchParams(window.location.search);
    const topicId = params.get("topic")?.trim() || null;
    const paperId = params.get("paper")?.trim() || null;
    return { topicId, paperId };
  } catch {
    return { topicId: null, paperId: null };
  }
}

function isBrowserNavState(value: unknown): value is BrowserNavState {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<BrowserNavState>;
  return (
    candidate.__prNav === true &&
    typeof candidate.topicId === "string" &&
    typeof candidate.paperId === "string"
  );
}

export function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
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

  // Reader navigation & reading history stack
  const [paperStartPage, setPaperStartPage] = useState(1);
  const [currentPage, setCurrentPage] = useState(1);
  const [jumpRequest, setJumpRequest] = useState<{ page: number; seq: number } | null>(null);
  const [navStack, setNavStack] = useState<NavHistoryEntry[]>([]);
  const [navIndex, setNavIndex] = useState(-1);

  // Refs to avoid stale closures in popstate / async navigation
  const currentTopicRef = useRef<TopicSummary | null>(null);
  const activePaperRef = useRef<Paper | null>(null);
  const currentPageRef = useRef(1);
  const readingStatesRef = useRef<Record<string, ReadingState>>({});
  const navStackRef = useRef<NavHistoryEntry[]>([]);
  const navIndexRef = useRef(-1);
  const navSeqRef = useRef(0);
  const authenticatedRef = useRef(false);

  currentTopicRef.current = currentTopic;
  activePaperRef.current = activePaper;
  currentPageRef.current = currentPage;
  readingStatesRef.current = readingStates;
  authenticatedRef.current = Boolean(authStatus?.authenticated);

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

  // Per-paper AI states (cached in memory across tab/paper switches; summary also synced from disk cache)
  const [summariesByPaper, setSummariesByPaper] = useState<
    Record<string, PaperSummaryCard | null>
  >({});
  const summariesByPaperRef = useRef<Record<string, PaperSummaryCard | null>>({});
  summariesByPaperRef.current = summariesByPaper;

  const [summaryCheckingPaperId, setSummaryCheckingPaperId] = useState<string | null>(null);
  const [summaryLoadingPaperId, setSummaryLoadingPaperId] = useState<string | null>(null);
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

  const commitNavState = useCallback((nextStack: NavHistoryEntry[], nextIndex: number) => {
    navStackRef.current = nextStack;
    navIndexRef.current = nextIndex;
    setNavStack(nextStack);
    setNavIndex(nextIndex);
  }, []);

  const syncCurrentHistoryPage = useCallback((page: number) => {
    const idx = navIndexRef.current;
    const stack = navStackRef.current;
    if (idx < 0 || idx >= stack.length) return;
    const current = stack[idx];
    if (current.page === page) return;

    const updatedEntry: NavHistoryEntry = { ...current, page };
    const nextStack = stack.slice();
    nextStack[idx] = updatedEntry;
    navStackRef.current = nextStack;
    setNavStack(nextStack);

    try {
      const state: BrowserNavState = {
        __prNav: true,
        idx,
        ...updatedEntry,
      };
      window.history.replaceState(
        state,
        "",
        buildNavigationUrl(updatedEntry.topicId, updatedEntry.paperId),
      );
    } catch {
      // ignore History API restriction
    }
  }, []);

  const recordNavigation = useCallback(
    (entry: NavHistoryEntry, mode: HistoryMode) => {
      if (mode === "none") return;

      const curIdx = navIndexRef.current;
      const curStack = navStackRef.current;

      if (mode === "replace" || curIdx < 0 || curStack.length === 0) {
        const nextStack = [entry];
        commitNavState(nextStack, 0);
        try {
          const state: BrowserNavState = { __prNav: true, idx: 0, ...entry };
          window.history.replaceState(
            state,
            "",
            buildNavigationUrl(entry.topicId, entry.paperId),
          );
        } catch {
          // ignore
        }
        return;
      }

      // Same topic + same paper -> update in place without pushing a duplicate entry
      const currentEntry = curStack[curIdx];
      if (
        currentEntry &&
        currentEntry.topicId === entry.topicId &&
        currentEntry.paperId === entry.paperId
      ) {
        const updated = { ...currentEntry, title: entry.title, page: entry.page };
        const nextStack = curStack.slice();
        nextStack[curIdx] = updated;
        commitNavState(nextStack, curIdx);
        try {
          const state: BrowserNavState = { __prNav: true, idx: curIdx, ...updated };
          window.history.replaceState(
            state,
            "",
            buildNavigationUrl(updated.topicId, updated.paperId),
          );
        } catch {
          // ignore
        }
        return;
      }

      // Persist the outgoing paper's latest page into its history slot before pushing
      const baseStack = curStack.slice(0, curIdx + 1);
      if (baseStack[curIdx]) {
        const latestPage = Math.max(1, currentPageRef.current);
        const flushed: NavHistoryEntry = { ...baseStack[curIdx], page: latestPage };
        baseStack[curIdx] = flushed;
        try {
          const prevState: BrowserNavState = { __prNav: true, idx: curIdx, ...flushed };
          window.history.replaceState(
            prevState,
            "",
            buildNavigationUrl(flushed.topicId, flushed.paperId),
          );
        } catch {
          // ignore
        }
      }

      const nextStack = [...baseStack, entry];
      const nextIdx = nextStack.length - 1;
      commitNavState(nextStack, nextIdx);
      try {
        const nextState: BrowserNavState = { __prNav: true, idx: nextIdx, ...entry };
        window.history.pushState(
          nextState,
          "",
          buildNavigationUrl(entry.topicId, entry.paperId),
        );
      } catch {
        // ignore
      }
    },
    [commitNavState],
  );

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
    async (
      topicId: string,
      preferredPaper?: Paper | null,
      options?: {
        historyMode?: HistoryMode;
        restorePage?: number;
        seq?: number;
      },
    ) => {
      const historyMode = options?.historyMode ?? "push";
      const seq = options?.seq ?? ++navSeqRef.current;

      const detail = await getTopicDetail(topicId);
      if (seq !== navSeqRef.current) return;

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
        const targetPage = Math.max(
          1,
          options?.restorePage ?? stateMap[paperToShow.id]?.last_page ?? 1,
        );
        setActivePaper(paperToShow);
        setPaperStartPage(targetPage);
        setCurrentPage(targetPage);
        setJumpRequest(null);

        recordNavigation(
          {
            topicId: detail.topic.id,
            paperId: paperToShow.id,
            title: paperToShow.title,
            page: targetPage,
          },
          historyMode,
        );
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
    [recordNavigation, refreshRecommendations, refreshTimeline],
  );

  // Hydrate cached summary from backend read-only endpoint when active paper changes
  useEffect(() => {
    const paperId = activePaper?.id;
    if (!paperId) return;

    setSummaryError(null);
    if (summariesByPaperRef.current[paperId] !== undefined) {
      return;
    }

    let cancelled = false;
    setSummaryCheckingPaperId(paperId);

    void getCachedPaperSummary(paperId)
      .then((res) => {
        setSummariesByPaper((prev) => {
          if (prev[paperId] && !(res.cached && res.summary)) {
            return prev;
          }
          return {
            ...prev,
            [paperId]: res.cached && res.summary ? res.summary : null,
          };
        });
      })
      .catch(() => {
        // Read-only cache lookup failure stays quiet
      })
      .finally(() => {
        if (!cancelled) {
          setSummaryCheckingPaperId((prev) => (prev === paperId ? null : prev));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activePaper?.id]);

  // Startup auth check before touching workspace or URL parameters
  useEffect(() => {
    let cancelled = false;
    void getAuthStatus()
      .then((status) => {
        if (cancelled) return;
        setAuthStatus(status);
        setAuthChecked(true);
        if (!status.authenticated) {
          setBooting(false);
        }
      })
      .catch(() => {
        if (cancelled) return;
        setAuthStatus({
          initialized: false,
          authenticated: false,
          passcode_enabled: false,
          display_name: null,
          email: null,
        });
        setAuthChecked(true);
        setBooting(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Gracefully return to LoginPortal if any business API unexpectedly returns HTTP 401
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (!authenticatedRef.current) return;
      authenticatedRef.current = false;
      setSettingsOpen(false);
      setAuthNotice("登录状态已失效，请重新登录");
      setAuthStatus((prev) =>
        prev
          ? { ...prev, authenticated: false }
          : {
              initialized: true,
              authenticated: false,
              passcode_enabled: true,
              display_name: null,
              email: null,
            },
      );
      void getAuthStatus()
        .then((latest) => {
          setAuthStatus(latest);
        })
        .catch(() => {});
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  // Initial workspace bootstrap after authentication: prioritize URL query (?topic=&paper=), then localStorage
  useEffect(() => {
    if (!authChecked || !authStatus?.authenticated) {
      return;
    }

    let cancelled = false;
    setBooting(true);
    const bootstrap = async () => {
      try {
        const allTopics = await listTopics();
        if (cancelled) return;
        const anchoredTopics = allTopics.filter((t) => Boolean(t.anchor_paper_id));
        setTopics(anchoredTopics);

        if (anchoredTopics.length > 0) {
          const { topicId: urlTopicId, paperId: urlPaperId } = readUrlNavigationParams();
          let storedId: string | null = null;
          try {
            storedId = window.localStorage.getItem(LAST_TOPIC_KEY);
          } catch {
            storedId = null;
          }

          const initialTopic =
            (urlTopicId && anchoredTopics.find((t) => t.id === urlTopicId)) ||
            (storedId && anchoredTopics.find((t) => t.id === storedId)) ||
            anchoredTopics[0];

          let preferredPaper: Paper | null = null;
          if (urlPaperId) {
            try {
              preferredPaper = await getPaper(urlPaperId);
            } catch {
              preferredPaper = null;
            }
          }
          if (cancelled) return;

          await loadTopicWorkspace(initialTopic.id, preferredPaper, {
            historyMode: "replace",
          });
        } else {
          setCurrentTopic(null);
          setActivePaper(null);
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
  }, [authChecked, authStatus?.authenticated, loadTopicWorkspace]);

  // Handle browser Back/Forward (and TopBar ← 返回 via history.back()) without pushing new entries
  useEffect(() => {
    const handlePopState = (event: PopStateEvent) => {
      const seq = ++navSeqRef.current;

      let targetTopicId: string | null = null;
      let targetPaperId: string | null = null;
      let targetPage: number | undefined;
      let targetIdx: number | null = null;

      if (isBrowserNavState(event.state)) {
        targetTopicId = event.state.topicId;
        targetPaperId = event.state.paperId;
        targetPage = typeof event.state.page === "number" ? event.state.page : undefined;
        targetIdx = typeof event.state.idx === "number" ? event.state.idx : null;

        const stack = navStackRef.current;
        if (
          targetIdx !== null &&
          targetIdx >= 0 &&
          targetIdx < stack.length &&
          stack[targetIdx].topicId === targetTopicId &&
          stack[targetIdx].paperId === targetPaperId
        ) {
          targetPage = stack[targetIdx].page;
        }
      } else {
        const params = readUrlNavigationParams();
        targetTopicId = params.topicId;
        targetPaperId = params.paperId;
      }

      if (!targetTopicId || !targetPaperId) return;

      const restore = async () => {
        setSummaryError(null);
        setTranslateError(null);
        setAskError(null);
        setAskDraftQuote(null);

        const sameTopic = currentTopicRef.current?.id === targetTopicId;
        let resolvedPaper: Paper | null = null;
        try {
          resolvedPaper = await getPaper(targetPaperId);
        } catch {
          resolvedPaper = null;
        }
        if (seq !== navSeqRef.current) return;

        if (sameTopic && resolvedPaper) {
          const restoredPage = Math.max(
            1,
            targetPage ?? readingStatesRef.current[resolvedPaper.id]?.last_page ?? 1,
          );
          const samePaper = activePaperRef.current?.id === resolvedPaper.id;
          setActivePaper(resolvedPaper);
          setPaperStartPage(restoredPage);
          setCurrentPage(restoredPage);
          if (samePaper) {
            setJumpRequest((prev) => ({ page: restoredPage, seq: (prev?.seq ?? 0) + 1 }));
          } else {
            setJumpRequest(null);
          }

          const curStack = navStackRef.current;
          const matchesExistingSlot =
            targetIdx !== null &&
            targetIdx >= 0 &&
            targetIdx < curStack.length &&
            curStack[targetIdx].topicId === targetTopicId &&
            curStack[targetIdx].paperId === resolvedPaper.id;

          if (matchesExistingSlot && targetIdx !== null) {
            navIndexRef.current = targetIdx;
            setNavIndex(targetIdx);
          } else {
            const rebuilt: NavHistoryEntry = {
              topicId: targetTopicId,
              paperId: resolvedPaper.id,
              title: resolvedPaper.title,
              page: restoredPage,
            };
            commitNavState([rebuilt], 0);
          }
          return;
        }

        await loadTopicWorkspace(targetTopicId, resolvedPaper, {
          historyMode: "none",
          restorePage: targetPage,
          seq,
        });
        if (seq !== navSeqRef.current) return;

        const curStack = navStackRef.current;
        const matchesExistingSlot =
          targetIdx !== null &&
          targetIdx >= 0 &&
          targetIdx < curStack.length &&
          curStack[targetIdx].topicId === targetTopicId &&
          curStack[targetIdx].paperId === targetPaperId;

        if (matchesExistingSlot && targetIdx !== null) {
          navIndexRef.current = targetIdx;
          setNavIndex(targetIdx);
        } else if (resolvedPaper) {
          const rebuilt: NavHistoryEntry = {
            topicId: targetTopicId,
            paperId: resolvedPaper.id,
            title: resolvedPaper.title,
            page: Math.max(1, targetPage ?? 1),
          };
          commitNavState([rebuilt], 0);
        }
      };

      void restore();
    };

    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [commitNavState, loadTopicWorkspace]);

  const handleGoBack = useCallback(() => {
    if (navIndexRef.current <= 0) return;
    syncCurrentHistoryPage(Math.max(1, currentPageRef.current));
    window.history.back();
  }, [syncCurrentHistoryPage]);

  const handleImportSeed = async (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => {
    setSeedError(null);
    setIsImportingSeed(true);
    try {
      const hadActivePaper = Boolean(activePaperRef.current);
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
      await loadTopicWorkspace(result.topic.id, result.seed_paper, {
        historyMode: hadActivePaper ? "push" : "replace",
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : "导入失败，请稍后重试";
      setSeedError(message);
      throw err;
    } finally {
      setIsImportingSeed(false);
    }
  };

  const handleOpenPaper = async (paper: Paper, recItem?: RecommendationItem) => {
    const seq = ++navSeqRef.current;
    setSummaryError(null);
    setTranslateError(null);
    setAskError(null);
    setAskDraftQuote(null);
    setJumpRequest(null);

    let resolvedPaper = paper;
    try {
      resolvedPaper = await getPaper(paper.id);
    } catch {
      resolvedPaper = paper;
    }
    if (seq !== navSeqRef.current) return;

    const targetPage = Math.max(1, readingStatesRef.current[resolvedPaper.id]?.last_page ?? 1);
    setActivePaper(resolvedPaper);
    setPaperStartPage(targetPage);
    setCurrentPage(targetPage);

    const topicId = currentTopicRef.current?.id;
    if (topicId) {
      recordNavigation(
        {
          topicId,
          paperId: resolvedPaper.id,
          title: resolvedPaper.title,
          page: targetPage,
        },
        "push",
      );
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
      syncCurrentHistoryPage(page);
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
    [currentTopic, activePaper, readingStates, syncCurrentHistoryPage],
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
    const seq = ++navSeqRef.current;
    const prevPaperId = activePaperRef.current?.id;
    setIsSwitchingAnchor(true);
    setRecError(null);
    try {
      const res = await switchTopicAnchor(currentTopic.id, paper.id);
      if (seq !== navSeqRef.current) return;

      const targetPage =
        res.anchor_paper.id === prevPaperId
          ? Math.max(1, currentPageRef.current)
          : Math.max(1, readingStatesRef.current[res.anchor_paper.id]?.last_page ?? 1);

      setCurrentTopic(res.topic);
      setActivePaper(res.anchor_paper);
      if (res.anchor_paper.id !== prevPaperId) {
        setPaperStartPage(targetPage);
        setCurrentPage(targetPage);
        setJumpRequest(null);
      }
      setRecommendations(res.recommendations);
      setTopics((prev) =>
        prev.map((t) => (t.id === res.topic.id ? res.topic : t)),
      );
      recordNavigation(
        {
          topicId: res.topic.id,
          paperId: res.anchor_paper.id,
          title: res.anchor_paper.title,
          page: targetPage,
        },
        "push",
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
    const startPage = Math.max(1, readingStatesRef.current[updated.id]?.last_page ?? 1);
    setActivePaper(updated);
    setPaperStartPage(startPage);
    setCurrentPage(startPage);
    setSummariesByPaper((prev) => ({ ...prev, [updated.id]: null }));
  };

  const handleUploadPdf = async (file: File) => {
    if (!activePaper) return;
    const updated = await uploadPaperPdf(activePaper.id, file);
    setActivePaper(updated);
    setPaperStartPage(1);
    setCurrentPage(1);
    setSummariesByPaper((prev) => ({ ...prev, [updated.id]: null }));
  };

  const handleGenerateSummary = async (refresh: boolean) => {
    if (!activePaper) return;
    const targetPaperId = activePaper.id;
    setSummaryLoadingPaperId(targetPaperId);
    setSummaryError(null);
    try {
      const card = await generatePaperSummary(targetPaperId, refresh);
      setSummariesByPaper((prev) => ({ ...prev, [targetPaperId]: card }));
    } catch (err) {
      if (activePaperRef.current?.id === targetPaperId) {
        setSummaryError(err instanceof Error ? err.message : "生成总结失败");
      }
    } finally {
      setSummaryLoadingPaperId((prev) => (prev === targetPaperId ? null : prev));
    }
  };

  const runTranslate = async (payload: { text?: string; page?: number }) => {
    if (!activePaper) return;
    const targetPaperId = activePaper.id;
    setTranslateLoading(true);
    setTranslateError(null);
    try {
      const res = await translatePaper(targetPaperId, payload);
      const entry: TranslationEntry = {
        ...res,
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      };
      setTranslationsByPaper((prev) => ({
        ...prev,
        [targetPaperId]: [entry, ...(prev[targetPaperId] ?? [])].slice(0, 12),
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
    const targetPaperId = activePaper.id;
    setAskLoading(true);
    setAskError(null);
    try {
      const res = await askPaper(targetPaperId, {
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
        [targetPaperId]: [...(prev[targetPaperId] ?? []), turn],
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

  const handleAuthenticated = (nextStatus: AuthStatus) => {
    setAuthNotice(null);
    setBooting(true);
    setAuthStatus(nextStatus);
  };

  const handleLogout = async () => {
    setSettingsOpen(false);
    setAuthNotice(null);
    try {
      const next = await logoutAuth();
      setAuthStatus(next);
    } catch {
      setAuthStatus((prev) =>
        prev
          ? { ...prev, authenticated: false }
          : {
              initialized: false,
              authenticated: false,
              passcode_enabled: false,
              display_name: null,
              email: null,
            },
      );
    } finally {
      setBooting(false);
    }
  };

  if (!authChecked) {
    return (
      <div className="h-screen flex items-center justify-center bg-[#FAF9F6] font-paper-serif text-[14px] tracking-wide text-[#8C877E]">
        PaperReader
      </div>
    );
  }

  if (!authStatus || !authStatus.authenticated) {
    return (
      <LoginPortal
        authStatus={
          authStatus ?? {
            initialized: false,
            authenticated: false,
            passcode_enabled: false,
            display_name: null,
            email: null,
          }
        }
        notice={authNotice}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  if (booting) {
    return (
      <div className="h-screen flex items-center justify-center bg-[#FAF9F6] font-paper-serif text-[14px] tracking-wide text-[#8C877E]">
        PaperReader
      </div>
    );
  }

  if (!currentTopic || !activePaper) {
    return (
      <div className="relative min-h-screen bg-[#FAF9F6]">
        <div className="fixed top-4 right-5 flex items-center gap-3 text-[12.5px] text-[#8C877E]">
          {authStatus.display_name && (
            <span className="text-[#6E6A63]">{authStatus.display_name}</span>
          )}
          <button
            type="button"
            onClick={() => {
              setSettingsInitialFocus("llm");
              setSettingsOpen(true);
            }}
            className="hover:text-[#1B1A18] transition-colors"
          >
            设置
          </button>
          <button
            type="button"
            onClick={() => void handleLogout()}
            className="hover:text-[#8F3A2B] transition-colors"
          >
            退出
          </button>
        </div>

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

        <SettingsModal
          open={settingsOpen}
          initialFocus={settingsInitialFocus}
          allowSeedSection={false}
          authStatus={authStatus}
          onAuthStatusChange={setAuthStatus}
          onLogout={handleLogout}
          onClose={() => setSettingsOpen(false)}
          onImportNewSeed={handleImportSeed}
          onWeightsUpdated={() => {}}
        />
      </div>
    );
  }

  const currentStatus: ReadingStatus =
    readingStates[activePaper.id]?.status ?? "reading";
  const readingStatusMap: Record<string, ReadingStatus> = {};
  Object.entries(readingStates).forEach(([pid, st]) => {
    readingStatusMap[pid] = st.status;
  });

  const isAnchor = currentTopic.anchor_paper_id === activePaper.id;
  const previousEntry = navIndex > 0 ? navStack[navIndex - 1] ?? null : null;

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#FAF9F6]">
      <TopBar
        topics={topics}
        currentTopic={currentTopic}
        activePaper={activePaper}
        previousPaper={previousEntry ? { title: previousEntry.title } : null}
        isAnchor={isAnchor}
        readingStatus={currentStatus}
        displayName={authStatus.display_name}
        isUpdatingStatus={isUpdatingStatus}
        isSwitchingAnchor={isSwitchingAnchor}
        sidebarOpen={sidebarOpen}
        onGoBack={handleGoBack}
        onSelectTopic={(topicId) =>
          void loadTopicWorkspace(topicId, null, { historyMode: "push" })
        }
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
              initialPage={paperStartPage}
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
            summaryChecking={summaryCheckingPaperId === activePaper.id}
            summaryLoading={summaryLoadingPaperId === activePaper.id}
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
        authStatus={authStatus}
        onAuthStatusChange={setAuthStatus}
        onLogout={handleLogout}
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
