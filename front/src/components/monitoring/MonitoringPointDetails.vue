<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import {
  ArrowDown,
  ArrowRight,
  Connection,
  DataLine,
  EditPen,
} from "@element-plus/icons-vue";
import { getApiErrorMessage } from "@/api/http";
import { formatBeijingDateTime } from "@/utils/beijingTime";
import {
  getMonitoringDetails,
  setMonitoringValue,
  type MonitoringDetails,
  type MonitorSnapshot,
} from "@/api/monitoringApi";

const props = defineProps<{ point: MonitorSnapshot | null }>();
const emit = defineEmits<{ close: []; written: [] }>();
const { t } = useI18n();
const details = ref<MonitoringDetails>();
const loading = ref(false);
const writing = ref(false);
const loadError = ref("");
const writeError = ref("");
const value = ref("");
const booleanValue = ref<boolean>();

const canSubmit = computed(() => {
  const type = details.value?.write_type;
  if (!type) return false;
  if (type === "Boolean") return booleanValue.value !== undefined;
  return (
    Boolean(value.value.trim()) ||
    [
      "String",
      "VisibleString",
      "Utf8String",
      "ByteString",
      "OctetString",
      "BitString",
    ].includes(type)
  );
});

watch(
  () => props.point?.id,
  async (id, _, onCleanup) => {
    details.value = undefined;
    loadError.value = "";
    writeError.value = "";
    value.value = "";
    booleanValue.value = undefined;
    if (id == null) return;
    const request = new AbortController();
    onCleanup(() => request.abort());
    loading.value = true;
    try {
      const result = await getMonitoringDetails(id, request.signal);
      if (!request.signal.aborted) details.value = result;
    } catch (error) {
      if (!request.signal.aborted) loadError.value = getApiErrorMessage(error);
    } finally {
      if (!request.signal.aborted) loading.value = false;
    }
  },
  { immediate: true },
);

async function submit() {
  if (!props.point || !canSubmit.value || writing.value) return;
  const id = props.point.id;
  writing.value = true;
  writeError.value = "";
  try {
    await setMonitoringValue(id, booleanValue.value ?? value.value);
    ElMessage.success(t("monitoring.writeSuccess"));
    emit("written");
  } catch (error) {
    writeError.value = getApiErrorMessage(error);
  } finally {
    writing.value = false;
  }
}
</script>

