export type ReadingStatus =
  | "to_read"
  | "reading"
  | "skimmed"
  | "mastered"
  | "deferred";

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
  created_at: string;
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
