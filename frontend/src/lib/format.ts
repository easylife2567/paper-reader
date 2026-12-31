import type {
  Paper,
  QuestionDirection,
  QuestionStatus,
  ReadingStatus,
  RecommendationTier,
  TreeNodeRole,
} from "../types/api";

export const READING_STATUS_OPTIONS: Array<{
  value: ReadingStatus;
  label: string;
}> = [
  { value: "to_read", label: "想读" },
  { value: "reading", label: "在读" },
  { value: "skimmed", label: "略读" },
  { value: "mastered", label: "精读" },
  { value: "deferred", label: "暂难" },
];

const READING_STATUS_LABEL_MAP: Record<string, string> = {
  to_read: "想读",
  reading: "在读",
  skimmed: "略读",
  mastered: "精读",
  deferred: "暂难",
};

const RELATION_TYPE_LABEL_MAP: Record<string, string> = {
  anchor: "当前锚点",
  seed: "种子论文",
  backward: "历史前置",
  backward_prereq: "前置基础",
  forward: "前沿演进",
  forward_advance: "后续演进",
  survey: "领域综述",
  co_citation: "共同引用",
  question_branch: "疑问拓展",
};

const QUESTION_DIRECTION_LABEL_MAP: Record<string, string> = {
  backward: "回溯起源",
  forward: "追踪进展",
  both: "双向拓展",
};

const QUESTION_STATUS_LABEL_MAP: Record<string, string> = {
  open: "探索中",
  answered: "已解决",
  dismissed: "已关闭",
};

const TREE_NODE_ROLE_LABEL_MAP: Record<TreeNodeRole, string> = {
  current_anchor: "当前锚点",
  history_anchor: "历史锚点",
  candidate: "推荐候选",
  question_leaf: "疑问支线",
};

export function formatTreeNodeRole(role?: TreeNodeRole | null): string {
  if (!role) return "文献节点";
  return TREE_NODE_ROLE_LABEL_MAP[role] ?? "文献节点";
}

export function formatReadingStatus(
  status?: ReadingStatus | string | null,
): string | null {
  if (!status) return null;
  return READING_STATUS_LABEL_MAP[status] ?? "未标记";
}

export function formatRelationType(relationType?: string | null): string {
  if (!relationType) return "相关文献";
  return RELATION_TYPE_LABEL_MAP[relationType] ?? "相关文献";
}

export function formatQuestionDirection(
  direction?: QuestionDirection | string | null,
): string | null {
  if (!direction) return null;
  return QUESTION_DIRECTION_LABEL_MAP[direction] ?? "定向拓展";
}

export function formatQuestionStatus(
  status?: QuestionStatus | string | null,
): string | null {
  if (!status) return null;
  return QUESTION_STATUS_LABEL_MAP[status] ?? null;
}

export function formatVenue(venue?: string | null): string | null {
  const trimmed = (venue ?? "").trim();
  if (!trimmed) return null;
  const lowered = trimmed.toLowerCase();
  if (lowered.startsWith("arxiv") || lowered === "corr") {
    return "arXiv";
  }
  return trimmed;
}

export function formatYearVenue(paper: Pick<Paper, "year" | "venue">): string {
  const parts: string[] = [];
  if (paper.year) {
    parts.push(String(paper.year));
  }
  const venue = formatVenue(paper.venue);
  if (venue) {
    parts.push(venue);
  }
  return parts.join(" · ") || "未知出处";
}

export function formatAuthors(authors: string[], max = 5): string {
  if (!authors.length) return "";
  if (authors.length <= max) return authors.join(", ");
  return `${authors.slice(0, max).join(", ")} 等`;
}

export function isReadStatus(status?: ReadingStatus | null): boolean {
  return status === "mastered" || status === "skimmed";
}

export function buildQuestionTextFromSelection(snippet: string): string {
  const compact = snippet.replace(/\s+/g, " ").trim();
  if (compact.length <= 72) {
    return compact;
  }
  return `${compact.slice(0, 71).trim()}…`;
}

export function isApiKeyMissingError(message: string): boolean {
  return message.includes("API Key") || message.includes("API key");
}

export interface BilingualLabel {
  zh: string;
  en: string;
  compactEn?: string;
}

