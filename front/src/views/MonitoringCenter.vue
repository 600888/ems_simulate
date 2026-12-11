<script setup lang="ts">
import { computed, onDeactivated, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  CircleCheck,
  Clock,
  DataLine,
  Delete,
  Plus,
  Remove,
  Search,
  Star,
  StarFilled,
  VideoPause,
  VideoPlay,
  Warning,
} from "@element-plus/icons-vue";
import {
  removeMonitoringEntry,
  setMonitoringPin,
  type MonitorEntry,
  type MonitorSnapshot,
  type MonitorStatus,
} from "@/api/monitoringApi";
import { getApiErrorMessage } from "@/api/http";
import MonitoringPointDetails from "@/components/monitoring/MonitoringPointDetails.vue";
import MonitoringPointPicker from "@/components/monitoring/MonitoringPointPicker.vue";
import MonitoringTrend from "@/components/monitoring/MonitoringTrend.vue";
import { useMonitoringBoard } from "@/composables/useMonitoringBoard";
import { effectiveViewportWidth } from "@/composables/useAppSettings";
import { formatBeijingDateTime, formatBeijingTime } from "@/utils/beijingTime";

const { t, locale } = useI18n();
const {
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
} = useMonitoringBoard();
const picker = ref(false);
const detailId = ref<number>();
const search = ref("");
const deviceFilter = ref("");
type StatusFilter = "all" | "normal" | "pending" | "abnormal";
const statusFilter = ref<StatusFilter>("all");
const page = ref(1);
const updating = ref(new Set<number>());
const clearing = ref(false);
const newPoints = ref(new Set<number>());
const pageSize = 8;
let highlightTimer: ReturnType<typeof setTimeout> | undefined;

type BoardRow = MonitorEntry &
  Pick<MonitorSnapshot, "status" | "value" | "quality" | "sampled_at">;

const rows = computed(() =>
  entries.value
    .map<BoardRow>((entry) => {
      const snapshot = readings.value[entry.id];
      if (!snapshot)
        return {
          ...entry,
          status: entry.available ? "pending" : "missing",
          value: null,
          quality: null,
          sampled_at: null,
        };
      return { ...snapshot, pinned: entry.pinned };
    })
    .sort(
      (left, right) =>
        Number(right.pinned) - Number(left.pinned) ||
        Number(newPoints.value.has(right.id)) -
          Number(newPoints.value.has(left.id)) ||
        left.id - right.id,
    ),
);
const detailPoint = computed(
  () => rows.value.find((row) => row.id === detailId.value) ?? null,
);

const isAbnormal = (status: MonitorStatus) =>
  status !== "normal" && status !== "pending";
const pinned = computed(() => rows.value.filter((point) => point.pinned));
const deviceKey = (point: MonitorEntry) =>
  point.channel_id?.toString() ?? `missing:${point.device_name}`;
const devices = computed(() => [
  ...new Map(rows.value.map((point) => [deviceKey(point), point.device_name])),
]);
const metrics = computed(() => {
  const counts = { normal: 0, pending: 0, abnormal: 0 };
  for (const point of rows.value) {
    const status = point.status;
    counts[status === "normal" || status === "pending" ? status : "abnormal"]++;
  }
  return [
    {
      filter: "all",
      label: t("monitoring.all"),
      value: rows.value.length,
      icon: DataLine,
    },
    {
      filter: "normal",
      label: t("monitoring.state.normal"),
      value: counts.normal,
      icon: CircleCheck,
    },
    {
      filter: "pending",
      label: t("monitoring.state.pending"),
      value: counts.pending,
      icon: Clock,
    },
    {
      filter: "abnormal",
      label: t("monitoring.abnormal"),
      value: counts.abnormal,
      icon: Warning,
    },
  ] as const;
});
const filtered = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  const status = statusFilter.value;
  return rows.value.filter(
    (point) =>
      (!query ||
        [point.name, point.code].some((value) =>
          value.toLocaleLowerCase().includes(query),
        )) &&
      (!deviceFilter.value || deviceKey(point) === deviceFilter.value) &&
      (status === "all" ||
        (status === "abnormal"
          ? isAbnormal(point.status)
          : point.status === status)),
  );
});
const startIndex = computed(() => (page.value - 1) * pageSize);
const visibleRows = computed(() =>
  filtered.value.slice(startIndex.value, startIndex.value + pageSize),
);

