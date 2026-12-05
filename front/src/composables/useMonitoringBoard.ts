import {
  onActivated,
  onDeactivated,
  onMounted,
  onUnmounted,
  ref,
  shallowRef,
} from "vue";
import {
  clearMonitoringEntries,
  getMonitoringEntries,
  getMonitoringSnapshots,
  getMonitoringTrends,
  type MonitorEntry,
  type MonitorSnapshot,
} from "@/api/monitoringApi";
import type { TrendPoint } from "@/utils/opcuaTrendPlot";

const MONITOR_INTERVAL_MS = 2000;
const SNAPSHOT_BATCH_SIZE = 2000;

export function useMonitoringBoard() {
  const entries = ref<MonitorEntry[]>([]);
  const readings = shallowRef<Record<number, MonitorSnapshot>>({});
  const trends = shallowRef<Record<number, TrendPoint[]>>({});
  const lastRefresh = ref<string>();
  const paused = ref(false);
  const loading = ref(true);
  const listError = ref(false);
  const refreshError = ref(false);
  let trendCursor: string | undefined;
  let active = false;
  let failures = 0;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  let snapshotRequest: AbortController | undefined;
  let listRequest: AbortController | undefined;

  function stopPolling() {
    clearTimeout(pollTimer);
    snapshotRequest?.abort();
  }

  function applySnapshots(items: MonitorSnapshot[]) {
    const nextReadings = { ...readings.value };
    const ids = new Set(entries.value.map((entry) => entry.id));
    for (const sample of items) {
      if (!ids.has(sample.id)) continue;
      const previous = nextReadings[sample.id];
      nextReadings[sample.id] = {
        ...sample,
        sampled_at:
          sample.sampled_at ??
          (sample.status === "normal" ? null : previous?.sampled_at) ??
          null,
      };
    }
    readings.value = nextReadings;
  }

  async function refreshTrends(signal: AbortSignal) {
    const points = entries.value.filter(
      (entry) => entry.pinned && entry.kind === "analog",
    );
    if (!points.length) return;
    const result = await getMonitoringTrends(trendCursor, signal);
    if (signal.aborted) return;
    const cutoff = Date.parse(result.cutoff);
    const nextTrends: Record<number, TrendPoint[]> = {};
    for (const entry of points) {
      const previous = result.reset ? [] : (trends.value[entry.id] ?? []);
      const added = result.series[entry.id] ?? [];
      const retained = previous.filter(
        (point) => Date.parse(point.timestamp ?? "") >= cutoff,
      );
      if (retained.length || added.length)
        nextTrends[entry.id] = retained.concat(added);
    }
    trends.value = nextTrends;
    trendCursor = result.cursor;
  }

  async function poll() {
    clearTimeout(pollTimer);
    if (
      !active ||
      paused.value ||
      snapshotRequest ||
      listRequest ||
      !entries.value.length
    )
      return;
    const request = new AbortController();
    snapshotRequest = request;
    const ids = entries.value.map((entry) => entry.id);
    const history = refreshTrends(request.signal).then(
      () => true,
      () => false,
    );
    try {
      const received: MonitorSnapshot[] = [];
      let observedAt = "";
      for (let index = 0; index < ids.length; index += SNAPSHOT_BATCH_SIZE) {
        const result = await getMonitoringSnapshots(
          ids.slice(index, index + SNAPSHOT_BATCH_SIZE),
          request.signal,
        );
        if (request.signal.aborted) return;
        received.push(...result.items);
        observedAt = result.observed_at;
      }
      applySnapshots(received);
      lastRefresh.value = observedAt;
      const historyLoaded = await history;
      if (request.signal.aborted) return;
      failures = historyLoaded ? 0 : failures + 1;
      refreshError.value = !historyLoaded;
      if (received.length < ids.length) void loadEntries();
    } catch {
      if (!request.signal.aborted) {
        failures += 1;
        refreshError.value = true;
      }
    } finally {
      await history;
      snapshotRequest = undefined;
      if (active && !paused.value && !listRequest) {
        const delay = request.signal.aborted
          ? 0
          : MONITOR_INTERVAL_MS * 2 ** Math.min(failures, 3);
        pollTimer = setTimeout(() => void poll(), delay);
      }
    }
  }

  async function loadEntries() {
    listRequest?.abort();
    clearTimeout(pollTimer);
    snapshotRequest?.abort();
    const request = new AbortController();
    listRequest = request;
    loading.value = entries.value.length === 0;
    listError.value = false;
    try {
      const next = await getMonitoringEntries(request.signal);
      if (request.signal.aborted) return;
      const previousPinned = new Set(
        entries.value.filter((entry) => entry.pinned).map((entry) => entry.id),
      );
      if (next.some((entry) => entry.pinned && !previousPinned.has(entry.id)))
        trendCursor = undefined;
      entries.value = next;
      readings.value = Object.fromEntries(
        next.flatMap((entry) =>
          readings.value[entry.id]
            ? [[entry.id, readings.value[entry.id]]]
            : [],
        ),
      );
      trends.value = Object.fromEntries(
        next.flatMap((entry) =>
          entry.pinned && trends.value[entry.id]
            ? [[entry.id, trends.value[entry.id]]]
            : [],
        ),
      );
      if (!next.length) {
        trendCursor = undefined;
        lastRefresh.value = undefined;
        refreshError.value = false;
      }
      if (paused.value)
        await refreshTrends(request.signal).catch(() => {
          if (!request.signal.aborted) refreshError.value = true;
        });
    } catch {
      if (!request.signal.aborted) listError.value = true;
    } finally {
      if (listRequest === request) {
        listRequest = undefined;
        loading.value = false;
        void poll();
      }
    }
  }

  async function clearEntries() {
    const count = await clearMonitoringEntries();
    listRequest?.abort();
    listRequest = undefined;
    stopPolling();
    entries.value = [];
    readings.value = {};
    trends.value = {};
    trendCursor = undefined;
    lastRefresh.value = undefined;
    failures = 0;
    refreshError.value = false;
    listError.value = false;
    loading.value = false;
    return count;
  }

  function togglePause() {
    paused.value = !paused.value;
    if (paused.value) stopPolling();
    else void poll();
  }

  function activate() {
    if (active) return;
    active = true;
    void loadEntries();
  }

  function deactivate() {
    active = false;
    stopPolling();
    listRequest?.abort();
    listRequest = undefined;
  }

  onMounted(activate);
  onActivated(activate);
  onDeactivated(deactivate);
  onUnmounted(deactivate);

  return {
    entries,
    readings,
    trends,
    loading,
    listError,
    refreshError,
    lastRefresh,
    paused,
    togglePause,
    loadEntries,
    clearEntries,
  };
}
