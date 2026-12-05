<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
  CirclePlus,
  Close,
  Cpu,
  Folder,
  Plus,
  Search,
} from "@element-plus/icons-vue";
import { getChannelList } from "@/api/channelApi";
import {
  getDeviceGroupTree,
  type DeviceGroupTreeNode,
} from "@/api/deviceGroupApi";
import { getApiErrorMessage } from "@/api/http";
import {
  addMonitoringEntries,
  getMonitoringCandidates,
  pointReferenceKey,
  type MonitorCandidate,
  type MonitorKind,
} from "@/api/monitoringApi";
import type { ChannelInfo } from "@/types/channel";

interface TreeNode {
  key: string;
  label: string;
  channel?: ChannelInfo;
  children?: TreeNode[];
}

const emit = defineEmits<{ close: []; added: [ids: number[]] }>();
const { t } = useI18n();
const pageSize = ref(10);
const channels = ref<ChannelInfo[]>([]);
const groups = ref<DeviceGroupTreeNode[]>([]);
const deviceFilter = ref("");
const search = ref("");
const kind = ref<MonitorKind>();
const page = ref(1);
const activeChannel = ref<ChannelInfo>();
const draft = ref(new Map<string, MonitorCandidate & { pinned: boolean }>());
const issues = ref(new Map<string, string>());
const saveError = ref("");
const saving = ref(false);
const deviceLoading = ref(true);
const deviceError = ref(false);
const pointLoading = ref(false);
const pointError = ref(false);
const catalog = ref<{
  items: MonitorCandidate[];
  total: number;
  supported: boolean;
}>({ items: [], total: 0, supported: true });
let request: AbortController | undefined;
let searchTimer: ReturnType<typeof setTimeout> | undefined;
let alive = true;

const selectedPoints = computed(() => [...draft.value.values()]);
const selectedPinnedCount = computed(
  () => selectedPoints.value.filter((point) => point.pinned).length,
);
const selectedDevices = computed(
  () => new Set(selectedPoints.value.map((point) => point.channel_id)).size,
);
const perChannel = computed(() => {
  const counts = new Map<number, number>();
  for (const item of selectedPoints.value)
    counts.set(item.channel_id, (counts.get(item.channel_id) ?? 0) + 1);
  return counts;
});

const tree = computed(() => {
  const grouped = new Set<number>();
  const query = deviceFilter.value.trim().toLocaleLowerCase();
  const deviceNode = (channel: ChannelInfo): TreeNode => ({
    key: `channel-${channel.id}`,
    label: channel.name,
    channel,
  });
  const visible = (channel: ChannelInfo) =>
    !query ||
    [channel.name, channel.code].some((value) =>
      value.toLocaleLowerCase().includes(query),
    );
  function groupNode(group: DeviceGroupTreeNode): TreeNode {
    const children = group.children
      .map(groupNode)
      .filter((child) => child.children?.length);
    const ids = new Set(group.devices.map((device) => device.id));
    for (const channel of channels.value) {
      if (channel.device_id == null || !ids.has(channel.device_id)) continue;
      grouped.add(channel.id);
      if (visible(channel)) children.push(deviceNode(channel));
    }
    return { key: `group-${group.id}`, label: group.name, children };
  }
  const roots = groups.value
    .map(groupNode)
    .filter((group) => group.children?.length);
  const ungrouped = channels.value
    .filter((channel) => !grouped.has(channel.id) && visible(channel))
    .map(deviceNode);
  if (ungrouped.length)
    roots.push({
      key: "ungrouped",
      label: t("monitoring.ungrouped"),
      children: ungrouped,
    });
  return roots;
});

async function loadDevices() {
  deviceLoading.value = true;
  deviceError.value = false;
  try {
    const [channelList, groupTree] = await Promise.all([
      getChannelList(),
      getDeviceGroupTree(),
    ]);
    if (!alive) return;
    channels.value = channelList;
    groups.value = groupTree.groups;
    activeChannel.value = channelList[0];
  } catch {
    if (alive) deviceError.value = true;
  } finally {
    if (alive) deviceLoading.value = false;
  }
}