watch([search, deviceFilter, statusFilter], () => {
  page.value = 1;
});
watch(
  () => filtered.value.length,
  (count) => {
    page.value = Math.min(page.value, Math.max(1, Math.ceil(count / pageSize)));
  },
);
watch(devices, (options) => {
  if (
    deviceFilter.value &&
    !options.some(([key]) => key === deviceFilter.value)
  )
    deviceFilter.value = "";
});

function displayValue(value: BoardRow["value"]) {
  if (typeof value === "boolean")
    return t(value ? "monitoring.trueValue" : "monitoring.falseValue");
  return value ?? "—";
}

async function handleAdded(ids: number[]) {
  picker.value = false;
  newPoints.value = new Set(ids);
  clearTimeout(highlightTimer);
  if (ids.length) {
    search.value = "";
    deviceFilter.value = "";
    statusFilter.value = "all";
    page.value = 1;
    ElMessage.success(t("monitoring.addedCount", { count: ids.length }));
    // Retain the ordering after the highlight fades so visible rows do not jump.
    highlightTimer = setTimeout(() => {
      showHighlight.value = false;
    }, 12000);
  } else {
    ElMessage.info(t("monitoring.noNewPoints"));
  }
  showHighlight.value = ids.length > 0;
  await loadEntries();
}

const showHighlight = ref(false);

async function handleClear() {
  if (clearing.value || updating.value.size || !entries.value.length) return;
  clearing.value = true;
  try {
    try {
      await ElMessageBox.confirm(
        t("monitoring.clearPrompt"),
        t("monitoring.clear"),
        {
          confirmButtonText: t("common.confirmClear"),
          cancelButtonText: t("common.cancel"),
          type: "warning",
        },
      );
    } catch {
      return;
    }
    const count = await clearEntries();
    clearTimeout(highlightTimer);
    newPoints.value.clear();
    showHighlight.value = false;
    search.value = "";
    deviceFilter.value = "";
    statusFilter.value = "all";
    page.value = 1;
    ElMessage.success(t("monitoring.cleared", { count }));
  } catch (error) {
    ElMessage.error(getApiErrorMessage(error));
  } finally {
    clearing.value = false;
  }
}

function entryRowClass({ row }: { row: BoardRow }) {
  return showHighlight.value && newPoints.value.has(row.id)
    ? "monitoring-row-new"
    : "";
}

async function rowAction(action: "pin" | "remove", point: BoardRow) {
  if (clearing.value || updating.value.has(point.id)) return;
  updating.value.add(point.id);
  try {
    if (action === "remove") {
      try {
        await ElMessageBox.confirm(
          t("monitoring.removePrompt", { name: point.name }),
          t("monitoring.remove"),
          { type: "warning" },
        );
      } catch {
        return;
      }
      await removeMonitoringEntry(point.id);
    } else {
      await setMonitoringPin(point.id, !point.pinned);
    }
    await loadEntries();
  } catch (error) {
    ElMessage.error(getApiErrorMessage(error));
  } finally {
    updating.value.delete(point.id);
  }
}

onDeactivated(() => {
  picker.value = false;
  detailId.value = undefined;
});
onUnmounted(() => clearTimeout(highlightTimer));
</script>