const EDGE_RELATION_BILINGUAL_MAP: Record<string, BilingualLabel> = {
  backward_prereq: { zh: "前置依赖", en: "Prerequisite", compactEn: "Prereq" },
  backward: { zh: "前置依赖", en: "Prerequisite", compactEn: "Prereq" },
  forward_advance: { zh: "后续改进", en: "Advance", compactEn: "Advance" },
  forward: { zh: "后续改进", en: "Advance", compactEn: "Advance" },
  survey: { zh: "综述概括", en: "Survey", compactEn: "Survey" },
  co_citation: { zh: "共同引用", en: "Co-citation", compactEn: "Co-cite" },
  question_branch: { zh: "疑问分支", en: "Question", compactEn: "Question" },
};

const TREE_NODE_ROLE_BILINGUAL_MAP: Record<TreeNodeRole, BilingualLabel> = {
  current_anchor: { zh: "当前锚点", en: "Anchor" },
  history_anchor: { zh: "历史锚点", en: "History" },
  candidate: { zh: "待看", en: "Candidate" },
  question_leaf: { zh: "疑问支线", en: "Question" },
};

const READING_STATUS_BILINGUAL_MAP: Record<string, BilingualLabel> = {
  mastered: { zh: "已精读", en: "Mastered" },
  skimmed: { zh: "已略读", en: "Skimmed" },
  reading: { zh: "在读", en: "Reading" },
  to_read: { zh: "想读", en: "To Read" },
  deferred: { zh: "暂难", en: "Deferred" },
};

export const TREE_DIRECTION_BILINGUAL = {
  upstream: { zh: "承接自", en: "Upstream" },
  downstream: { zh: "演进至", en: "Downstream" },
} as const;

export const TREE_ENDPOINT_BILINGUAL = {
  root: { zh: "根基", en: "Root" },
  frontier: { zh: "前沿", en: "Frontier" },
} as const;

export function formatEdgeRelationBilingual(
  relationType?: string | null,
): BilingualLabel {
  if (!relationType) {
    return { zh: "相关脉络", en: "Related", compactEn: "Related" };
  }
  return (
    EDGE_RELATION_BILINGUAL_MAP[relationType] ?? {
      zh: "相关脉络",
      en: "Related",
      compactEn: "Related",
    }
  );
}

export function formatTreeNodeRoleBilingual(
  role?: TreeNodeRole | null,
): BilingualLabel {
  if (!role) return { zh: "文献节点", en: "Node" };
  return TREE_NODE_ROLE_BILINGUAL_MAP[role] ?? { zh: "文献节点", en: "Node" };
}

export function formatReadingStatusBilingual(
  status?: ReadingStatus | string | null,
): BilingualLabel | null {
  if (!status) return null;
  return READING_STATUS_BILINGUAL_MAP[status] ?? null;
}

const TIER_REASON_BILINGUAL_MAP: Record<string, BilingualLabel> = {
  主线相关: { zh: "主线相关", en: "Mainline", compactEn: "Main" },
  主线综述: { zh: "主线综述", en: "Survey", compactEn: "Survey" },
  主线前沿: { zh: "主线前沿", en: "Frontier", compactEn: "Frontier" },
  前置组件: { zh: "前置组件", en: "Prerequisite", compactEn: "Prereq" },
  跨领域方法: { zh: "跨领域方法", en: "Cross-domain", compactEn: "Method" },
  概念补课: { zh: "概念补课", en: "Concept", compactEn: "Concept" },
};

export function isSecondaryTier(
  tier?: RecommendationTier | string | null,
): boolean {
  return tier === "secondary";
}

export function formatTierReasonBilingual(
  tierReason?: string | null,
  tier?: RecommendationTier | string | null,
): BilingualLabel | null {
  const cleaned = (tierReason ?? "").trim();
  if (cleaned && TIER_REASON_BILINGUAL_MAP[cleaned]) {
    return TIER_REASON_BILINGUAL_MAP[cleaned];
  }
  if (tier === "secondary") {
    return cleaned
      ? { zh: cleaned, en: "Secondary", compactEn: "Secondary" }
      : { zh: "次要推荐", en: "Secondary", compactEn: "Secondary" };
  }
  if (cleaned) {
    return { zh: cleaned, en: "Mainline", compactEn: "Main" };
  }
  return null;
}

export function formatBilingualText(
  label: BilingualLabel,
  compact = false,
): string {
  const en = compact && label.compactEn ? label.compactEn : label.en;
  return `${label.zh} · ${en}`;
}
