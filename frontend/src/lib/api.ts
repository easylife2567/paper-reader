import type {
  AnchorSwitchResponse,
  AuthStatus,
  BilingualExportMode,
  BilingualExportStatus,
  FeedbackAction,
  HomeOverview,
  LLMSettings,
  LibraryFilter,
  LibraryResponse,
  Paper,
  PaperAskResponse,
  PaperDigest,
  PaperDigestCacheResponse,
  PaperFiguresResponse,
  PaperNeighborsResponse,
  PaperSummaryCacheResponse,
  PaperSummaryCard,
  PaperTranslation,
  QuestionBranch,
  QuestionDirection,
  QuestionStatus,
  ReadingState,
  ReadingStatus,
  RecommendationDirection,
  RecommendationFeedbackResponse,
  RecommenderSettings,
  RecommenderWeights,
  SeedImportResult,
  TopicDetail,
  TopicRecommendations,
  TopicSummary,
  TopicTimeline,
  TopicTree,
  TreeExpandDirection,
  TreeExpandResponse,
  TreeNodeAction,
  TreeNodeActionResponse,
  TreeTranslateTitlesResponse,
} from "../types/api";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseErrorMessage(resp: Response): Promise<string> {
  try {
    const data = (await resp.json()) as { detail?: string };
    if (data?.detail) {
      return data.detail;
    }
  } catch {
    // ignore JSON parse failure
  }
  return `请求失败 (${resp.status})`;
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(input, {
    credentials: "include",
    ...init,
  });
  if (!resp.ok) {
    if (resp.status === 401 && !input.startsWith("/api/auth/")) {
      unauthorizedHandler?.();
    }
    throw new ApiError(await parseErrorMessage(resp), resp.status);
  }
  return (await resp.json()) as T;
}

export async function getAuthStatus(): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/status");
}

export async function setupAuth(payload: {
  display_name: string;
  email?: string | null;
  passcode?: string | null;
}): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/setup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function loginAuth(payload?: {
  passcode?: string | null;
  display_name?: string | null;
  email?: string | null;
}): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload ?? {}),
  });
}

export async function logoutAuth(): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/logout", {
    method: "POST",
  });
}

export async function updateAuthProfile(payload: {
  display_name?: string;
  email?: string | null;
  passcode?: string | null;
  disable_passcode?: boolean;
  current_passcode?: string | null;
}): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function listTopics(): Promise<TopicSummary[]> {
  return requestJson<TopicSummary[]>("/api/topics");
}

export async function createTopic(name: string, goal?: string): Promise<TopicSummary> {
  return requestJson<TopicSummary>("/api/topics", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, goal: goal?.trim() || null }),
  });
}

export async function getTopicDetail(topicId: string): Promise<TopicDetail> {
  return requestJson<TopicDetail>(`/api/topics/${encodeURIComponent(topicId)}`);
}

export async function getPaper(paperId: string): Promise<Paper> {
  return requestJson<Paper>(`/api/papers/${encodeURIComponent(paperId)}`);
}

export async function setPaperFavorite(
  paperId: string,
  isFavorite: boolean,
): Promise<Paper> {
  return requestJson<Paper>(
    `/api/papers/${encodeURIComponent(paperId)}/favorite`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_favorite: isFavorite }),
    },
  );
}

export async function getLibrary(params?: {
  filter?: LibraryFilter;
  topicId?: string | null;
  q?: string;
}): Promise<LibraryResponse> {
  const qs = new URLSearchParams();
  if (params?.filter) qs.set("filter", params.filter);
  if (params?.topicId) qs.set("topic_id", params.topicId);
  if (params?.q && params.q.trim()) qs.set("q", params.q.trim());
  const suffix = qs.toString();
  return requestJson<LibraryResponse>(`/api/library${suffix ? `?${suffix}` : ""}`);
}

export async function getPaperNeighbors(
  paperId: string,
  params?: { limit?: number; topicId?: string | null },
): Promise<PaperNeighborsResponse> {
  const qs = new URLSearchParams();
  if (params?.limit) qs.set("limit", String(params.limit));
  if (params?.topicId) qs.set("topic_id", params.topicId);
  const suffix = qs.toString();
  return requestJson<PaperNeighborsResponse>(
    `/api/papers/${encodeURIComponent(paperId)}/neighbors${suffix ? `?${suffix}` : ""}`,
  );
}

export function getPaperPdfUrl(paperId: string): string {
  return `/api/papers/${encodeURIComponent(paperId)}/pdf`;
}

export async function importSeed(params: {
  topicId: string;
  file?: File | null;
  identifier?: string;
  goal?: string;
}): Promise<SeedImportResult> {
  const { topicId, file, identifier, goal } = params;
  const endpoint = `/api/topics/${encodeURIComponent(topicId)}/seed`;

  if (file) {
    const formData = new FormData();
    formData.append("file", file);
    if (identifier?.trim()) {
      formData.append("identifier", identifier.trim());
    }
    if (goal?.trim()) {
      formData.append("goal", goal.trim());
    }
    return requestJson<SeedImportResult>(endpoint, {
      method: "POST",
      body: formData,
    });
  }

  return requestJson<SeedImportResult>(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      identifier: identifier?.trim() || null,
      goal: goal?.trim() || null,
    }),
  });
}