<template>
  <div class="monitoring-center">
    <header class="monitoring-center__header">
      <div>
        <h1>{{ t("monitoring.title") }}</h1>
        <p v-if="!rows.length" class="monitoring-center__intro">
          {{ t("monitoring.intro") }}
        </p>
        <div v-else class="monitoring-center__refresh">
          <span
            class="monitoring-center__live"
            :class="{ 'is-live': !paused && !refreshError && lastRefresh }"
            role="status"
          >
            <i aria-hidden="true" />
            {{
              t(
                paused
                  ? "monitoring.paused"
                  : refreshError || !lastRefresh
                    ? "monitoring.waiting"
                    : "monitoring.live",
              )
            }}
          </span>
          <time v-if="lastRefresh" :datetime="lastRefresh">
            {{
              t("monitoring.lastRefresh", {
                time: formatBeijingTime(lastRefresh),
              })
            }}
          </time>
        </div>
      </div>
      <div v-if="rows.length" class="monitoring-center__actions">
        <el-button
          :icon="paused ? VideoPlay : VideoPause"
          @click="togglePause"
          >{{ t(paused ? "monitoring.resume" : "monitoring.pause") }}</el-button
        >
        <el-button
          type="primary"
          :icon="Plus"
          :disabled="clearing"
          @click="picker = true"
          >{{ t("monitoring.add") }}</el-button
        >
        <el-button
          type="danger"
          plain
          :icon="Delete"
          :loading="clearing"
          :disabled="updating.size > 0"
          @click="handleClear"
          >{{ t("monitoring.clear") }}</el-button
        >
      </div>
    </header>

    <div
      v-if="listError || refreshError"
      class="monitoring-center__notice"
      role="alert"
    >
      {{ t(listError ? "monitoring.boardError" : "monitoring.refreshError") }}
      <el-button link type="primary" @click="loadEntries">{{
        t("monitoring.retry")
      }}</el-button>
    </div>

    <div
      v-if="!rows.length"
      v-loading="loading"
      class="monitoring-center__empty"
    >
      <template v-if="!loading && !listError">
        <div class="monitoring-center__empty-icon">
          <el-icon><DataLine /></el-icon>
        </div>
        <h2>{{ t("monitoring.empty") }}</h2>
        <p>{{ t("monitoring.emptyDescription") }}</p>
        <el-button type="primary" :icon="Plus" @click="picker = true">{{
          t("monitoring.add")
        }}</el-button>
      </template>
    </div>

    <template v-else>
      <div
        class="monitoring-center__metrics"
        role="group"
        :aria-label="t('monitoring.status')"
      >
        <button
          v-for="metric in metrics"
          :key="metric.filter"
          type="button"
          class="monitoring-center__metric"
          :data-tone="metric.filter"
          :aria-pressed="statusFilter === metric.filter"
          @click="statusFilter = metric.filter"
        >
          <span class="monitoring-center__metric-icon"
            ><el-icon><component :is="metric.icon" /></el-icon
          ></span>
          <span class="monitoring-center__metric-copy">
            <span>{{ metric.label }}</span>
            <span class="monitoring-center__metric-value">
              <strong>{{ metric.value }}</strong>
              <small v-if="metric.filter === 'all'">{{
                t("monitoring.coveredDevices", { count: devices.length })
              }}</small>
            </span>
          </span>
        </button>
      </div>

      <section
        v-if="pinned.length"
        class="monitoring-center__highlights"
        aria-labelledby="monitoring-key-points"
      >
        <div class="monitoring-center__section-heading">
          <h2 id="monitoring-key-points">{{ t("monitoring.highlight") }}</h2>
          <small
            v-if="pinned.some((point) => point.kind === 'analog')"
            class="monitoring-center__trend-label"
          >
            <el-icon><Clock /></el-icon>{{ t("monitoring.trendWindow") }}
          </small>
        </div>
        <div class="monitoring-center__cards">
          <article
            v-for="point in pinned"
            :key="point.id"
            class="monitoring-center__card"
          >
            <div class="monitoring-center__card-header">
              <div class="monitoring-center__card-title">
                <div class="monitoring-center__card-name">
                  <h3 :title="point.name">{{ point.name }}</h3>
                  <el-button
                    class="monitoring-center__card-unpin"
                    type="primary"
                    text
                    size="small"
                    :icon="StarFilled"
                    :title="t('monitoring.unpin')"
                    :aria-label="t('monitoring.unpin')"
                    :disabled="clearing || updating.has(point.id)"
                    @click="rowAction('pin', point)"
                  />
                </div>
                <small :title="point.device_name">{{
                  point.device_name
                }}</small>
              </div>
              <span
                class="monitoring-center__status"
                :data-tone="
                  isAbnormal(point.status) ? 'abnormal' : point.status
                "
              >
                <i aria-hidden="true" />{{
                  t(`monitoring.state.${point.status}`)
                }}
              </span>
            </div>
            <div
              class="monitoring-center__card-content"
              :class="{ 'has-trend': point.kind === 'analog' }"
            >
              <div class="monitoring-center__reading">
                <div class="monitoring-center__reading-value">
                  <strong :title="String(displayValue(point.value))">{{
                    displayValue(point.value)
                  }}</strong>
                  <small v-if="point.unit">{{ point.unit }}</small>
                </div>
              </div>
              <MonitoringTrend
                v-if="point.kind === 'analog'"
                :samples="trends[point.id] ?? []"
                :unit="point.unit"
              />
            </div>
            <el-button
              class="monitoring-center__card-details"
              link
              type="primary"
              @click="detailId = point.id"
            >
              {{ t("monitoring.details") }}
            </el-button>
          </article>
        </div>
      </section>

      <section
        class="monitoring-center__table"
        aria-labelledby="monitoring-points-title"
      >
        <div class="monitoring-center__toolbar">
          <div class="monitoring-center__table-title">
            <h2 id="monitoring-points-title">
              {{ t("monitoring.pointTable") }}
            </h2>
            <el-tag
              v-if="statusFilter !== 'all'"
              effect="plain"
              size="small"
              closable
              @close="statusFilter = 'all'"
            >
              {{
                metrics.find((metric) => metric.filter === statusFilter)?.label
              }}
            </el-tag>
          </div>
          <div class="monitoring-center__filters">
            <el-select
              v-model="deviceFilter"
              :placeholder="t('monitoring.allDevices')"
              :aria-label="t('monitoring.device')"
            >
              <el-option :label="t('monitoring.allDevices')" value="" />
              <el-option
                v-for="[key, name] in devices"
                :key="key"
                :label="name"
                :value="key"
              />
            </el-select>
            <el-input
              v-model="search"
              :prefix-icon="Search"
              :placeholder="t('monitoring.findPoint')"
              :aria-label="t('monitoring.findPoint')"
              clearable
            />
          </div>
        </div>

        <el-table
          :data="visibleRows"
          row-key="id"
          :empty-text="t('monitoring.noMatches')"
          :row-class-name="entryRowClass"
        >
          <el-table-column :label="t('monitoring.point')" min-width="175">
            <template #default="{ row }">
              <div class="monitoring-center__point-title">
                <strong>{{ row.name }}</strong>
                <el-icon
                  v-if="row.pinned"
                  class="monitoring-center__pin"
                  :title="t('monitoring.highlight')"
                  ><StarFilled
                /></el-icon>
                <el-tag
                  v-if="showHighlight && newPoints.has(row.id)"
                  size="small"
                  >{{ t("monitoring.newPoint") }}</el-tag
                >
              </div>
              <small class="monitoring-center__code"
                >{{ row.code
                }}<template v-if="row.station != null">
                  ·
                  {{
                    t("monitoring.station", { station: row.station })
                  }}</template
                ></small
              >
            </template>
          </el-table-column>
          <el-table-column
            :label="t('monitoring.device')"
            min-width="115"
            prop="device_name"
            show-overflow-tooltip
          />
          <el-table-column
            :label="t('monitoring.currentValue')"
            min-width="100"
            show-overflow-tooltip
          >
            <template #default="{ row }"
              ><strong class="monitoring-center__number">{{
                displayValue(row.value)
              }}</strong></template
            >
          </el-table-column>
          <el-table-column :label="t('monitoring.unit')" width="64">
            <template #default="{ row }">{{ row.unit || "—" }}</template>
          </el-table-column>
          <el-table-column :label="t('monitoring.status')" min-width="108">
            <template #default="{ row }">
              <span
                class="monitoring-center__status"
                :data-tone="isAbnormal(row.status) ? 'abnormal' : row.status"
                :title="row.quality == null ? undefined : String(row.quality)"
                ><i aria-hidden="true" />{{
                  t(`monitoring.state.${row.status}`)
                }}</span
              >
            </template>
          </el-table-column>
          <el-table-column :label="t('monitoring.lastSample')" min-width="166">
            <template #default="{ row }"
              ><time
                class="monitoring-center__sample-time"
                :datetime="row.sampled_at ?? undefined"
                >{{ formatBeijingDateTime(row.sampled_at, false) }}</time
              ></template
            >
          </el-table-column>
          <el-table-column
            :label="t('monitoring.actions')"
            :width="locale === 'zh-CN' ? 292 : 330"
            :fixed="effectiveViewportWidth >= 900 ? 'right' : false"
          >
            <template #default="{ row }">
              <div class="monitoring-center__row-actions">
                <el-button size="small" @click="detailId = row.id">
                  {{ t("monitoring.details") }}
                </el-button>
                <el-button
                  :type="row.pinned ? 'success' : 'primary'"
                  size="small"
                  :icon="row.pinned ? StarFilled : Star"
                  :disabled="clearing || updating.has(row.id)"
                  @click="rowAction('pin', row)"
                >
                  {{ t(row.pinned ? "monitoring.unpin" : "monitoring.pin") }}
                </el-button>
                <el-button
                  type="danger"
                  size="small"
                  :icon="Remove"
                  :disabled="clearing || updating.has(row.id)"
                  @click="rowAction('remove', row)"
                >
                  {{ t("monitoring.remove") }}
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <footer v-if="filtered.length" class="monitoring-center__table-footer">
          <span>{{
            t("monitoring.pageSummary", {
              start: startIndex + 1,
              end: startIndex + visibleRows.length,
              count: filtered.length,
            })
          }}</span>
          <el-pagination
            v-if="filtered.length > pageSize"
            v-model:current-page="page"
            :page-size="pageSize"
            :total="filtered.length"
            layout="prev, pager, next"
            small
          />
        </footer>
      </section>
    </template>

    <MonitoringPointDetails
      :point="detailPoint"
      @close="detailId = undefined"
      @written="loadEntries"
    />
    <MonitoringPointPicker
      v-if="picker"
      @close="picker = false"
      @added="handleAdded"
    />
  </div>
