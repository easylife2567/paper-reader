import type {
  Paper,
  ReadingState,
  ReadingStatus,
  SeedImportResult,
  TopicDetail,
  TopicSummary,
} from "../types/api";

class ApiError extends Error {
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

async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(input, init);
  if (!resp.ok) {
    throw new ApiError(await parseErrorMessage(resp), resp.status);
  }
  return (await resp.json()) as T;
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