export async function updateReadingState(
  topicId: string,
  paperId: string,
  patch: Partial<{
    status: ReadingStatus;
    mastery: number;
    useful: boolean;
    last_page: number;
    notes: string;
  }>,
): Promise<ReadingState> {
  return requestJson<ReadingState>(
    `/api/topics/${encodeURIComponent(topicId)}/papers/${encodeURIComponent(paperId)}/state`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
  );
}

export async function getTopicRecommendations(
  topicId: string,
  opts?: { limit?: number; questionLimit?: number; enrichFrontier?: boolean },
): Promise<TopicRecommendations> {
  const params = new URLSearchParams();
  if (opts?.limit) params.set("limit", String(opts.limit));
  if (opts?.questionLimit) params.set("question_limit", String(opts.questionLimit));
  if (opts?.enrichFrontier !== undefined) {
    params.set("enrich_frontier", String(opts.enrichFrontier));
  }
  params.set("include_logs", "false");
  const qs = params.toString();
  return requestJson<TopicRecommendations>(
    `/api/topics/${encodeURIComponent(topicId)}/recommendations${qs ? `?${qs}` : ""}`,
  );
}

export async function submitRecommendationFeedback(
  topicId: string,
  payload: {
    candidate_paper_id: string;
    direction: RecommendationDirection;
    action: FeedbackAction;
    question_id?: string | null;
    log_id?: string | null;
    limit?: number;
    question_limit?: number;
  },
): Promise<RecommendationFeedbackResponse> {
  return requestJson<RecommendationFeedbackResponse>(
    `/api/topics/${encodeURIComponent(topicId)}/recommendations/feedback`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function switchTopicAnchor(
  topicId: string,
  paperId: string,
): Promise<AnchorSwitchResponse> {
  return requestJson<AnchorSwitchResponse>(
    `/api/topics/${encodeURIComponent(topicId)}/anchor`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paper_id: paperId, fetch_citations: true }),
    },
  );
}

export async function getTopicTimeline(topicId: string): Promise<TopicTimeline> {
  return requestJson<TopicTimeline>(
    `/api/topics/${encodeURIComponent(topicId)}/timeline`,
  );
}

export async function createQuestionBranch(
  topicId: string,
  payload: {
    text: string;
    anchor_paper_id?: string | null;
    quote_snippet?: string | null;
    direction?: QuestionDirection;
  },
): Promise<QuestionBranch> {
  return requestJson<QuestionBranch>(
    `/api/topics/${encodeURIComponent(topicId)}/questions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function updateQuestionBranch(
  topicId: string,
  questionId: string,
  payload: {
    status?: QuestionStatus;
    text?: string;
    direction?: QuestionDirection;
  },
): Promise<QuestionBranch> {
  return requestJson<QuestionBranch>(
    `/api/topics/${encodeURIComponent(topicId)}/questions/${encodeURIComponent(questionId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function fetchPaperPdfFromArxiv(paperId: string): Promise<Paper> {
  return requestJson<Paper>(
    `/api/papers/${encodeURIComponent(paperId)}/fetch-pdf`,
    { method: "POST" },
  );
}

export async function uploadPaperPdf(paperId: string, file: File): Promise<Paper> {
  const formData = new FormData();
  formData.append("file", file);
  return requestJson<Paper>(`/api/papers/${encodeURIComponent(paperId)}/pdf`, {
    method: "POST",
    body: formData,
  });
}

export async function getCachedPaperSummary(
  paperId: string,
): Promise<PaperSummaryCacheResponse> {
  return requestJson<PaperSummaryCacheResponse>(
    `/api/papers/${encodeURIComponent(paperId)}/summary`,
  );
}

export async function generatePaperSummary(
  paperId: string,
  refresh = false,
): Promise<PaperSummaryCard> {
  return requestJson<PaperSummaryCard>(
    `/api/papers/${encodeURIComponent(paperId)}/summary`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh }),
    },
  );
}

export async function getPaperFigures(
  paperId: string,
): Promise<PaperFiguresResponse> {
  return requestJson<PaperFiguresResponse>(
    `/api/papers/${encodeURIComponent(paperId)}/figures`,
  );
}

export function getPaperFigureUrl(paperId: string, figureId: string): string {
  return `/api/papers/${encodeURIComponent(paperId)}/figures/${encodeURIComponent(figureId)}`;
}

export async function getCachedPaperDigest(
  paperId: string,
): Promise<PaperDigestCacheResponse> {
  return requestJson<PaperDigestCacheResponse>(
    `/api/papers/${encodeURIComponent(paperId)}/digest`,
  );
}

export async function generatePaperDigest(
  paperId: string,
  refresh = false,
): Promise<PaperDigest> {
  return requestJson<PaperDigest>(
    `/api/papers/${encodeURIComponent(paperId)}/digest`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh }),
    },
  );
}