</template>

<style scoped>
.monitoring-center {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 22px;
  min-width: 0;
  width: 100%;
  padding: 27px clamp(16px, 2.6vw, 36px) 25px;
  background: var(--bg-main);
  color: var(--text-primary);
  container-type: inline-size;
}

.monitoring-center__header,
.monitoring-center__section-heading,
.monitoring-center__toolbar,
.monitoring-center__table-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.monitoring-center__header h1 {
  margin: 0;
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.035em;
  line-height: 1.25;
}

.monitoring-center__intro,
.monitoring-center__refresh {
  margin: 8px 0 0;
  color: var(--text-secondary);
  font-size: 13px;
}

.monitoring-center__refresh,
.monitoring-center__actions,
.monitoring-center__live,
.monitoring-center__table-title,
.monitoring-center__point-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.monitoring-center__live,
.monitoring-center__status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  padding: 4px 8px;
  border-radius: 5px;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
}

.monitoring-center__live {
  background: var(--bg-muted);
  color: var(--text-secondary);
}

.monitoring-center__live.is-live {
  background: var(--status-normal-bg);
  color: var(--status-text-normal);
}

.monitoring-center__live i,
.monitoring-center__status i {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
}

.monitoring-center__refresh time {
  font-variant-numeric: tabular-nums;
}

