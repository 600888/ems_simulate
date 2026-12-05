<script setup lang="ts">
import { computed, onDeactivated, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  DataLine,
  Plus,
  Remove,
  Search,
  Star,
  StarFilled,
  VideoPause,
  VideoPlay,
} from "@element-plus/icons-vue";
import {
  removeMonitoringEntry,
  setMonitoringPin,
  type MonitorEntry,
  type MonitorSnapshot,
  type MonitorStatus,
} from "@/api/monitoringApi";
import { getApiErrorMessage } from "@/api/http";
import MonitoringPointPicker from "@/components/monitoring/MonitoringPointPicker.vue";
import MonitoringTrend from "@/components/monitoring/MonitoringTrend.vue";
import { useMonitoringBoard } from "@/composables/useMonitoringBoard";
import { formatBeijingDateTime } from "@/utils/beijingTime";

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
} = useMonitoringBoard();
const picker = ref(false);
const search = ref("");
const deviceFilter = ref("");
const onlyAbnormal = ref(false);
const page = ref(1);
const updating = ref(new Set<number>());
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

const isAbnormal = (status: MonitorStatus) =>
  status !== "normal" && status !== "pending";
const abnormalCount = computed(
  () => rows.value.filter((point) => isAbnormal(point.status)).length,
);
const pinned = computed(() => rows.value.filter((point) => point.pinned));
const deviceKey = (point: MonitorEntry) =>
  point.channel_id?.toString() ?? `missing:${point.device_name}`;
const devices = computed(() => [
  ...new Map(rows.value.map((point) => [deviceKey(point), point.device_name])),
]);
const filtered = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  return rows.value.filter(
    (point) =>
      (!query ||
        [point.name, point.code].some((value) =>
          value.toLocaleLowerCase().includes(query),
        )) &&
      (!deviceFilter.value || deviceKey(point) === deviceFilter.value) &&
      (!onlyAbnormal.value || isAbnormal(point.status)),
  );
});
const startIndex = computed(() => (page.value - 1) * pageSize);
const visibleRows = computed(() =>
  filtered.value.slice(startIndex.value, startIndex.value + pageSize),
);

