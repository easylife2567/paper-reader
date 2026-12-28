import { useState } from "react";

import { SeedDropZone } from "./components/SeedDropZone";
import { SeedTransitionView } from "./components/SeedTransitionView";
import { createTopic, importSeed } from "./lib/api";
import type { SeedImportResult } from "./types/api";

function deriveTopicName(file: File | null, identifier: string): string {
  if (file) {
    return file.name.replace(/\.pdf$/i, "").trim() || "未命名课题";
  }
  const trimmed = identifier.trim();
  return trimmed.slice(0, 80) || "未命名课题";
}

export function App() {
  const [seedResult, setSeedResult] = useState<SeedImportResult | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const handleImport = async (payload: {
    file: File | null;
    identifier: string;
    goal: string;
  }) => {
    setErrorMessage(null);
    setIsSubmitting(true);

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
      setSeedResult(result);
    } catch (err) {
      const message = err instanceof Error ? err.message : "导入失败，请稍后重试";
      setErrorMessage(message);
    } finally {
      setIsSubmitting(false);
    }
  };

  if (seedResult) {
    return (
      <SeedTransitionView
        result={seedResult}
        onReset={() => {
          setSeedResult(null);
          setErrorMessage(null);
        }}
      />
    );
  }

  return (
    <SeedDropZone
      onSubmit={handleImport}
      isSubmitting={isSubmitting}
      errorMessage={errorMessage}
    />
  );
}

export default App;