.monitoring-center__actions .el-button + .el-button {
  margin-left: 0;
}

.monitoring-center__metrics,
.monitoring-center__empty,
.monitoring-center__card,
.monitoring-center__table {
  background: var(--panel-bg);
  border: 1px solid var(--border-color);
  border-radius: 11px;
}

.monitoring-center__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  overflow: hidden;
  background: var(--border-color);
  gap: 1px;
}

.monitoring-center__metric,
.monitoring-center__status {
  --tone-color: var(--status-text-info);
  --tone-bg: var(--status-info-bg);
}

[data-tone="normal"] {
  --tone-color: var(--status-text-normal);
  --tone-bg: var(--status-normal-bg);
}

[data-tone="pending"] {
  --tone-color: var(--text-secondary);
  --tone-bg: var(--bg-muted);
}

[data-tone="abnormal"] {
  --tone-color: var(--status-text-error);
  --tone-bg: var(--status-error-bg);
}

.monitoring-center__metric {
  display: flex;
  align-items: center;
  text-align: left;
  gap: 12px;
  min-width: 0;
  min-height: 76px;
  padding: 11px 15px;
  border: 0;
  box-shadow: inset 0 -3px transparent;
  background: var(--panel-bg);
  color: var(--text-primary);
  font: inherit;
  cursor: pointer;
}

