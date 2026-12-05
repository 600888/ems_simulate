import {
  onActivated,
  onDeactivated,
  onMounted,
  onUnmounted,
  ref,
  shallowRef,
} from "vue";
import {
  getMonitoringEntries,
  getMonitoringSnapshots,
  type MonitorEntry,
  type MonitorSnapshot,
} from "@/api/monitoringApi";
import type { TrendPoint } from "@/utils/opcuaTrendPlot";

const MONITOR_INTERVAL_MS = 2000;
const MONITOR_TREND_MS = 30 * 60 * 1000;
const MAX_TREND_SAMPLES = MONITOR_TREND_MS / MONITOR_INTERVAL_MS + 1;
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
  const gaps = new Set<number>();
  let active = false;
  let failures = 0;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  let snapshotRequest: AbortController | undefined;
  let listRequest: AbortController | undefined;

  function markGap() {
    for (const entry of entries.value) if (entry.pinned) gaps.add(entry.id);
  }

  function stopPolling() {
    clearTimeout(pollTimer);
    snapshotRequest?.abort();
    markGap();
  }

  function applySnapshots(items: MonitorSnapshot[], observedAt: string) {
    const nextReadings = { ...readings.value };
    const nextTrends = { ...trends.value };
    const byId = new Map(entries.value.map((entry) => [entry.id, entry]));
    const cutoff = Date.parse(observedAt) - MONITOR_TREND_MS;
    for (const sample of items) {
      const entry = byId.get(sample.id);
      if (!entry) continue;
      const previous = nextReadings[sample.id];
      nextReadings[sample.id] = {
        ...sample,
        sampled_at:
          sample.sampled_at ??
          (sample.status === "normal" ? null : previous?.sampled_at) ??
          null,
      };
      const series = (nextTrends[sample.id] ?? []).filter(
        (point) => Date.parse(point.timestamp ?? "") >= cutoff,
      );
      if (
        entry.pinned &&
        sample.status === "normal" &&
        typeof sample.value === "number" &&
        sample.kind === "analog"
      ) {
        series.push({
          timestamp: observedAt,
          value: sample.value,
          breakBefore: gaps.delete(sample.id),
        });
      } else if (entry.pinned) {
        gaps.add(sample.id);
      }
      if (entry.pinned)
        nextTrends[sample.id] = series.slice(-MAX_TREND_SAMPLES);
    }
    readings.value = nextReadings;
    trends.value = nextTrends;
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
      applySnapshots(received, observedAt);
      lastRefresh.value = observedAt;
      failures = 0;
      refreshError.value = false;
      if (received.length < ids.length) void loadEntries();
    } catch {
      if (!request.signal.aborted) {
        failures += 1;
        refreshError.value = true;
        markGap();
      }
    } finally {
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
      const pinned = new Set(
        next.filter((entry) => entry.pinned).map((entry) => entry.id),
      );
      for (const id of gaps) if (!pinned.has(id)) gaps.delete(id);
      if (!next.length) {
        lastRefresh.value = undefined;
        refreshError.value = false;
      }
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
  };
}