watch([search, deviceFilter, onlyAbnormal], () => {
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

const clock = computed(
  () =>
    new Intl.DateTimeFormat(locale.value, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    }),
);
function timeLabel(value: string | null | undefined) {
  const parsed = Date.parse(value ?? "");
  return Number.isFinite(parsed) ? clock.value.format(parsed) : "—";
}

function displayValue(value: BoardRow["value"]) {
  if (typeof value === "boolean")
    return t(value ? "monitoring.trueValue" : "monitoring.falseValue");
  return value ?? "—";
}

function statusType(status: MonitorStatus) {
  if (status === "normal") return "success";
  if (status === "pending") return "info";
  return status === "bad_quality" || status === "missing"
    ? "danger"
    : "warning";
}

async function handleAdded(ids: number[]) {
  picker.value = false;
  newPoints.value = new Set(ids);
  clearTimeout(highlightTimer);
  if (ids.length) {
    search.value = "";
    deviceFilter.value = "";
    onlyAbnormal.value = false;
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

function entryRowClass({ row }: { row: BoardRow }) {
  return showHighlight.value && newPoints.value.has(row.id)
    ? "monitoring-row-new"
    : "";
}

async function rowAction(action: "pin" | "remove", point: BoardRow) {
  if (updating.value.has(point.id)) return;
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
});
onUnmounted(() => clearTimeout(highlightTimer));
</script>

<template>
  <main class="monitoring-center">
    <header class="monitoring-center__header">
      <div>
        <h1>{{ t("monitoring.title") }}</h1>
        <p>
          {{
            rows.length
              ? t("monitoring.summary", {
                  points: rows.length,
                  devices: devices.length,
                })
              : t("monitoring.intro")
          }}
        </p>
      </div>
      <div v-if="rows.length" class="monitoring-center__actions">
        <span
          class="monitoring-center__live"
          :class="{ 'is-live': !paused && !refreshError && lastRefresh }"
          role="status"
        >
          <span class="monitoring-center__dot" aria-hidden="true" />
          {{
            t(
              paused
                ? "monitoring.paused"
                : refreshError || !lastRefresh
                  ? "monitoring.waiting"
                  : "monitoring.live",
            )
          }}
          <time
            v-if="lastRefresh"
            :datetime="lastRefresh"
            :title="
              t('monitoring.lastRefresh', { time: timeLabel(lastRefresh) })
            "
            >{{ timeLabel(lastRefresh) }}</time
          >
        </span>
        <el-button
          :icon="paused ? VideoPlay : VideoPause"
          @click="togglePause"
          >{{ t(paused ? "monitoring.resume" : "monitoring.pause") }}</el-button
        >
        <el-button type="primary" :icon="Plus" @click="picker = true">{{
          t("monitoring.add")
        }}</el-button>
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
      <section
        v-if="pinned.length"
        class="monitoring-center__highlights"
        aria-labelledby="monitoring-key-points"
      >
        <div class="monitoring-center__section-heading">
          <h2 id="monitoring-key-points">{{ t("monitoring.highlight") }}</h2>
          <small v-if="pinned.some((point) => point.kind === 'analog')">{{
            t("monitoring.trendWindow")
          }}</small>
        </div>
        <div class="monitoring-center__cards">
          <article
            v-for="point in pinned"
            :key="point.id"
            class="monitoring-center__card"
          >
            <div class="monitoring-center__card-header">
              <span class="monitoring-center__point-icon"
                ><el-icon><DataLine /></el-icon
              ></span>
              <h3 :title="point.name">{{ point.name }}</h3>
              <el-icon
                class="monitoring-center__pin"
                :title="t('monitoring.highlight')"
                ><StarFilled
              /></el-icon>
            </div>
            <div class="monitoring-center__card-body">
              <div class="monitoring-center__reading">
                <div class="monitoring-center__reading-value">
                  <strong :title="String(displayValue(point.value))">{{
                    displayValue(point.value)
                  }}</strong>
                  <small v-if="point.unit">{{ point.unit }}</small>
                </div>
                <small :title="point.device_name">{{
                  point.device_name
                }}</small>
              </div>
              <MonitoringTrend
                v-if="point.kind === 'analog' && point.status === 'normal'"
                :samples="trends[point.id] ?? []"
              />
              <el-tag v-else :type="statusType(point.status)" size="small">{{
                t(`monitoring.state.${point.status}`)
              }}</el-tag>
            </div>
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
            <div
              class="monitoring-center__tabs"
              role="group"
              :aria-label="t('monitoring.status')"
            >
              <button
                type="button"
                :aria-pressed="!onlyAbnormal"
                @click="onlyAbnormal = false"
              >
                {{ t("monitoring.all", { count: rows.length }) }}
              </button>
              <button
                type="button"
                :aria-pressed="onlyAbnormal"
                @click="onlyAbnormal = true"
              >
                {{ t("monitoring.abnormal", { count: abnormalCount }) }}
              </button>
            </div>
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
          stripe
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
            <template #default="{ row }"
              ><el-tag
                :type="statusType(row.status)"
                size="small"
                :title="row.quality == null ? undefined : String(row.quality)"
                >{{ t(`monitoring.state.${row.status}`) }}</el-tag
              ></template
            >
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
            :width="locale === 'zh-CN' ? 214 : 270"
            fixed="right"
          >
            <template #default="{ row }">
              <div class="monitoring-center__row-actions">
                <el-button
                  :type="row.pinned ? 'success' : 'primary'"
                  size="small"
                  :icon="row.pinned ? StarFilled : Star"
                  :disabled="updating.has(row.id)"
                  @click="rowAction('pin', row)"
                >
                  {{ t(row.pinned ? "monitoring.unpin" : "monitoring.pin") }}
                </el-button>
                <el-button
                  type="danger"
                  size="small"
                  :icon="Remove"
                  :disabled="updating.has(row.id)"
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

    <MonitoringPointPicker
      v-if="picker"
      @close="picker = false"
      @added="handleAdded"
    />
  </main>
</template>

<style scoped>
.monitoring-center {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 19px;
  padding: 23px clamp(12px, 2vw, 28px) 25px;
  color: var(--text-primary);
  min-width: 0;
}
.monitoring-center h2 {
  font-size: 17px;
  margin: 0;
}
.monitoring-center__header,
.monitoring-center__section-heading,
.monitoring-center__toolbar,
.monitoring-center__table-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.monitoring-center__header h1 {
  margin: 0;
  font-size: 29px;
  line-height: 1.35;
}
.monitoring-center__header p {
  margin: 5px 0 0;
  color: var(--text-secondary);
  font-size: 14px;
}
.monitoring-center__actions,
.monitoring-center__live,
.monitoring-center__table-title,
.monitoring-center__point-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.monitoring-center__actions .el-button + .el-button {
  margin-left: 0;
}
.monitoring-center__live {
  color: var(--text-secondary);
  font-size: 13px;
}
.monitoring-center__live.is-live {
  color: var(--status-text-normal);
}
.monitoring-center__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}
.monitoring-center__live time {
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
  margin-right: 5px;
}
.monitoring-center__empty,
.monitoring-center__card,
.monitoring-center__table {
  background: var(--panel-bg);
  border: 1px solid var(--border-color);
  border-radius: 10px;
}
.monitoring-center__empty {
  flex: 1;
  min-height: 315px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 13px;
  padding: 20px;
  text-align: center;
}
.monitoring-center__empty-icon {
  width: 65px;
  height: 65px;
  display: grid;
  place-items: center;
  border-radius: 16px;
  font-size: 31px;
  color: var(--el-color-primary);
  background: var(--item-active-bg);
}
.monitoring-center__empty h2 {
  font-size: 22px;
}
.monitoring-center__empty p {
  margin: -5px 0 3px;
  color: var(--text-secondary);
}
.monitoring-center__notice {
  background: var(--bg-subtle);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 7px 12px;
  font-size: 13px;
}
.monitoring-center__notice .el-button {
  margin-left: 8px;
}
.monitoring-center__section-heading {
  margin-bottom: 10px;
}
.monitoring-center__section-heading small,
.monitoring-center__reading small {
  color: var(--text-secondary);
}
.monitoring-center__cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 13px;
}
.monitoring-center__card {
  min-width: 0;
  padding: 13px 15px;
  min-height: 126px;
  --monitor-accent: var(--el-color-primary);
}
.monitoring-center__card:nth-child(3n + 2) {
  --monitor-accent: var(--status-text-normal);
}
.monitoring-center__card:nth-child(3n + 3) {
  --monitor-accent: var(--el-color-primary-dark-2);
}
.monitoring-center__card-header,
.monitoring-center__card-body,
.monitoring-center__reading-value {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}
.monitoring-center__card-header h3,
.monitoring-center__reading small,
.monitoring-center__reading strong {
  margin: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.monitoring-center__card-header h3 {
  flex: 1;
  font-size: 14px;
}
.monitoring-center__point-icon {
  display: grid;
  place-items: center;
  width: 27px;
  height: 27px;
  border-radius: 6px;
  flex: none;
  color: var(--monitor-accent);
  background: var(--item-active-bg);
}
.monitoring-center__pin {
  color: var(--el-color-primary);
  flex: none;
}
.monitoring-center__card-body {
  color: var(--monitor-accent);
  justify-content: space-between;
  min-height: 58px;
  margin-top: 9px;
}
.monitoring-center__reading {
  min-width: 0;
  color: var(--text-primary);
}
.monitoring-center__reading > small {
  display: block;
}
.monitoring-center__reading strong {
  font-size: clamp(19px, 2.2vw, 31px);
}
.monitoring-center__reading strong,
.monitoring-center__number,
.monitoring-center__code {
  font-variant-numeric: tabular-nums;
}
.monitoring-center__sample-time {
  color: var(--text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.monitoring-center__row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.monitoring-center__row-actions .el-button + .el-button {
  margin-left: 0;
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
.monitoring-center__table {
  overflow: hidden;
}
.monitoring-center__toolbar {
  padding: 12px 15px;
}
.monitoring-center__filters {
  display: grid;
  grid-template-columns: minmax(112px, 145px) minmax(153px, 216px);
  gap: 8px;
}
.monitoring-center__tabs {
  display: flex;
  gap: 3px;
  padding: 3px;
  background: var(--bg-muted);
  border-radius: 7px;
}
.monitoring-center__tabs button {
  border: 0;
  border-radius: 5px;
  padding: 4px 9px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.monitoring-center__tabs button[aria-pressed="true"] {
  color: var(--el-color-primary);
  background: var(--panel-bg);
  font-weight: 600;
}
.monitoring-center__table :deep(.el-table) {
  --el-table-header-bg-color: var(--bg-subtle);
}
.monitoring-center__table :deep(.el-table__cell) {
  padding-block: 6px;
}
.monitoring-center__table :deep(.monitoring-row-new > .el-table__cell) {
  background: var(--item-hover-bg);
}
.monitoring-center__table-footer {
  font-size: 12px;
  padding: 7px 15px;
  color: var(--text-secondary);
}
@media (max-width: 1050px) {
  .monitoring-center__cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 690px) {
  .monitoring-center__cards {
    grid-template-columns: minmax(0, 1fr);
  }
  .monitoring-center__filters {
    grid-template-columns: 1fr;
    width: 100%;
  }
}
</style>