.monitoring-center__metric:hover,
.monitoring-center__metric[aria-pressed="true"] {
  background: color-mix(in srgb, var(--tone-bg) 56%, var(--panel-bg));
}

.monitoring-center__metric[aria-pressed="true"] {
  box-shadow: inset 0 -3px var(--tone-color);
}

.monitoring-center__metric:focus-visible {
  outline: 2px solid var(--tone-color);
  outline-offset: -4px;
}

.monitoring-center__metric-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: 8px;
  background: var(--tone-bg);
  color: var(--tone-color);
  font-size: 17px;
}

.monitoring-center__metric-copy {
  display: grid;
  min-width: 0;
  gap: 2px;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.monitoring-center__metric-value {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 7px;
}

.monitoring-center__metric-value strong {
  color: var(--text-primary);
  font-size: 25px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
  line-height: 1.1;
}

.monitoring-center__metric-value small {
  font-size: 11px;
  font-weight: 400;
}

.monitoring-center__notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 8px 12px;
  background: var(--el-color-warning-light-9);
  color: var(--el-text-color-primary);
  font-size: 13px;
}

.monitoring-center__empty {
  flex: 1;
  min-height: 315px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 12px;
  padding: 20px;
  text-align: center;
}

.monitoring-center__empty-icon {
  display: grid;
  place-items: center;
  width: 60px;
  height: 60px;
  border-radius: 16px;
  background: var(--item-active-bg);
  color: var(--status-text-info);
  font-size: 29px;
}

.monitoring-center h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.monitoring-center__empty h2 {
  font-size: 22px;
}

.monitoring-center__empty p {
  margin: 0 0 4px;
  color: var(--text-secondary);
}

.monitoring-center__section-heading {
  margin-bottom: 11px;
}

.monitoring-center__trend-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
  font-size: 12px;
}

.monitoring-center__cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.monitoring-center__card {
  display: flex;
  flex-direction: column;
  gap: 11px;
  min-width: 0;
  min-height: 146px;
  padding: 14px 15px 10px;
  color: var(--el-color-primary);
}