export async function translatePaper(
  paperId: string,
  payload: { text?: string; page?: number },
): Promise<PaperTranslation> {
  return requestJson<PaperTranslation>(
    `/api/papers/${encodeURIComponent(paperId)}/translate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function startBilingualExport(
  paperId: string,
  payload?: {
    mode?: BilingualExportMode;
    refresh?: boolean;
    max_pages?: number;
  },
): Promise<BilingualExportStatus> {
  return requestJson<BilingualExportStatus>(
    `/api/papers/${encodeURIComponent(paperId)}/export-bilingual`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: payload?.mode ?? "side_by_side",
        refresh: payload?.refresh ?? false,
        ...(payload?.max_pages !== undefined ? { max_pages: payload.max_pages } : {}),
      }),
    },
  );
}

export async function getBilingualExportStatus(
  paperId: string,
  mode: BilingualExportMode = "side_by_side",
): Promise<BilingualExportStatus> {
  const qs = new URLSearchParams({ mode });
  return requestJson<BilingualExportStatus>(
    `/api/papers/${encodeURIComponent(paperId)}/export-bilingual/status?${qs.toString()}`,
  );
}

export function getBilingualExportDownloadUrl(
  paperId: string,
  mode: BilingualExportMode = "side_by_side",
): string {
  const qs = new URLSearchParams({ mode });
  return `/api/papers/${encodeURIComponent(paperId)}/export-bilingual/download?${qs.toString()}`;
}

export async function downloadBilingualExportPdf(
  paperId: string,
  mode: BilingualExportMode = "side_by_side",
  customUrl?: string | null,
): Promise<void> {
  const url = customUrl || getBilingualExportDownloadUrl(paperId, mode);
  const resp = await fetch(url, { credentials: "include" });
  if (!resp.ok) {
    if (resp.status === 401) {
      unauthorizedHandler?.();
    }
    throw new ApiError(await parseErrorMessage(resp), resp.status);
  }

  const disposition = resp.headers.get("content-disposition") || "";
  let filename = `${paperId}_${mode === "side_by_side" ? "bilingual" : "translated"}.pdf`;
  const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  const plainMatch = disposition.match(/filename="?([^";]+)"?/i);
  if (utf8Match?.[1]) {
    try {
      filename = decodeURIComponent(utf8Match[1]);
    } catch {
      // keep fallback filename
    }
  } else if (plainMatch?.[1]) {
    filename = plainMatch[1];
  }

  const blob = await resp.blob();
  const objectUrl = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

export async function askPaper(
  paperId: string,
  payload: { question: string; quote_snippet?: string | null },
): Promise<PaperAskResponse> {
  return requestJson<PaperAskResponse>(
    `/api/papers/${encodeURIComponent(paperId)}/ask`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function getLLMSettings(): Promise<LLMSettings> {
  return requestJson<LLMSettings>("/api/settings/llm");
}

export async function updateLLMSettings(payload: {
  base_url?: string;
  model?: string;
  api_key?: string;
  clear_api_key?: boolean;
}): Promise<LLMSettings> {
  return requestJson<LLMSettings>("/api/settings/llm", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function getRecommenderSettings(): Promise<RecommenderSettings> {
  return requestJson<RecommenderSettings>("/api/settings/recommender");
}

export async function updateRecommenderSettings(
  weights: Partial<RecommenderWeights>,
): Promise<RecommenderSettings> {
  return requestJson<RecommenderSettings>("/api/settings/recommender", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ weights }),
  });
}

export async function getHomeOverview(): Promise<HomeOverview> {
  return requestJson<HomeOverview>("/api/home");
}

export async function getTopicTree(
  topicId: string,
  includeHidden = false,
): Promise<TopicTree> {
  const qs = includeHidden ? "?include_hidden=true" : "";
  return requestJson<TopicTree>(
    `/api/topics/${encodeURIComponent(topicId)}/tree${qs}`,
  );
}

export async function expandTopicTreeNode(
  topicId: string,
  payload: {
    paper_id: string;
    direction?: TreeExpandDirection;
    limit?: number;
  },
): Promise<TreeExpandResponse> {
  return requestJson<TreeExpandResponse>(
    `/api/topics/${encodeURIComponent(topicId)}/tree/expand`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        paper_id: payload.paper_id,
        direction: payload.direction ?? "both",
        limit: payload.limit ?? 3,
      }),
    },
  );
}

export async function applyTopicTreeNodeAction(
  topicId: string,
  payload: {
    paper_id: string;
    action: TreeNodeAction;
    refill?: boolean;
  },
): Promise<TreeNodeActionResponse> {
  return requestJson<TreeNodeActionResponse>(
    `/api/topics/${encodeURIComponent(topicId)}/tree/node-action`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        paper_id: payload.paper_id,
        action: payload.action,
        refill: payload.refill ?? true,
      }),
    },
  );
}

export async function translateTopicTreeTitles(
  topicId: string,
  paperIds?: string[],
): Promise<TreeTranslateTitlesResponse> {
  return requestJson<TreeTranslateTitlesResponse>(
    `/api/topics/${encodeURIComponent(topicId)}/tree/translate-titles`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        paperIds && paperIds.length > 0 ? { paper_ids: paperIds } : {},
      ),
    },
  );
}
