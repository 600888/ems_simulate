import { instance } from "@/api/http";
import { submitPointImport } from "@/api/pointImportApi";

jest.mock("@/api/http", () => ({
  instance: { post: jest.fn(), get: jest.fn() },
}));

const post = jest.mocked(instance.post);
const get = jest.mocked(instance.get);
const task = {
  id: "import-1",
  channel_id: 7,
  status: "running",
  stage: "processing",
  progress: 50,
  rows_completed: 100,
  rows_total: 200,
  error: null,
  result: null,
};

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
});
afterEach(() => jest.useRealTimers());

test("submits once with a 30-second timeout and polls through a transient failure", async () => {
  post.mockResolvedValue({
    data: { data: { ...task, stage: "pending", progress: 0 } },
  });
  get
    .mockRejectedValueOnce(new Error("network"))
    .mockResolvedValueOnce({ data: { data: task } })
    .mockResolvedValueOnce({
      data: {
        data: {
          ...task,
          status: "completed",
          progress: 100,
          result: { total: 200 },
        },
      },
    });
  const form = new FormData();
  const progress = jest.fn();
  const result = submitPointImport(
    "/api/channels/import-points",
    form,
    progress,
  );
  const assertion = expect(result).resolves.toEqual({ total: 200 });

  await jest.advanceTimersByTimeAsync(1500);
  await assertion;

  expect(form.get("background")).toBe("true");
  expect(post).toHaveBeenCalledTimes(1);
  expect(post).toHaveBeenCalledWith(
    "/api/channels/import-points",
    form,
    expect.objectContaining({ timeout: 30000 }),
  );
  expect(get).toHaveBeenCalledWith(
    "/api/channels/point-import-tasks/import-1",
    expect.objectContaining({ timeout: 30000 }),
  );
  expect(progress.mock.calls.map(([snapshot]) => snapshot.progress)).toEqual([
    0, 0, 50, 100,
  ]);
});

test("rejects with the failure reported by the import task", async () => {
  post.mockResolvedValue({ data: { data: task } });
  get.mockResolvedValue({
    data: { data: { ...task, status: "failed", error: "Invalid workbook" } },
  });
  const assertion = expect(
    submitPointImport("/import", new FormData()),
  ).rejects.toThrow("Invalid workbook");
  await jest.advanceTimersByTimeAsync(500);
  await assertion;
  expect(get).toHaveBeenCalledTimes(1);
});
