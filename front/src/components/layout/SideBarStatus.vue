<template>
  <div class="sidebar-status" :class="{ collapsed: isCollapse }">
    <div
      v-if="!isHealthy || (!initializing && !initializationFailed)"
      class="status-indicator"
      :class="statusClass"
      :title="statusText"
    >
      <span class="status-dot"></span>
      <span class="status-label" v-if="!isCollapse">{{ statusText }}</span>
    </div>
    <div v-if="progressText" class="startup-progress" :title="progressText">
      <span v-if="!isCollapse" class="startup-label" role="status">{{
        progressText
      }}</span>
      <el-progress
        v-if="initializing"
        :aria-label="progressText"
        :percentage="percentage"
        :indeterminate="!progress?.total"
        :show-text="false"
        :stroke-width="4"
      />
      <el-icon
        v-else-if="isCollapse"
        class="startup-warning"
        :aria-label="progressText"
      >
        <WarningFilled />
      </el-icon>
    </div>
    <el-button
      v-if="canRestart && !isCollapse"
      class="restart-btn"
      size="small"
      :loading="restarting"
      @click="handleRestart"
    >
      {{ $t("sidebar.restartBackend") }}
    </el-button>
    <el-tooltip
      v-else-if="canRestart && isCollapse"
      :content="$t('sidebar.restartBackend')"
      placement="right"
    >
      <el-button
        class="restart-btn-collapsed"
        size="small"
        :loading="restarting"
        @click="handleRestart"
      >
        <el-icon><Refresh /></el-icon>
      </el-button>
    </el-tooltip>
  </div>
</template>

<script lang="ts" setup>
import { ref, computed, onMounted, onUnmounted } from "vue";
import { Refresh, WarningFilled } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { showError, showErrorOnce } from "@/api/http";
import { isTauri, checkBackendStatus, restartBackend } from "@/utils/tauri";
import { useI18n } from "vue-i18n";
import { isAutoRefreshPaused } from "@/composables/autoRefreshGate";
import { backendHealth } from "@/composables/backendStartup";

defineProps<{
  isCollapse: boolean;
}>();

const { t } = useI18n();
const isHealthy = ref(false);
const restarting = ref(false);
const checking = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let stopped = false;
let statusRevision = 0;
let consecutiveFailures = 0;
const FAILURE_THRESHOLD = 3;
const initializing = computed(
  () => backendHealth.value?.status === "initializing",
);
const initializationFailed = computed(
  () => backendHealth.value?.status === "failed",
);
const progress = computed(() => backendHealth.value?.device_initialization);
const canRestart = computed(
  () =>
    restarting.value ||
    initializationFailed.value ||
    (!isHealthy.value && backendHealth.value !== undefined),
);
const percentage = computed(() => {
  const current = progress.value;
  return current?.total
    ? Math.round((current.completed / current.total) * 100)
    : 0;
});
const progressText = computed(() => {
  if (!isHealthy.value) return "";
  if (initializationFailed.value) return t("sidebar.deviceLoadFailed");
  const current = progress.value;
  if (initializing.value) {
    return current?.current_device
      ? t("sidebar.loadingDevice", {
          name: current.current_device,
          current: current.completed + 1,
          total: current.total,
        })
      : t("sidebar.loadingDevices");
  }
  return current?.failed
    ? t("sidebar.devicesSkipped", { count: current.failed })
    : "";
});

const statusClass = computed(() => ({
  healthy: isHealthy.value,
  unhealthy: !isHealthy.value,
}));

const statusText = computed(() => {
  if (checking.value && !isHealthy.value) return t("sidebar.checking");
  return isHealthy.value
    ? t("sidebar.backendHealthy")
    : t("sidebar.backendDown");
});