<template>
  <el-dialog
    :model-value="point !== null"
    class="monitoring-point-dialog"
    width="min(760px, calc(100% - 24px))"
    align-center
    :show-close="!writing"
    :close-on-click-modal="false"
    :close-on-press-escape="!writing"
    @update:model-value="!$event && emit('close')"
  >
    <template #header="{ titleId }">
      <div v-if="point" class="point-details__heading">
        <div class="point-details__icon" aria-hidden="true">
          <el-icon><DataLine /></el-icon>
        </div>
        <div>
          <h2 :id="titleId">{{ point.name }}</h2>
          <div class="point-details__identity">
            <span>{{ point.device_name }}</span>
            <code>{{ point.code }}</code>
            <span v-if="point.station != null">{{
              t("monitoring.station", { station: point.station })
            }}</span>
          </div>
        </div>
      </div>
    </template>

    <div v-if="point" v-loading="loading" class="point-details">
      <div class="point-details__reading">
        <div class="point-details__value">
          <span>{{ t("monitoring.currentValue") }}</span>
          <div class="point-details__measurement">
            <strong>{{
              typeof point.value === "boolean"
                ? t(
                    point.value
                      ? "monitoring.trueValue"
                      : "monitoring.falseValue",
                  )
                : (point.value ?? "—")
            }}</strong>
            <span v-if="point.unit">{{ point.unit }}</span>
          </div>
        </div>
        <div class="point-details__sample">
          <span class="point-details__status" :data-status="point.status">
            {{ t(`monitoring.state.${point.status}`) }}
          </span>
          <div>
            <span>{{ t("monitoring.lastSample") }}</span>
            <time :datetime="point.sampled_at ?? undefined">{{
              formatBeijingDateTime(point.sampled_at, false)
            }}</time>
          </div>
        </div>
      </div>
      <el-alert
        v-if="loadError"
        :title="loadError"
        type="error"
        :closable="false"
      />
      <template v-if="details">
        <section class="point-details__write">
          <h3>
            <el-icon aria-hidden="true"><EditPen /></el-icon
            >{{ t("monitoring.editValue") }}
          </h3>
          <el-form
            v-if="details.write_type"
            class="point-details__form"
            label-position="top"
            @submit.prevent="submit"
          >
            <el-form-item :label="t('monitoring.newValue')">
              <el-select
                v-if="details.write_type === 'Boolean'"
                v-model="booleanValue"
                :disabled="writing"
              >
                <el-option :label="t('monitoring.trueValue')" :value="true" />
                <el-option :label="t('monitoring.falseValue')" :value="false" />
              </el-select>
              <el-input
                v-else
                v-model="value"
                :disabled="writing"
                :placeholder="
                  details.write_type === 'Number'
                    ? undefined
                    : details.write_type
                "
              />
            </el-form-item>
            <el-button
              type="primary"
              native-type="submit"
              :loading="writing"
              :disabled="!canSubmit"
            >
              {{ t("monitoring.writeValue") }}
            </el-button>
            <p
              v-if="writeError"
              class="point-details__field-error"
              role="alert"
            >
              {{ writeError }}
            </p>
          </el-form>
          <p v-else class="point-details__muted">
            {{ details.write_error || t("monitoring.cannotWrite") }}
          </p>
        </section>
        <section class="point-details__relationships">
          <h3>
            <el-icon aria-hidden="true"><Connection /></el-icon
            >{{ t("monitoring.relationships") }}
          </h3>
          <p v-if="!details.mappings.length" class="point-details__empty">
            {{ t("monitoring.noRelationships") }}
          </p>
          <article
            v-for="mapping in details.mappings"
            :key="mapping.id"
            class="point-details__mapping"
          >
            <div class="point-details__tags">
              <el-tag v-if="mapping.is_target" size="small" effect="plain">{{
                t("monitoring.upstream")
              }}</el-tag>
              <el-tag v-if="mapping.is_source" size="small" effect="plain">{{
                t("monitoring.downstream")
              }}</el-tag>
              <el-tag
                v-if="!mapping.enabled"
                class="point-details__disabled"
                size="small"
                type="info"
                >{{ t("monitoring.mappingDisabled") }}</el-tag
              >
            </div>
            <div class="point-details__flow">
              <div class="point-details__endpoint">
                <span>{{ t("monitoring.sourcePoints") }}</span>
                <ul v-if="mapping.sources.length">
                  <li v-for="(source, index) in mapping.sources" :key="index">
                    <code>{{ source.alias }}</code>
                    <span
                      >{{ source.device_name }} / {{ source.point_code }}</span
                    >
                  </li>
                </ul>
                <span v-else>—</span>
              </div>
              <span class="point-details__arrow" aria-hidden="true">
                <el-icon class="point-details__arrow-right"
                  ><ArrowRight
                /></el-icon>
                <el-icon class="point-details__arrow-down"
                  ><ArrowDown
                /></el-icon>
              </span>
              <div
                class="point-details__endpoint"
                :class="{ 'is-current': mapping.is_target }"
              >
                <span>{{ t("monitoring.targetPoint") }}</span>
                <strong
                  >{{ mapping.target.device_name }} /
                  {{ mapping.target.point_code }}</strong
                >
              </div>
            </div>
            <div class="point-details__formula">
              <span>{{ t("monitoring.formula") }}</span>
              <code>{{ mapping.formula }}</code>
            </div>
          </article>
        </section>
      </template>
    </div>
  </el-dialog>
</template>

<style scoped>
:global(.monitoring-point-dialog.el-dialog) {
  --el-dialog-padding-primary: clamp(14px, 4vw, 24px);
  --el-dialog-bg-color: var(--panel-bg);
  --el-dialog-border-radius: 16px;
}

.point-details {
  display: grid;
  gap: 16px;
  min-height: 72px;
  max-height: min(660px, 68dvh);
  overflow: auto;
  scrollbar-width: thin;
  color: var(--text-primary);
}

.point-details__heading {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-right: 24px;
  overflow-wrap: anywhere;
}

.point-details__heading h2 {
  margin: 0 0 4px;
  color: var(--text-primary);
  font-size: clamp(18px, 4vw, 22px);
  line-height: 1.3;
}