function changeDevice(node: TreeNode) {
  if (!node.channel || node.channel.id === activeChannel.value?.id) return;
  page.value = 1;
  search.value = "";
  kind.value = undefined;
  activeChannel.value = node.channel;
}

function queueCatalog(delay = 0) {
  clearTimeout(searchTimer);
  request?.abort();
  if (!activeChannel.value) return;
  pointLoading.value = true;
  pointError.value = false;
  searchTimer = setTimeout(() => void loadCatalog(), delay);
}

async function loadCatalog() {
  const channel = activeChannel.value;
  if (!channel) return;
  const limit = pageSize.value;
  const handle = new AbortController();
  request = handle;
  try {
    const result = await getMonitoringCandidates(
      channel.id,
      {
        search: search.value.trim(),
        kind: kind.value || undefined,
        offset: (page.value - 1) * limit,
        limit,
      },
      handle.signal,
    );
    if (!handle.signal.aborted) {
      catalog.value = result;
      const lastPage = Math.max(1, Math.ceil(result.total / limit));
      if (page.value > lastPage) page.value = lastPage;
      for (const point of result.items)
        if (point.already_added) removeFromDraft(point);
    }
  } catch {
    if (!handle.signal.aborted) pointError.value = true;
  } finally {
    if (!handle.signal.aborted) pointLoading.value = false;
  }
}

watch(
  activeChannel,
  () => {
    catalog.value = { items: [], total: 0, supported: true };
    queueCatalog();
  },
  { flush: "post" },
);
watch([search, kind, page, pageSize], () => queueCatalog(180), {
  flush: "post",
});

function removeFromDraft(point: MonitorCandidate) {
  const key = pointReferenceKey(point);
  draft.value.delete(key);
  issues.value.delete(key);
}

function toggleSelection(point: MonitorCandidate, checked: boolean) {
  const key = pointReferenceKey(point);
  if (!checked) removeFromDraft(point);
  else if (!point.already_added && !draft.value.has(key))
    draft.value.set(key, { ...point, pinned: false });
}

function candidateRowClass({ row }: { row: MonitorCandidate }) {
  return draft.value.has(pointReferenceKey(row)) ? "is-selected-point" : "";
}

function clearSelection() {
  draft.value.clear();
  issues.value.clear();
}

function setSelectedPinned(pinned: boolean) {
  if (saving.value) return;
  for (const point of selectedPoints.value) point.pinned = pinned;
}

async function submit() {
  if (!draft.value.size || saving.value) return;
  saving.value = true;
  saveError.value = "";
  issues.value.clear();
  try {
    const result = await addMonitoringEntries(selectedPoints.value);
    if (!alive) return;
    for (const issue of result.issues) {
      issues.value.set(
        pointReferenceKey(issue),
        t(
          issue.reason === "missing"
            ? "monitoring.candidateRemoved"
            : "monitoring.candidateUnsupported",
        ),
      );
    }
    if (!result.issues.length) emit("added", result.added);
  } catch (error) {
    if (alive) saveError.value = getApiErrorMessage(error);
  } finally {
    if (alive) saving.value = false;
  }
}

onMounted(() => void loadDevices());
onUnmounted(() => {
  alive = false;
  request?.abort();
  clearTimeout(searchTimer);
});
</script>

