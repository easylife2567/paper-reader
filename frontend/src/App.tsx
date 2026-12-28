import { useCallback, useEffect, useRef, useState } from "react";

import { AbstractPaperView } from "./components/AbstractPaperView";
import { DigestView, type DigestExpandRequest } from "./components/DigestView";
import { HomeView } from "./components/HomeView";
import { LibraryView } from "./components/LibraryView";
import { LiteratureTreeView } from "./components/LiteratureTreeView";
import { LoginPortal } from "./components/LoginPortal";
import { PdfReader } from "./components/PdfReader";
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
  generatePaperDigest,
  getAuthStatus,
  getCachedPaperDigest,
  getHomeOverview,
  getPaper,
  getPaperPdfUrl,
  getTopicDetail,
  getTopicRecommendations,
  getTopicTimeline,
  importSeed,
  listTopics,
  logoutAuth,
  setPaperFavorite,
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
  HomeOverview,
  LayoutMode,
  LibraryPaperItem,
  Paper,
  PaperDigest,
  PdfHighlightTarget,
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

type MainViewMode = "home" | "reader" | "library" | "tree";

interface NavHistoryEntry {
  kind?: "home" | "paper" | "library";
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

function buildNavigationUrl(
  topicId: string,
  paperId: string,
  kind: "home" | "paper" | "library" = "paper",
): string {
  const url = new URL(window.location.href);
  if (kind === "home") {
    url.searchParams.delete("topic");
    url.searchParams.delete("paper");
    url.searchParams.delete("view");
    return `${url.pathname}${url.search}${url.hash}`;
  }
  if (kind === "library") {
    if (topicId) {
      url.searchParams.set("topic", topicId);
    } else {
      url.searchParams.delete("topic");
    }
    if (paperId) {
      url.searchParams.set("paper", paperId);
    } else {
      url.searchParams.delete("paper");
    }
    url.searchParams.set("view", "library");
    return `${url.pathname}${url.search}${url.hash}`;
  }
  url.searchParams.set("topic", topicId);
  url.searchParams.set("paper", paperId);
  url.searchParams.delete("view");
  return `${url.pathname}${url.search}${url.hash}`;
}

function readUrlNavigationParams(): {
  topicId: string | null;
  paperId: string | null;
  view: string | null;
} {
  try {
    const params = new URLSearchParams(window.location.search);
    const topicId = params.get("topic")?.trim() || null;
    const paperId = params.get("paper")?.trim() || null;
    const view = params.get("view")?.trim() || null;
    return { topicId, paperId, view };
  } catch {
    return { topicId: null, paperId: null, view: null };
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

  // Cold-start & study home state
  const [homeOverview, setHomeOverview] = useState<HomeOverview | null>(null);
  const [homeLoading, setHomeLoading] = useState(false);
  const [isImportingSeed, setIsImportingSeed] = useState(false);
  const [seedError, setSeedError] = useState<string | null>(null);

  // Layout & modals (default quiet Study Home; dual-mode focus workspace in reader)
  const [mainView, setMainView] = useState<MainViewMode>("home");
  const [layoutMode, setLayoutMode] = useState<LayoutMode>("digest");
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(readStoredSidebarOpen);
  const [compareSidebarOpen, setCompareSidebarOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<SidebarTabId>("recommend");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsInitialFocus, setSettingsInitialFocus] = useState<"llm" | "seed">("llm");

  // Optimistic global favorite sync & quiet toast
  const [favoriteOverrides, setFavoriteOverrides] = useState<
    Record<string, { is_favorite: boolean; favorited_at: string | null }>
  >({});
  const favoriteOverridesRef = useRef<
    Record<string, { is_favorite: boolean; favorited_at: string | null }>
  >({});
  favoriteOverridesRef.current = favoriteOverrides;
  const [quietToast, setQuietToast] = useState<string | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  // Reader navigation & reading history stack
  const [paperStartPage, setPaperStartPage] = useState(1);
  const [currentPage, setCurrentPage] = useState(1);
  const [jumpRequest, setJumpRequest] = useState<{ page: number; seq: number } | null>(null);
  const [highlightTarget, setHighlightTarget] = useState<PdfHighlightTarget | null>(null);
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

  // Per-paper AI states (cached in memory across tab/paper switches; digest also synced from disk cache)
  const [digestsByPaper, setDigestsByPaper] = useState<
    Record<string, PaperDigest | null>
  >({});
  const digestsByPaperRef = useRef<Record<string, PaperDigest | null>>({});
  digestsByPaperRef.current = digestsByPaper;

  const [digestCheckingPaperId, setDigestCheckingPaperId] = useState<string | null>(null);
  const [digestLoadingPaperId, setDigestLoadingPaperId] = useState<string | null>(null);
  const [digestError, setDigestError] = useState<string | null>(null);
  const [digestExpandingKey, setDigestExpandingKey] = useState<string | null>(null);
  const [digestExpandedByPaper, setDigestExpandedByPaper] = useState<
    Record<string, Record<string, boolean>>
  >({});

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
    if (current.kind === "library" || current.kind === "home" || current.page === page) return;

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
        buildNavigationUrl(updatedEntry.topicId, updatedEntry.paperId, updatedEntry.kind ?? "paper"),
      );
    } catch {
      // ignore History API restriction
    }
  }, []);

  const recordNavigation = useCallback(
    (entry: NavHistoryEntry, mode: HistoryMode) => {
      if (mode === "none") return;

      const normalizedEntry: NavHistoryEntry = {
        kind: "paper",
        ...entry,
      };
      const curIdx = navIndexRef.current;
      const curStack = navStackRef.current;

      if (mode === "replace" || curIdx < 0 || curStack.length === 0) {
        const nextStack = [normalizedEntry];
        commitNavState(nextStack, 0);
        try {
          const state: BrowserNavState = { __prNav: true, idx: 0, ...normalizedEntry };
          window.history.replaceState(
            state,
            "",
            buildNavigationUrl(
              normalizedEntry.topicId,
              normalizedEntry.paperId,
              normalizedEntry.kind ?? "paper",
            ),
          );
        } catch {
          // ignore
        }
        return;
      }

      // Same kind + topic + paper -> update in place without pushing a duplicate entry
      const currentEntry = curStack[curIdx];
      if (
        currentEntry &&
        (currentEntry.kind ?? "paper") === (normalizedEntry.kind ?? "paper") &&
        (normalizedEntry.kind === "home" ||
          (currentEntry.topicId === normalizedEntry.topicId &&
            (normalizedEntry.kind === "library" ||
              currentEntry.paperId === normalizedEntry.paperId)))
      ) {
        const updated = {
          ...currentEntry,
          title: normalizedEntry.title,
          page: normalizedEntry.page,
        };
        const nextStack = curStack.slice();
        nextStack[curIdx] = updated;
        commitNavState(nextStack, curIdx);
        try {
          const state: BrowserNavState = { __prNav: true, idx: curIdx, ...updated };
          window.history.replaceState(
            state,
            "",
            buildNavigationUrl(updated.topicId, updated.paperId, updated.kind ?? "paper"),
          );
        } catch {
          // ignore
        }
        return;
      }

      // Persist the outgoing paper's latest page into its history slot before pushing
      const baseStack = curStack.slice(0, curIdx + 1);
      if (baseStack[curIdx] && (baseStack[curIdx].kind ?? "paper") === "paper") {
        const latestPage = Math.max(1, currentPageRef.current);
        const flushed: NavHistoryEntry = { ...baseStack[curIdx], page: latestPage };
        baseStack[curIdx] = flushed;
        try {
          const prevState: BrowserNavState = { __prNav: true, idx: curIdx, ...flushed };
          window.history.replaceState(
            prevState,
            "",
            buildNavigationUrl(flushed.topicId, flushed.paperId, "paper"),
          );
        } catch {
          // ignore
        }
      }

      const nextStack = [...baseStack, normalizedEntry];
      const nextIdx = nextStack.length - 1;
      commitNavState(nextStack, nextIdx);
      try {
        const nextState: BrowserNavState = { __prNav: true, idx: nextIdx, ...normalizedEntry };
        window.history.pushState(
          nextState,
          "",
          buildNavigationUrl(
            normalizedEntry.topicId,
            normalizedEntry.paperId,
            normalizedEntry.kind ?? "paper",
          ),
        );
      } catch {
        // ignore
      }
    },
    [commitNavState],
  );

  const showQuietToast = useCallback((message: string) => {
    setQuietToast(message);
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setQuietToast(null);
      toastTimerRef.current = null;
    }, 2600);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const applyPaperFavoriteLocally = useCallback(
    (paperId: string, isFavorite: boolean, favoritedAt: string | null) => {
      setFavoriteOverrides((prev) => ({
        ...prev,
        [paperId]: { is_favorite: isFavorite, favorited_at: favoritedAt },
      }));

      const patchPaper = (p: Paper): Paper =>
        p.id === paperId ? { ...p, is_favorite: isFavorite, favorited_at: favoritedAt } : p;

      setActivePaper((prev) => (prev ? patchPaper(prev) : prev));

      setRecommendations((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          anchor_paper: prev.anchor_paper ? patchPaper(prev.anchor_paper) : null,
          backward: prev.backward.map((it) => ({ ...it, paper: patchPaper(it.paper) })),
          forward: prev.forward.map((it) => ({ ...it, paper: patchPaper(it.paper) })),
          question_branches: prev.question_branches.map((br) => ({
            ...br,
            recommendations: br.recommendations.map((it) => ({
              ...it,
              paper: patchPaper(it.paper),
            })),
          })),
        };
      });

      setTimeline((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          anchor: prev.anchor
            ? { ...prev.anchor, paper: patchPaper(prev.anchor.paper) }
            : null,
          backward: prev.backward.map((n) => ({ ...n, paper: patchPaper(n.paper) })),
          forward: prev.forward.map((n) => ({ ...n, paper: patchPaper(n.paper) })),
          question_branches: prev.question_branches.map((br) => ({
            ...br,
            nodes: br.nodes.map((n) => ({ ...n, paper: patchPaper(n.paper) })),
          })),
        };
      });
    },
    [],
  );

  const handleToggleFavorite = useCallback(
    async (paper: Paper) => {
      const existingOverride = favoriteOverridesRef.current[paper.id];
      const prevFav = existingOverride
        ? existingOverride.is_favorite
        : Boolean(paper.is_favorite);
      const prevFavAt = existingOverride
        ? existingOverride.favorited_at
        : paper.favorited_at ?? null;
      const nextFav = !prevFav;
      const optimisticFavAt = nextFav ? prevFavAt ?? new Date().toISOString() : null;

      applyPaperFavoriteLocally(paper.id, nextFav, optimisticFavAt);

      try {
        const updated = await setPaperFavorite(paper.id, nextFav);
        applyPaperFavoriteLocally(
          paper.id,
          Boolean(updated.is_favorite),
          updated.favorited_at ?? null,
        );
      } catch (err) {
        applyPaperFavoriteLocally(paper.id, prevFav, prevFavAt);
        showQuietToast(
          err instanceof Error ? err.message : "收藏状态更新失败，请稍后重试",
        );
      }
    },
    [applyPaperFavoriteLocally, showQuietToast],
  );

  const refreshHomeOverview = useCallback(async () => {
    setHomeLoading(true);
    try {
      const data = await getHomeOverview();
      setHomeOverview(data);
    } catch {
      // keep existing homeOverview on transient error
    } finally {
      setHomeLoading(false);
    }
  }, []);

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
        setHighlightTarget(null);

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

      setDigestError(null);
      setTranslateError(null);
      setAskError(null);
      setAskDraftQuote(null);

      void refreshRecommendations(detail.topic.id);
      void refreshTimeline(detail.topic.id);
    },
    [recordNavigation, refreshRecommendations, refreshTimeline],
  );

  // Hydrate cached digest from backend read-only endpoint when active paper changes (never invokes LLM)
  useEffect(() => {
    const paperId = activePaper?.id;
    if (!paperId) return;

    setDigestError(null);
    if (digestsByPaperRef.current[paperId] !== undefined) {
      return;
    }

    let cancelled = false;
    setDigestCheckingPaperId(paperId);

    void getCachedPaperDigest(paperId)
      .then((res) => {
        setDigestsByPaper((prev) => {
          if (prev[paperId] && !(res.cached && res.digest)) {
            return prev;
          }
          return {
            ...prev,
            [paperId]: res.cached && res.digest ? res.digest : null,
          };
        });
      })
      .catch(() => {
        // Read-only cache lookup failure stays quiet
      })
      .finally(() => {
        if (!cancelled) {
          setDigestCheckingPaperId((prev) => (prev === paperId ? null : prev));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activePaper?.id]);

  // Press Escape in compare mode (when no input is focused and settings closed) to return smoothly to digest mode
  useEffect(() => {
    if (layoutMode !== "compare" || mainView !== "reader" || settingsOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const activeEl = document.activeElement as HTMLElement | null;
      if (activeEl) {
        const tag = activeEl.tagName;
        if (
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          activeEl.isContentEditable
        ) {
          return;
        }
      }
      setLayoutMode("digest");
      setCompareSidebarOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [layoutMode, mainView, settingsOpen]);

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

  // Initial workspace bootstrap after authentication:
  // If URL carries explicit ?topic=&paper=, jump straight to reader;
  // otherwise land on the quiet Study HomeView.
  useEffect(() => {
    if (!authChecked || !authStatus?.authenticated) {
      return;
    }

    let cancelled = false;
    setBooting(true);
    const bootstrap = async () => {
      try {
        const [allTopics, homeData] = await Promise.all([
          listTopics(),
          getHomeOverview().catch(() => null),
        ]);
        if (cancelled) return;
        const anchoredTopics = allTopics.filter((t) => Boolean(t.anchor_paper_id));
        setTopics(anchoredTopics);
        if (homeData) {
          setHomeOverview(homeData);
        }

        const { topicId: urlTopicId, paperId: urlPaperId, view: urlView } =
          readUrlNavigationParams();

        if (urlTopicId && urlPaperId) {
          const matchedTopic = anchoredTopics.find((t) => t.id === urlTopicId);
          if (matchedTopic) {
            let preferredPaper: Paper | null = null;
            try {
              preferredPaper = await getPaper(urlPaperId);
            } catch {
              preferredPaper = null;
            }
            if (cancelled) return;

            setMainView(urlView === "library" ? "library" : "reader");
            await loadTopicWorkspace(matchedTopic.id, preferredPaper, {
              historyMode: "replace",
            });
            return;
          }
        }

        if (urlView === "library") {
          setMainView("library");
          recordNavigation(
            {
              kind: "library",
              topicId: "",
              paperId: "",
              title: "文献库",
              page: 1,
            },
            "replace",
          );
          return;
        }

        // Default landing: quiet Study HomeView
        setMainView("home");
        recordNavigation(
          {
            kind: "home",
            topicId: "",
            paperId: "",
            title: "书房主页",
            page: 1,
          },
          "replace",
        );
      } catch {
        setMainView("home");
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
  }, [authChecked, authStatus?.authenticated, loadTopicWorkspace, recordNavigation]);

  // Handle browser Back/Forward (and TopBar ← 返回 via history.back()) without pushing new entries
  useEffect(() => {
    const handlePopState = (event: PopStateEvent) => {
      const seq = ++navSeqRef.current;

      let targetKind: "home" | "paper" | "library" = "paper";
      let targetTopicId: string | null = null;
      let targetPaperId: string | null = null;
      let targetPage: number | undefined;
      let targetIdx: number | null = null;

      if (isBrowserNavState(event.state)) {
        targetKind =
          event.state.kind === "home"
            ? "home"
            : event.state.kind === "library"
              ? "library"
              : "paper";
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
        if (params.view === "library") {
          targetKind = "library";
        } else if (!targetTopicId || !targetPaperId) {
          targetKind = "home";
        }
      }

      if (targetKind === "home") {
        setMainView("home");
        const curStack = navStackRef.current;
        if (
          targetIdx !== null &&
          targetIdx >= 0 &&
          targetIdx < curStack.length &&
          curStack[targetIdx].kind === "home"
        ) {
          navIndexRef.current = targetIdx;
          setNavIndex(targetIdx);
        }
        void refreshHomeOverview();
        return;
      }

      if (targetKind === "library") {
        setMainView("library");
        const curStack = navStackRef.current;
        if (
          targetIdx !== null &&
          targetIdx >= 0 &&
          targetIdx < curStack.length &&
          curStack[targetIdx].kind === "library"
        ) {
          navIndexRef.current = targetIdx;
          setNavIndex(targetIdx);
        }
        return;
      }

      if (!targetTopicId || !targetPaperId) return;

      const restore = async () => {
        setMainView("reader");
        setDigestError(null);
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
            setHighlightTarget(null);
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
  }, [commitNavState, loadTopicWorkspace, refreshHomeOverview]);

  const handleGoHome = useCallback(() => {
    setMainView("home");
    recordNavigation(
      {
        kind: "home",
        topicId: "",
        paperId: "",
        title: "书房主页",
        page: 1,
      },
      "push",
    );
    void refreshHomeOverview();
  }, [recordNavigation, refreshHomeOverview]);

  const handleOpenLibraryFromHome = useCallback(() => {
    setMainView("library");
    recordNavigation(
      {
        kind: "library",
        topicId: currentTopicRef.current?.id ?? "",
        paperId: activePaperRef.current?.id ?? "",
        title: "文献库",
        page: Math.max(1, currentPageRef.current),
      },
      "push",
    );
  }, [recordNavigation]);

  const handleOpenPaperFromHome = useCallback(
    async (topicId: string, paper: Paper) => {
      setMainView("reader");
      await loadTopicWorkspace(topicId, paper, { historyMode: "push" });
    },
    [loadTopicWorkspace],
  );

  const handleOpenTopicFromHome = useCallback(
    async (topicId: string) => {
      setMainView("reader");
      await loadTopicWorkspace(topicId, null, { historyMode: "push" });
    },
    [loadTopicWorkspace],
  );

  const handleGoBack = useCallback(() => {
    const curEntry = navIndexRef.current >= 0 ? navStackRef.current[navIndexRef.current] : null;
    if (mainView === "library" && (!currentTopicRef.current || !activePaperRef.current)) {
      handleGoHome();
      return;
    }
    // If user opened Library/Tree directly without pushing a library entry, return straight to Reader
    if (mainView !== "reader" && curEntry?.kind !== "library") {
      setMainView("reader");
      return;
    }
    if (navIndexRef.current <= 0) {
      handleGoHome();
      return;
    }
    syncCurrentHistoryPage(Math.max(1, currentPageRef.current));
    window.history.back();
  }, [handleGoHome, mainView, syncCurrentHistoryPage]);

  const handleToggleLibrary = useCallback(() => {
    setMainView((prev) => (prev === "library" ? "reader" : "library"));
  }, []);

  const handleToggleTreeView = useCallback(() => {
    setMainView((prev) => {
      const next = prev === "tree" ? "reader" : "tree";
      if (next === "tree" && currentTopicRef.current) {
        void refreshTimeline(currentTopicRef.current.id);
      }
      return next;
    });
  }, [refreshTimeline]);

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
      setMainView("reader");
      await loadTopicWorkspace(result.topic.id, result.seed_paper, {
        historyMode: hadActivePaper || navIndexRef.current >= 0 ? "push" : "replace",
      });
      void refreshHomeOverview();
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
    setMainView("reader");
    setDigestError(null);
    setTranslateError(null);
    setAskError(null);
    setAskDraftQuote(null);
    setJumpRequest(null);
    setHighlightTarget(null);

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

  const handleOpenPaperFromLibrary = async (item: LibraryPaperItem) => {
    const topicId = currentTopicRef.current?.id;
    const curPaperId = activePaperRef.current?.id ?? item.id;
    if (topicId) {
      recordNavigation(
        {
          kind: "library",
          topicId,
          paperId: curPaperId,
          title: "文献库",
          page: Math.max(1, currentPageRef.current),
        },
        "push",
      );
    }

    setMainView("reader");

    const currentMatches = topicId && item.topic_ids.includes(topicId);
    const targetTopic = currentMatches
      ? currentTopicRef.current
      : topics.find((t) => item.topic_ids.includes(t.id)) ??
        currentTopicRef.current ??
        topics[0] ??
        null;

    if (targetTopic && targetTopic.id !== currentTopicRef.current?.id) {
      await loadTopicWorkspace(targetTopic.id, item, { historyMode: "push" });
      return;
    }
    if (targetTopic) {
      await handleOpenPaper(item);
      return;
    }
    // Fallback if somehow no topic is loaded yet
    handleGoHome();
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
        setHighlightTarget(null);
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
    setDigestsByPaper((prev) => ({ ...prev, [updated.id]: null }));
    showQuietToast("PDF 已获取，可基于全文重新生成精读");
  };

  const handleUploadPdf = async (file: File) => {
    if (!activePaper) return;
    const updated = await uploadPaperPdf(activePaper.id, file);
    setActivePaper(updated);
    setPaperStartPage(1);
    setCurrentPage(1);
    setDigestsByPaper((prev) => ({ ...prev, [updated.id]: null }));
    showQuietToast("PDF 已上传，可基于全文重新生成精读");
  };

  const handleGenerateDigest = async (refresh: boolean) => {
    if (!activePaper) return;
    const targetPaperId = activePaper.id;
    setDigestLoadingPaperId(targetPaperId);
    setDigestError(null);
    try {
      const nextDigest = await generatePaperDigest(targetPaperId, refresh);
      setDigestsByPaper((prev) => ({ ...prev, [targetPaperId]: nextDigest }));
      setDigestExpandedByPaper((prev) => ({ ...prev, [targetPaperId]: {} }));
    } catch (err) {
      if (activePaperRef.current?.id === targetPaperId) {
        setDigestError(err instanceof Error ? err.message : "生成文献精读失败");
      }
    } finally {
      setDigestLoadingPaperId((prev) => (prev === targetPaperId ? null : prev));
    }
  };

  const openSidebarForAction = useCallback(() => {
    if (mainView === "reader" && layoutMode === "compare") {
      setCompareSidebarOpen(true);
    } else {
      persistSidebarOpen(true);
    }
  }, [layoutMode, mainView]);

  const handleToggleCompare = useCallback(() => {
    setCompareSidebarOpen(false);
    setLayoutMode((prev) => (prev === "compare" ? "digest" : "compare"));
  }, []);

  const handleExpandFromDigest = async (req: DigestExpandRequest) => {
    if (!currentTopic || !activePaper) return;
    const targetPaperId = activePaper.id;
    setDigestExpandingKey(req.key);
    try {
      await createQuestionBranch(currentTopic.id, {
        text: req.question,
        anchor_paper_id: currentTopic.anchor_paper_id ?? activePaper.id,
        quote_snippet: req.quoteSnippet ?? null,
        direction: req.direction,
      });
      await Promise.all([
        refreshRecommendations(currentTopic.id),
        refreshTimeline(currentTopic.id),
      ]);
      setDigestExpandedByPaper((prev) => ({
        ...prev,
        [targetPaperId]: { ...(prev[targetPaperId] ?? {}), [req.key]: true },
      }));
      openSidebarForAction();
      setActiveTab("recommend");
      showQuietToast("已在推荐栏生成疑问拓展分支");
    } catch (err) {
      showQuietToast(err instanceof Error ? err.message : "拓展文献失败");
    } finally {
      setDigestExpandingKey((prev) => (prev === req.key ? null : prev));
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
    openSidebarForAction();
    setActiveTab("translate");
    void runTranslate({ text });
  };

  const handleAskSelection = (text: string) => {
    openSidebarForAction();
    setActiveTab("ask");
    setAskDraftQuote(text);
  };

  const handleExpandSelection = async (text: string) => {
    if (!currentTopic || !activePaper) return;
    openSidebarForAction();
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
      showQuietToast("已在推荐栏生成疑问拓展分支");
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
    const safePage = Math.max(1, page);
    setMainView("reader");
    setLayoutMode("compare");
    setCompareSidebarOpen(false);
    setPaperStartPage(safePage);
    setCurrentPage(safePage);
    setHighlightTarget((prev) => ({
      page: safePage,
      nonce: (prev?.nonce ?? 0) + 1,
    }));
  };

  const handleJumpToFigure = (
    page: number,
    bbox?: [number, number, number, number],
    pageWidth?: number,
    pageHeight?: number,
  ) => {
    const safePage = Math.max(1, page);
    setMainView("reader");
    setLayoutMode("compare");
    setCompareSidebarOpen(false);
    setPaperStartPage(safePage);
    setCurrentPage(safePage);
    setHighlightTarget((prev) => ({
      page: safePage,
      bbox,
      pageWidth,
      pageHeight,
      nonce: (prev?.nonce ?? 0) + 1,
    }));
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

  if (mainView === "library" && (!currentTopic || !activePaper)) {
    return (
      <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#FAF9F6]">
        <header className="h-12 shrink-0 bg-[#FAF9F6] border-b border-[#E6E2DA] px-5 flex items-center justify-between select-none z-20">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={handleGoHome}
              className="font-paper-serif text-[15px] tracking-wide text-[#1B1A18] hover:text-[#5C5852] transition-colors"
              title="返回书房主页"
            >
              PaperReader
            </button>
            <span className="h-3.5 w-px bg-[#E0DCD3]" aria-hidden="true" />
            <button
              type="button"
              onClick={handleGoHome}
              className="flex items-center gap-1 px-1.5 py-1 text-[12.5px] text-[#5C5852] hover:text-[#1B1A18] hover:bg-[#F2EFE8] rounded-md transition-colors"
            >
              <span aria-hidden="true">←</span>
              <span>书房主页</span>
            </button>
          </div>
          <div className="flex items-center gap-3 text-[12.5px] text-[#5C5852]">
            <button
              type="button"
              onClick={() => {
                setSettingsInitialFocus("llm");
                setSettingsOpen(true);
              }}
              className="px-2 py-1 rounded-md hover:text-[#1B1A18] hover:bg-[#F2EFE8] transition-colors"
            >
              设置
            </button>
          </div>
        </header>

        <main className="flex-1 min-h-0">
          <LibraryView
            topics={topics}
            activePaperId={null}
            favoriteOverrides={favoriteOverrides}
            onOpenPaper={(paper) => void handleOpenPaperFromLibrary(paper)}
            onToggleFavorite={(paper) => handleToggleFavorite(paper)}
            onBackToReader={handleGoHome}
          />
        </main>

        <SettingsModal
          open={settingsOpen}
          initialFocus={settingsInitialFocus}
          authStatus={authStatus}
          onAuthStatusChange={setAuthStatus}
          onLogout={handleLogout}
          onClose={() => setSettingsOpen(false)}
          onImportNewSeed={handleImportSeed}
          onWeightsUpdated={() => {
            void refreshHomeOverview();
          }}
        />

        {quietToast && (
          <div
            role="status"
            className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-md bg-[#1B1A18] text-[#FAF9F6] text-[12.5px] shadow-[0_6px_20px_rgba(27,26,24,0.16)]"
          >
            {quietToast}
          </div>
        )}
      </div>
    );
  }

  if (mainView === "home" || !currentTopic || !activePaper) {
    return (
      <>
        <HomeView
          home={homeOverview}
          loading={homeLoading}
          displayName={authStatus.display_name}
          isImportingSeed={isImportingSeed}
          seedError={seedError}
          onImportSeed={handleImportSeed}
          onOpenPaper={(topicId, paper) => void handleOpenPaperFromHome(topicId, paper)}
          onOpenTopic={(topicId) => void handleOpenTopicFromHome(topicId)}
          onOpenLibrary={handleOpenLibraryFromHome}
          onOpenSettings={() => {
            setSettingsInitialFocus("llm");
            setSettingsOpen(true);
          }}
          onRefreshHome={() => void refreshHomeOverview()}
        />

        <SettingsModal
          open={settingsOpen}
          initialFocus={settingsInitialFocus}
          allowSeedSection={topics.length > 0}
          authStatus={authStatus}
          onAuthStatusChange={setAuthStatus}
          onLogout={handleLogout}
          onClose={() => setSettingsOpen(false)}
          onImportNewSeed={handleImportSeed}
          onWeightsUpdated={() => {
            void refreshHomeOverview();
          }}
        />

        {quietToast && (
          <div
            role="status"
            className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-md bg-[#1B1A18] text-[#FAF9F6] text-[12.5px] shadow-[0_6px_20px_rgba(27,26,24,0.16)]"
          >
            {quietToast}
          </div>
        )}
      </>
    );
  }

  const currentStatus: ReadingStatus =
    readingStates[activePaper.id]?.status ?? "reading";
  const readingStatusMap: Record<string, ReadingStatus> = {};
  Object.entries(readingStates).forEach(([pid, st]) => {
    readingStatusMap[pid] = st.status;
  });

  const isAnchor = currentTopic.anchor_paper_id === activePaper.id;
  const currentEntry = navIndex >= 0 ? navStack[navIndex] ?? null : null;
  const previousEntry =
    mainView !== "reader" && currentEntry?.kind !== "library"
      ? { title: activePaper.title }
      : navIndex > 0
        ? navStack[navIndex - 1] ?? null
        : null;

  const isCompareMode = mainView === "reader" && layoutMode === "compare";
  const effectiveSidebarOpen = isCompareMode ? compareSidebarOpen : sidebarOpen;

  const sidebarProps = {
    activeTab,
    onSelectTab: (tab: SidebarTabId) => {
      setActiveTab(tab);
      if (tab === "timeline" && currentTopic) {
        void refreshTimeline(currentTopic.id);
      }
    },
    activePaper,
    currentPage,
    recommendations,
    recLoading,
    recError,
    readingStatusMap,
    busyPaperId,
    onOpenPaper: (paper: Paper, item?: RecommendationItem) =>
      void handleOpenPaper(paper, item),
    onSetAnchor: (paper: Paper) => void handleSetAnchor(paper),
    onToggleFavorite: (paper: Paper) => void handleToggleFavorite(paper),
    onFeedback: (item: RecommendationItem, action: FeedbackAction) =>
      void handleFeedback(item, action),
    onDismissQuestion: (qid: string) => void handleDismissQuestion(qid),
    onRefreshRecommendations: () => void refreshRecommendations(currentTopic.id),
    timeline,
    timelineLoading,
    timelineError,
    isTreeOpen: mainView === "tree",
    onToggleTreeView: handleToggleTreeView,
    onRefreshTimeline: () => void refreshTimeline(currentTopic.id),
    translations: translationsByPaper[activePaper.id] ?? [],
    translateLoading,
    translateError,
    onTranslateCurrentPage: () => void runTranslate({ page: currentPage }),
    onClearTranslations: () =>
      setTranslationsByPaper((prev) => ({ ...prev, [activePaper.id]: [] })),
    askTurns: askTurnsByPaper[activePaper.id] ?? [],
    askDraftQuote,
    askLoading,
    askExpandingId,
    askError,
    onClearAskQuote: () => setAskDraftQuote(null),
    onSubmitAsk: handleSubmitAsk,
    onJumpToPage: handleJumpToPage,
    onExpandFromTurn: handleExpandFromTurn,
    onOpenSettings: () => {
      setSettingsInitialFocus("llm");
      setSettingsOpen(true);
    },
  };

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-[#FAF9F6]">
      <TopBar
        topics={topics}
        currentTopic={currentTopic}
        activePaper={activePaper}
        previousPaper={previousEntry ? { title: previousEntry.title } : null}
        isAnchor={isAnchor}
        isLibraryOpen={mainView === "library"}
        showCompareToggle={mainView === "reader"}
        layoutMode={layoutMode}
        readingStatus={currentStatus}
        displayName={authStatus.display_name}
        isUpdatingStatus={isUpdatingStatus}
        isSwitchingAnchor={isSwitchingAnchor}
        sidebarOpen={effectiveSidebarOpen}
        onGoHome={handleGoHome}
        onGoBack={handleGoBack}
        onSelectTopic={(topicId) => {
          setMainView("reader");
          void loadTopicWorkspace(topicId, null, { historyMode: "push" });
        }}
        onOpenNewSeed={() => {
          setSettingsInitialFocus("seed");
          setSettingsOpen(true);
        }}
        onToggleCompare={handleToggleCompare}
        onToggleLibrary={handleToggleLibrary}
        onToggleFavorite={(paper) => void handleToggleFavorite(paper)}
        onChangeStatus={(status) => void handleChangeStatus(status)}
        onSetAnchor={() => void handleSetAnchor(activePaper)}
        onOpenSettings={() => {
          setSettingsInitialFocus("llm");
          setSettingsOpen(true);
        }}
        onToggleSidebar={() => {
          if (isCompareMode) {
            setCompareSidebarOpen((v) => !v);
          } else {
            persistSidebarOpen(!sidebarOpen);
          }
        }}
      />

      <div className="relative flex-1 min-h-0 flex overflow-hidden">
        {/* Primary canvas: Dual-mode Digest/Compare Reader | Quiet Library | Bidirectional Literature Tree */}
        <main className="flex-1 min-w-0 h-full min-h-0">
          {mainView === "library" ? (
            <LibraryView
              topics={topics}
              activePaperId={activePaper.id}
              favoriteOverrides={favoriteOverrides}
              onOpenPaper={(paper) => void handleOpenPaperFromLibrary(paper)}
              onToggleFavorite={(paper) => handleToggleFavorite(paper)}
              onBackToReader={() => setMainView("reader")}
            />
          ) : mainView === "tree" ? (
            <LiteratureTreeView
              timeline={timeline}
              topicId={currentTopic.id}
              activePaperId={activePaper.id}
              favoriteOverrides={favoriteOverrides}
              onOpenPaper={(paper) => void handleOpenPaper(paper)}
              onSetAnchor={(paper) => void handleSetAnchor(paper)}
              onToggleFavorite={(paper) => void handleToggleFavorite(paper)}
              onBackToReader={() => setMainView("reader")}
            />
          ) : (
            <div className="flex h-full min-h-0 w-full overflow-hidden">
              {/* Left original source pane: collapsed (0%) in digest mode, 45% in compare mode */}
              <div
                aria-hidden={!isCompareMode}
                className={`h-full min-h-0 shrink-0 overflow-hidden transition-[width,opacity] duration-300 ease-out ${
                  isCompareMode
                    ? "w-[45%] opacity-100 border-r border-[#E6E2DA]"
                    : "w-0 opacity-0 border-r-0 pointer-events-none"
                }`}
              >
                {isCompareMode &&
                  (activePaper.has_pdf ? (
                    <PdfReader
                      paperId={activePaper.id}
                      pdfUrl={getPaperPdfUrl(activePaper.id)}
                      initialPage={paperStartPage}
                      jumpRequest={jumpRequest}
                      highlightTarget={highlightTarget}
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
                  ))}
              </div>

              {/* Main / right editorial digest pane (~68% in digest mode with sidebar, 55% in compare mode) */}
              <div className="flex-1 min-w-0 h-full min-h-0">
                <DigestView
                  paper={activePaper}
                  digest={digestsByPaper[activePaper.id] ?? null}
                  checkingCache={digestCheckingPaperId === activePaper.id}
                  loading={digestLoadingPaperId === activePaper.id}
                  errorMessage={digestError}
                  layoutMode={layoutMode}
                  readingStatus={currentStatus}
                  expandingKey={digestExpandingKey}
                  expandedKeys={digestExpandedByPaper[activePaper.id] ?? {}}
                  onGenerate={(refresh) => void handleGenerateDigest(refresh)}
                  onJumpToPage={handleJumpToPage}
                  onJumpToFigure={handleJumpToFigure}
                  onToggleCompare={handleToggleCompare}
                  onFetchArxivPdf={handleFetchArxivPdf}
                  onUploadPdf={handleUploadPdf}
                  onExpandItem={handleExpandFromDigest}
                  onMarkStatus={(status) => void handleChangeStatus(status)}
                  onAskSelection={handleAskSelection}
                  onExpandSelection={(text) => void handleExpandSelection(text)}
                  onOpenSettings={() => {
                    setSettingsInitialFocus("llm");
                    setSettingsOpen(true);
                  }}
                />
              </div>
            </div>
          )}
        </main>

        {/* Quiet docked sidebar in default digest/tree view (~32% width) */}
        {!isCompareMode && sidebarOpen && mainView !== "library" && (
          <Sidebar {...sidebarProps} />
        )}

        {/* Lightweight overlay drawer sidebar when manually invoked in compare mode */}
        {isCompareMode && compareSidebarOpen && (
          <div className="absolute top-0 right-0 bottom-0 z-30 flex">
            <Sidebar
              {...sidebarProps}
              overlay
              onCloseOverlay={() => setCompareSidebarOpen(false)}
            />
          </div>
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

      {quietToast && (
        <div
          role="status"
          className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-md bg-[#1B1A18] text-[#FAF9F6] text-[12.5px] shadow-[0_6px_20px_rgba(27,26,24,0.16)]"
        >
          {quietToast}
        </div>
      )}
    </div>
  );
}

export default App;