.point-details__icon {
  display: grid;
  flex: none;
  width: 42px;
  height: 42px;
  place-items: center;
  border-radius: 11px;
  background: var(--item-active-bg);
  color: var(--el-color-primary);
  font-size: 22px;
}

.point-details__identity {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  color: var(--text-secondary);
  font-size: 12px;
}

.point-details__identity code,
.point-details__endpoint code {
  width: fit-content;
  max-width: 100%;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--panel-bg);
  color: var(--el-color-primary);
}

.point-details__identity code {
  background: var(--bg-subtle);
}

.point-details__reading {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, auto);
  gap: 12px;
  align-items: start;
  padding: clamp(12px, 4vw, 19px);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  background: var(--bg-subtle);
  overflow-wrap: anywhere;
}

.point-details__value > span,
.point-details__sample > div > span,
.point-details__endpoint > span,
.point-details__formula > span {
  color: var(--text-secondary);
  font-size: 12px;
}

.point-details__measurement {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
  margin-top: 4px;
}

.point-details__measurement strong {
  min-width: 0;
  font-size: clamp(24px, 6vw, 36px);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.point-details__measurement span {
  color: var(--text-secondary);
}

.point-details__sample {
  display: grid;
  gap: 8px;
  justify-items: end;
  text-align: right;
  font-size: 12px;
}

.point-details__sample time {
  display: block;
  font-variant-numeric: tabular-nums;
}

.point-details__status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 6px;
  background: var(--status-error-bg);
  color: var(--status-text-error);
  font-weight: 600;
}

.point-details__status::before {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
  content: "";
}

.point-details__status[data-status="normal"] {
  background: var(--status-normal-bg);
  color: var(--status-text-normal);
}

.point-details__status[data-status="pending"],
.point-details__status[data-status="offline"] {
  background: var(--bg-muted);
  color: var(--text-secondary);
}

.point-details h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 12px;
  color: var(--text-primary);
  font-size: 15px;
}

.point-details h3 .el-icon {
  color: var(--el-color-primary);
}

.point-details__write,
.point-details__mapping {
  padding: clamp(12px, 3vw, 16px);
  border: 1px solid var(--border-color);
  border-radius: 12px;
}

.point-details__form {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px 12px;
  align-items: end;
}

.point-details__form :deep(.el-form-item) {
  margin-bottom: 0;
}

.point-details__form :deep(.el-form-item__label) {
  margin-bottom: 4px;
  color: var(--text-secondary);
  font-size: 12px;
}

.point-details__field-error {
  grid-column: 1 / -1;
  margin: 0;
  color: var(--status-text-error);
  overflow-wrap: anywhere;
}

.point-details__muted,
.point-details__empty {
  margin: 0;
  color: var(--text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.point-details__empty {
  padding: 22px 12px;
  border: 1px dashed var(--border-color);
  border-radius: 12px;
  text-align: center;
}

.point-details__mapping {
  display: grid;
  gap: 10px;
  overflow-wrap: anywhere;
}

.point-details__mapping + .point-details__mapping {
  margin-top: 8px;
}

.point-details__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.point-details__disabled {
  margin-left: auto;
}

.point-details__flow {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: stretch;
  gap: 8px;
}

.point-details__endpoint,
.point-details__formula {
  display: grid;
  align-content: start;
  gap: 5px;
  min-width: 0;
  padding: 9px 11px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--bg-subtle);
}

.point-details__endpoint.is-current {
  border-color: var(--el-color-primary-light-7);
}

.point-details__endpoint ul {
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.point-details__endpoint li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 7px;
  font-size: 13px;
}

.point-details__arrow {
  display: grid;
  align-self: center;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--item-active-bg);
  color: var(--el-color-primary);
}

.point-details__arrow .point-details__arrow-down {
  display: none;
}

.point-details__formula code {
  color: var(--text-primary);
  white-space: pre-wrap;
}

@media (max-width: 520px) {
  .point-details__flow {
    grid-template-columns: minmax(0, 1fr);
  }

  .point-details__arrow {
    justify-self: center;
  }

  .point-details__arrow .point-details__arrow-right {
    display: none;
  }

  .point-details__arrow .point-details__arrow-down {
    display: inline-flex;
  }
}
</style>
