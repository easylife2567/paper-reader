export type ReadingStatus =
  | "to_read"
  | "reading"
  | "skimmed"
  | "mastered"
  | "deferred";

export type RecommendationDirection =
  | "backward"
  | "forward"
  | "question_branch";

export type RecommendationTier = "primary" | "secondary";

export type QuestionDirection = "backward" | "forward" | "both";
export type QuestionStatus = "open" | "answered" | "dismissed";

export type FeedbackAction =
  | "click"
  | "to_read"
  | "accept"
  | "skip"
  | "dismiss"
  | "too_hard"
  | "already_read";

export type SidebarTabId =
  | "timeline"
  | "ask"
  | "translate";

export type LayoutMode = "digest" | "compare";

export interface TopicSummary {
  id: string;
  name: string;
  goal: string | null;
  anchor_paper_id: string | null;
  created_at: string;
}

export interface Paper {
  id: string;
  title: string;
  title_zh?: string | null;
  authors: string[];
  year: number | null;
  venue: string | null;
  venue_tier: number;
  abstract: string | null;
  arxiv_id: string | null;
  doi: string | null;
  openalex_id: string | null;
  pdf_path: string | null;
  has_pdf: boolean;
  citation_count: number;
  role_tag: string | null;
  is_seed: boolean;
  is_favorite: boolean;
  favorited_at: string | null;
  created_at: string;
}

export type LibraryFilter =
  | "favorites"
  | "all"
  | "reading"
  | "to_read"
  | "mastered"
  | "skimmed"
  | "deferred";

export interface LibraryPaperItem extends Paper {
  reading_state: ReadingState | null;
  has_summary: boolean;
  topic_ids: string[];
}

export interface LibraryCounts {
  favorites: number;
  all: number;
  reading: number;
  to_read: number;
  mastered: number;
  skimmed: number;
  deferred: number;
}

export interface LibraryResponse {
  filter: LibraryFilter;
  topic_id: string | null;
  q: string | null;
  counts: LibraryCounts;
  items: LibraryPaperItem[];
}

export interface PaperNeighborNode {
  paper: Paper;
  direction: "backward" | "forward";
  relation_type: string;
  relation_label: string;
  reason: string;
  reading_state: ReadingState | null;
  reading_status: ReadingStatus | null;
  is_favorite: boolean;
}

export interface PaperNeighborsResponse {
  paper_id: string;
  paper: Paper;
  topic_id: string | null;
  backward: PaperNeighborNode[];
  forward: PaperNeighborNode[];
  total_backward: number;
  total_forward: number;
}

export interface ReadingState {
  topic_id: string;
  paper_id: string;
  status: ReadingStatus;
  mastery: number | null;
  useful: boolean | null;
  last_page: number;
  notes: string | null;
  updated_at: string;
}

export interface TopicPaper extends Paper {
  relation_type: string | null;
  reason: string | null;
  reading_state: ReadingState | null;
}

export interface CitationStats {
  backward_count: number;
  forward_count: number;
  total_papers: number;
}

export interface TopicDetail {
  topic: TopicSummary;
  anchor_paper: Paper | null;
  citation_stats: CitationStats;
  papers: TopicPaper[];
}

export interface SeedImportResult {
  topic: TopicSummary;
  seed_paper: Paper;
  citation_stats: CitationStats;
  backward_papers: Paper[];
  forward_papers: Paper[];
  used_cache: boolean;
  warnings: string[];
}

export interface ResearchQuestion {
  id: string;
  topic_id: string;
  anchor_paper_id: string;
  text: string;
  quote_snippet: string | null;
  direction: QuestionDirection | null;
  status: QuestionStatus;
  created_at: string;
}

export interface RecommendationItem {
  paper: Paper;
  direction: RecommendationDirection;
  score: number;
  score_breakdown: Record<string, unknown>;
  reason: string;
  recommendation_tier?: RecommendationTier;
  tier_reason?: string | null;
  log_id: string | null;
  question_id: string | null;
  is_arxiv_frontier: boolean;
  frontier_protected: boolean;
  co_citation_count: number;
}

export interface QuestionBranch {
  question: ResearchQuestion;
  recommendations: RecommendationItem[];
  warnings: string[];
}

export interface TopicRecommendations {
  topic_id: string;
  anchor_paper_id: string | null;
  anchor_paper: Paper | null;
  backward: RecommendationItem[];
  forward: RecommendationItem[];
  question_branches: QuestionBranch[];
  warnings: string[];
}