const doHealthCheck = async () => {
  if (!restarting.value && !isAutoRefreshPaused.value) {
    const revision = statusRevision;
    checking.value = true;
    const status = await checkBackendStatus();
    checking.value = false;
    if (stopped) return;
    if (revision === statusRevision && status.online) {
      consecutiveFailures = 0;
      isHealthy.value = true;
      if (status.health || backendHealth.value === undefined) {
        backendHealth.value = status.health ?? null;
      }
    } else if (revision === statusRevision) {
      consecutiveFailures++;
      if (consecutiveFailures >= FAILURE_THRESHOLD) {
        isHealthy.value = false;
      }
      if (backendHealth.value === undefined) backendHealth.value = null;
    }
  }
  if (!stopped) {
    timer = setTimeout(
      doHealthCheck,
      !backendHealth.value || initializing.value || restarting.value
        ? 1000
        : 5000,
    );
  }
};

const handleRestart = async () => {
  if (restarting.value) return;
  if (!isTauri()) {
    ElMessage.warning(t("sidebar.restartUnavailable"));
    return;
  }
  restarting.value = true;
  isHealthy.value = false;
  statusRevision++;
  backendHealth.value = undefined;
  try {
    await restartBackend();
    // Rust 已等待健康检查成功；前端再确认一次，确保状态栏与实际服务一致。
    const status = await checkBackendStatus();
    isHealthy.value = status.online;
    backendHealth.value = status.health ?? (status.online ? null : undefined);
    consecutiveFailures = status.online ? 0 : FAILURE_THRESHOLD;
    if (status.online && status.health?.status !== "failed") {
      ElMessage.success(t("sidebar.restartSuccess"));
    } else {
      showErrorOnce(t("sidebar.restartFailed"));
    }
  } catch (error) {
    console.error("Restart backend failed:", error);
    isHealthy.value = false;
    showError(error, t("sidebar.restartFailed"));
  } finally {
    restarting.value = false;
  }
};

onMounted(doHealthCheck);

onUnmounted(() => {
  stopped = true;
  clearTimeout(timer);
});
</script>

<style lang="scss" scoped>
.sidebar-status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-top: 1px solid var(--sb-border, rgba(255, 255, 255, 0.08));
  background: var(--sb-bg-main);
  gap: 6px;
  min-height: 40px;

  &.collapsed {
    flex-direction: column;
    padding: 8px 4px;
    gap: 6px;
  }
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.status-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  transition: background-color 0.3s;

  .healthy & {
    background-color: #67c23a;
    box-shadow: 0 0 6px rgba(103, 194, 58, 0.5);
    animation: breathe 2s ease-in-out infinite;
  }

  .unhealthy & {
    background-color: #f56c6c;
    box-shadow: 0 0 6px rgba(245, 108, 108, 0.5);
    animation: pulse-red 1.5s ease-in-out infinite;
  }
}

@keyframes breathe {
  0% {
    box-shadow: 0 0 0 0 rgba(103, 194, 58, 0.7);
  }
  70% {
    box-shadow: 0 0 0 5px rgba(103, 194, 58, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(103, 194, 58, 0);
  }
}

@keyframes pulse-red {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.5;
  }
}

.status-label {
  font-size: 12px;
  color: var(--text-secondary, rgba(255, 255, 255, 0.6));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.startup-progress {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 4px;

  .collapsed & {
    width: 100%;
    max-width: 32px;
    justify-items: center;

    :deep(.el-progress) {
      width: 100%;
    }
  }
}

.startup-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--text-secondary);
}

.startup-warning {
  color: var(--el-color-warning);
}

.restart-btn {
  flex-shrink: 0;
  padding: 0 8px;
  height: 26px;
  font-size: 11px;
  border-color: #f56c6c;
  color: #f56c6c;

  &:hover {
    background-color: rgba(245, 108, 108, 0.1);
  }
}

.restart-btn-collapsed {
  padding: 4px;
  height: 26px;
  width: 26px;
  font-size: 12px;
  border-color: #f56c6c;
  color: #f56c6c;

  &:hover {
    background-color: rgba(245, 108, 108, 0.1);
  }
}
</style>