.monitoring-center__card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.monitoring-center__card-title {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.monitoring-center__card-name {
  display: flex;
  align-items: center;
  gap: 4px;
}

.monitoring-center__card-unpin {
  flex: none;
  width: 24px;
  height: 24px;
  padding: 0;
}

.monitoring-center__card-details {
  align-self: flex-start;
}

.monitoring-center__card-title h3,
.monitoring-center__card-title small,
.monitoring-center__reading strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.monitoring-center__card-title h3 {
  margin: 0;
  color: var(--text-primary);
  font-size: 14px;
  line-height: 1.4;
}

.monitoring-center__card-title small {
  color: var(--text-secondary);
  font-size: 12px;
}

.monitoring-center__card-content {
  display: grid;
  flex: 1;
  align-items: center;
  min-width: 0;
}

.monitoring-center__card-content.has-trend {
  grid-template-columns: min(32%, 112px) minmax(0, 1fr);
  gap: 8px;
}

.monitoring-center__card-content.has-trend .monitoring-center__reading-value {
  flex-wrap: wrap;
  row-gap: 4px;
}

.monitoring-center__reading-value {
  display: flex;
  align-items: baseline;
  gap: 7px;
  color: var(--text-primary);
}

.monitoring-center__reading strong {
  font-size: 31px;
  line-height: 1;
  letter-spacing: -0.04em;
}

.monitoring-center__reading small {
  flex: none;
  color: var(--text-secondary);
  font-size: 13px;
}

.monitoring-center__reading strong,
.monitoring-center__number,
.monitoring-center__sample-time,
.monitoring-center__code {
  font-variant-numeric: tabular-nums;
}

.monitoring-center__pin {
  color: var(--el-color-primary);
  flex: none;
}

.monitoring-center__table {
  min-width: 0;
  overflow: hidden;
}

.monitoring-center__toolbar {
  padding: 13px 15px;
}

.monitoring-center__filters {
  flex: 0 1 365px;
  display: grid;
  grid-template-columns: minmax(104px, 0.65fr) minmax(0, 1fr);
  gap: 8px;
  min-width: 0;
}

.monitoring-center__table :deep(.el-table) {
  --el-table-bg-color: var(--panel-bg);
  --el-table-tr-bg-color: var(--panel-bg);
  --el-table-header-bg-color: var(--bg-subtle);
  --el-table-row-hover-bg-color: var(--table-hover-bg);
  --el-table-border-color: var(--border-color);
}

.monitoring-center__table :deep(th.el-table__cell) {
  padding-block: 7px;
  color: var(--text-secondary);
  font-size: 12px;
}

.monitoring-center__table :deep(td.el-table__cell) {
  padding-block: 8px;
}

.monitoring-center__table :deep(.monitoring-row-new > .el-table__cell) {
  background: var(--item-active-bg);
}

.monitoring-center__table-footer {
  gap: 8px;
  padding: 9px 15px;
  color: var(--text-secondary);
  font-size: 12px;
}

.monitoring-center__number {
  font-size: 15px;
}

.monitoring-center__code {
  display: block;
  color: var(--text-secondary);
  font-size: 11px;
  line-height: 1.45;
}

.monitoring-center__sample-time {
  color: var(--text-secondary);
  font-size: 12px;
  white-space: nowrap;
}

.monitoring-center__status {
  background: var(--tone-bg);
  color: var(--tone-color);
}

.monitoring-center__row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.monitoring-center__row-actions .el-button + .el-button {
  margin-left: 0;
}

@container (max-width: 925px) {
  .monitoring-center__cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (max-width: 760px) {
  .monitoring-center__metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (max-width: 600px) {
  .monitoring-center__cards {
    grid-template-columns: minmax(0, 1fr);
  }
}

@container (max-width: 480px) {
  .monitoring-center__metric {
    padding-inline: 9px;
    gap: 7px;
  }
  .monitoring-center__metric-icon {
    width: 28px;
    height: 28px;
  }
  .monitoring-center__metric-value strong {
    font-size: 22px;
  }
  .monitoring-center__filters {
    flex-basis: 100%;
  }
}
</style>