export interface RecommendationFeedbackResponse {
  reading_state: ReadingState | null;
  is_negative: boolean;
  recommendations: TopicRecommendations | null;
}

export interface AnchorSwitchResponse {
  topic: TopicSummary;
  anchor_paper: Paper;
  fetched_citations: boolean;
  citation_stats: CitationStats;
  recommendations: TopicRecommendations;
  warnings: string[];
}

export interface TimelineNode {
  paper: Paper;
  title_zh?: string | null;
  reading_state: ReadingState | null;
  relation_type: string;
  score: number | null;
  reason: string | null;
  recommendation_tier?: RecommendationTier;
  tier_reason?: string | null;
  co_citation_count: number;
  is_arxiv_frontier: boolean;
  frontier_protected: boolean;
}

export interface TimelineQuestionBranch {
  question: ResearchQuestion;
  nodes: TimelineNode[];
}

export interface TopicTimeline {
  topic: TopicSummary;
  anchor: TimelineNode | null;
  backward: TimelineNode[];
  forward: TimelineNode[];
  question_branches: TimelineQuestionBranch[];
  status_counts: Record<string, number>;
  citation_stats: CitationStats;
}

export interface LLMSettings {
  base_url: string;
  model: string;
  has_api_key: boolean;
  api_key_hint: string | null;
}

export interface RecommenderWeights {
  topic_relevance: number;
  role_match: number;
  citation_strength: number;
  venue_weight: number;
  time_fit: number;
}

export interface RecommenderSettings {
  weights: RecommenderWeights;
  frontier_window_months: number;
  enable_arxiv_frontier_slot: boolean;
  default_limit: number;
  question_branch_limit: number;
}

export interface PaperSummaryCard {
  paper_id: string;
  problem: string;
  method: string;
  contributions: string[];
  limitations: string[];
  prerequisites: string[];
  cached: boolean;
  updated_at: string;
}

export interface PaperSummaryCacheResponse {
  cached: boolean;
  summary: PaperSummaryCard | null;
}

export type DigestSource = "full_text" | "abstract_only";
export type DigestFigureSection = "problem" | "method" | "results";

export interface PaperFigure {
  id: string;
  label: string;
  page: number;
  bbox: number[];
  page_width: number;
  page_height: number;
  caption: string;
  filename: string;
  width: number;
  height: number;
  url: string;
}

export interface PaperFiguresResponse {
  paper_id: string;
  figures: PaperFigure[];
}

export interface PdfHighlightTarget {
  page: number;
  bbox?: [number, number, number, number];
  pageWidth?: number;
  pageHeight?: number;
  nonce: number;
}

export interface DigestTextBlock {
  text: string;
  pages: number[];
}

export interface DigestInnovation {
  title: string;
  detail: string;
  vs_prior: string;
  pages: number[];
}

export interface DigestMethodStep {
  title: string;
  detail: string;
  pages: number[];
}

export interface DigestExperimentDesign {
  datasets: string;
  baselines: string;
  metrics: string;
  setup: string;
  ablation_note: string;
  pages: number[];
}

export interface DigestKeyResult {
  finding: string;
  evidence: string;
  pages: number[];
}

export interface DigestLimitation {
  point: string;
  pages: number[];
}

export interface DigestTakeaways {
  text: string;
  next_focus: string;
}

export interface DigestFigure {
  id: string;
  label: string;
  page: number;
  section: DigestFigureSection;
  explanation: string;
  focus: string;
  url: string;
  bbox: number[];
  page_width: number;
  page_height: number;
  caption: string;
}

export interface DigestPrerequisite {
  concept: string;
  why: string;
  pages: number[];
}

export interface DigestFollowUpQuestion {
  question: string;
  direction: QuestionDirection;
}

export interface PaperDigest {
  paper_id: string;
  source: DigestSource;
  one_liner: string;
  problem: DigestTextBlock;
  innovations?: DigestInnovation[];
  intuition: DigestTextBlock;
  method_steps: DigestMethodStep[];
  experiment_design?: DigestExperimentDesign | null;
  key_results: DigestKeyResult[];
  limitations: DigestLimitation[];
  takeaways?: DigestTakeaways | null;
  figures?: DigestFigure[];
  prerequisites: DigestPrerequisite[];
  follow_up_questions: DigestFollowUpQuestion[];
  generated_at: string;
  cached: boolean;
}

export interface PaperDigestCacheResponse {
  cached: boolean;
  digest: PaperDigest | null;
}

export interface PaperTranslation {
  paper_id: string;
  source_text: string;
  translation: string;
  page: number | null;
}