<template>
  <el-dialog
    :model-value="true"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :title="t('monitoring.addTitle')"
    class="monitor-picker management-dialog"
    append-to-body
    @update:model-value="
      (open: boolean) => {
        if (!open) emit('close');
      }
    "
  >
    <template #header="{ titleId }">
      <div class="management-heading">
        <el-icon><CirclePlus /></el-icon>
        <h2 :id="titleId">{{ t("monitoring.addTitle") }}</h2>
        <span>{{ t("monitoring.addDescription") }}</span>
      </div>
    </template>

    <div class="management-layout monitor-picker__body" v-loading="saving">
      <aside
        class="management-sidebar monitor-picker__devices"
        v-loading="deviceLoading"
      >
        <el-input
          v-model="deviceFilter"
          :prefix-icon="Search"
          :placeholder="t('monitoring.findDevice')"
          :aria-label="t('monitoring.findDevice')"
          clearable
        />
        <div class="tree-caption monitor-picker__section-heading">
          <span>{{ t("deviceManagement.tree") }}</span>
          <span>{{
            t("monitoring.deviceCount", { count: channels.length })
          }}</span>
        </div>
        <div v-if="deviceError" class="monitor-picker__message" role="alert">
          {{ t("monitoring.catalogError") }}
          <el-button link type="primary" @click="loadDevices">{{
            t("monitoring.retry")
          }}</el-button>
        </div>
        <el-scrollbar
          v-else
          class="management-tree-scroll monitor-picker__scroll"
        >
          <el-tree
            :data="tree"
            node-key="key"
            default-expand-all
            highlight-current
            :current-node-key="
              activeChannel ? `channel-${activeChannel.id}` : undefined
            "
            :expand-on-click-node="true"
            :empty-text="deviceLoading ? ' ' : t('monitoring.noDevices')"
            :aria-label="t('deviceManagement.tree')"
            @node-click="changeDevice"
          >
            <template #default="{ data }">
              <div
                class="management-tree-node monitor-picker__node"
                :title="data.label"
              >
                <el-icon
                  ><component :is="data.channel ? Cpu : Folder"
                /></el-icon>
                <span class="tree-node-label">{{ data.label }}</span>
                <el-tag
                  v-if="data.channel && perChannel.get(data.channel.id)"
                  size="small"
                  effect="light"
                  >{{ perChannel.get(data.channel.id) }}</el-tag
                >
              </div>
            </template>
          </el-tree>
        </el-scrollbar>
      </aside>

      <section
        class="management-main monitor-picker__catalog"
        v-loading="pointLoading"
      >
        <div v-if="activeChannel" class="management-list">
          <div class="management-filters monitor-picker__filters">
            <h3 :title="activeChannel.name">{{ activeChannel.name }}</h3>
            <div class="monitor-picker__search">
              <el-input
                v-model="search"
                :prefix-icon="Search"
                :placeholder="t('monitoring.findPoint')"
                :aria-label="t('monitoring.findPoint')"
                clearable
                @input="page = 1"
              />
              <el-select
                v-model="kind"
                :placeholder="t('monitoring.allKinds')"
                :aria-label="t('monitoring.allKinds')"
                clearable
                @change="page = 1"
              >
                <el-option
                  v-for="item in ['analog', 'digital']"
                  :key="item"
                  :label="t(`monitoring.${item}`)"
                  :value="item"
                />
              </el-select>
            </div>
          </div>
          <div v-if="pointError" class="monitor-picker__message" role="alert">
            {{ t("monitoring.catalogError") }}
            <el-button link type="primary" @click="queueCatalog()">{{
              t("monitoring.retry")
            }}</el-button>
          </div>
          <p v-else-if="!catalog.supported" class="monitor-picker__message">
            {{ t("monitoring.unsupported") }}
          </p>
          <el-table
            v-else
            class="management-table monitor-picker__table"
            height="100%"
            :data="catalog.items"
            :row-key="pointReferenceKey"
            :empty-text="pointLoading ? ' ' : t('monitoring.noCandidates')"
            :row-class-name="candidateRowClass"
          >
            <el-table-column width="44">
              <template #default="{ row }">
                <el-checkbox
                  :model-value="
                    row.already_added || draft.has(pointReferenceKey(row))
                  "
                  :disabled="row.already_added || saving"
                  :aria-label="row.name"
                  @change="(checked: boolean) => toggleSelection(row, checked)"
                />
              </template>
            </el-table-column>
            <el-table-column :label="t('monitoring.point')" min-width="154">
              <template #default="{ row }">
                <strong>{{ row.name }}</strong>
                <small class="monitor-picker__metadata"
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
            <el-table-column :label="t('monitoring.kind')" width="86">
              <template #default="{ row }">{{
                t(`monitoring.${row.kind}`)
              }}</template>
            </el-table-column>
            <el-table-column :label="t('monitoring.unit')" width="60">
              <template #default="{ row }">{{ row.unit || "—" }}</template>
            </el-table-column>
            <el-table-column :label="t('monitoring.status')" width="96">
              <template #default="{ row }">
                <el-tag v-if="row.already_added" type="info" size="small">{{
                  t("monitoring.alreadyAdded")
                }}</el-tag>
                <el-tag
                  v-else-if="draft.has(pointReferenceKey(row))"
                  size="small"
                  >{{ t("monitoring.selectedTag") }}</el-tag
                >
              </template>
            </el-table-column>
          </el-table>
          <div class="management-pagination monitor-picker__pagination">
            <span>{{
              t("monitoring.pointCount", { count: catalog.total })
            }}</span>
            <el-pagination
              v-if="catalog.supported"
              v-model:current-page="page"
              v-model:page-size="pageSize"
              :page-sizes="[10, 20, 50, 100]"
              :pager-count="5"
              :total="catalog.total"
              layout="sizes, prev, pager, next"
              small
              @size-change="page = 1"
            />
          </div>
        </div>
      </section>

      <aside class="monitor-picker__selected">
        <div class="monitor-picker__section-heading">
          <h3>
            {{ t("monitoring.selected") }}
            <el-tag size="small">{{ draft.size }}</el-tag>
          </h3>
          <el-button
            link
            type="primary"
            :disabled="!draft.size || saving"
            @click="clearSelection"
            >{{ t("common.clear") }}</el-button
          >
        </div>
        <small>{{
          t("monitoring.fromDevices", { count: selectedDevices })
        }}</small>
        <div v-if="draft.size" class="monitor-picker__pin-actions">
          <el-button
            link
            type="primary"
            size="small"
            :disabled="saving || selectedPinnedCount === draft.size"
            @click="setSelectedPinned(true)"
            >{{ t("monitoring.pinAll") }}</el-button
          >
          <el-button
            link
            size="small"
            :disabled="saving || selectedPinnedCount === 0"
            @click="setSelectedPinned(false)"
            >{{ t("monitoring.unpinAll") }}</el-button
          >
        </div>
        <p v-if="!draft.size" class="monitor-picker__message">
          {{ t("monitoring.selectedEmpty") }}
        </p>
        <el-scrollbar
          v-else
          class="monitor-picker__scroll monitor-picker__selected-scroll"
        >
          <ul class="monitor-picker__selection">
            <li v-for="point in selectedPoints" :key="pointReferenceKey(point)">
              <div>
                <strong>{{ point.name }}</strong>
                <small class="monitor-picker__metadata"
                  >{{ point.device_name }} · {{ point.code }}</small
                >
                <el-checkbox
                  v-model="point.pinned"
                  size="small"
                  :disabled="saving"
                  :aria-label="t('monitoring.pinPoint', { name: point.name })"
                  >{{ t("monitoring.pin") }}</el-checkbox
                >
                <small
                  v-if="issues.has(pointReferenceKey(point))"
                  class="monitor-picker__issue"
                  role="alert"
                  >{{ issues.get(pointReferenceKey(point)) }}</small
                >
              </div>
              <el-button
                text
                :icon="Close"
                :disabled="saving"
                :title="t('monitoring.unselect', { name: point.name })"
                :aria-label="t('monitoring.unselect', { name: point.name })"
                @click="removeFromDraft(point)"
              />
            </li>
          </ul>
        </el-scrollbar>
      </aside>
    </div>

    <template #footer>
      <div
        v-if="saveError"
        class="monitor-picker__issue monitor-picker__save-error"
        role="alert"
      >
        {{ saveError }}
      </div>
      <div class="management-footer monitor-picker__footer">
        <span>{{
          t("monitoring.confirmSummary", {
            points: draft.size,
            devices: selectedDevices,
          })
        }}</span>
        <div>
          <el-button :disabled="saving" @click="emit('close')">{{
            t("common.cancel")
          }}</el-button>
          <el-button
            type="primary"
            :icon="Plus"
            :loading="saving"
            :disabled="!draft.size || issues.size > 0"
            @click="submit"
            >{{ t("monitoring.addCount", { count: draft.size }) }}</el-button
          >
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.monitor-picker__section-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  justify-content: space-between;
}
.monitor-picker__section-heading h3,
.monitor-picker__filters h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}
.monitor-picker__body {
  --management-dialog-layout: grid;
  grid-template-columns: auto minmax(0, 1fr) clamp(205px, 22vw, 280px);
  overflow: hidden;
}
.monitor-picker__devices {
  min-height: 0;
}
.monitor-picker__selected {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  min-height: 0;
  padding: 16px 14px;
  background: var(--bg-subtle);
  border-left: 1px solid var(--border-color);
}
.monitor-picker__selected small {
  color: var(--text-secondary);
  font-size: 12px;
}
.monitor-picker__pin-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.monitor-picker__pin-actions .el-button + .el-button {
  margin-left: 0;
}
.monitor-picker__selected-scroll {
  flex: 1;
  min-height: 0;
}
.monitor-picker__scroll :deep(.el-scrollbar__wrap),
.monitor-picker__table :deep(.el-table__body-wrapper .el-scrollbar__wrap) {
  overscroll-behavior: contain;
}
.monitor-picker__node .el-tag {
  margin-left: auto;
  flex: none;
}
.monitor-picker__filters,
.monitor-picker__pagination {
  flex-shrink: 0;
}
.monitor-picker__filters h3 {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.monitor-picker__search {
  flex: 0 1 360px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(88px, 118px);
  gap: 8px;
  min-width: 0;
}
.monitor-picker__pagination {
  flex-wrap: wrap;
  gap: 8px;
}
.monitor-picker__pagination :deep(.el-pagination) {
  max-width: 100%;
  flex-wrap: wrap;
  row-gap: 4px;
}
.monitor-picker__table :deep(.is-selected-point > .el-table__cell) {
  background: var(--management-soft);
}
.monitor-picker__metadata {
  display: block;
  line-height: 1.4;
  overflow-wrap: anywhere;
}
.monitor-picker__selection {
  list-style: none;
  margin: 0;
  padding: 0 5px 0 0;
  display: grid;
  gap: 9px;
}
.monitor-picker__selection li {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  border: 1px solid var(--border-color);
  background: var(--panel-bg);
  border-radius: 7px;
  padding: 9px 7px 9px 10px;
}
.monitor-picker__selection li .el-button {
  padding: 5px;
}
.monitor-picker__issue {
  display: block;
  color: var(--el-color-danger) !important;
}
.monitor-picker__message {
  margin: 12px;
  color: var(--text-secondary);
}
.monitor-picker__save-error {
  text-align: left;
  margin-bottom: 7px;
}
.monitor-picker__footer {
  flex-wrap: wrap;
}
@media (max-width: 720px) {
  .monitor-picker__body {
    grid-template-columns: auto minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr) minmax(96px, 30%);
  }
  .management-sidebar.monitor-picker__devices {
    grid-row: 1 / -1;
    width: clamp(100px, 28vw, 165px);
  }
  .monitor-picker__selected {
    border-left: none;
    border-top: 1px solid var(--border-color);
    padding: 8px;
  }
  .management-filters.monitor-picker__filters,
  .management-pagination.monitor-picker__pagination {
    padding: 8px;
  }
}
</style>
