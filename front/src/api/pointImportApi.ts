import { instance } from "./http";
import { HTTP_TIMEOUT_POINT_IMPORT } from "@/constants";

export interface PointImportProgress {
  id: string;
  channel_id: number;
  status: "running" | "completed" | "failed";
  stage: string;
  progress: number;
  rows_completed: number | null;
  rows_total: number | null;
  error: string | null;
}

interface PointImportTask<Result> extends PointImportProgress {
  result: Result | null;
}

export type PointImportProgressListener = (task: PointImportProgress) => void;

export async function submitPointImport<Result>(
  url: string,
  formData: FormData,
  onProgress?: PointImportProgressListener,
): Promise<Result> {
  formData.set("background", "true");
  const response = await instance.post<{ data: PointImportTask<Result> }>(
    url,
    formData,
    {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: HTTP_TIMEOUT_POINT_IMPORT,
    },
  );
  let task = response.data.data;
  let pollFailures = 0;
  onProgress?.(task);
  while (task.status === "running") {
    await new Promise((resolve) => setTimeout(resolve, 500));
    try {
      const status = await instance.get<{ data: PointImportTask<Result> }>(
        `/api/channels/point-import-tasks/${encodeURIComponent(task.id)}`,
        { timeout: HTTP_TIMEOUT_POINT_IMPORT, silentErrors: true },
      );
      task = status.data.data;
      pollFailures = 0;
    } catch (error) {
      if (++pollFailures >= 3) throw error;
      onProgress?.({ ...task, stage: "reconnecting" });
      continue;
    }
    onProgress?.(task);
  }
  if (task.status === "failed" || task.result === null) {
    throw new Error(task.error ?? "");
  }
  return task.result;
}