export type BilingualExportMode = "side_by_side" | "translated_only";
export type BilingualExportState =
  | "idle"
  | "queued"
  | "running"
  | "completed"
  | "failed";

export interface BilingualExportStatus {
  job_id: string | null;
  status: BilingualExportState;
  progress: number;
  current_page: number;
  total_pages: number;
  mode: BilingualExportMode;
  cached: boolean;
  error: string | null;
  warning?: string | null;
  download_url: string | null;
  updated_at: string | null;
}

export interface PaperAskCitation {
  page: number;
  snippet: string;
}

export interface PaperAskResponse {
  paper_id: string;
  question: string;
  answer: string;
  citations: PaperAskCitation[];
}

export interface AuthStatus {
  initialized: boolean;
  authenticated: boolean;
  passcode_enabled: boolean;
  display_name: string | null;
  email: string | null;
}

export type TreeNodeRole =
  | "current_anchor"
  | "history_anchor"
  | "candidate"
  | "question_leaf";

export type TreeNodeStatus = "active" | "hidden";
export type TreeNodeDirection = "seed" | "backward" | "forward" | "question";
export type TreeExpandDirection = "backward" | "forward" | "both";
export type TreeNodeAction = "set_anchor" | "hide" | "restore";

export interface TopicTreeNode {
  topic_id: string;
  paper_id: string;
  paper: Paper;
  title_zh?: string | null;
  node_role: TreeNodeRole;
  status: TreeNodeStatus;
  discovered_from_paper_id: string | null;
  direction: TreeNodeDirection | null;
  question_id: string | null;
  reason: string | null;
  recommendation_tier?: RecommendationTier;
  tier_reason?: string | null;
  root_reached: boolean;
  frontier_reached: boolean;
  expanded_backward: boolean;
  expanded_forward: boolean;
  reading_state: ReadingState | null;
  reading_status: ReadingStatus | null;
  is_favorite: boolean;
  has_pdf: boolean;
  has_digest: boolean;
  created_at: string;
  updated_at: string;
}

export interface TopicTreeEdge {
  topic_id: string;
  source_paper_id: string;
  target_paper_id: string;
  relation_type: string;
  reason: string | null;
  question_id: string | null;
  created_at: string;
}

export interface TopicTreeStats {
  history_anchor_count: number;
  total_nodes: number;
  mastered_count: number;
  candidate_count: number;
  question_count: number;
}

export interface TopicTree {
  topic: TopicSummary;
  current_anchor_id: string | null;
  nodes: TopicTreeNode[];
  edges: TopicTreeEdge[];
  questions: ResearchQuestion[];
  hidden_count: number;
  stats: TopicTreeStats;
}

export interface TreeExpandResponse {
  topic_id: string;
  paper_id: string;
  direction: TreeExpandDirection;
  added_node_ids: string[];
  added_edges_count: number;
  root_reached: boolean;
  frontier_reached: boolean;
  warnings: string[];
  tree: TopicTree;
}

export interface TreeNodeActionResponse {
  topic_id: string;
  paper_id: string;
  action: TreeNodeAction;
  refilled_paper_ids: string[];
  warnings: string[];
  tree: TopicTree;
}

export interface TreeTranslateTitlesResponse {
  translations: Record<string, string>;
  translated_count: number;
  skipped_reason?: string | null;
}

export interface HomeContinuePaper {
  paper: Paper;
  topic_id: string;
  topic_name: string;
  reading_status: ReadingStatus | null;
  last_page: number;
  updated_at: string | null;
  has_digest: boolean;
  one_liner: string | null;
}

export interface HomeSuggestionItem {
  paper: Paper;
  topic_id: string;
  topic_name: string;
  direction: string;
  node_role: TreeNodeRole;
  reason: string;
  recommendation_tier?: RecommendationTier;
  tier_reason?: string | null;
  year: number | null;
  venue: string | null;
  is_favorite: boolean;
  reading_status: ReadingStatus | null;
  has_digest: boolean;
}

export interface HomeTopicItem {
  id: string;
  name: string;
  goal: string | null;
  anchor_paper_id: string | null;
  created_at: string;
  tree_node_count: number;
  mastered_count: number;
  to_read_count: number;
  open_question_count: number;
  candidate_count: number;
}

export interface HomeLibraryCounts {
  favorites: number;
  all: number;
}

export interface HomeOverview {
  continue_reading: HomeContinuePaper | null;
  recent_papers: HomeContinuePaper[];
  next_suggestions: HomeSuggestionItem[];
  topics: HomeTopicItem[];
  library_counts: HomeLibraryCounts;
}
